"""Deliver new Radar notifications without blocking collection or audio."""

from contextlib import closing
import logging
import re
import sqlite3
import threading
import urllib.error
import urllib.request


class PushNotifications:
    def __init__(self, db_path, topic):
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", topic):
            raise ValueError("Topico ntfy invalido")
        self.db_path = db_path
        self.url = "https://ntfy.sh/" + topic
        self.stopped = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        # Initialize before starting collection; do not send historical alerts.
        with closing(sqlite3.connect(self.db_path, timeout=10)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("CREATE TABLE IF NOT EXISTS push_cursor (id INTEGER PRIMARY KEY CHECK(id=1), last_id INTEGER NOT NULL)")
            conn.execute("INSERT OR IGNORE INTO push_cursor SELECT 1, COALESCE(MAX(notification_id),0) FROM alert_notifications")
        self.thread.start()

    def stop(self):
        self.stopped.set()
        self.thread.join(timeout=12)

    def _send(self, row):
        if row["source"] == "outage":
            title = "TESTE - Outage" if row["is_simulation"] else "Novo outage"
            message = "Outage de rede: " + (row["location"] or "local nao informado")
            priority = "4"
        else:
            title = "Anomalia de trafego"
            level = "altissimo" if row["level"] == 2 else "intermediario"
            message = "Anomalia em " + (row["os"] or "sistema desconhecido") + ": nivel " + level
            priority = "5" if row["level"] == 2 else "3"
        request = urllib.request.Request(self.url, data=message.encode("utf-8"), method="POST",
            headers={"Title": title, "Priority": priority, "Content-Type": "text/plain; charset=utf-8"})
        with urllib.request.urlopen(request, timeout=10) as response:
            if response.status not in (200, 201):
                raise OSError("ntfy retornou HTTP " + str(response.status))

    def _run(self):
        while not self.stopped.is_set():
            try:
                with closing(sqlite3.connect(self.db_path, timeout=10)) as conn:
                    conn.row_factory = sqlite3.Row
                    row = conn.execute("""SELECT n.notification_id,n.source,n.level,
                        o.location,o.is_simulation,e.os FROM alert_notifications n
                        LEFT JOIN outage_alerts o ON n.source='outage' AND o.outage_id=n.event_key
                        LEFT JOIN os_episodes e ON n.source='os' AND CAST(n.event_key AS INTEGER)=e.episode_id
                        WHERE n.notification_id > (SELECT last_id FROM push_cursor WHERE id=1)
                        ORDER BY n.notification_id LIMIT 1""").fetchone()
                    if row is None:
                        self.stopped.wait(2)
                        continue
                    self._send(row)
                    with conn:
                        conn.execute("UPDATE push_cursor SET last_id=? WHERE id=1", (row["notification_id"],))
                    logging.info("Push enviado para notificacao %s", row["notification_id"])
            except (OSError, sqlite3.Error, ValueError, urllib.error.URLError):
                logging.exception("Falha no envio push; nova tentativa em 30 segundos")
                self.stopped.wait(30)
