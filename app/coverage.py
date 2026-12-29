"""Minute-level collection evidence. Retain neither API bodies nor media identifiers."""

from .statistics import METRICS

SCHEMA = """
CREATE TABLE IF NOT EXISTS coverage_minutes(
 service INTEGER REFERENCES services ON DELETE CASCADE,
 minute INTEGER NOT NULL, sampled INTEGER NOT NULL, failed INTEGER NOT NULL,
 history_boundary INTEGER NOT NULL, unknown_page INTEGER NOT NULL,
 queue_limit INTEGER NOT NULL, PRIMARY KEY(service,minute)
) WITHOUT ROWID;
"""


def observe(c, service, data, stamp, failure=None):
    """One bounded record per service and minute. Only persist derived limits."""
    boundary = data.pop("_historyBoundary", 0)
    if failure:
        boundary = 0
    elif boundary and data.get("events"):
        # Check overlap with this instance's previously retained page before
        # the collector inserts new rows. Clock comparisons alone are unsafe.
        oldest = data["events"][-1]
        if c.execute("SELECT 1 FROM events WHERE service=? AND remote=? AND at=?",
                     (service["id"], str(oldest["id"]), int(oldest["at"]))).fetchone():
            boundary = 0
    c.execute(
        """INSERT INTO coverage_minutes VALUES(?,?,?,?,?,?,?)
           ON CONFLICT(service,minute) DO UPDATE SET
             sampled=max(sampled,excluded.sampled), failed=max(failed,excluded.failed),
             history_boundary=max(history_boundary,excluded.history_boundary),
             unknown_page=max(unknown_page,excluded.unknown_page),
             queue_limit=max(queue_limit,excluded.queue_limit)""",
        (service["id"], stamp//60*60, 0 if failure else stamp, stamp if failure or data.get("partial") else 0,
         boundary or 0, stamp if boundary is None else 0, stamp if not failure and data.get("truncated") else 0),
    )


def activity(c, start, end, *, exclusive=False):
    """Use the same time fields as Statistics. Count independently of display limits."""
    counts = {}
    period = ">= ? AND {field} < ?" if exclusive else "BETWEEN ? AND ?"
    for key, (table, field, _, _) in METRICS.items():
        counts[key] = dict(c.execute(
            f"SELECT service,count(*) FROM {table} WHERE {field} {period.format(field=field)} GROUP BY service",
            (start, end)))
    counts["counters"] = dict(c.execute(
        f"SELECT service,count(*) FROM transfer_counters WHERE at {period.format(field='at')} GROUP BY service",
        (start, end)))
    # These are shared limits across all instances, not allowances per instance.
    limited = {}
    for key, order, cap in (("events", "at", 150), ("tasks", "start", 20000)):
        table, field, _, _ = METRICS[key]
        if sum(counts[key].values()) <= cap:
            limited[key] = set()
            continue
        shown = dict(c.execute(
            f"""SELECT service,count(*) FROM (
                   SELECT service FROM {table} WHERE {field} {period.format(field=field)}
                   ORDER BY {order} DESC LIMIT ?) GROUP BY service""", (start, end, cap)))
        limited[key] = {sid for sid, n in counts[key].items() if shown.get(sid, 0) < n}
    return counts, limited


def report(c, stamp, hours=24, *, exclusive=False):
    from .capabilities import PARTIAL
    from .store import now
    current = now() if exclusive else stamp
    start = stamp - (round(hours * 3600) if exclusive else hours * 3600)
    through = stamp - int(exclusive)
    # Exclude the two partial boundary minutes from the minute denominator.
    first, stop = (start+59)//60*60, stamp//60*60
    total = max(0, (stop-first)//60)
    counts, limited = activity(c, start, stamp, exclusive=exclusive)
    rows = []
    for service in c.execute(
        "SELECT id,name,kind,enabled,success,checked,error FROM services ORDER BY name COLLATE NOCASE"
    ):
        sid, kind, last = service["id"], service["kind"], service["success"]
        minutes, latest, failed, boundary, unknown, queue = c.execute(
            """SELECT count(*) FILTER(WHERE minute>=? AND minute<? AND sampled>0),
                      max(sampled) FILTER(WHERE sampled BETWEEN ? AND ?),
                      max(failed) FILTER(WHERE failed BETWEEN ? AND ?),
                      max(history_boundary) FILTER(WHERE history_boundary BETWEEN ? AND ?),
                      max(unknown_page) FILTER(WHERE unknown_page BETWEEN ? AND ?),
                      max(queue_limit) FILTER(WHERE queue_limit BETWEEN ? AND ?)
               FROM coverage_minutes WHERE service=? AND minute BETWEEN ? AND ?""",
            (first, stop, *((start, through)*5), sid, start//60*60, through//60*60)).fetchone()
        # A later poll can overwrite the timestamp in a partial final minute.
        # Recover only observed checks inside the range, never a later result.
        if exclusive and stamp % 60:
            sample, error = c.execute(
                """SELECT max(at) FILTER(WHERE status>=0), max(at) FILTER(WHERE status<=0)
                   FROM performance_checks WHERE service=? AND at>=? AND at<?""",
                (sid, max(start, stop), stamp)).fetchone()
            latest = sample or latest
            failed = error or failed
        recovered, since, until = c.execute(
            """SELECT count(*), at, max(until) FROM gaps
               WHERE service=? AND until BETWEEN ? AND ?""", (sid, start, through)).fetchone()
        if not service["enabled"]:
            state = "Disabled"
        elif service["error"] == PARTIAL and service["checked"] and 0 <= current - service["checked"] < 90:
            state = "Partial"
        elif service["error"]:
            state = "Unavailable"
        elif last is None:
            state = "Missing samples"
        elif not 0 <= current-last < 90:
            state = "Stale"
        else:
            state = "Current"
        active = state in ("Unavailable", "Stale", "Partial")
        active_since = last
        if active and not last:
            active_since = c.execute(
                """SELECT opened FROM incidents WHERE service=? AND code='Service unavailable'
                   AND closed IS NULL""", (sid,)).fetchone()
            active_since = active_since[0] if active_since else service["checked"]
        supported = {"alerts", "transfers", "counters"} if kind == "qBittorrent" else {"alerts", "tasks"}
        if kind in ("Prowlarr", "Byparr"):
            supported = {"alerts"}
        if kind in ("Sonarr", "Radarr", "Whisparr"):
            supported.add("events")
        values = {k: group.get(sid, 0) if k in supported else None for k, group in counts.items()}
        limits = []
        if boundary:
            limits.append("Truncated history")
        if unknown:
            limits.append("Incomplete or unverified history page")
        if queue:
            limits.append("Queue or torrent list limit")
        if sid in limited["events"]:
            limits.append("History display limit (150)")
        if sid in limited["tasks"]:
            limits.append("Timeline limit (20,000)")
        partial = (minutes < total or (not exclusive and state != "Current") or recovered > 0
                   or bool(failed) or not latest)
        rows.append(dict(
            service=sid, name=service["name"], kind=kind, state=state, last=last,
            minutes=minutes, total=total, partial=partial, limits=limits, counts=values,
            active=active, activeSince=active_since if active else None, recovered=recovered,
            lastGap=dict(start=since, end=until) if recovered else None,
        ))
    return dict(hours=hours, start=start, end=stamp, rows=rows,
                incomplete=sum(1 for r in rows if r["partial"] or r["limits"]))
