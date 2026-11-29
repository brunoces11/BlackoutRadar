"""Read-only detail pages for collected events and local OS episodes."""

import json


def _object(value):
    return json.loads(value) if value else None


def page(conn, kind, offset=0, limit=50):
    if kind not in ("outage", "os") or not 0 <= offset <= 2**63 - 1 or not 1 <= limit <= 50:
        raise ValueError("Consulta de detalhes invalida")
    if kind == "outage":
        # Include baseline/acknowledged events, anomalies and legacy/simulated alerts
        # without a source payload. Opening details never acknowledges anything.
        query = """WITH listed AS (
            SELECT e.source,e.event_id,e.start_at,e.end_at,e.status AS source_status,
                   e.first_seen_at,e.last_seen_at,e.raw_json,
                   o.location,o.alerted_at,o.acknowledged_at,COALESCE(o.is_simulation,0) AS is_simulation,
                   n.notification_id,
                   CASE WHEN n.notification_id IS NOT NULL AND n.acknowledged_at IS NULL AND o.acknowledged_at IS NULL
                        THEN 1 ELSE 0 END AS pending
            FROM events e LEFT JOIN outage_alerts o
                ON e.source='outages' AND o.outage_id=e.event_id
            LEFT JOIN alert_notifications n ON n.source='outage' AND n.event_key=o.outage_id
            WHERE e.source IN ('outages','anomalies')
            UNION ALL
            SELECT 'outages',o.outage_id,o.start_at,NULL,NULL,NULL,NULL,NULL,
                   o.location,o.alerted_at,o.acknowledged_at,o.is_simulation,n.notification_id,
                   CASE WHEN n.notification_id IS NOT NULL AND n.acknowledged_at IS NULL AND o.acknowledged_at IS NULL
                        THEN 1 ELSE 0 END
            FROM outage_alerts o LEFT JOIN alert_notifications n
                ON n.source='outage' AND n.event_key=o.outage_id
            WHERE NOT EXISTS (SELECT 1 FROM events e
                WHERE e.source='outages' AND e.event_id=o.outage_id)
        ) """
        total = conn.execute(query + "SELECT COUNT(*) FROM listed").fetchone()[0]
        rows = conn.execute(query + """SELECT * FROM listed
            ORDER BY pending DESC,start_at DESC,source,event_id LIMIT ? OFFSET ?""", (limit, offset))
        items = []
        for row in rows:
            item = dict(row)
            item["raw"] = _object(item.pop("raw_json"))
            item["key"] = item["source"] + ":" + item["event_id"]
            items.append(item)
    else:
        query = """WITH listed AS (
            SELECT e.*,(SELECT COUNT(*) FROM alert_notifications n WHERE n.source='os'
                AND n.event_key=CAST(e.episode_id AS TEXT) AND n.acknowledged_at IS NULL) AS pending
            FROM os_episodes e
        ) """
        total = conn.execute(query + "SELECT COUNT(*) FROM listed").fetchone()[0]
        rows = conn.execute(query + """SELECT * FROM listed
            ORDER BY (pending>0) DESC,started_at DESC,episode_id DESC LIMIT ? OFFSET ?""", (limit, offset))
        items = []
        for row in rows:
            item = dict(row)
            item["key"] = "os:" + str(item["episode_id"])
            notices = conn.execute("""SELECT notification_id,level,created_at,acknowledged_at
                FROM alert_notifications WHERE source='os' AND event_key=?
                ORDER BY notification_id""", (str(item["episode_id"]),))
            item["notices"] = []
            for notice_row in notices:
                notice = dict(notice_row)
                sample = conn.execute("""SELECT * FROM os_samples WHERE os=? AND hour>=?
                    AND (? IS NULL OR hour<?) AND level>=? ORDER BY hour LIMIT 1""",
                    (item["os"], item["started_at"], item["ended_at"], item["ended_at"], notice["level"])).fetchone()
                notice["sample"] = dict(sample) if sample else None
                if sample:
                    notice["sample"]["controls"] = _object(notice["sample"].pop("controls_json"))
                item["notices"].append(notice)
            items.append(item)
    next_offset = offset + len(items)
    return {"kind": kind, "items": items, "total": total,
            "next_offset": next_offset if next_offset < total else None}
