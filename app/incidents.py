"""Read-only incident reports keyed by the original alert or completed task.

A request counter contains no request IDs. Even a matching client, indexer and
timestamp in Prowlarr cannot identify the request counted by Byparr. Keep those
observations in context, never merge their incident IDs or change delivery.
"""
import datetime as dt
import math
from zoneinfo import ZoneInfo

from . import byparr, instability, messages, rss, store
from .diagnostics import PREFIX
from .sources import safe_task

LIMIT = 200
INDEXER = PREFIX + "Indexer"


def event(at, service, kind, label, evidence, *, confidence="Coincidence",
          end=None, incident=None, origin=None, indexer=None, overlap=None):
    return dict(at=at, end=end, service=service, kind=kind, label=label,
                confidence=confidence, evidence=evidence, origin=origin,
                indexer=indexer, incident=incident, overlap=overlap)


def schedule_at(history, plan, stamp):
    """Use the last recorded revision at this instant, including a real pause."""
    current = plan.get("mode")
    changed = (plan.get("pausedAt") if current == "Recovery" else
               plan.get("activated") if current == "Managed" else plan.get("since"))
    record = next((r for r in history if r["at"] <= stamp), None)
    if changed is not None and changed <= stamp and (not record or record["at"] <= changed):
        record = plan
    for later in history:
        if later["at"] <= stamp:
            break
        if later.get("pausedAt") is not None and later["pausedAt"] <= stamp:
            record = dict(later, mode="Recovery")
            break
    if not record:
        return ("Unknown", "Unknown") if plan or history else ("Off", "Off")
    mode = record.get("mode", "Unknown")
    if mode == "Off":
        return mode, "Off"
    if not record.get("tz") or "windows" not in record:
        return mode, "Unknown"
    try:
        local = dt.datetime.fromtimestamp(stamp, ZoneInfo(record["tz"]))
        inside = rss.blocked(local.strftime("%H:%M"), rss.periods(record["windows"]))
    except (ValueError, KeyError, OverflowError):
        return mode, "Unknown"
    return mode, "Inside" if inside else "Outside"


def trigger(c, run):
    """Distinguish a confirmed command from a coincident task or a Dry Run."""
    sid, start, end = run["service"], run["start"], run["end"]
    row = c.execute("SELECT origin FROM rss_origins WHERE service=? AND start=?", (sid, start)).fetchone()
    if row and row["origin"] in ("Native fallback", "Possible fallback"):
        return row["origin"] + " observed by the source."
    matches = c.execute("""SELECT e.command,e.state FROM rss_execution e
        JOIN rss_slots s USING(service,due)
        WHERE e.service=? AND s.outcome='Submitted' AND e.command IS NOT NULL
          AND e.state IN ('Completed','Failed') AND e.started>? AND e.started<? AND abs(e.ended-?)<1
        LIMIT 2""", (sid, start-1, start+1, end)).fetchall()
    if len(matches) == 1:
        return f"Run times match acknowledged Managed command #{matches[0][0]} · {matches[0][1]}."
    if row and row["origin"] == "Manual":
        return "Manual trigger. No unique Managed confirmation."
    return "Trigger unknown."


def run_event(c, run, history, plan, runs, source=False):
    at, end, sid = run["start"], run["end"], run["service"]
    is_rss = run["task"] == "RssSync"
    overlap = max((min(end, other["end"]) - max(at, other["start"])
                   for other in runs if other["service"] != sid
                   and other["end"] > at and other["start"] < end), default=0) if is_rss else None
    # Never carry arbitrary result bodies or plugin data into the report.
    result = run["result"] if run["result"] in ("Failed", "Completed", "Observed", "Cancelled") else "Unknown"
    label = f"{run['task']} · {result}"
    evidence = "Selected task record." if source else "Time coincidence only."
    if is_rss:
        mode, blackout = schedule_at(history, plan, at)
        evidence += f" Plan at start · {mode}. Blackout · {blackout}. " + trigger(c, run)
    return event(at, sid, "RSS" if is_rss else "Task", label, evidence, end=end,
                 confidence="Source" if source else "Coincidence", overlap=overlap)


