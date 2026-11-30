"""Independent, persistent Web Push delivery for each browser subscription."""

import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import hashlib
import json
import logging
from pathlib import Path
import re
import sqlite3
import threading
import time
from urllib.parse import urlsplit

from notification_feed import notification_page


class TestRateLimitError(ValueError):
    """A registered device requested another test before its cooldown ended."""


def initialize(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS web_push_subscriptions (
        token_hash TEXT PRIMARY KEY, endpoint_hash TEXT NOT NULL UNIQUE,
        subscription_json TEXT NOT NULL, last_id INTEGER NOT NULL,
        failures INTEGER NOT NULL DEFAULT 0, next_attempt REAL NOT NULL DEFAULT 0,
        test_pending INTEGER NOT NULL DEFAULT 0, last_test REAL NOT NULL DEFAULT 0,
        updated_at REAL NOT NULL
    )""")


def token_hash(token):
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
        raise ValueError("Identificador de inscrição inválido")
    return hashlib.sha256(token.encode()).hexdigest()


def validated_subscription(data):
    if not isinstance(data, dict):
        raise ValueError("Inscrição inválida")
    endpoint = data.get("endpoint")
    if not isinstance(endpoint, str) or not 1 <= len(endpoint) <= 2048:
        raise ValueError("Endpoint inválido")
    url = urlsplit(endpoint)
    host = url.hostname or ""
    allowed = (host in ("fcm.googleapis.com", "jmt17.google.com")
               or host == "updates.push.services.mozilla.com"
               or host == "web.push.apple.com" or host.endswith(".notify.windows.com"))
    if (not allowed or url.scheme != "https" or url.port not in (None, 443)
            or url.username or url.password or url.fragment or not url.path.startswith("/")):
        raise ValueError("Serviço de push não permitido")
    keys = data.get("keys")
    if not isinstance(keys, dict):
        raise ValueError("Chaves ausentes")
    decoded = {}
    for name, size in (("auth", 16), ("p256dh", 65)):
        value = keys.get(name)
        if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{20,90}={0,2}", value):
            raise ValueError("Chave inválida")
        try:
            decoded[name] = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
        except ValueError:
            raise ValueError("Chave inválida") from None
        if len(decoded[name]) != size:
            raise ValueError("Chave inválida")
    from cryptography.hazmat.primitives.asymmetric import ec
    ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), decoded["p256dh"])
    return {"endpoint": endpoint, "keys": {k: keys[k] for k in ("auth", "p256dh")}}


class WebPushService:
    def __init__(self, db_path, config):
        self.db_path = db_path
        self.key_file = config("RADAR_WEB_PUSH_PRIVATE_KEY_FILE")
        self.subject = config("RADAR_WEB_PUSH_SUBJECT") or config("RADAR_PUBLIC_URL")
        self.public_key = None
        self.stopped = threading.Event()
        self.wake = threading.Event()
        self.thread = None
        if self.key_file and self.subject:
            try:
                from cryptography.hazmat.primitives import serialization
                from cryptography.hazmat.primitives.asymmetric import ec
                key = serialization.load_pem_private_key(Path(self.key_file).read_bytes(), password=None)
                if not isinstance(key, ec.EllipticCurvePrivateKey) or not isinstance(key.curve, ec.SECP256R1):
                    raise ValueError("Curva inválida")
                public = key.public_key().public_bytes(serialization.Encoding.X962,
                                                       serialization.PublicFormat.UncompressedPoint)
                self.public_key = base64.urlsafe_b64encode(public).decode().rstrip("=")
            except (ImportError, OSError, ValueError, TypeError):
                logging.warning("Web Push indisponível: confira a chave VAPID persistente")

    def status(self):
        return {"enabled": self.public_key is not None, "public_key": self.public_key}

    def subscribe(self, token, subscription):
        if not self.public_key:
            raise ValueError("Web Push não configurado")
        digest = token_hash(token)
        subscription = validated_subscription(subscription)
        endpoint = hashlib.sha256(subscription["endpoint"].encode()).hexdigest()
        encoded = json.dumps(subscription, separators=(",", ":"))
        with closing(sqlite3.connect(self.db_path, timeout=10)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            old = conn.execute("SELECT token_hash FROM web_push_subscriptions WHERE endpoint_hash=?", (endpoint,)).fetchone()
            if old and old[0] != digest:
                raise ValueError("Recrie a inscrição neste navegador")
            exists = conn.execute("SELECT 1 FROM web_push_subscriptions WHERE token_hash=?", (digest,)).fetchone()
            if not exists and conn.execute("SELECT COUNT(*) FROM web_push_subscriptions").fetchone()[0] >= 2000:
                raise ValueError("Limite de inscrições atingido")
            head = conn.execute("SELECT COALESCE(MAX(notification_id),0) FROM alert_notifications").fetchone()[0]
            conn.execute("""INSERT INTO web_push_subscriptions
                (token_hash,endpoint_hash,subscription_json,last_id,updated_at) VALUES (?,?,?,?,?)
                ON CONFLICT(token_hash) DO UPDATE SET endpoint_hash=excluded.endpoint_hash,
                subscription_json=excluded.subscription_json,failures=0,next_attempt=0,
                updated_at=excluded.updated_at""", (digest, endpoint, encoded, head, time.time()))
        self.wake.set()
        return {"subscribed": True}

    def unsubscribe(self, token):
        with closing(sqlite3.connect(self.db_path, timeout=10)) as conn, conn:
            conn.execute("DELETE FROM web_push_subscriptions WHERE token_hash=?", (token_hash(token),))
        return {"subscribed": False}

    def test(self, token):
        digest = token_hash(token)
        now = time.time()
        with closing(sqlite3.connect(self.db_path, timeout=10)) as conn, conn:
            result = conn.execute("""UPDATE web_push_subscriptions SET test_pending=1,
                last_test=?,next_attempt=0 WHERE token_hash=? AND last_test<=?""",
                (now, digest, now - 30))
            if not result.rowcount:
                if conn.execute("SELECT 1 FROM web_push_subscriptions WHERE token_hash=?", (digest,)).fetchone():
                    raise TestRateLimitError("Aguarde 30 segundos entre testes")
                raise ValueError("Ative as notificações neste dispositivo")
        self.wake.set()
        return {"queued": True}

    def start(self):
        if self.public_key:
            self.thread = threading.Thread(target=self._run, name="web-push", daemon=True)
            self.thread.start()

    def stop(self):
        self.stopped.set()
        self.wake.set()
        if self.thread:
            self.thread.join(timeout=20)

    def _send(self, subscription, payload):
        import requests
        from pywebpush import webpush

        class NoRedirectSession(requests.Session):
            def request(self, *args, **kwargs):
                kwargs["allow_redirects"] = False
                return super().request(*args, **kwargs)

        with NoRedirectSession() as session:
            return webpush(subscription_info=subscription, data=json.dumps(payload, ensure_ascii=False),
                           vapid_private_key=self.key_file, vapid_claims={"sub": self.subject},
                           ttl=86400, timeout=8, headers={"Urgency": "high"}, requests_session=session)

    def deliver(self, row):
        payload = None
        try:
            with closing(sqlite3.connect(self.db_path, timeout=10)) as conn:
                conn.row_factory = sqlite3.Row
                conn.execute("BEGIN")
                page = notification_page(conn, row["last_id"], 1)
            if row["test_pending"]:
                payload = {"notification_id": "test", "title": "TESTE — Blackout Radar",
                           "body": "Web Push ativo neste dispositivo. Nenhum incidente real foi gerado.", "url": "/"}
            elif page["reset"]:
                with closing(sqlite3.connect(self.db_path, timeout=10)) as conn, conn:
                    conn.execute("UPDATE web_push_subscriptions SET last_id=? WHERE token_hash=?",
                                 (page["head"], row["token_hash"]))
                return
            elif page["items"]:
                payload = {key: page["items"][0][key] for key in ("notification_id", "title", "body", "url")}
            else:
                return
            response = self._send(json.loads(row["subscription_json"]), payload)
            if response.status_code not in (200, 201, 202):
                raise OSError("Push recusado")
            with closing(sqlite3.connect(self.db_path, timeout=10)) as conn, conn:
                conn.execute("""UPDATE web_push_subscriptions SET failures=0,next_attempt=0,updated_at=?,
                    test_pending=CASE WHEN ? THEN 0 ELSE test_pending END,
                    last_id=CASE WHEN ? THEN last_id ELSE ? END
                    WHERE token_hash=? AND subscription_json=?""",
                    (time.time(), row["test_pending"], row["test_pending"], payload["notification_id"],
                     row["token_hash"], row["subscription_json"]))
        except Exception as exc:
            # Exceptions from providers may contain private endpoints and credentials.
            response = getattr(exc, "response", None)
            status = getattr(response, "status_code", None)
            with closing(sqlite3.connect(self.db_path, timeout=10)) as conn, conn:
                if status in (404, 410):
                    conn.execute("DELETE FROM web_push_subscriptions WHERE token_hash=? AND subscription_json=?",
                                 (row["token_hash"], row["subscription_json"]))
                else:
                    delay = min(3600, 30 * 2 ** min(row["failures"], 7))
                    conn.execute("""UPDATE web_push_subscriptions SET failures=failures+1,next_attempt=?
                        WHERE token_hash=? AND subscription_json=?""",
                        (time.time() + delay, row["token_hash"], row["subscription_json"]))
            logging.warning("Web Push: entrega adiada ou inscrição expirada (HTTP %s)", status or "indisponível")

    def _run(self):
        with ThreadPoolExecutor(max_workers=4, thread_name_prefix="web-push-send") as pool:
            while not self.stopped.is_set():
                rows = []
                try:
                    with closing(sqlite3.connect(self.db_path, timeout=10)) as conn:
                        conn.row_factory = sqlite3.Row
                        rows = conn.execute("""SELECT * FROM web_push_subscriptions
                            WHERE next_attempt<=? AND (test_pending=1 OR last_id !=
                                (SELECT COALESCE(MAX(notification_id),0) FROM alert_notifications))
                            ORDER BY next_attempt,updated_at LIMIT 8""", (time.time(),)).fetchall()
                    list(pool.map(self.deliver, rows))
                except Exception:
                    logging.warning("Web Push: falha temporária na fila; nova tentativa automática")
                self.wake.wait(2 if not rows else .1)
                self.wake.clear()
