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
        r.sources_json AS region_sources,r.alert_type AS region_alert_type,r.group_key AS region_group,
        c.country AS country_code,c.variation AS country_variation,
        t.continent AS continent_code,t.source AS continent_source,t.delta_pct AS continent_delta,
        a.status AS anomaly_status,a.country_codes AS anomaly_countries
        FROM alert_notifications n
        LEFT JOIN outage_alerts o ON n.source='outage' AND o.outage_id=n.event_key
        LEFT JOIN os_episodes e ON n.source='os' AND n.event_key=CAST(e.episode_id AS TEXT)
        LEFT JOIN regional_episodes r ON n.source='region' AND n.event_key=CAST(r.episode_id AS TEXT)
        LEFT JOIN country_alert_episodes c ON n.source='country' AND n.event_key=CAST(c.episode_id AS TEXT)
        LEFT JOIN continental_alert_episodes t ON n.source='continent' AND n.event_key=CAST(t.episode_id AS TEXT)
        LEFT JOIN events a ON n.source='anomaly' AND a.source='anomalies' AND a.event_id=n.event_key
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
        elif item["source"] == "region":
            targets = json.loads(item["region_targets"] or "[]")
            sources = json.loads(item["region_sources"] or "[]")
            alert_type = item.get("region_alert_type") or "regional"
            if alert_type == "islands_threshold":
                title = "Alerta regional crítico"
                body = "Ilhas Remotas Pacífico · Localidades: " + (", ".join(targets) or "não informado")
            elif alert_type == "location":
                title = "Interrupção regional crítica" if item["level"] == 2 else "Interrupção regional identificada"
                body = "Localidade: " + (", ".join(targets) or "não informado")
            elif alert_type == "threshold":
                title = "Alerta regional: múltiplas localidades em 30 minutos"
                body = "Localidades: " + (", ".join(targets) or "não informado")
            else:
                title = "Alerta regional crítico" if item["level"] == 2 else "Alerta regional persistente"
                body = "Localidades: " + (", ".join(targets) or "não informado")
            if item.get("region_group") == "asia_pacific":
                body = "Ásia-Pacífico · " + body
            elif item.get("region_group") == "pacific_islands" and alert_type != "islands_threshold":
                body = "Ilhas Remotas Pacífico · " + body
            if sources:
                body += " · Indicadores: " + "/".join(sources).upper()
        elif item["source"] == "country":
            title = "Desvio crítico por país" if item["level"] == 2 else "Desvio relevante por país"
            body = "País: " + (item["country_code"] or "não informado") + " · HTTP/HTTPS"
            if item["country_variation"] is not None:
                body += " · " + f"{item['country_variation']:+.1f}%".replace("-", "−").replace(".", ",")
        elif item["source"] == "continent":
            title = "Desvio crítico por continente" if item["level"] == 2 else "Desvio relevante por continente"
            body = (item["continent_code"] or "Continente não informado") + " · " + \
                (item["continent_source"] or "fonte não informada").upper()
            if item["continent_delta"] is not None:
                body += " · " + f"{item['continent_delta']:+.1f}%".replace("-", "−").replace(".", ",")
        else:
            title = "Anomalia de tráfego reportada"
            countries = json.loads(item["anomaly_countries"] or "[]")
            body = "Status: " + (item["anomaly_status"] or "não informado")
            if countries:
                body += " · Países: " + ", ".join(countries)
        item.update(title=("TESTE — " if simulation else "") + title,
                    body=body[:500], simulation=simulation,
                    url="/?notification=" + str(item["notification_id"]))
        items.append(item)
    cursor = head if bootstrap else (items[-1]["notification_id"] if items else after)
    return {"version": 1, "head": head, "cursor": cursor, "bootstrap": bootstrap,
            "reset": reset, "has_more": cursor < head, "items": items}
