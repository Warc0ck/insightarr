"""Read-only report model shared by previews, deliveries and authenticated reads.

The caller supplies a single SQLite read snapshot. Only aggregate values, public
metric names and scoped annotation times may leave this module.
"""
from collections import Counter
import json
from statistics import median

from fastapi import HTTPException

from . import analytics, journey, notification_rules, performance, rss, rss_health, statistics, store

SECTIONS = ["health", "incidents", "rss", "scheduling", "search", "transfers", "downloads",
            "library", "performance", "anomalies", "annotations", "coverage"]

# Keep the Statistics labels, units and calculations. Wire IDs are independent
# of the selected language and the order of the rows in Statistics.
_COMPARISONS = {
    "RSS starts": ("rss", "rss.starts"),
    "RSS rate": ("rss", "rss.rate"),
    "RSS overlap": ("rss", "rss.overlap"),
    "Median RSS duration": ("rss", "rss.duration"),
    "Byparr timeouts": ("search", "byparr.timeouts"),
    "Byparr timeout rate": ("search", "byparr.rate"),
    "Prowlarr queries": ("search", "prowlarr.queries"),
    "Prowlarr unknown outcomes": ("search", "prowlarr.unknown"),
    "Prowlarr failures": ("search", "prowlarr.failures"),
    "Prowlarr failure rate (known outcomes)": ("search", "prowlarr.failureRate"),
    "Trickplay time": ("library", "library.minutes"),
    "Downloaded": ("transfers", "transfers.downloaded"),
    "Uploaded": ("transfers", "transfers.uploaded"),
    "Downloaded per hour": ("transfers", "transfers.downloadRate"),
    "Uploaded per hour": ("transfers", "transfers.uploadRate"),
}
_LIVE = {"health.online", "health.enabled", "health.stale", "incidents.open"}
_KINDS = analytics.MANAGERS | {"Jellyfin", "Prowlarr", "Byparr", "qBittorrent"}
_REQUIRED = {
    "rss": analytics.MANAGERS, "scheduling": analytics.MANAGERS, "downloads": analytics.MANAGERS,
    "prowlarr": {"Prowlarr"}, "byparr": {"Byparr"}, "library": {"Jellyfin"},
    "transfers": {"qBittorrent"},
}


def _annotations(c, windows, scope, strict=False):
    """Count once across splits. Clip visible times to included fragments."""
    total, times = 0, []
    if not windows:
        return total, times
    for start, end, recorded in c.execute("""
            SELECT start,end,services FROM annotations WHERE start<? AND (start>=? OR end>?)
            ORDER BY start DESC,id DESC""", (windows[-1][1], windows[0][0], windows[0][0])):
        # External clients must not infer a shared annotation's time by
        # requesting only one of its instances. Unassigned notes stay private.
        assigned = set(json.loads(recorded))
        if strict and (not assigned or not assigned.issubset(scope)):
            continue
        if scope and not scope.intersection(assigned):
            continue
        found = False
        for a, b in windows:
            if start >= b or (start < a and (end is None or end <= a)):
                continue
            found = True
            if len(times) < 5:
                times.append([max(a, start), min(b, end) if end is not None else None])
        total += int(found)
    return total, times


def _schedule(c, windows, services, stamp):
    """Reconstruct planned Managed slots even when the worker missed a decision."""
    current = rss.read(c)
    counts = Counter()
    seen = False
    for a, b in windows:
        for plan, left, right, legacy in rss_health.periods(c, current, a, b-1):
            left, right = max(left, a-1), min(right, b-1)
            if left >= right or not services.intersection(map(int, plan["rules"])):
                continue
            seen = True
            decisions = {(r["service"], r["due"]): dict(r) for r in c.execute("""
                SELECT s.service,s.due,s.outcome,e.state,e.observed,e.started
                FROM rss_slots s LEFT JOIN rss_execution e USING(service,due)
                WHERE s.plan=? AND s.due>? AND s.due<=?""", (plan["version"], left, right))}
            for sid, due, excluded in rss.slots(plan, left, right):
                if sid not in services or excluded:
                    continue
                counts["expected"] += 1
                row = decisions.get((sid, due), {})
                state = rss_health.execution(row, due, False, stamp, {}, {})["state"]
                counts["completed"] += int(state == "Completed")
                counts["failed"] += int(state == "Failed")
                counts["missed"] += int(state in ("Skipped", "Failed"))
                counts["unconfirmed"] += int(state == "Unconfirmed")
                if row.get("started"):
                    counts["drift"] += int(not -1 <= row["started"]-due <= rss.GRACE)
    return counts if seen else None


