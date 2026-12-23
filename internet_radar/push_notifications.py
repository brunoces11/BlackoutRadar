"""Deliver new Radar notifications without blocking collection or audio."""

from contextlib import closing
import json
import logging
import re
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request


PROVIDERS = ("ntfy", "pushover")
PUSHOVER_URL = "https://api.pushover.net/1/messages.json"


class PushRejected(OSError):
    """A request that must not be retried unchanged indefinitely."""

    def __init__(self, message, retry_after=float("inf")):
        super().__init__(message)
        self.retry_after = retry_after


class PushSettings:
    def __init__(self, db_path, config):
        self.db_path = db_path
        self.config = config
        self.test_generation = 0

    @staticmethod
    def initialize(conn):
        conn.execute("""CREATE TABLE IF NOT EXISTS push_settings (
            id INTEGER PRIMARY KEY CHECK(id=1),
            provider TEXT NOT NULL CHECK(provider IN ('ntfy','pushover'))
        )""")
        conn.execute("INSERT OR IGNORE INTO push_settings VALUES (1,'ntfy')")

    def credentials(self, provider):
        if provider == "ntfy":
            topic = self.config("RADAR_NTFY_TOPIC") or ""
            return (topic,) if re.fullmatch(r"[A-Za-z0-9_-]{1,64}", topic) else None
        if provider == "pushover":
            token = self.config("RADAR_PUSHOVER_APP_TOKEN") or ""
            user = self.config("RADAR_PUSHOVER_USER_KEY") or ""
            return (token, user) if all(re.fullmatch(r"[A-Za-z0-9]{30}", v) for v in (token, user)) else None
        return None

    def active(self):
        with closing(sqlite3.connect(self.db_path, timeout=10)) as conn:
            return conn.execute("SELECT provider FROM push_settings WHERE id=1").fetchone()[0]

    def target(self):
        provider = self.active()
        return provider, self.credentials(provider)

    def status(self):
        return {"provider": self.active(), "providers": {
            provider: {"configured": self.credentials(provider) is not None}
            for provider in PROVIDERS}}

    def select(self, provider):
        if provider not in PROVIDERS or self.credentials(provider) is None:
            raise ValueError("Provedor invalido ou credenciais ausentes no .env")
        with closing(sqlite3.connect(self.db_path, timeout=10)) as conn, conn:
            conn.execute("UPDATE push_settings SET provider=? WHERE id=1", (provider,))
        return self.status()

    def send_test(self):
        provider, credentials = self.target()
        if credentials is None:
            raise ValueError("Configure as credenciais antes de testar")
        self.send(provider, credentials, "Internet Radar", "Notificacao de teste do Internet Radar.", "3")
        self.test_generation += 1
        return {"provider": provider, "accepted": True}

    @staticmethod
    def send(provider, credentials, title, message, priority):
        if provider == "ntfy":
            request = urllib.request.Request("https://ntfy.sh/" + credentials[0],
                data=message.encode("utf-8"), method="POST",
                headers={"Title": title, "Priority": priority, "Content-Type": "text/plain; charset=utf-8"})
            with urllib.request.urlopen(request, timeout=10) as response:
                if response.status not in (200, 201):
                    raise OSError("ntfy retornou HTTP " + str(response.status))
            return
        # Pushover priority 1 is high; priority 2 requires emergency retry/expiry.
        request = urllib.request.Request(PUSHOVER_URL, method="POST",
            data=urllib.parse.urlencode({"token": credentials[0], "user": credentials[1],
                "title": title, "message": message[:1024],
                "priority": "1" if priority in ("4", "5") else "0"}).encode("utf-8"),
            headers={"Content-Type": "application/x-www-form-urlencoded"})
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                if response.status != 200:
                    raise OSError("Pushover retornou HTTP " + str(response.status))
                try:
                    result = json.load(response)
                except (ValueError, UnicodeError):
                    raise OSError("Resposta invalida do Pushover") from None
        except urllib.error.HTTPError as exc:
            status = exc.code
            exc.close()
            if 400 <= status < 500:
                raise PushRejected(f"Pushover rejeitou a notificacao (HTTP {status})",
                    retry_after=3600 if status == 429 else float("inf")) from None
            raise OSError(f"Pushover retornou HTTP {status}") from None
        if not isinstance(result, dict) or result.get("status") != 1:
            raise PushRejected("Pushover nao aceitou a notificacao")


