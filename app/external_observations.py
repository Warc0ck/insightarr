"""Small, allowlisted projections of stored observations on the caller's scoped connection."""
import json

from . import analytics, diagnostics, journey, rss, rss_health, rss_view

ALERT_TYPES = frozenset(journey.WARNINGS) | {
    "Service unavailable", "Queue warning", "Task failed", "RSS sync overdue",
    "Unstable connection", "Byparr timeouts", "Performance anomaly",
}


def category(code):
    if code == diagnostics.GROUP or (code or "").startswith(diagnostics.PREFIX):
        return "Service health"
    if (code or "").startswith("Anomaly: "):
        return "Performance anomaly"
    return code if code in ALERT_TYPES else "Other"


def number(value):
    return value if type(value) is int and value >= 0 else None


def enrich(c, stamp, rows, scopes, names):
    ids = json.dumps([r["id"] for r in rows])
    severity = dict(c.execute("""SELECT i.service, max(h.severity='error')
        FROM monitored_incidents i LEFT JOIN incident_details h ON h.incident=i.id
        WHERE i.closed IS NULL AND i.code LIKE ? AND i.service IN (SELECT value FROM json_each(?))
        GROUP BY i.service""", (diagnostics.PREFIX+"%", ids)))
    observations = {s["id"]: s for s in c.execute("""SELECT id,name,
        json_extract(snapshot,'$.health') AS checks, json_extract(snapshot,'$.checksAt') AS checked,
        json_extract(snapshot,'$.down') AS down, json_extract(snapshot,'$.up') AS up,
        json_extract(snapshot,'$.playing') AS playing FROM services
        WHERE id IN (SELECT value FROM json_each(?))""", (ids,))}
    for row in rows:
        s = observations[row["id"]]
        if names and "service_names" in scopes:
            row["name"] = s["name"]
        if row["kind"] in analytics.MANAGERS:
            at, count = number(s["checked"]), number(s["checks"])
            # Health is polled every five minutes. Allow a normal poll cycle of delay.
            valid = row["online"] and at is not None and 0 <= stamp-at < 390 and count is not None
            row.update(healthChecked=at, health=(
                None if not valid else "Healthy" if count == 0 else
                "Error" if severity.get(row["id"]) else "Warning"))
        if "live" in scopes:
            if row["kind"] == "qBittorrent":
                row.update(downloadBps=number(s["down"]) if row["online"] else None,
                           uploadBps=number(s["up"]) if row["online"] else None, rateUnit="B/s")
            elif row["kind"] == "Jellyfin":
                row["playing"] = number(s["playing"]) if row["online"] else None


def schedule_details(c, stamp, summary, rows):
    plan = rss.read(c)
    mode = summary["mode"]
    sources = rss.sources(c)
    next_start = {}
    if mode in ("Managed", "Dry Run") and plan.get("tz") == rss.timezone():
        for sid, due, excluded in rss.slots(plan, stamp, stamp+2*86400):
            if not excluded:
                next_start.setdefault(sid, due)
    results = []
    left = plan.get("activated", plan.get("since", stamp))
    right = min(stamp, (plan.get("pausedAt") or stamp+1)-1)
    managed = mode == "Managed" or (mode == "Recovery" and plan.get("activated"))
    for row in rows:
        if row["kind"] not in analytics.MANAGERS:
            continue
        sid = row["id"]
        if mode == "Off" or sid not in summary["services"]:
            results.append(dict(service=sid, mode="Off", timer=None, nextPlanned=None, nextSimulated=None,
                                nativeFallbackDue=None, lastResult=None, lastDurationSeconds=None))
            continue
        source = sources[sid]
        task = next((t for t in json.loads(source["snapshot"]).get("tasks", [])
                     if t.get("key") == "RssSync"), {})
        rule = plan["rules"][str(sid)]
        timer = rss_view.timer_state(plan, source, rule, task.get("interval"), stamp)
        native = task.get("next")
        # A rehearsal and a dispatch acknowledgement are never completed executions.
        last = c.execute("""SELECT s.due,s.outcome,e.state,e.observed,e.started,e.ended
            FROM rss_slots s LEFT JOIN rss_execution e USING(service,due)
            WHERE s.service=? AND s.plan=? AND s.due<=? AND s.due>?
              AND s.outcome NOT IN ('Blackout','Would run','Paused')
            ORDER BY s.due DESC LIMIT 1""", (sid,plan.get("version"),right,left)).fetchone() if managed else None
        state = seconds = None
        if last:
            record = rss_health.execution(dict(last), last["due"], False, stamp, {}, {})
            state = record["state"]
            if state not in {"Completed","Failed","Unconfirmed","Accepted","Running","Skipped","Pending"}:
                state = "Unconfirmed"
            if state in ("Completed","Failed") and record["duration"] is not None and record["duration"] >= 0:
                seconds = record["duration"]
        results.append(dict(service=sid, mode=mode, timer=timer,
                            nextPlanned=next_start.get(sid) if mode=="Managed" else None,
                            nextSimulated=next_start.get(sid) if mode=="Dry Run" else None,
                            nativeFallbackDue=native if timer=="Verified" and type(native) in (float,int)
                            and native > stamp else None, lastResult=state, lastDurationSeconds=seconds))
    return results