def bounded(rows, report):
    for i, row in enumerate(rows):
        if i >= LIMIT:
            report["limited"] = True
            return
        yield row


def recovered(c, sid, iid):
    # The review journal deliberately skips administrative disablement.
    return c.execute("""SELECT 1 FROM review_index
                        WHERE service=? AND kind='recovered' AND num=?""", (sid, iid)).fetchone() is not None


def add_metrics(c, report, timeout):
    sid, iid = report["service"], report["incident"]
    left, right = report["from"], report["to"]
    timeline = report["timeline"]
    # A previous image did not retain the disable boundary per occurrence.
    # Such increments remain visible but cannot establish rule membership.
    boundary = c.execute("SELECT * FROM byparr_windows WHERE incident=?", (iid,)).fetchone()
    floor = boundary["after_interval"] if boundary else 0
    ceiling = boundary["closing_interval"] if boundary else None
    if floor:
        # A peak before a disabled instance was re-enabled belongs to its
        # earlier period. Start with the first retained interval thereafter.
        first = c.execute("""SELECT start FROM byparr_intervals
                             WHERE service=? AND id>? ORDER BY id LIMIT 1""", (sid, floor)).fetchone()
        if first:
            left = max(left, first[0])
    pools = [sid] if timeout else [r[0] for r in c.execute("SELECT id FROM services WHERE kind='Byparr'")]
    for pool in pools:
        peak = c.execute("""SELECT at,depth FROM byparr_queue
                            WHERE service=? AND at BETWEEN ? AND ?
                            ORDER BY depth DESC,at LIMIT 1""", (pool, left, right)).fetchone()
        if peak:
            report["peakQueue"] = max(report["peakQueue"] or 0, peak["depth"])
            timeline.append(event(peak["at"], pool, "Queue", f"Peak queue depth · {peak['depth']}",
                                  "Highest sampled depth in this window. Brief peaks can be missed.",
                                  confidence="Verified" if timeout else "Coincidence"))
    rows = c.execute("""SELECT id,service,start,at,amount FROM byparr_intervals
                        WHERE amount>0 AND at>? AND at<=? AND start>=?
                          AND (? IS NULL OR service=?) AND id>? AND (? IS NULL OR id<=?)
                        ORDER BY at,id LIMIT ?""",
                     (left, right, left, sid if timeout else None, sid, floor, ceiling, ceiling, LIMIT+1))
    for row in bounded(rows, report):
        confirmed = timeout and boundary is not None
        if confirmed and row["id"] <= boundary["opening_interval"] and row["at"] <= report["opened"]:
            why = "Same counter and instance. This interval contributed to the opening threshold."
        elif confirmed:
            why = "Same counter and instance during this warning. Individual requests are unknown."
        else:
            why = "Observed counter change. No individual request identifier links it to this event."
        timeline.append(event(row["start"], row["service"], "HTTP 408", f"{row['amount']} × HTTP 408",
                              why, end=row["at"], confidence="Verified" if confirmed else "Coincidence"))


