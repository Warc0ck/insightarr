"""Per-instance, one-sided comparisons. The detector never controls a service."""
import datetime as dt
import json
from statistics import median

from . import anomaly_samples as samples
from .anomaly_samples import DAY, PERIOD, Sample

# Display label, measurement unit, smallest meaningful change.
METRICS = {
    "api": ("API latency", "ms", 100),
    "progress": ("Download progress", "pp/min", 0.1),
    "byparrSuccess": ("Byparr success", "%", 10),
    "RssSync": ("RSS Sync", "s", 5),
    "DownloadedMoviesScan": ("Movie import", "s", 15),
    "DownloadedEpisodesScan": ("Episode import", "s", 15),
    "ManualImport": ("Manual import", "s", 15),
    "RefreshLibrary": ("Library scan", "s", 30),
    "RefreshTrickplayImages": ("Trickplay", "s", 60),
}
for _kind, _suffix in samples.SEARCH.items():
    METRICS["search"+_suffix] = ("Search latency · "+_kind, "ms", 500)
    METRICS["searchSuccess"+_suffix] = ("Search success · "+_kind, "%", 10)
PREFIX = "Anomaly: "
STALE = 90
MINIMUM = 20
DAYS = 3
STREAK = 3

SCHEMA = samples.SCHEMA + """
CREATE TABLE IF NOT EXISTS anomaly_state(
 service INTEGER PRIMARY KEY REFERENCES services ON DELETE CASCADE,
 checked INTEGER NOT NULL, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS anomaly_cases(
 incident INTEGER PRIMARY KEY REFERENCES incidents ON DELETE CASCADE, data TEXT NOT NULL);
CREATE TRIGGER IF NOT EXISTS anomaly_reset AFTER UPDATE OF revision,enabled ON services
 WHEN NEW.revision IS NOT OLD.revision OR NEW.enabled IS NOT OLD.enabled
 BEGIN
   UPDATE anomaly_state SET checked=0 WHERE service=NEW.id;
   DELETE FROM anomaly_new WHERE service=NEW.id;
 END;
"""


def install(c):
    # A previous image may have continued collecting while rolled back.
    # Preserve its measurements for comparisons, never send a backlog.
    c.execute("DELETE FROM anomaly_new")


def prune(c, stamp):
    c.execute("DELETE FROM anomaly_windows WHERE at<?", (stamp-31*DAY,))
    c.execute("DELETE FROM anomaly_new WHERE end<?", (stamp-31*DAY,))
    # Case lifetime follows incidents. Never retire an unresolved case.


def _segments(sample, zone):
    local = dt.datetime.fromtimestamp(sample.at, zone)
    result = {}
    if sample.size:
        result["Size"] = ("<1 GiB" if sample.size < 2**30 else
                          "1–10 GiB" if sample.size < 10*2**30 else "≥10 GiB")
    if sample.load is not None:
        result["Workload"] = next((name for limit, name in (
            (1, "0"), (4, "1–3"), (10, "4–9"), (25, "10–24"), (100, "25–99"))
            if sample.load < limit), "≥100")
    result["Hour"] = f"{local.hour:02}:00"
    result["Weekday"] = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")[local.weekday()]
    result["Day type"] = "Weekend" if local.weekday() >= 5 else "Weekday"
    return local.date(), result


def _enough(rows):
    return len(rows) >= MINIMUM and len({day for _,day,_ in rows}) >= DAYS


