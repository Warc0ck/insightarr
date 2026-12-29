"""Managed RSS evidence. Monitor decisions and external runs without dispatching."""
import json

from . import rss, rss_view
from .sources import epoch

SCHEMA = """
CREATE TABLE IF NOT EXISTS rss_execution(
 service INTEGER, due INTEGER, dispatched INTEGER, service_revision TEXT, command INTEGER, state TEXT,
 observed INTEGER, started REAL, ended REAL, reason TEXT DEFAULT '', blocker INTEGER,
 PRIMARY KEY(service,due),
 FOREIGN KEY(service,due) REFERENCES rss_slots(service,due) ON DELETE CASCADE);
CREATE INDEX IF NOT EXISTS rss_execution_start ON rss_execution(service,started);
CREATE TABLE IF NOT EXISTS rss_origins(
 service INTEGER REFERENCES services ON DELETE CASCADE, start REAL, origin TEXT NOT NULL,
 state TEXT NOT NULL, PRIMARY KEY(service,start));
CREATE INDEX IF NOT EXISTS rss_origins_start ON rss_origins(start);
"""

LIMIT = 200
UNCERTAIN_AFTER = 300
FAILED = {"failed", "aborted", "cancelled", "orphaned"}


def decision(c, plan, services, sid, due, stamp, outcome):
    """Keep the original reason even if a different service recovers before the next poll."""
    blocker = None
    reason = {"Missed":"Scheduler tick outside the dispatch window",
              "Blackout":"Daily blackout"}.get(outcome, "")
    if outcome == "Unavailable":
        if plan["tz"] != rss.timezone():
            reason = "Scheduler time zone changed"
        else:
            for key, rule in plan["rules"].items():
                s = services.get(int(key))
                if not rss.ready(s, rule, stamp):
                    blocker = int(key)
                    if s and s["success"] and not s["error"] and not 0 <= stamp-s["success"] < 90:
                        reason = "Stale collection"
                    else:
                        reason = "Service or RSS task unavailable"
                    break
    c.execute("INSERT INTO rss_execution(service,due,reason,blocker) VALUES(?,?,?,?)",
              (sid,due,reason,blocker))


def pending(c, service, stamp, plan):
    return c.execute("""SELECT s.due,s.plan,s.outcome,e.dispatched,e.command
        FROM rss_slots s LEFT JOIN rss_execution e USING(service,due)
        LEFT JOIN rss_confirmations a USING(service,due)
        WHERE s.service=? AND s.due BETWEEN ? AND ? AND
        ((s.outcome='Submitted' AND e.command IS NOT NULL AND e.state IN ('Accepted','Running')
          AND e.service_revision=?)
          OR (s.outcome='Unconfirmed' AND a.observed IS NULL AND s.due>=? AND s.plan=?))
        ORDER BY s.due""", (service["id"],stamp-3600,stamp,service["revision"],
                            stamp-UNCERTAIN_AFTER,plan.get("version"))).fetchall()


def recent_runs(c, service, stamp):
    # On the first successful poll after an outage the last observed task
    # can already be several hours old. Check it once, while evidence lasts.
    earliest = min(stamp-UNCERTAIN_AFTER,service["success"] or stamp)
    return c.execute("""SELECT r.start,r.end FROM runs r
        LEFT JOIN rss_origins o USING(service,start)
        WHERE r.service=? AND task='RssSync' AND end BETWEEN ? AND ? AND o.origin IS NULL""",
        (service["id"],max(stamp-86400,earliest),stamp)).fetchall()


def active(c, service):
    if not c.execute("SELECT 1 FROM services WHERE id=? AND enabled=1 AND revision=? AND error IS NULL",
                     (service["id"],service["revision"])).fetchone():
        return None
    plan = rss.read(c)
    rule = plan.get("rules",{}).get(str(service["id"]))
    # A pause stops dispatch immediately. An acknowledged command may still
    # finish. Only observe it through the same enabled connection revision.
    return plan if (plan.get("mode")=="Managed" and rule and rule["revision"]==service["revision"]) else {}


def needs_commands(c, service, stamp):
    plan = active(c,service)
    return plan is not None and bool(pending(c,service,stamp,plan) or (plan and recent_runs(c,service,stamp)))


