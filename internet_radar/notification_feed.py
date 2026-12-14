"""Read the existing alert queue without changing global acknowledgements."""

import json


def notification_page(conn, after=None, limit=100):
    if after is not None and (type(after) is not int or not 0 <= after <= 2**63 - 1):
        raise ValueError("Cursor invalido")
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("Limite invalido")
    head = conn.execute("SELECT COALESCE(MAX(notification_id),0) FROM alert_notifications").fetchone()[0]
    reset = after is not None and after > head
    bootstrap = after is None or reset
    rows = conn.execute("""SELECT n.notification_id,n.source,n.level,n.created_at,
        o.location,o.is_simulation,e.os,r.targets_json AS region_targets,
        r.sources_json AS region_sources FROM alert_notifications n
        LEFT JOIN outage_alerts o ON n.source='outage' AND o.outage_id=n.event_key
        LEFT JOIN os_episodes e ON n.source='os' AND n.event_key=CAST(e.episode_id AS TEXT)
        LEFT JOIN regional_episodes r ON n.source='region' AND n.event_key=CAST(r.episode_id AS TEXT)
        WHERE n.notification_id<=? AND n.notification_id>?
        ORDER BY n.notification_id """ + ("DESC" if bootstrap else "ASC") + " LIMIT ?",
        (head, 0 if bootstrap else after, limit)).fetchall()
    if bootstrap:
        rows = list(reversed(rows))
    items = []
    for row in rows:
        item = dict(row)
        simulation = bool(item.pop("is_simulation"))
        if item["source"] == "outage":
            title = "Novo outage de rede"
            body = "Interrupção de rede: " + (item["location"] or "local não informado")
        elif item["source"] == "os":
            title = "Anomalia de tráfego: " + (item["os"] or "sistema não informado")
            body = "Nível " + ("significativo" if item["level"] == 2 else "intermediário")
        else:
            targets = json.loads(item["region_targets"] or "[]")
            sources = json.loads(item["region_sources"] or "[]")
            title = "Alerta regional crítico" if item["level"] == 2 else "Alerta regional persistente"
            body = "Localidades: " + (", ".join(targets) or "não informado")
            if sources:
                body += " · Indicadores: " + "/".join(sources).upper()
        item.update(title=("TESTE — " if simulation else "") + title,
                    body=body[:500], simulation=simulation,
                    url="/?notification=" + str(item["notification_id"]))
        items.append(item)
    cursor = head if bootstrap else (items[-1]["notification_id"] if items else after)
    return {"version": 1, "head": head, "cursor": cursor, "bootstrap": bootstrap,
            "reset": reset, "has_more": cursor < head, "items": items}