def compare(c, sid, key, sample, since=None):
    """Use only earlier evidence. Never compare a run to itself or an overlapping task."""
    from .notification_rules import timezone
    zone = timezone()
    _, desired = _segments(sample, zone)
    group = []
    floor = since or 0
    for window in (7, 30):
        start = max(floor, sample.at-window*DAY)
        group = [(s.value, *_segments(s, zone)) for s in samples.history(c, sid, key, start, sample.at)]
        if _enough(group):
            break
    segments = []
    if _enough(group):
        for dimension, value in desired.items():
            if dimension == "Day type" and any(s.startswith("Weekday ") for s in segments):
                continue
            subset = [row for row in group if row[2].get(dimension) == value]
            if _enough(subset):
                group = subset
                segments.append(f"{dimension} {value}")
    label, unit, minimum = METRICS[key]
    higher = unit in ("s", "ms")
    amount = "pp" if unit == "%" else unit
    rule = (f"{'Higher' if higher else 'Lower'} by at least the largest of 3 scaled MADs, "
            + ("25% of the median, " if higher else "") + f"and {minimum} {amount}.")
    related = []
    if sample.count is not None:
        noun = {"progress":"transfers", "api":"timed checks"}.get(key)
        noun = noun or ("timed queries" if unit == "ms" else "known outcomes")
        related.append(f"{sample.count} {noun} in five minutes")
        if key in (*samples.QUERY_METRICS, "byparrSuccess") and sample.count < samples.REQUESTS:
            related.append(f"At least {samples.REQUESTS} required")
    if sample.load is not None and key not in (*samples.QUERY_METRICS, "byparrSuccess", "progress"):
        related.append(f"Observed workload {sample.load:g}")
    if sample.size:
        related.append("Size " + desired["Size"])
    low = high = None
    status = "Missing observation" if sample.value is None else "Insufficient history"
    if _enough(group):
        center = median(value for value, _, _ in group)
        mad = median(abs(value-center) for value, _, _ in group)
        margin = max(3*1.4826*mad, center*.25 if higher else 0, minimum)
        low = max(0, center-margin)
        high = min(100, center+margin) if unit == "%" else center+margin
        if sample.value is not None:
            delta = sample.value-center if higher else center-sample.value
            status = "Deviation" if delta >= margin else "Normal"
    return dict(service=sid, metric=key, label=label, unit=unit, at=sample.at, status=status,
                observed=sample.value, low=low, high=high, samples=len(group),
                days=len({day for _,day,_ in group}), window=window, segments=segments,
                deviations=0, normal=0, incident=None, affected=[], related=related,
                since=since, rule=rule, closed=None)


def _related(c, row):
    start = row["at"]
    end = start + (row["observed"] if row["unit"] == "s" else PERIOD)
    for task, count in c.execute("""SELECT task,count(*) FROM runs WHERE service=? AND task!=?
                                    AND task IN ('RssSync','RefreshLibrary','RefreshTrickplayImages')
                                    AND start<? AND end>? GROUP BY task""",
                                 (row["service"], row["metric"], end, start)):
        row["related"].append(f"{count} overlapping {METRICS[task][0]} runs")
    count = c.execute("""SELECT count(*) FROM import_runs WHERE service=? AND task!=?
                         AND start<? AND end>?""", (row["service"], row["metric"], end, start)).fetchone()[0]
    if count:
        row["related"].append(f"{count} overlapping import commands")
    if not row["related"]:
        row["related"].append("No overlapping tasks recorded for this instance")


def _reset(row, reason, since=None):
    row.update(status="Missing observation", observed=None, at=None, deviations=0, normal=0,
               related=[reason], affected=row["affected"] if row["incident"] else [])
    if since is not None:
        row.update(status="Insufficient history", low=None, high=None, samples=0, days=0,
                   since=since, window=30, segments=[])


def _advance(c, service, previous, sample, stamp, incident, *, seed=False):
    key, sid = previous["metric"], service["id"]
    row = compare(c, sid, key, sample, previous["since"])
    active = previous["incident"]
    row["incident"] = active
    if row["observed"] is not None:
        _related(c, row)
    if active:
        row["affected"] = previous["affected"]
    if seed:
        # Viewing an old run must never open, extend or recover an incident.
        row["related"].append("Historical comparison only")
        return row
    if row["status"] == "Deviation":
        row["deviations"] = previous["deviations"]+1
        row["affected"] = (previous["affected"] + [dict(at=sample.at, value=sample.value)])[-10:]
        if active or row["deviations"] >= STREAK:
            reason = (f"{row['label']} {sample.value:.3f} {row['unit']}. "
                      f"Typical {row['low']:.3f}–{row['high']:.3f} {row['unit']} "
                      f"from {row['samples']} observations across {row['days']} days.")
            row["incident"] = incident(c, service, PREFIX+row["label"], True, observed=stamp, reason=reason,
                                       affected=row["affected"])
            c.execute("INSERT OR REPLACE INTO anomaly_cases VALUES(?,?)",
                      (row["incident"], json.dumps(row)))
    elif row["status"] == "Normal":
        row["normal"] = previous["normal"]+1
        if active and row["normal"] >= STREAK:
            incident(c, service, PREFIX+row["label"], False, observed=stamp)
            row.update(incident=None, affected=[])
    return row