class PushNotifications:
    def __init__(self, db_path, topic=None, *, settings=None):
        if settings is None and not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", topic or ""):
            raise ValueError("Topico ntfy invalido")
        self.db_path = db_path
        self.settings = settings or PushSettings(db_path, lambda name: topic if name == "RADAR_NTFY_TOPIC" else None)
        self.stopped = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        # Initialize before starting collection; do not send historical alerts.
        with closing(sqlite3.connect(self.db_path, timeout=10)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            self.settings.initialize(conn)
            conn.execute("CREATE TABLE IF NOT EXISTS push_cursor (id INTEGER PRIMARY KEY CHECK(id=1), last_id INTEGER NOT NULL)")
            conn.execute("INSERT OR IGNORE INTO push_cursor SELECT 1, COALESCE(MAX(notification_id),0) FROM alert_notifications")
        self.thread.start()

    def stop(self):
        self.stopped.set()
        self.thread.join(timeout=12)

    def _send(self, row):
        provider, credentials = self.settings.target()
        if credentials is None:
            return False
        if row["source"] == "outage":
            title = "TESTE - Outage" if row["is_simulation"] else "Novo outage"
            message = "Outage de rede: " + (row["location"] or "local nao informado")
            priority = "4"
        elif row["source"] == "os":
            title = "Anomalia de trafego"
            level = "altissimo" if row["level"] == 2 else "intermediario"
            message = "Anomalia em " + (row["os"] or "sistema desconhecido") + ": nivel " + level
            priority = "5" if row["level"] == 2 else "3"
        elif row["source"] == "region":
            targets = json.loads(row["region_targets"] or "[]")
            alert_type = row["region_alert_type"] if "region_alert_type" in row.keys() else "regional"
            if alert_type == "islands_threshold":
                title = "Alerta regional critico"
                message = "Ilhas Remotas Pacifico - Localidades: " + (", ".join(targets) or "nao informadas")
            elif alert_type == "location":
                title = "Interrupcao regional critica" if row["level"] == 2 else "Interrupcao regional identificada"
                message = "Localidade: " + (", ".join(targets) or "nao informada")
            elif alert_type == "threshold":
                title = "Alerta regional: multiplas localidades em 30 minutos"
                message = "Localidades: " + (", ".join(targets) or "nao informadas")
            else:
                title = "Alerta regional critico" if row["level"] == 2 else "Alerta regional persistente"
                message = "Sinal em " + (", ".join(targets) or "localidades nao informadas")
            group = row["region_group"] if "region_group" in row.keys() else None
            if group == "asia_pacific":
                message = "Asia-Pacifico - " + message
            elif group == "pacific_islands" and alert_type != "islands_threshold":
                message = "Ilhas Remotas Pacifico - " + message
            if "region_sources" in row.keys():
                sources = json.loads(row["region_sources"] or "[]")
                if sources:
                    message += " - Indicadores: " + "/".join(sources).upper()
            priority = "5" if row["level"] == 2 else "3"
        elif row["source"] == "country":
            title = "Desvio critico por pais" if row["level"] == 2 else "Desvio relevante por pais"
            message = "Pais: " + (row["country_code"] or "nao informado") + " - HTTP/HTTPS"
            if row["country_variation"] is not None:
                message += " - " + f"{row['country_variation']:+.1f}%"
            priority = "5" if row["level"] == 2 else "3"
        elif row["source"] == "continent":
            title = "Desvio critico por continente" if row["level"] == 2 else "Desvio relevante por continente"
            message = (row["continent_code"] or "Continente nao informado") + " - " + \
                (row["continent_source"] or "fonte nao informada").upper()
            if row["continent_delta"] is not None:
                message += " - " + f"{row['continent_delta']:+.1f}%"
            priority = "5" if row["level"] == 2 else "3"
        else:
            title = "Anomalia de trafego reportada"
            countries = json.loads(row["anomaly_countries"] or "[]")
            message = "Status: " + (row["anomaly_status"] or "nao informado")
            if countries:
                message += " - Paises: " + ", ".join(countries)
            priority = "5"
        self.settings.send(provider, credentials, title, message, priority)

    def _run(self):
        blocked = None
        blocked_until = 0
        while not self.stopped.is_set():
            try:
                target = self.settings.target()
                signature = (target, self.settings.test_generation)
                if signature == blocked and time.monotonic() < blocked_until:
                    self.stopped.wait(2)
                    continue
                with closing(sqlite3.connect(self.db_path, timeout=10)) as conn:
                    conn.row_factory = sqlite3.Row
                    row = conn.execute("""SELECT n.notification_id,n.source,n.level,
                        o.location,o.is_simulation,e.os,r.targets_json AS region_targets,
                        r.sources_json AS region_sources,r.alert_type AS region_alert_type,r.group_key AS region_group,
                        c.country AS country_code,c.variation AS country_variation,
                        t.continent AS continent_code,t.source AS continent_source,t.delta_pct AS continent_delta,
                        a.status AS anomaly_status,a.country_codes AS anomaly_countries
                        FROM alert_notifications n
                        LEFT JOIN outage_alerts o ON n.source='outage' AND o.outage_id=n.event_key
                        LEFT JOIN os_episodes e ON n.source='os' AND CAST(n.event_key AS INTEGER)=e.episode_id
                        LEFT JOIN regional_episodes r ON n.source='region' AND CAST(n.event_key AS INTEGER)=r.episode_id
                        LEFT JOIN country_alert_episodes c ON n.source='country' AND CAST(n.event_key AS INTEGER)=c.episode_id
                        LEFT JOIN continental_alert_episodes t ON n.source='continent' AND CAST(n.event_key AS INTEGER)=t.episode_id
                        LEFT JOIN events a ON n.source='anomaly' AND a.source='anomalies' AND a.event_id=n.event_key
                        WHERE n.notification_id > (SELECT last_id FROM push_cursor WHERE id=1)
                        ORDER BY n.notification_id LIMIT 1""").fetchone()
                    if row is None:
                        self.stopped.wait(2)
                        continue
                    if self._send(row) is False:
                        self.stopped.wait(2)
                        continue
                    with conn:
                        conn.execute("UPDATE push_cursor SET last_id=? WHERE id=1", (row["notification_id"],))
                    logging.info("Push enviado para notificacao %s", row["notification_id"])
            except PushRejected as exc:
                # Invalid requests should not be repeated; allow credential/provider
                # changes, a successful manual test, or periodic quota recovery.
                blocked = signature
                blocked_until = time.monotonic() + exc.retry_after
                logging.warning("%s; envio pendente ate a correcao ou nova tentativa", exc)
            except (OSError, sqlite3.Error, ValueError, urllib.error.URLError):
                logging.warning("Falha no envio push; nova tentativa em 30 segundos")
                self.stopped.wait(30)