def parse(item, stamp):
    # Never retain raw commands, response bodies, errors or upstream user names.
    if not isinstance(item,dict) or item.get("name") != "RssSync":
        return
    command = item.get("id")
    if type(command) is not int or not 0 < command < 2**63:
        return
    try:
        queued, start, end = (epoch(item.get(k)) for k in ("queued","started","ended"))
    except (AttributeError, TypeError, ValueError, OverflowError):
        return
    status = item.get("status")
    if status in FAILED:
        state = "Failed"
    elif status == "completed" and start and end:
        state = "Completed"
    elif status in ("started","running") and start:
        state = "Running"
    elif status == "queued":
        state = "Accepted"
    else:
        return
    dates = [v for v in (queued,start,end) if v is not None]
    if dates != sorted(dates) or any(t > stamp+1 for t in dates):
        return
    return dict(command=command, queued=queued, start=start, end=end,
                state=state, trigger=item.get("trigger"))


def matches_run(cmd, start, end):
    return (cmd["state"] in ("Completed","Failed") and cmd["start"] and cmd["end"]
            and abs(cmd["start"]-start)<1 and abs(cmd["end"]-end)<1)


def observe(c, service, commands, stamp):
    """Use acknowledged IDs for attribution. A timing match alone remains ambiguous."""
    plan = active(c,service)
    if plan is None:
        return
    sid = service["id"]
    parsed = [cmd for item in commands if (cmd := parse(item,stamp))]
    for slot in pending(c,service,stamp,plan):
        due, version, outcome, dispatched, command = slot
        if outcome == "Submitted":
            matches = [r for r in parsed if r["command"] == command]
            if len(matches) != 1:
                continue
            cmd = matches[0]
            # An upstream restart may reuse a numeric ID. Never attribute a
            # scheduled run or an earlier command to this dispatch.
            if (cmd["trigger"] != "manual" or not dispatched or not cmd["queued"]
                    or not dispatched-1 <= cmd["queued"] <= dispatched+30):
                continue
            c.execute("""UPDATE rss_execution SET state=?,observed=?,started=?,ended=?,reason=?
                         WHERE service=? AND due=? AND (state!='Running' OR ?!='Accepted')""",
                      (cmd["state"],stamp,cmd["start"],cmd["end"],
                       "Command failed" if cmd["state"]=="Failed" else "",sid,due,cmd["state"]))
        elif version == plan["version"]:
            # Preserve the earlier, conservative lost-response correlation.
            # It is never counted as a confirmed managed completion.
            matches = [r for r in parsed if due <= (r["queued"] or 0) <= due+30]
            runs = c.execute("""SELECT start,end FROM runs WHERE service=? AND task='RssSync'
                                 AND start BETWEEN ? AND ?""", (sid,due,due+30)).fetchall()
            if (len(matches)==len(runs)==1 and matches[0]["trigger"]=="manual"
                    and matches[0]["state"]=="Completed" and matches_run(matches[0],*runs[0])
                    and runs[0]["end"] <= stamp):
                c.execute("INSERT OR IGNORE INTO rss_confirmations VALUES(?,?,?)",(sid,due,stamp))
    if not plan:
        return
    s = c.execute("SELECT snapshot,success,error FROM services WHERE id=?",(sid,)).fetchone()
    timer = next((t for t in json.loads(s["snapshot"]).get("tasks",[])
                  if t["key"]=="RssSync"), {})
    for start, end in recent_runs(c,service,stamp):
        matches = [r for r in parsed if matches_run(r,start,end)]
        if len(matches) != 1:
            continue
        cmd = matches[0]
        if cmd["trigger"] == "scheduled":
            verified = (not s["error"] and s["success"] and 0 <= stamp-s["success"] < 90
                        and timer.get("interval") == plan["fallback"][str(sid)])
            origin = "Native fallback" if verified else "Possible fallback"
        elif cmd["trigger"] == "manual":
            origin = "Manual"
        else:
            origin = "Unknown"
        c.execute("INSERT OR IGNORE INTO rss_origins VALUES(?,?,?,?)",(sid,start,origin,cmd["state"]))