def _plan(raw, sid):
    """Signature of starts this instance could actually make on a local day."""
    from . import rss
    rule = raw.get("rules", {}).get(str(sid))
    if raw.get("mode") != "Managed" or not rule:
        return None
    windows = rss.periods(raw.get("windows", ""))
    allowed = [60*h+m for h in range(24) for m in sorted(rule["minutes"])
               if not rss.blocked(f"{h:02}:{m:02}", windows)]
    return [raw.get("tz"), allowed]


def _revision(c, sid, stamp):
    from . import rss
    previous = None
    since = None
    for item in reversed(rss.history(c)):
        if item["at"] > stamp:
            continue
        plan = dict(item, rules={str(r["service"]): r for r in item["rows"]})
        current = _plan(plan, sid)
        if current != previous:
            since = item["at"]
        previous = current
    return since


def _empty(sid, key):
    label, unit, _ = METRICS[key]
    return dict(service=sid, metric=key, label=label, unit=unit, at=None,
                status="Insufficient history", observed=None, low=None, high=None,
                samples=0, days=0, window=30, segments=[], deviations=0, normal=0,
                incident=None, affected=[], related=[], since=None, closed=None,
                rule="Requires 20 earlier observations across at least three days.")


def _schedule(c, sid, state, taskmap, stamp):
    from . import rss
    rows = state["rows"]
    for key in ("RssSync", *samples.JELLY):
        if key not in rows:
            continue
        if key == "RssSync":
            signature = _plan(rss.read(c), sid)
            if "plan" not in state:
                rows[key]["since"] = _revision(c, sid, stamp)
            elif state["plan"] != signature:
                _reset(rows[key], "RSS schedule changed", stamp)
            state["plan"] = signature
        if "interval" in taskmap.get(key, {}):
            interval = taskmap[key]["interval"]
            if key in state["intervals"] and state["intervals"][key] != interval:
                _reset(rows[key], "Task interval changed", stamp)
            state["intervals"][key] = interval


def _missed(c, sid, state, stamp):
    """Only Managed decisions provide evidence that an expected run was skipped."""
    from . import rss
    plan = rss.read(c)
    if plan.get("mode") != "Managed" or str(sid) not in plan.get("rules", {}):
        return False
    start = max(state.get("missed", 0), stamp-DAY, state["rows"]["RssSync"]["at"] or 0)
    due = c.execute("""SELECT max(s.due) FROM rss_slots s
                       LEFT JOIN rss_execution e USING(service,due)
                       WHERE s.service=? AND s.plan=? AND s.due>? AND s.due<=?
                       AND (s.outcome IN ('Missed','Blocked','Unavailable') OR e.state='Failed')""",
                    (sid, plan.get("version"), start, stamp)).fetchone()[0]
    if due is not None:
        state["missed"] = due
        return True
    return False


def _tasks(c, service, state, stamp, incident, snapshot, gap, import_gap, seed):
    sid, kind = service["id"], service["kind"]
    keys = samples.tasks(kind)
    if not keys:
        return
    by_key = {t["key"]:t for t in snapshot.get("tasks", [])}
    _schedule(c, sid, state, by_key, stamp)
    rows = state["rows"]
    pending = c.execute("""SELECT metric,start,end FROM anomaly_new WHERE service=? AND end<=?
                           ORDER BY end,start""", (sid, stamp)).fetchall()
    if pending:
        c.execute("DELETE FROM anomaly_new WHERE service=? AND end<=?", (sid, stamp))
    for key in keys:
        row = rows[key]
        task = by_key.get(key, {})
        if gap:
            _reset(row, "Collection interrupted")
        if key == "RssSync" and not seed and _missed(c, sid, state, stamp):
            _reset(row, "Scheduled RSS run missed")
        # *arr may report this start alongside the PREVIOUS completion.
        # Jellyfin reports running state separately from LastExecutionResult.
        a, b = task.get("start"), task.get("end")
        if key == "RssSync":
            prior = state.pop("running", None)
            if prior and a != prior:
                _reset(row, "No completion observed for the previous RSS run")
            if a and b and b < a <= stamp+1:
                state["running"] = a
                continue
        if key in samples.JELLY and task.get("state") == "Running" and not (a and b and a <= b):
            continue
        missing = import_gap if key in samples.IMPORTS else not (a and b and a <= b <= stamp+1)
        if missing:
            _reset(row, "Task observation unavailable")
            continue
        if seed:
            latest = samples.recent(c, sid, key, stamp)
            spans = [latest] if latest else []
        else:
            spans = [(a,b) for metric,a,b in pending if metric == key]
        for a,b in spans:
            if a < (row["since"] or 0):
                continue
            if not seed and b <= stamp-STALE:
                # A late copy of an earlier run must neither extend a streak
                # nor erase evidence from later, already observed runs.
                if row["at"] is None or a > row["at"]:
                    _reset(row, "Task completed outside the fresh collection interval")
                continue
            value = samples.run(c, sid, key, a, b)
            row = _advance(c, service, row, value, stamp, incident, seed=seed)
        rows[key] = row