def add_search(c, report, timeout, runs, stamp):
    left, right, sid = report["from"], report["to"], report["service"]
    timeline = report["timeline"]
    managers = {r["service"] for r in runs} if timeout else {sid}
    # A source report can identify an instance even though it doesn't identify
    # any one RSS execution or any individual Byparr request.
    rows = c.execute("""SELECT q.*,s.id AS matched FROM prowlarr_queries q
                        LEFT JOIN services s ON s.id=q.origin AND s.kind=q.source
                        WHERE q.success=0 AND q.at BETWEEN ? AND ?
                          AND (? OR q.origin IS NULL OR q.origin=?)
                        ORDER BY q.at,q.service,q.remote LIMIT ?""", (left, right, timeout, sid, LIMIT+1))
    for row in bounded(rows, report):
        origin = row["matched"]
        if origin is not None:
            managers.add(origin)
            why = f"Verified origin · Prowlarr identified {row['source']} #{origin}."
        else:
            why = f"{row['source']} · Prowlarr did not identify a unique configured instance."
        why += " No shared request or task ID."
        label = f"Failed query #{row['remote']} · {row['kind']} · {row['category']}"
        timeline.append(event(row["at"], row["service"], "Query", label, why,
                              origin=origin, indexer=row["indexer"]))
    # Only contextual indexer health observations from relevant managers.
    # Connectivity, disk and other failures are independently investigated.
    # Health polling can lag behind recovery. Only include delayed checks
    # until the next occurrence. Keep all other evidence bounded by closure.
    until = right
    if (timeout and report["closed"] is not None and right == report["closed"]
            and recovered(c, sid, report["incident"])):
        following = c.execute("""SELECT min(opened) FROM incidents
                                 WHERE service=? AND code=? AND id>?""",
                               (sid, byparr.WARNING, report["incident"])).fetchone()[0]
        until = min(stamp, right + byparr.WINDOW, left + report["hours"]*3600)
        if following is not None:
            until = max(right, min(until, following - 1))
    rows = c.execute("""SELECT id,service,code,opened,closed FROM incidents
                        WHERE opened BETWEEN ? AND ? AND code LIKE ?
                        ORDER BY opened,id""", (left, until, INDEXER + "%"))
    for row in bounded((r for r in rows if r["service"] in managers
                        and r["id"] != report["incident"]), report):
        title = messages.description(row["code"], "Service")[0]
        late = row["opened"] > right
        if late:
            report["to"] = row["opened"]
        when = " after timeout recovery" if late else ""
        timeline.append(event(row["opened"], row["service"], "Health", title,
                              f"Separate health warning{when}. The check does not identify a failed request.",
                              incident=row["id"], end=row["closed"]))


def add_interruptions(c, report, stamp):
    """Project one interval per recorded outage, never a second copy from the journal."""
    sid, iid = report["service"], report["incident"]
    overview = instability.describe(c, iid, stamp)
    if overview:
        report["impact"] += " Full episode · " + overview
    if c.execute("SELECT 1 FROM connection_windows WHERE incident=? AND retired>0", (iid,)).fetchone():
        report["limited"] = True
    rows = c.execute("""SELECT i.id,i.opened,i.closed,b.disabled,b.unknown,b.downtime,b.checked
                        FROM connection_breaks b JOIN incidents i ON i.id=b.incident
                        WHERE b.episode=? AND i.service=? AND i.code=? AND i.opened BETWEEN ? AND ?
                        ORDER BY i.opened,i.id LIMIT ?""",
                     (iid, sid, instability.OUTAGE, report["from"], report["to"], LIMIT+1))
    for row in bounded(rows, report):
        end = None if row["disabled"] else row["closed"]
        if row["checked"] > report["to"]:
            end = None
            why = "This interruption continued beyond the selected evidence window."
        else:
            if row["disabled"]:
                why = "Monitoring was disabled before a successful check."
            elif end is None:
                why = "No successful check has been observed since this interruption."
            else:
                why = "A successful check ended this interruption. The group requires 10 stable minutes."
            why += f" Observed downtime · {messages.elapsed(row['downtime'])}."
            if row["unknown"]:
                why += f" Excluded {messages.elapsed(row['unknown'])} without observations."
        report["timeline"].append(event(row["opened"], sid, "Interruption", "Collection interrupted",
                                        why, confidence="Verified", incident=row["id"], end=end))