def _task_counts(c, managers, windows):
    """Only explicit outcomes support successful or failed run counts."""
    counts = Counter()
    durations = []
    for sid in managers:
        for a, b in windows:
            # A manager task often records only "Observed". A matching
            # command with the same service and start can supply its outcome.
            for outcome, n in c.execute("""SELECT
                    CASE WHEN r.result='Observed' THEN coalesce(o.state,r.result) ELSE r.result END outcome,
                    count(*) FROM runs r LEFT JOIN rss_origins o USING(service,start)
                    WHERE r.service=? AND r.task='RssSync' AND r.end>=? AND r.end<? GROUP BY outcome""",
                    (sid, a, b)):
                counts["ended"] += n
                counts[outcome] += n
            for action, n in c.execute("""SELECT lower(action),count(*) FROM events
                    WHERE service=? AND at>=? AND at<? GROUP BY lower(action)""", (sid, a, b)):
                counts["events"] += n
                if action == "grabbed":
                    counts["grabs"] += n
                elif action in journey.IMPORTS:
                    counts["imports"] += n
                elif action in journey.FAILURES:
                    counts["failed"] += n
            durations.extend(row[0] for row in c.execute("""SELECT end-start FROM import_runs
                    WHERE service=? AND end>=? AND end<? AND end>=start""", (sid, a, b)))
    return counts, durations


def _incident_totals(c, services, windows, anomalies, only=False):
    totals = Counter()
    for a, b in windows:
        totals.update(statistics.incident_counts(c, a, b, services, include_anomalies=anomalies,
                                                only_anomalies=only))
    return totals


def _availability(summary):
    counts = summary.counts
    definitive = counts["successes"] + counts["failures"]
    return 100 * counts["successes"] / definitive if definitive else None