def periods(c, current, since, stamp):
    """Managed intervals are (activation, pause). Activation keeps the rehearsal ID."""
    right = stamp
    if current.get("mode") == "Managed" or (current.get("mode") == "Recovery" and current.get("activated")):
        activated = current.get("activated",current["since"])
        right = min(stamp, (current.get("pausedAt") or stamp+1)-1)
        if right >= since:
            yield current, max(activated,since-1), right, False
        right = activated-1
    for change in rss.history(c):
        if right < since:
            break
        if change["at"] > right:
            continue
        if change["mode"] == "Managed":
            left = max(since-1,change["at"])
            version = change.get("version")
            if not version:
                old = c.execute("SELECT plan FROM rss_slots WHERE due>? AND due<=? LIMIT 1",
                                (left,right)).fetchone()
                version = old[0] if old else "legacy-"+str(change["at"])
            rules = {str(r["service"]): r for r in change["rows"]}
            yield dict(mode="Managed",version=version,rules=rules,windows=change["windows"],
                       tz=change.get("tz",rss.timezone())), left, right, "tz" not in change
        right = (change.get("pausedAt") or change["at"])-1


def execution(row, due, excluded, stamp, item, names):
    reason = row.get("reason") or ""
    if row.get("blocker") is not None:
        key = row["blocker"]
        reason += " · " + names.get(key, f"Service #{key}")
    outcome = row.get("outcome","Missing")
    origin = "Managed"
    state = row.get("state")
    if excluded:
        state, reason = "Blackout", "Daily blackout"
    elif outcome in ("Missed","Unavailable","Blocked","Paused"):
        state = "Skipped"
    elif outcome == "Missing":
        state = "Pending" if stamp-due <= rss.GRACE else "Skipped"
        reason = "Awaiting decision" if state=="Pending" else "No decision recorded"
    elif outcome in ("Pending","Sending") and stamp-due <= rss.GRACE:
        state = "Pending"
    elif state in ("Accepted","Running") and stamp-(row.get("observed") or due) > UNCERTAIN_AFTER:
        state, reason = "Unconfirmed", f"Last evidence: {state}"
    elif not state:
        state = "Unconfirmed"
    if state=="Unconfirmed":
        origin = "Possible Managed" if row.get("correlated") else "Unknown"
        if row.get("correlated"):
            reason = "Matching run observed without an acknowledged ID"
        reason = reason or "No confirmed command result"
    start, end = row.get("started"), row.get("ended")
    sent = row.get("dispatched")
    return dict(**item, due=due, decision=outcome, state=state, origin=origin, reason=reason,
                dispatchDelay=sent-due if sent and outcome!="Blocked" else None,
                startDelay=round(start-sent,3) if start and sent else None,
                duration=round(end-start,3) if start and end else None)