def add_alert(c, report, alert):
    sid, iid = report["service"], report["incident"]
    title, _, explanation, impact, action, recovery, _ = messages.description(alert["code"], "The service")
    report.update(title=title, impact=impact, checks=[action])
    if alert["code"] == instability.WARNING:
        explanation = "Two interruptions on this connection within 15 minutes opened this group."
    elif alert["code"] == instability.OUTAGE:
        # A journal reference can point directly at an individual interruption.
        group = c.execute("""SELECT g.id FROM connection_breaks b JOIN incidents g ON g.id=b.episode
                             WHERE b.incident=? AND g.service=?""", (iid, sid)).fetchone()
        if group:
            report["checks"].append(f"Review Unstable connection #{group[0]} for the full episode.")
    report["timeline"].append(event(alert["opened"], sid, "Alert", title, explanation,
                                    confidence="Source", incident=iid))
    if alert["closed"] is not None:
        observed = not alert["split"] and recovered(c, sid, iid)
        if observed:
            label, kind = "Recovered", "Recovery"
            if alert["code"] == byparr.WARNING:
                recovery += " This only clears the timeout rule. Check indexer alerts separately."
        else:
            label, kind = "Closed", "Alert"
            recovery = "No recovery evidence. Disabling a connection also closes an alert."
        report["timeline"].append(event(alert["closed"], sid, kind, label, recovery,
                                        confidence="Verified", incident=iid))


def investigate(c, service, hours=24, incident=None, task=None, start=None, occurrence=None):
    if (hours not in (1, 6, 12, 24, 168) or not 0 < service < 2**63
            or (incident is not None and (task is not None or start is not None or not 0 < incident < 2**63))
            or (incident is None and (not safe_task(task) or start is None or not math.isfinite(start)))):
        raise ValueError("Select one saved alert or completed task and a supported range.")
    stamp = store.now()
    alert = run = None
    if incident is not None:
        alert = c.execute("""SELECT i.code,i.opened,i.closed,d.split
                              FROM incidents i JOIN incident_keys k ON k.incident=i.id
                              LEFT JOIN incident_details d ON d.incident=i.id
                              WHERE i.service=? AND i.id=? AND (? IS NULL OR k.occurrence=?)""",
                          (service, incident, occurrence, occurrence)).fetchone()
    else:
        run = c.execute("SELECT * FROM runs WHERE service=? AND task=? AND start=?",
                        (service, task, start)).fetchone()
    if not alert and not run:
        raise LookupError("This event is no longer available for the selected service.")
    opened, closed = (alert["opened"], alert["closed"]) if alert else (run["start"], run["end"])
    timeout = bool(alert and alert["code"] == byparr.WARNING)
    search = timeout or bool(alert and alert["code"].startswith(INDEXER)) or task == "RssSync"
    history, plan = rss.history(c), rss.read(c)
    mode, blackout = schedule_at(history, plan, opened)
    left = opened - byparr.WINDOW
    end = (stamp if closed is None else closed) if alert else min(stamp, closed + byparr.WINDOW)
    right = min(max(end, opened), left + hours*3600)
    report = dict(service=service, incident=incident, task=task, hours=hours,
                  opened=opened, closed=closed, duration=max(0, (closed if closed is not None else stamp)-opened),
                  affected=[service], mode=mode, blackout=blackout, peakQueue=None,
                  limited=end > right, timeline=[])
    report.update({"from": left, "to": right})
    runs = []
    if search:
        rows = c.execute("""SELECT * FROM runs WHERE task='RssSync' AND end>=? AND start<=?
                            ORDER BY start,service LIMIT ?""", (left, right, LIMIT+1))
        runs = list(bounded(rows, report))
        for other in runs:
            if other != run:
                report["timeline"].append(run_event(c, other, history, plan, runs))
        add_metrics(c, report, timeout)
        add_search(c, report, timeout, runs, stamp)
    if alert:
        add_alert(c, report, alert)
        if alert["code"] == instability.WARNING:
            add_interruptions(c, report, stamp)
    else:
        report["timeline"].append(run_event(c, run, history, plan, runs, source=True))
        failed = run["result"] == "Failed"
        report.update(title=task,
                      impact="The task reported a failure." if failed else
                             "A task run was recorded. Its timing alone cannot establish downstream impact.",
                      checks=["Review task history and service health."])
    if search:
        report["checks"].append("Compare RSS times, failed queries and indexer health. Timing alone cannot establish a cause.")
    if end > right:
        report["checks"].append(f"Only the first {hours} h of context are shown, starting 15 minutes before this event. Check history for later observations.")
    report["timeline"].sort(key=lambda row: row["at"])
    return report