def _period(c, services, scope, sections, bounds, removed, zone, anomalies, stamp, strictAnnotations=False):
    a, b = bounds
    windows = list(analytics.remaining(a, b, removed))
    evidence = {}
    info, common = analytics.summarize(c, zone, services, bounds, removed, evidence=evidence)
    managers = {sid for sid, kind in services.items() if kind in analytics.MANAGERS}
    info["expectedSeconds"] = len(services) * (b-a-info["excludedSeconds"])
    info["coveredSeconds"] = sum(row["coveredSeconds"] for row in evidence.values())
    info["missingSeconds"] = info["expectedSeconds"] - info["coveredSeconds"]
    info["status"] = ("Insufficient history" if a < stamp-31*analytics.DAY else
                      "No data" if not info["samples"] else
                      "Partial" if info["partial"] else "Complete")
    for sid, data in evidence.items():
        data.update(service=sid, kind=services[sid] if services[sid] in _KINDS else "Other")
        if "rss" not in sections:
            data.pop("rssStarts", None)
    info["serviceCoverage"] = list(evidence.values())
    rows = {}

    def add(section, key, label, unit, value):
        if section in sections:
            rows[key] = (section, label, unit, value)

    for label, unit, value in common:
        section, key = _COMPARISONS[label]
        add(section, key, label, unit, value)

    if sections.intersection({"health", "performance"}):
        combined = performance.Summary()
        for sid in services:
            instance = performance.Summary()
            for x, y in windows:
                for _, part in performance._parts(c, sid, x, y):
                    instance.merge(part)
            combined.merge(instance)
            if "health" in sections:
                evidence[sid]["availability"] = _availability(instance)
        results = combined.format(a, b)
        add("health", "health.availability", "Availability", "%", _availability(combined))
        add("health", "health.failures", "Failed checks", "checks",
            results["failures"] if results["samples"] else None)
        add("performance", "performance.median", "Median API latency", "ms", results["medianMs"])
        add("performance", "performance.p95", "95th percentile API latency", "ms", results["p95Ms"])
        add("performance", "performance.duration", "Median task duration", "s", results["medianSeconds"])
        add("performance", "performance.duration95", "95th percentile task duration", "s", results["p95Seconds"])
        add("performance", "performance.failures", "Task failures", "runs", results["taskFailures"])
    if "health" in sections:
        # Count a gap once even if maintenance splits its observed span.
        gaps = sum(any(start < y and (end is None or end > x) for x, y in windows)
                   for sid in services for start, end in c.execute("""
                   SELECT at,until FROM gaps WHERE service=? AND at<? AND (until IS NULL OR until>?)""",
                   (sid, b, a)))
        add("health", "health.gaps", "Collection gaps", "gaps", gaps if gaps or info["samples"] else None)

    for section, only in (("incidents", False), ("anomalies", True)):
        if section not in sections:
            continue
        totals = _incident_totals(c, services, windows, anomalies, only)
        observed = bool(info["samples"] or totals.total())
        noun = "Anomalies" if only else "Incidents"
        add(section, section+".opened", noun+" opened", "cases", totals["opened"] if observed else None)
        add(section, section+".resolved", noun+" resolved", "cases", totals["closed"] if observed else None)

    if sections.intersection({"rss", "downloads"}):
        counts, durations = _task_counts(c, managers, windows)
        known = any(counts[key] for key in ("Completed", "Failed", "Cancelled", "Aborted"))
        measured = bool(counts["ended"] or ("rss.starts" in rows and rows["rss.starts"][3] is not None))
        add("rss", "rss.completed", "RSS runs ended", "runs", counts["ended"] if measured else None)
        add("rss", "rss.failed", "Reported RSS failures", "runs", counts["Failed"] if known else None)
        observed = bool(counts["events"] or any(evidence[sid]["samples"] for sid in managers))
        for key, label in (("grabs", "Grabs"), ("imports", "Import events"), ("failed", "Failed download or import events")):
            add("downloads", "downloads."+key, label, "events", counts[key] if observed else None)
        add("downloads", "downloads.duration", "Median import command duration", "s",
            median(durations) if durations else None)

    if "scheduling" in sections:
        counts = _schedule(c, windows, managers, stamp)
        for key, label in (("expected", "Planned Managed starts"), ("completed", "Confirmed Managed completions"),
                           ("missed", "Missed Managed starts"), ("failed", "Failed Managed commands"),
                           ("unconfirmed", "Unconfirmed executions"),
                           ("drift", "Managed starts outside tolerance")):
            add("scheduling", "scheduling."+key, label, "runs", counts[key] if counts is not None else None)

    if "library" in sections:
        reads = [statistics.library_counts(c, x, y, services) for x, y in windows]
        for key, label in (("scans", "Library scans"), ("trickplay", "Scheduled Trickplay runs")):
            values = [row[key] for row in reads if row[key] is not None]
            add("library", "library."+key, label, "runs", sum(values) if values else None)

    if "annotations" in sections:
        total, info["annotationTimes"] = _annotations(c, windows, scope, strictAnnotations)
        add("annotations", "annotations.count", "Annotations", "entries", total if windows else None)
    add("coverage", "coverage.percent", "Collection coverage", "%", info["coverage"])
    return info, rows


