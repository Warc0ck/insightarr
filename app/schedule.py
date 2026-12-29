"""Read-only timetable and scenario calculations in elapsed seconds."""
from collections import defaultdict, Counter
import datetime as dt
import json
import os
from statistics import median
from zoneinfo import ZoneInfo
from .store import now
from . import rss as scheduler, rss_view

DAY = 86400
LIMIT = 20000


def windows(spec, start, end, zone):
    return backup_windows(scheduler.periods(spec), start, end, zone)


def backup_windows(periods, start, end, zone):
    """Step through real minutes so repeated and skipped local times match RSS."""
    if not periods:
        return []
    spans = []
    stamp = int(start // 60) * 60
    while stamp < end:
        local = dt.datetime.fromtimestamp(stamp, zone)
        if scheduler.blocked(f"{local.hour:02}:{local.minute:02}", periods):
            if spans and spans[-1][1] == stamp:
                spans[-1][1] = min(stamp+60, end)
            else:
                spans.append([max(stamp, start), min(stamp+60, end)])
        stamp += 60
    return [tuple(span) for span in spans]


def overlaps(jobs, backups):
    # Count each second once even for three concurrent services or overlapping backups.
    events = []
    for service,a,b in jobs + [(0,a,b) for a,b in backups]:
        if b>a:
            events.extend([(a,service,1),(b,service,-1)])
    active = Counter()
    concurrent = backup = previous = 0
    for stamp, service, delta in sorted(events):
        count = len(active) - int(0 in active)
        if count >= 2:
            concurrent += stamp-previous
        if count and 0 in active:
            backup += stamp-previous
        active[service] += delta
        if not active[service]:
            del active[service]
        previous = stamp
    return dict(concurrent=round(concurrent,2), backup=round(backup,2))


def timeline(c, hours, services, stamp, *, bounds=None):
    """Keep retained observations separate from live projections."""
    start = bounds[0] if bounds else stamp - hours*3600
    values = json.dumps(services)
    scope = "(?='[]' OR service IN (SELECT value FROM json_each(?)))"
    window = "(r.end>?1 OR r.start=?1) AND r.start<?2" if bounds else "r.end>=? AND r.start<=?"
    rows = c.execute(f"""SELECT 'run-'||r.rowid AS id,r.*,s.name,s.kind FROM runs r JOIN services s ON s.id=r.service
            WHERE {window} AND {scope} ORDER BY r.start DESC LIMIT ?""",
            (start,stamp,values,values,LIMIT+1)).fetchall()
    gaps = c.execute(f"SELECT count(*) FROM gaps WHERE until>=? AND at<? AND {scope}",
                     (start,stamp,values,values)).fetchone()[0]
    return dict(start=start, end=stamp, hours=hours, tz=os.getenv("TZ","Europe/Helsinki"),
                limited=len(rows)>LIMIT, runs=[dict(row) for row in rows[:LIMIT]], gaps=gaps)


def timeline_forecasts(c, selected, stamp):
    """The next start per task, with a measured seven-day median duration.

    Never project a stale task, use the backup timer as a Managed start,
    or count a projection as an observation.
    """
    horizon = stamp + DAY
    plan = scheduler.read(c)
    fixed = rss_view.starts(plan, stamp, horizon)
    managers = scheduler.sources(c)
    ready = plan.get("tz") == scheduler.timezone() and all(
        scheduler.ready(managers.get(int(key)), rule, stamp) for key, rule in plan.get("rules", {}).items())
    estimates = []
    for sid, name, kind, snapshot in c.execute("""SELECT id,name,kind,snapshot FROM services
            WHERE enabled=1 AND error IS NULL AND success BETWEEN ? AND ?""", (stamp-89, stamp)):
        if selected and sid not in selected:
            continue
        samples = defaultdict(list)
        for key, elapsed in c.execute("""SELECT task,end-start FROM runs
                WHERE service=? AND end BETWEEN ? AND ? AND end>start""", (sid, stamp-7*DAY, stamp)):
            samples[key].append(elapsed)
        for task in json.loads(snapshot).get("tasks", []):
            key = task["key"]
            if not samples[key]:
                continue
            seconds = median(samples[key])
            due = task.get("next")
            source = "Scheduled"
            if key == "RssSync" and kind in scheduler.DEFAULTS:
                mode, due = rss_view.effective(plan, sid, due, fixed)
                if mode == "Recovery" or (mode == "Managed" and not ready):
                    continue
                if mode == "Managed":
                    source = mode
            interval = (task.get("interval") or 0) * 60
            if not due and kind == "Jellyfin" and task.get("end") and interval >= 60:
                due = task["end"] + interval
                if due < stamp:
                    due += ((stamp-due)//interval)*interval
                    if due < stamp:
                        due += interval
                source = "Interval estimate"
            if due and stamp <= due < horizon:
                estimates.append(dict(service=sid, name=name, task=key, start=due, end=due+seconds,
                                      samples=len(samples[key]), source=source))
    return sorted(estimates, key=lambda row: row["start"])


def calculate(c, hours, step, spec):
    stamp = now()
    start = stamp - hours*3600
    horizon = stamp + DAY
    zone = ZoneInfo(os.getenv("TZ","Europe/Helsinki"))
    past = windows(spec,start,stamp,zone)
    future = windows(spec,stamp,horizon,zone)
    rows = c.execute(
        """SELECT r.*,s.name,s.kind FROM runs r JOIN services s ON s.id=r.service
           WHERE r.end >= ? AND r.start <= ? ORDER BY r.start DESC LIMIT ?""",
        (stamp-7*DAY,stamp,LIMIT+1)).fetchall()
    durations = defaultdict(list)
    timeline = []
    for r in rows[:LIMIT]:
        if r["end"]>r["start"] and r["end"]<=stamp:
            durations[r["service"],r["task"]].append(r["end"]-r["start"])
        if r["end"]>=start:
            timeline.append(dict(r))
    observed = [(r["service"],max(start,r["start"]),min(stamp,r["end"])) for r in timeline]
    all_tasks = []
    for s in c.execute("SELECT id,name,kind,success,error,snapshot FROM services WHERE enabled=1 ORDER BY name COLLATE NOCASE"):
        if s["kind"]=="qBittorrent":
            continue
        fresh = bool(s["success"] and not s["error"] and 0 <= stamp-s["success"]<90)
        for t in json.loads(s["snapshot"]).get("tasks",[]):
            all_tasks.append((s,t,fresh))
    plan = scheduler.read(c)
    fixed = rss_view.starts(plan, stamp, horizon)
    blackout = scheduler.periods(plan.get("windows", ""))
    plan_zone = ZoneInfo(plan.get("tz", str(zone)))
    native_jobs = []
    offsets = {}
    predicted = []
    shifted = []
    coverage = []
    for s,t,fresh in all_tasks:
        sid = s["id"]
        key = t["key"]
        rss = key=="RssSync" and s["kind"] in ("Radarr","Sonarr","Whisparr")
        if rss:
            offsets.setdefault(sid,len(offsets)*step*60)
        offset = offsets.get(sid,0) if rss else 0
        samples = durations[sid,key]
        interval = (t.get("interval") or 0)*60
        anchor = t.get("next")
        duration = median(samples) if samples else None
        method = "Scheduled"
        if not anchor and s["kind"]=="Jellyfin" and t.get("end") and interval>=60:
            anchor = t["end"]+interval
            method = "Interval estimate"
        mode, effective = rss_view.effective(plan, sid, anchor, fixed) if rss else ("Native", anchor)
        reason = ("Stale source" if not fresh else "No duration" if not samples else "")
        def project(delay):
            cadence = interval + duration if rss else interval
            first = anchor + delay
            if first < stamp:
                first += ((stamp-first)//cadence)*cadence
                if first < stamp:
                    first += cadence
            events = []
            at = first
            while at < horizon:
                events.append((sid,at,min(horizon,at+duration)))
                at += cadence
            return first, events

        first = moved = native = None
        if not reason and anchor and interval >= 60:
            native, jobs = project(0)
            native_jobs.extend(jobs)
        if mode == "Managed":
            # Use real wall-clock slots including both sides of clock changes.
            method = mode
            first = effective
            if not reason:
                for at in fixed.get(sid, ()):
                    if at < horizon:
                        predicted.append((sid, at, min(at+duration, horizon)))
                for at in fixed.get(sid, ()):
                    shifted_at = at + offset
                    if shifted_at >= horizon:
                        break
                    local = dt.datetime.fromtimestamp(shifted_at, plan_zone)
                    if scheduler.blocked(local.strftime("%H:%M"), blackout):
                        continue
                    if moved is None:
                        moved = shifted_at
                    shifted.append((sid, shifted_at, min(shifted_at+duration, horizon)))
        elif mode == "Recovery":
            reason = "Recovery · timing uncertain"
        elif not reason:
            if native is None:
                reason = "No next run" if not anchor else "No recurring interval"
            else:
                first = native
                predicted.extend(jobs)
                moved, moved_jobs = project(offset)
                shifted.extend(moved_jobs)
        coverage.append(dict(name=s["name"],task=key,service=sid,samples=len(samples),
                             seconds=duration,source=reason or method,offset=offset,
                             next=first,native=native,eligible=bool(first and not reason),proposed=moved))
    return dict(start=start, end=stamp, hours=hours, tz=str(zone), limited=len(rows)>LIMIT,
                earliest=min((r["start"] for r in rows[:LIMIT]), default=None),
                runs=timeline, coverage=coverage,
                observed=overlaps(observed,past), baseline=overlaps(predicted,future),
                native=overlaps(native_jobs,future), scenario=overlaps(shifted,future), step=step, windows=spec,
                gaps=c.execute("SELECT count(*) FROM gaps WHERE until>=? AND at<?",(start,stamp)).fetchone()[0])