def observe(c, service, stamp, incident, *, import_gap=False):
    """Run after collector.persist, in the same transaction, including failed polls."""
    sid, kind = service["id"], service["kind"]
    live = c.execute("SELECT enabled,error,snapshot FROM services WHERE id=?", (sid,)).fetchone()
    if not live or not live["enabled"]:
        return
    saved = c.execute("SELECT checked,data FROM anomaly_state WHERE service=?", (sid,)).fetchone()
    slot = stamp//PERIOD*PERIOD
    first = saved is None or saved["checked"] == 0
    if first:
        rows = {k:_empty(sid,k) for k in (*samples.continuous(kind), *samples.tasks(kind))}
        for code,iid in c.execute("SELECT code,id FROM incidents WHERE service=? AND closed IS NULL", (sid,)):
            for row in rows.values():
                if code == PREFIX + row["label"]:
                    row["incident"] = iid
                    case = c.execute("SELECT data FROM anomaly_cases WHERE incident=?", (iid,)).fetchone()
                    if case:
                        row["affected"] = json.loads(case[0])["affected"]
        prior = json.loads(saved["data"]) if saved else {}
        for key,row in rows.items():
            row["since"] = prior.get("rows", {}).get(key, {}).get("since")
        state = dict(prior, rows=rows, intervals=prior.get("intervals", {}), slot=prior.get("slot",slot-30*DAY))
    else:
        state = json.loads(saved["data"])
        rows = state["rows"]
    gap = bool(not first and not 0 <= stamp-saved["checked"] < STALE)
    failed = bool(live["error"])
    if slot > state["slot"]:
        values = samples.windows(c, sid, kind, max(slot-30*DAY, state["slot"]), slot)
        for key in samples.continuous(kind):
            row = rows[key]
            if gap or slot != state["slot"]+PERIOD:
                _reset(row, "Collection interrupted")
            sample = values.get(key, Sample(slot-PERIOD, None))
            if first and sample.value is None and not sample.count:
                continue
            rows[key] = _advance(c, service, row, sample, stamp, incident, seed=first or gap)
        state["slot"] = slot
    if gap or failed:
        for row in rows.values():
            _reset(row, "Collection interrupted")
    if not failed:
        snapshot = json.loads(live["snapshot"]) if samples.tasks(kind) else {}
        _tasks(c, service, state, stamp, incident, snapshot, gap, import_gap, first)
    else:
        c.execute("DELETE FROM anomaly_new WHERE service=?", (sid,))
    c.execute("INSERT OR REPLACE INTO anomaly_state VALUES(?,?,?)",
              (sid, stamp, json.dumps(state, separators=(",",":"))))


def view(c, stamp, incident_id=None):
    """Read only. A case retains the last confirmed deviation after recovery."""
    result = dict(at=stamp, rows=[])
    if incident_id is not None:
        saved = c.execute("""SELECT a.data,i.closed,s.data AS current,s.checked FROM anomaly_cases a
            JOIN incidents i ON i.id=a.incident LEFT JOIN anomaly_state s ON s.service=i.service
            WHERE i.id=?""", (incident_id,)).fetchone()
        if saved:
            row = json.loads(saved["data"])
            row["closed"] = saved["closed"]
            if saved["closed"] is None and saved["current"]:
                current = json.loads(saved["current"])["rows"][row["metric"]]
                row.update(normal=current["normal"], deviations=current["deviations"])
                if not 0 <= stamp-saved["checked"] < STALE:
                    row.update(normal=0, deviations=0)
            result["rows"].append(row)
        return result
    for sid,kind,checked,data in c.execute("""SELECT s.id,s.kind,a.checked,a.data FROM services s
            LEFT JOIN anomaly_state a ON a.service=s.id WHERE s.enabled=1 ORDER BY s.id"""):
        rows = json.loads(data)["rows"] if data else {}
        for key in (*samples.continuous(kind), *samples.tasks(kind)):
            row = rows.get(key) or _empty(sid, key)
            if checked is not None and not 0 <= stamp-checked < STALE:
                _reset(row, "Collection interrupted")
            result["rows"].append(row)
    return result