def calculate(c, start, end, beforeStart=None, beforeEnd=None, *, services=None, sections=None,
              excludeMaintenance=False, includeAnomalies=False, stamp=None, strictAnnotations=False):
    """Use UTC seconds and half-open periods. Scope identifiers never resolve by name."""
    from . import access
    stamp = stamp if stamp is not None else store.now()
    bounds = [(start, end)]
    if beforeStart is not None or beforeEnd is not None:
        bounds.append((beforeStart, beforeEnd))
    for a, b in bounds:
        analytics.validate(a, b, stamp)
    zone = notification_rules.timezone()
    scope = set(services or ())
    selected = {sid: kind for sid, kind in c.execute("SELECT id,kind FROM services ORDER BY id")
                if not scope or sid in scope}
    if scope.difference(selected):
        raise HTTPException(404, "Service no longer available.")
    restricted = access.restricted_report_metrics(c, selected)
    sections = set(sections or SECTIONS)
    if sections.difference(SECTIONS):
        raise HTTPException(400, "Choose available report sections.")
    if not includeAnomalies:
        sections.discard("anomalies")
    sections.add("coverage")
    masks = analytics.exclusions(c, zone, selected, bounds, excludeMaintenance)
    periods = [_period(c, selected, scope, sections, period, mask, zone, includeAnomalies, stamp, strictAnnotations)
               for period, mask in zip(bounds, masks)]
    current, values = periods[0]
    baseline, prior = periods[1] if len(periods) == 2 else (None, {})

    # Live observations carry generatedAt and never participate in a historical delta.
    if "health" in sections:
        health = statistics.live_health(c, stamp, selected)
        stale = c.execute("""SELECT count(*) FROM services WHERE enabled=1
            AND id IN (SELECT value FROM json_each(?))
            AND (checked IS NULL OR checked<=? OR checked>?)""",
            (json.dumps(list(selected)), stamp-90, stamp)).fetchone()[0]
        values["health.online"] = ("health", "Online now", "services", health["online"])
        values["health.enabled"] = ("health", "Enabled now", "services", health["enabled"])
        values["health.stale"] = ("health", "Stale checks now", "services", stale)
    if "incidents" in sections:
        active = c.execute("""SELECT count(*) FROM monitored_incidents WHERE closed IS NULL
            AND service IN (SELECT value FROM json_each(?))
            AND (? OR code NOT GLOB 'Anomaly: *')
            AND id NOT IN (SELECT incident FROM anomaly_duplicates)""",
            (json.dumps(list(selected)), includeAnomalies)).fetchone()[0]
        values["incidents.open"] = ("incidents", "Still open now", "cases", active)
    kinds = set(selected.values())

    def status(key, section, info, value):
        if not info:
            return None
        required = _REQUIRED.get(key.split(".")[0])
        if required and not kinds.intersection(required):
            return "Not applicable"
        if section in restricted or key in restricted:
            return "Restricted"
        if key == "rss.overlap" and sum(kind in analytics.MANAGERS for kind in selected.values()) < 2:
            return "Not applicable"
        if key in _LIVE or key == "annotations.count":
            return "Complete" if value is not None else "No data"
        if info["status"] == "Insufficient history":
            return "Insufficient history"
        if value is None:
            return "No data"
        return "Partial" if info["partial"] else "Complete"

    metrics = []
    for key, (section, label, unit, value) in values.items():
        previous = prior[key][3] if key in prior else None
        if section in restricted or key in restricted:
            value = previous = None
        metrics.append(dict(id=key, section=section, label=label, unit=unit,
                            status=status(key, section, current, value),
                            baselineStatus=status(key, section, baseline, previous) if key not in _LIVE else None,
                            **analytics.changes(value, previous)))
    metrics.sort(key=lambda row: SECTIONS.index(row["section"]))
    return dict(schemaVersion=1, timeZone=zone.key, generatedAt=stamp,
                serviceCount=len(selected), sections=[s for s in SECTIONS if s in sections],
                current=current, baseline=baseline, metrics=metrics,
                unequalCoverage=bool(baseline and current["coverage"] != baseline["coverage"]))
