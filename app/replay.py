"""Read-only replay of fixed-minute RSS plans against historical observations."""
from collections import Counter, defaultdict
from itertools import groupby
from math import ceil
from statistics import median
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field

from . import rss, schedule


class Proposal(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    mode: Literal["Typical", "Conservative"]
    rules: list[rss.Rule] = Field(min_length=1, max_length=50)
    windows: str = Field(default="", max_length=200)
    backups: str = Field(default="", max_length=128)


class Invalid(ValueError):
    """Only these validation messages are intended for the browser."""


class Uncertainty:
    def __init__(self):
        self.rows = []
        self.more = 0

    def add(self, start, end, reason, service=None):
        if end <= start:
            return
        if len(self.rows) < 100:
            self.rows.append(dict(start=start, end=end, reason=reason, service=service))
        else:
            self.more += 1


def _recorded(db, start, end, zone, uncertain):
    # The current plan may predate the revision journal. Recovery can also
    # start without a new journal entry, even with the same version identifier.
    changes = {}
    for row in reversed(rss.history(db)):
        if row.get("pausedAt") and row["pausedAt"] < row["at"]:
            changes[row["pausedAt"]] = dict(mode="Recovery", tz=row.get("tz"))
        changes[row["at"]] = dict(row, rules={str(r["service"]): r for r in row["rows"]})
    current = rss.read(db)
    from . import access
    if current and access.restricted():
        allowed={str(r[0]) for r in db.execute("SELECT id FROM services")}
        current["rules"]={k:v for k,v in current["rules"].items() if k in allowed}
        if not current["rules"]:
            current={}
    if current:
        at = current["since"]
        if current["mode"] == "Managed":
            at = current.get("activated", at)
        if current["mode"] == "Recovery":
            paused = current.get("pausedAt")
            if not paused:
                # Activation persists Recovery before the first timer write.
                # The plan's since field still denotes the preceding rehearsal.
                entry = db.execute("""SELECT at FROM config_changes WHERE area='Scheduling' AND at>=?
                                      AND json_extract(current,'$.mode')='Recovery'
                                      ORDER BY at DESC,id DESC LIMIT 1""", (at,)).fetchone()
                paused = entry[0] if entry else None
            if paused:
                at = paused
            else:
                uncertain.add(max(at,start), end, "Recovery start unknown")
                at = end
        changes[at] = current

    revisions, slots, services = [], [], set()
    dates = sorted(t for t in changes if t < end)
    uncertain.add(start, min(dates, default=end), "No recorded schedule")
    for at, right in zip(dates, dates[1:] + [end]):
        if right <= start:
            continue
        left, plan = max(start, at), changes[at]
        mode = plan["mode"]
        tz = plan.get("tz") or str(zone)
        revisions.append(dict(start=left, end=right, mode=mode, tz=tz))
        if mode not in ("Managed", "Dry Run"):
            uncertain.add(left, right, "Recovery paused" if mode == "Recovery" else "Fixed scheduling off")
            continue
        if not plan.get("tz"):
            uncertain.add(left, right, "No historical time zone. Using the selected zone")
        # A save/activation sets the scheduler cursor to the current minute.
        # Keep the application rule (exclusive cursor, inclusive last second).
        try:
            eligible = [(sid, due) for sid, due, excluded in
                        rss.slots(dict(plan, tz=tz), max(at, start-1), right-1) if not excluded]
        except (ValueError, ZoneInfoNotFoundError):
            uncertain.add(left, right, "Historical time zone or blackout unavailable")
            continue
        services.update(int(sid) for sid in plan["rules"])
        slots.extend(eligible)
    return revisions, slots, services


def _coverage(db, sid, start, end, uncertain):
    """Complete, clean polling minutes. Report contiguous holes without filling them."""
    first, stop = (start+59)//60*60, end//60*60
    if stop <= first:
        uncertain.add(start, end, "No complete minute", sid)
        return 0, 0
    count, expected = 0, first
    for minute, in db.execute("""SELECT minute FROM coverage_minutes
            WHERE service=? AND minute>=? AND minute<? AND sampled>0 AND failed=0
            ORDER BY minute""", (sid, first, stop)):
        if minute > expected:
            uncertain.add(expected, minute, "Missing or failed checks", sid)
        count += 1
        expected = minute+60
    uncertain.add(expected, stop, "Missing or failed checks", sid)
    for a, b in db.execute("""SELECT at,until FROM gaps WHERE service=? AND at<?
                            AND (until IS NULL OR until>?) ORDER BY at""", (sid, end, start)):
        uncertain.add(max(start, a), min(end, b or end), "Recorded interruption", sid)
    return count, (stop-first)//60


def _observations(db, start, end, services, mode, uncertain):
    values = defaultdict(list)
    actual, trickplay = [], []
    starts = 0
    # A Trickplay task and one or more measured generation jobs may describe
    # the same interval. Keep the samples separate and intersect the union.
    rows = db.execute("""SELECT r.service,r.task,r.start,r.end FROM runs r
            JOIN services s ON s.id=r.service
            WHERE r.start<?2 AND (
                (r.start>=?1 AND r.task='RssSync' AND s.kind IN ('Sonarr','Radarr','Whisparr'))
                OR (r.end>?1 AND r.task='RefreshTrickplayImages' AND s.kind='Jellyfin'))
            UNION ALL
            SELECT service,'Trickplay',start,end FROM jelly_jobs
            WHERE end>?1 AND start<?2 LIMIT ?3""", (start, end, schedule.LIMIT+1))
    for i, (sid, task, a, b) in enumerate(rows):
        if i >= schedule.LIMIT:
            raise Invalid("More than 20,000 RSS and Trickplay records. Select a shorter range.")
        services.add(sid)
        data = values[sid, task]
        if task == "RssSync":
            starts += 1
            if b > a:
                actual.append((sid, a, min(b, end)))
        elif b > a:
            trickplay.append((max(start, a), min(b, end)))
        if start <= a < b <= end:
            data.append(b-a)
    names = {sid: (name, kind) for sid, name, kind in db.execute(
        "SELECT id,name,kind FROM services WHERE kind IN ('Sonarr','Radarr','Whisparr','Jellyfin')")}
    services.update(sid for sid, in db.execute("SELECT id FROM services WHERE enabled=1 AND kind='Jellyfin'"))
    samples, durations = [], {}
    for sid in sorted(services):
        name, kind = names.get(sid, (f"Removed service #{sid}", None))
        minutes, total = _coverage(db, sid, start, end, uncertain)
        tasks = ["RssSync"]
        if kind == "Jellyfin":
            tasks = ["RefreshTrickplayImages"]
            if (sid, "Trickplay") in values:
                tasks.append("Trickplay")
        for task in tasks:
            data = values[sid, task]
            seconds = None
            if data:
                seconds = median(data) if mode == "Typical" else sorted(data)[ceil(len(data)*0.95)-1]
                if task == "RssSync":
                    durations[sid] = seconds
            elif task == "RssSync":
                uncertain.add(start, end, "No completed RSS duration", sid)
            samples.append(dict(service=sid, name=name, task=task, minutes=minutes,
                                total=total, count=len(data), seconds=seconds))
    return samples, durations, starts, actual, trickplay


def _summary(starts, jobs, backups, trickplay, has_windows):
    """Count maximal continuous conflicts, not pairs or duplicate evidence."""
    # Service IDs are positive. Reserve two markers for independent context.
    events = []
    for sid, a, b in jobs:
        events.extend(((a, sid, 1), (b, sid, -1)))
    for marker, spans in ((0, backups), (-1, trickplay)):
        for a, b in spans:
            events.extend(((a, marker, 1), (b, marker, -1)))
    active = Counter()
    counts, seconds = [0]*3, [0.0]*3
    previous, running = None, (False, False, False)
    for stamp, changes in groupby(sorted(events), key=lambda e: e[0]):
        for i, on in enumerate(running):
            if on:
                seconds[i] += stamp-previous
        for _, sid, delta in changes:
            active[sid] += delta
            if not active[sid]:
                del active[sid]
        n = len(active) - (0 in active) - (-1 in active)
        current = (n >= 2, n > 0 and 0 in active, n > 0 and -1 in active)
        for i, on in enumerate(current):
            counts[i] += int(on and not running[i])
        previous, running = stamp, current
    result = dict(starts=starts, modeled=len(jobs) if starts is not None else None)
    for i, (count, minutes, known) in enumerate((
            ("overlaps", "overlapMinutes", True),
            ("backupConflicts", "backupMinutes", has_windows),
            ("trickplayOverlaps", "trickplayMinutes", bool(trickplay)))):
        available = known and starts is not None and len(jobs) == starts
        result[count] = counts[i] if available else None
        result[minutes] = round(seconds[i]/60, 3) if available else None
    return result


def replay(db, start, end, zone, proposal):
    """Simulate both plans in [start, end). No calls to the scheduler or sources."""
    if type(start) is not int or type(end) is not int or not 0 < end-start <= 31*86400:
        raise Invalid("Choose a positive range of at most 31 days.")
    if isinstance(zone, str):
        zone = ZoneInfo(zone)
    proposal = Proposal.model_validate(proposal)
    try:
        # Use the same validation as the schedule editor without saving the draft.
        plan = rss.build(db, rss.Settings(version="", enabled=True, rules=proposal.rules,
                                          windows=proposal.windows), start)
        periods = rss.periods(proposal.backups)
    except ValueError as exc:
        raise Invalid(str(exc)) from None
    plan["tz"] = str(zone)
    uncertain = Uncertainty()
    revisions, recorded, services = _recorded(db, start, end, zone, uncertain)
    baseline = bool(services)
    services.update(int(sid) for sid in plan["rules"])
    proposed = [(sid, due) for sid, due, excluded in rss.slots(plan, start-1, end-1) if not excluded]
    samples, durations, starts, actual, trickplay = _observations(
        db, start, end, services, proposal.mode, uncertain)
    backups = schedule.backup_windows(periods, start, end, zone)

    def simulate(slots, known=True):
        jobs = [(sid, due, min(end, due+durations[sid])) for sid, due in slots if sid in durations]
        return _summary(len(slots) if known else None, jobs, backups, trickplay, bool(periods))

    observed = starts or db.execute("""SELECT 1 FROM performance_checks JOIN services s ON s.id=service
                WHERE s.kind IN ('Sonarr','Radarr','Whisparr') AND at>=? AND at<?
                AND task_available=1 LIMIT 1""", (start,end)).fetchone()
    return dict(start=start, end=end, tz=str(zone), mode=proposal.mode, samples=samples,
                actual=_summary(starts if observed else None, actual, backups, trickplay, bool(periods)),
                recorded=simulate(recorded, baseline), proposed=simulate(proposed),
                uncertain=uncertain.rows, more=uncertain.more, revisions=revisions,
                assumptions=[
                    "Observed RSS starts include all sources. A task alone cannot confirm a Managed command.",
                    "Only starts in this range count. Overlap stops at the end of the range.",
                    "Recorded uses saved Managed and Dry Run minutes in their original zones. Missing revisions, Off and Recovery are omitted.",
                    "Both simulations use the same positive durations completed in the range per instance and task. Typical uses the median and Conservative the nearest-rank 95th percentile.",
                    "Eligibility checks minutes and blackouts only. Both clock folds count. A missing duration prevents conflict totals.",
                    "Count continuous intervals with at least two RSS services, or with RSS during a planned backup window or observed Trickplay task or job. Each second counts once.",
                    "Coverage counts complete minutes with a successful check and no failed checks. Gaps can hide runs.",
                    "This does not predict responses or timeouts, change timers, send commands or advance Dry Run.",
                ])