def report(c, stamp, hours=24):
    """Read from a single snapshot. Generate due slots independently of stored decisions."""
    since = stamp-hours*3600
    current = rss.read(c)
    services = rss.sources(c)
    duplicates = rss.duplicate_targets(services, current.get("rules", {}))
    names = dict(c.execute("SELECT id,name FROM services"))
    rows, signals, executions = [], [], []

    def warn(item, label, due, outcome, reason, last):
        signals.append(dict(**item, signal=label, due=due, decision=outcome,
                            reason=reason, lastCompleted=last))

    for plan, left, right, legacy in periods(c,current,since,stamp):
        version = plan["version"]
        decisions = {(r["service"],r["due"]):dict(r) for r in c.execute("""
            SELECT s.*,e.dispatched,e.state,e.observed,e.started,e.ended,e.reason,e.blocker,
                   a.observed AS correlated FROM rss_slots s
            LEFT JOIN rss_execution e USING(service,due)
            LEFT JOIN rss_confirmations a USING(service,due)
            WHERE s.plan=? AND s.due>? AND s.due<=?""", (version,left,right))}
        expected = {int(key):[] for key in plan["rules"]}
        for sid,due,excluded in rss.slots(plan,left,right):
            expected[sid].append((due,excluded))

        for sid, slots in expected.items():
            item = dict(service=sid, name=names.get(sid, f"Service #{sid}"), plan=version)
            gaps = c.execute("""SELECT 1 FROM gaps WHERE service=? AND at<=?
                                AND (until IS NULL OR until>?) LIMIT 1""",(sid,right,left)).fetchone()
            last = c.execute("""SELECT MAX(e.ended) FROM rss_execution e JOIN rss_slots s USING(service,due)
                                WHERE e.service=? AND s.plan=? AND e.due<=? AND e.state='Completed'""",
                             (sid,version,left)).fetchone()[0]
            row = dict(**item, expected=0, completed=0, missed=0, unconfirmed=0,
                       skipped=0, blackout=0, fallback=0, incomplete=legacy or bool(gaps))
            matched, possible, completions = set(), set(), []
            if last:
                completions.append(last)
            for due, excluded in slots:
                evidence = decisions.get((sid,due),{})
                record = execution(evidence,due,excluded,stamp,item,names)
                executions.append(record)
                state, outcome = record["state"],record["decision"]
                reason = record["reason"] or outcome
                if not evidence or outcome in ("Unavailable","Missed"):
                    row["incomplete"] = True
                if excluded:
                    row["blackout"] += 1
                    continue
                row["expected"] += 1
                if state=="Completed":
                    row["completed"] += 1
                    last = evidence["ended"]
                    completions.append(last)
                elif state in ("Failed","Skipped"):
                    row["missed"] += 1
                    row["skipped"] += int(state=="Skipped")
                    warn(item,"Managed RSS run missed",due,outcome,reason,last)
                elif state=="Unconfirmed":
                    row["unconfirmed"] += 1
                    row["incomplete"] = True
                    if evidence.get("correlated"):
                        possible.add(due)
                    warn(item,"RSS execution unconfirmed",due,outcome,reason,last)
                if outcome in ("Missed","Unavailable","Blocked") or (not evidence and state=="Skipped"):
                    warn(item,"Scheduler degraded",due,outcome,reason,last)
                if evidence.get("reason")=="Backup timer changed":
                    warn(item,"Backup timer changed",due,outcome,reason,last)
                if evidence.get("started"):
                    start = evidence["started"]
                    matched.add(start)
                    if not -1 <= start-due <= rss.GRACE:
                        warn(item,"RSS schedule drift",due,outcome,
                             f"Start offset {start-due:+.1f} s",last)
            # Compare actual observed tasks separately. Never let a manual or
            # scheduled task cover up a blocked or missing Managed command.
            runs = c.execute("""SELECT r.start,r.end,o.origin,o.state FROM runs r
                LEFT JOIN rss_origins o USING(service,start)
                WHERE r.service=? AND task='RssSync' AND start>? AND start<=?""", (sid,left,right))
            for start,end,origin,state in runs:
                if any(abs(start-t)<1 for t in matched) and origin not in ("Native fallback","Possible fallback"):
                    continue
                if origin=="Manual" and any(t<=start<=t+30 for t in possible):
                    # The possible match is already visible on the unconfirmed
                    # decision. It cannot prove an additional, unexpected run.
                    continue
                origin = origin or "Unknown"
                if origin == "Native fallback":
                    row["fallback"] += 1
                    label = "Native fallback detected"
                else:
                    label = "Unexpected RSS execution"
                if origin in ("Unknown","Possible fallback"):
                    row["incomplete"] = True
                reason = f"{origin} · {state or 'Observed task only'}"
                previous = max((t for t in completions if t<=start),default=None)
                warn(item,label,start,"Observed",reason,previous)
                executions.append(dict(**item,due=start,decision="Observed",state=state or "Unconfirmed",
                                       origin=origin,reason=reason,dispatchDelay=None,startDelay=None,
                                       duration=round(end-start,3)))
            if plan is current and plan["mode"]=="Managed":
                s = services.get(sid)
                rule = plan["rules"][str(sid)]
                if rss.heartbeat and stamp-rss.heartbeat >= 90:
                    row["incomplete"] = True
                    warn(item,"Scheduler degraded",stamp,"Check","Scheduler heartbeat overdue",last)
                if not rss.ready(s,rule,stamp) or plan["tz"]!=rss.timezone():
                    row["incomplete"] = True
                    warn(item,"Scheduler degraded",stamp,"Check","Stale or unavailable input or time zone changed",last)
                elif not s["identified"] or sid in duplicates:
                    row["incomplete"] = True
                    warn(item,"Scheduler degraded",stamp,"Check","Missing instance identity or duplicate endpoint",last)
                elif s:
                    interval = next(t.get("interval") for t in json.loads(s["snapshot"])["tasks"]
                                    if t["key"]=="RssSync")
                    status = rss_view.timer_state(plan,s,rule,interval,stamp)
                    if status=="Mismatch":
                        warn(item,"Backup timer changed",s["success"],"Check",
                             f"Observed {interval} min, expected {plan['fallback'][str(sid)]} min",last)
            row["lastCompleted"] = last
            row["adherence"] = round(100*row["completed"]/row["expected"],2) if row["expected"] else None
            rows.append(row)
    for records in (signals,executions):
        records.sort(key=lambda r:r["due"],reverse=True)
    return dict(rows=rows,signals=signals[:LIMIT],executions=executions[:LIMIT],
                limited=max(len(signals),len(executions))>LIMIT)
