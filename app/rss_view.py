"""Read-only projections from one SQLite snapshot. Never acquire the control lock."""
from collections import defaultdict
from functools import lru_cache
import datetime as dt
import json

from . import rss
from .store import get

MINIMUM = 12 * 3600


@lru_cache(maxsize=32)
def _clock_changes(tz, day):
    """Find offset changes in the coming year once per zone and UTC day."""
    zone = rss.ZoneInfo(tz)
    def offset(minute):
        return dt.datetime.fromtimestamp(minute * 60, zone).utcoffset()
    changes = []
    start = day * 1440 - 1
    before = offset(start)
    for stop in range(start + 1440, start + 367 * 1440, 1440):
        after = offset(stop)
        if after != before:
            left, right = stop - 1440, stop
            while right > left + 1:
                middle = (left + right) // 2
                if offset(middle) == before:
                    left = middle
                else:
                    right = middle
            changes.append(right)
        before = after
    return tuple(changes)


@lru_cache(maxsize=512)
def _clock_gap(tz, change, minutes, windows):
    """Elapsed minutes between the closest allowed slots straddling a clock change."""
    zone = rss.ZoneInfo(tz)
    periods = rss.periods(windows)
    def nearest(first, step):
        # A local date can be skipped. Include the adjacent full days.
        for minute in range(first, first + step * 2880, step):
            local = dt.datetime.fromtimestamp(minute * 60, zone)
            if local.minute in minutes and not rss.blocked(local.strftime("%H:%M"), periods):
                return minute
    left = nearest(change - 1, -1)
    right = nearest(change, 1)
    if left is not None and right is not None:
        return right - left


def warnings(plan, services, stamp, fallback):
    """Advisory only. Never change the approved normal-day backup interval."""
    result = []
    if not fallback:
        return result
    tz = plan["tz"]
    zone = rss.ZoneInfo(tz)
    today = dt.datetime.fromtimestamp(stamp, zone).date()
    # The repeated hour can outlast the transition. Keep the warning all local day.
    for change in _clock_changes(tz, int(stamp // 86400) - 1):
        day = dt.datetime.fromtimestamp(change * 60, zone).date()
        if day < today:
            continue
        for key, backup in fallback.items():
            service = services.get(int(key))
            if service is None:
                continue
            minutes = tuple(plan["rules"][key]["minutes"])
            gap = _clock_gap(tz, change, minutes, plan["windows"])
            if gap is not None and gap > backup - 15:
                risk = ("The native timer may run before the next planned start."
                        if gap >= backup else "The safety margin is shorter than 15 min.")
                result.append(f'{service["name"]} · Clock change on {day} ({tz}): '
                              f'{gap} min between allowed starts instead of the normal daily maximum '
                              f'of {backup-15} min. Backup remains {backup} min. {risk}')
    return result


def starts(plan, stamp, horizon):
    by_service = defaultdict(list)
    if plan.get("mode") == "Managed" and plan.get("tz") == rss.timezone():
        for sid, due, excluded in rss.slots(plan, stamp, horizon):
            if not excluded:
                by_service[sid].append(due)
    return by_service


def effective(plan, sid, native, fixed):
    if str(sid) in plan.get("rules", {}):
        if plan["mode"] == "Recovery":
            return "Recovery", None
        if plan["mode"] == "Managed":
            times = fixed.get(sid)
            return "Managed", times[0] if times else None
    return "Native", native


def window_reason(c, plan, stamp):
    if int(get(c, "rss_cursor", "0")) != stamp // 60 * 60:
        return "Waiting for the scheduler tick"
    if any(rss.slots(plan, stamp - 30, stamp + 60)):
        return "Waiting for a safe gap between RSS slots"
    clock = dt.datetime.fromtimestamp(stamp, rss.ZoneInfo(plan["tz"]))
    if rss.blocked(clock.strftime("%H:%M"), rss.periods(plan["windows"])):
        return "Waiting for the blackout to end"


def interval_reason(original, fallback):
    if fallback > 120:
        return "Calculated backup exceeds 120 min"
    if type(original) is not int:
        return "Native interval unavailable"
    if original < 10:
        return "Original interval below 10 min"
    if original >= fallback:
        return "Original must be shorter than backup"


def timer_state(plan, s, rule, interval, stamp):
    if s["error"] or not s["success"] or interval is None:
        return "Unavailable"
    if not 0 <= stamp - s["success"] < 90:
        return "Stale"
    if rule and (s["revision"] != rule["revision"] or s["kind"] != rule["kind"]):
        return "Service changed"
    key = str(s["id"])
    if rule and plan["mode"] in ("Managed", "Recovery"):
        if plan["mode"] == "Managed" and s["success"] < plan.get("activated", 0):
            return "Pending"
        target = plan.get("original", {}) if plan["mode"] == "Recovery" else plan["fallback"]
        if interval != target.get(key):
            return "Mismatch"
        return "Restored" if plan["mode"] == "Recovery" else "Verified"
    return "Observed"


def timer_context(plan):
    # Activation retains the rehearsal version. A dry reading cannot verify a backup.
    return [plan.get("version"), plan.get("mode")]


def observe_timer(c, s, data, stamp):
    """Retain the last matching task observation even if a later poll detects drift."""
    plan = rss.read(c)
    rule = plan.get("rules", {}).get(str(s["id"]))
    task = next((t for t in data.get("tasks", []) if t["key"] == "RssSync"), None)
    old = json.loads(s["snapshot"])
    if old.get("timerPlan") == timer_context(plan):
        data["verifiedAt"] = old.get("verifiedAt")
    data["timerPlan"] = timer_context(plan)
    if not task or data.get("partial"):
        return
    sample = dict(s, success=stamp, error=None)
    state = timer_state(plan, sample, rule, task.get("interval"), stamp)
    if state in ("Verified", "Restored", "Observed"):
        data["verifiedAt"] = stamp


def enrich(c, plan, services, rows, stamp, issues):
    mode = plan.get("mode", "Off")
    rules = plan.get("rules", {})
    fixed = starts(plan, stamp, stamp + 2 * 86400)
    selected = [r for r in rows if r["selected"]]
    summary = dict(stamp=stamp, nextStart=None, nextName=None, verified=0,
                   lastSuccess=None, total=len(rules), rehearsal=None)
    for row in rows:
        s = services[row["service"]]
        key = str(s["id"])
        snap = json.loads(s["snapshot"])
        state = timer_state(plan, s, rules.get(key), row["native"], stamp)
        original = plan.get("original", {}).get(key)
        task = next((t for t in snap.get("tasks", []) if t["key"] == "RssSync"), {})
        origin, due = effective(plan, s["id"], task.get("next"), fixed)
        row.update(state=state, original=original, origin=origin, next=due,
                   lastStart=task.get("start"), nativeDue=task.get("next"),
                   verifiedAt=snap.get("verifiedAt") if snap.get("timerPlan") == timer_context(plan) else None)
        if not row["selected"]:
            continue
        if state in ("Verified", "Restored", "Observed"):
            summary["verified"] += 1
            row["verifiedAt"] = s["success"]
        if mode == "Dry Run":
            row["issue"] = interval_reason(row["native"], row["fallback"])
            if state == "Observed" and not row["issue"]:
                end = task.get("end") or 0
                if ((task.get("start") or 0) > end or stamp - end < 60
                        or (task.get("next") or 0) <= stamp + 30):
                    row["issue"] = "Waiting for an idle RSS task"
        end = snap.get("rssSuccess")
        if end and end > (summary["lastSuccess"] or 0):
            summary.update(lastSuccess=end, lastName=s["name"])
    if mode in ("Managed", "Dry Run") and plan.get("tz") == rss.timezone():
        for sid, due, excluded in rss.slots(plan, stamp, stamp + 2*86400):
            if not excluded:
                summary.update(nextStart=due, nextName=services[sid]["name"] if sid in services else "Missing service")
                break
    if mode == "Dry Run":
        result = rss.audit(c, stamp)
        elapsed = max(0, stamp - plan["since"])
        reasons = []
        if result.get("reason"):
            reasons.append(result["reason"])
        for field, label in (("gaps","collection gaps"),("missing","missing decisions"),("late","late decisions")):
            if result.get(field):
                reasons.append(f'{result[field]} {label}')
        counts = result.get("counts", {})
        if any(k not in ("Would run", "Blackout") for k in counts):
            reasons.append("Check unsuccessful decisions")
        if not result.get("ready"):
            reasons.append("Check service settings and recent collections")
        reasons.extend(issues)
        if not result["ok"] and not reasons:
            reasons.append("Awaiting matching decisions for every selected service")
        for r in selected:
            if r.get("issue"):
                reasons.append(f'{r["name"]} · {r["issue"]}')
        wait = window_reason(c, plan, stamp)
        if wait:
            reasons.append(wait)
        summary["rehearsal"] = dict(elapsed=elapsed, remaining=max(0, MINIMUM-elapsed),
            minimum=MINIMUM, counts=counts, expected=result.get("expected"), recorded=sum(counts.values()),
            reasons=reasons, auditPassed=result["ok"], eligible=result["ok"] and not reasons and elapsed>=MINIMUM)
    return summary
