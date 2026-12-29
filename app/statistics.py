"""Read-only aggregates of retained observations. Never include event references."""
from datetime import datetime
import json
import os
from zoneinfo import ZoneInfo


# Table, observation time, label and measurements. All SQL fragments are constants.
METRICS = {
    "tasks": ("runs", "end", "task", "avg(end-start) AS mean, max(end-start) AS peak"),
    "events": ("events", "at", "action", "min(at) AS first"),
    "alerts": ("monitored_incidents", "opened", "code", "count(*) FILTER(WHERE closed IS NULL) AS open, "
               "count(resolved_at) AS resolved, avg(resolved_at-opened) AS mean"),
    "transfers": ("samples", "at", "NULL",
                  "avg(down) AS down, max(down) AS peakDown, avg(up) AS up, max(up) AS peakUp"),
}


def transfer_volume(c, service, start, stamp):
    """Only add deltas with both observations inside the selected window."""
    previous = first = None
    downloaded = uploaded = resets = gaps = intervals = 0
    for row in c.execute(
        """SELECT at, downloaded, uploaded FROM transfer_counters
           WHERE service=? AND at BETWEEN ? AND ? ORDER BY at""", (service, start, stamp)
    ):
        at, down, up = row
        if previous is None:
            first = at
        else:
            last, old_down, old_up = previous
            if at - last > 90:
                gaps += 1
            # A decrease in either direction invalidates both session baselines.
            if down < old_down or up < old_up:
                resets += 1
            else:
                downloaded += down - old_down
                uploaded += up - old_up
                intervals += 1
        previous = row
    end = previous[0] if previous is not None else None
    partial = not intervals or first - start > 90 or stamp - end > 90 or resets > 0 or gaps > 0
    return dict(downloaded=downloaded if intervals else None, uploaded=uploaded if intervals else None,
                first=first, last=end, resets=resets, gaps=gaps, partial=partial)


def live_health(c, stamp, services=None):
    """Point-in-time state is independent of historical task boundaries."""
    from .capabilities import PARTIAL
    return dict(c.execute("""
        SELECT count(*) AS enabled,
            count(*) FILTER(WHERE (error IS NULL AND success BETWEEN ?1 AND ?2)
                OR (error=?3 AND checked BETWEEN ?1 AND ?2)) AS online,
            count(*) FILTER(WHERE error=?3 AND checked BETWEEN ?1 AND ?2) AS partial
        FROM services WHERE enabled=1 AND (?4 IS NULL OR id IN (SELECT value FROM json_each(?4)))""",
        (stamp-89, stamp, PARTIAL, json.dumps(list(services)) if services is not None else None)).fetchone())


def library_counts(c, start, end, services=None):
    from .capabilities import PARTIAL
    scope = json.dumps(list(services)) if services is not None else None
    counts = dict(c.execute("""
        SELECT count(*) FILTER(WHERE r.task='RefreshLibrary') AS scans,
               count(*) FILTER(WHERE r.task='RefreshTrickplayImages') AS trickplay
        FROM runs r JOIN services s ON s.id=r.service
        WHERE s.kind='Jellyfin' AND r.end>=?1 AND r.end<?2
        AND (?3 IS NULL OR s.id IN (SELECT value FROM json_each(?3)))""", (start, end, scope)).fetchone())
    # A missing task cannot establish a measured zero. A current snapshot
    # at the cutoff can confirm support, but is never counted as a run.
    available = {r[0] for r in c.execute("""SELECT json_extract(t.value,'$.key')
        FROM services s, json_each(s.snapshot,'$.tasks') t
        WHERE s.kind='Jellyfin' AND s.checked BETWEEN ?1 AND ?2
        AND (s.error IS NULL OR s.error=?3)
        AND (?4 IS NULL OR s.id IN (SELECT value FROM json_each(?4)))""",
        (start, end, PARTIAL, scope))}
    for field, task in (("scans", "RefreshLibrary"), ("trickplay", "RefreshTrickplayImages")):
        if not counts[field] and task not in available:
            counts[field] = None
    return counts


def incident_counts(c, start, end, services=None, *, include_anomalies=True, only_anomalies=False):
    """Resolve grouped interruptions once, excluding administrative closures."""
    scope = json.dumps(list(services)) if services is not None else None
    return dict(c.execute("""
        SELECT count(*) FILTER(WHERE i.opened>=?1 AND i.opened<?2) AS opened,
               count(*) FILTER(WHERE i.resolved_at>=?1 AND i.resolved_at<?2
                                AND coalesce(d.split,0)=0) AS closed
        FROM monitored_incidents i LEFT JOIN incident_details d ON d.incident=i.id
        WHERE (?3 IS NULL OR i.service IN (SELECT value FROM json_each(?3)))
          AND (?4 OR i.code NOT GLOB 'Anomaly: *')
          AND (NOT ?5 OR i.code GLOB 'Anomaly: *')
          AND i.id NOT IN (SELECT incident FROM anomaly_duplicates)""",
        (start, end, scope, include_anomalies, only_anomalies)).fetchone())


def overview(c, panels, stamp):
    """Only compute optional 24-hour summaries while Overview is visible."""
    from . import analytics
    result = {}
    start = stamp - 86400
    if "volume" in panels:
        clients = c.execute(
            """SELECT id FROM services WHERE kind='qBittorrent' AND
               (enabled=1 OR EXISTS(SELECT 1 FROM samples WHERE service=id AND at>=? AND at<?))""",
            (start, stamp),
        )
        volumes = [transfer_volume(c, row[0], start, stamp-1) for row in clients]
        measured = [v for v in volumes if v["downloaded"] is not None]
        result["volume"] = dict(
            downloaded=sum(v["downloaded"] for v in measured) if measured else None,
            uploaded=sum(v["uploaded"] for v in measured) if measured else None,
            partial=any(v["partial"] for v in volumes),
        )
    if "tasks" in panels:
        result["tasks"] = dict(c.execute(
            "SELECT count(*) AS n, avg(end-start) AS mean, max(end-start) AS peak FROM runs WHERE end>=? AND end<?",
            (start, stamp),
        ).fetchone())
    if "events" in panels:
        result["events"] = dict(c.execute(
            "SELECT count(*) AS n, count(DISTINCT action) AS types, max(at) AS latest FROM events WHERE at>=? AND at<?",
            (start, stamp),
        ).fetchone())
    if "health" in panels:
        result["health"] = live_health(c, stamp)
    if "search" in panels:
        queries, failed, known = c.execute("""SELECT count(*), count(*) FILTER(WHERE success=0), count(success)
            FROM prowlarr_queries WHERE at>=? AND at<?""", (start, stamp)).fetchone()
        if not queries:
            observed = c.execute("""SELECT 1 FROM coverage_minutes m JOIN services s ON s.id=m.service
                WHERE s.kind='Prowlarr' AND m.sampled>=? AND m.sampled<? AND m.failed=0
                AND m.unknown_page=0 AND m.history_boundary=0 LIMIT 1""", (start, stamp)).fetchone()
            if not observed:
                queries = failed = None
        elif not known:
            failed = None
        intervals, timeouts = c.execute("""SELECT count(*), sum(amount) FROM byparr_intervals
            WHERE start>=? AND at<?""", (start, stamp)).fetchone()
        result["search"] = dict(queries=queries, failed=failed, intervals=intervals, timeouts=timeouts)
    if "library" in panels:
        result["library"] = library_counts(c, start, stamp)
    if "incidents" in panels:
        result["incidents"] = incident_counts(c, start, stamp)
    if "coverage" in panels:
        enabled = c.execute("SELECT id FROM services WHERE enabled=1")
        seconds = [analytics.coverage(c, sid, [(start, stamp)])[1] for sid, in enabled]
        result["coverage"] = dict(sampled=round(sum(seconds)/60, 3), expected=len(seconds)*1440)
    if "daily" in panels:
        # Match local clock times rather than subtracting 24 hours over DST.
        pair = analytics.ranges(c, stamp, "today")
        daily = dict(partial=False)
        services = [r[0] for r in c.execute("""SELECT id FROM services
            WHERE enabled=1 AND kind IN ('Radarr','Sonarr','Whisparr','Jellyfin')""")]
        for label, key in (("today", "current"), ("yesterday", "baseline")):
            a, b = pair[key]["start"], pair[key]["end"]
            n = c.execute("""SELECT count(*) FROM runs WHERE end>=? AND end<?
                AND service IN (SELECT id FROM services WHERE enabled=1
                    AND kind IN ('Radarr','Sonarr','Whisparr','Jellyfin'))""", (a, b)).fetchone()[0]
            coverage = [analytics.coverage(c, sid, [(a,b)]) for sid in services]
            daily[label] = n if n or any(samples for samples, _, _ in coverage) else None
            daily["partial"] |= (not coverage or a==b or
                                 any(seconds < b-a or failures for _, seconds, failures in coverage))
        result["daily"] = daily
    return result


def hour_windows(start, end):
    """Map local heatmap labels to actual [start, end) UTC seconds within the snapshot."""
    zone = ZoneInfo(os.getenv("TZ", "Europe/Helsinki"))
    windows = {}
    cursor = start
    while cursor < end:
        local = datetime.fromtimestamp(cursor, zone)
        key = local.isoformat(timespec="hours")[:13]
        # A local hour may be skipped, repeated or only partially visible.
        stop = min(end, cursor + 3600 - local.minute * 60 - local.second)
        if datetime.fromtimestamp(stop - 1, zone).hour != local.hour:
            # Some zones change their offset by a fraction of an hour.
            lo, hi = cursor, stop
            while hi - lo > 1:
                mid = (lo + hi) // 2
                if datetime.fromtimestamp(mid, zone).hour == local.hour:
                    lo = mid
                else:
                    hi = mid
            stop = hi
        windows.setdefault(key, [cursor, stop])[1] = stop
        cursor = stop
    return windows


def report(c, metric, hours, service, stamp, alert=None, *, exclusive=False):
    table, field, label, values = METRICS[metric]
    start = stamp - (round(hours * 3600) if exclusive else hours * 3600)
    tz = ZoneInfo(os.getenv("TZ", "Europe/Helsinki"))
    # Fold both occurrences of a repeated local hour together. Keep missing hours empty.
    def local_hour(t):
        return datetime.fromtimestamp(t, tz).isoformat(timespec="hours")[:13]

    c.create_function("local_hour", 1, local_hour)
    where = f"{field} >= ? AND {field} {'<' if exclusive else '<='} ?"
    args = [start, stamp]
    if service is not None:
        where += " AND service = ?"
        args.append(service)
    options = []
    if metric == "alerts":
        options = [r[0] for r in c.execute(
            f"SELECT DISTINCT code FROM monitored_incidents WHERE {where} ORDER BY code COLLATE NOCASE", args
        )]
        if alert is not None:
            where += " AND code = ?"
            args.append(alert)
    summary = f"""SELECT service, s.name, {label} AS label, count(*) AS n,
                         max({field}) AS latest, {values}
                    FROM {table} JOIN services s ON s.id=service WHERE {where}
                   GROUP BY service, label ORDER BY n DESC, s.name, label"""
    hourly = "avg(down) AS down, avg(up) AS up" if metric == "transfers" else "count(*) AS n"
    heat = f"""SELECT local_hour({field}) AS slot, {hourly} FROM {table}
                WHERE {where} GROUP BY slot ORDER BY slot"""
    rows = [dict(r) for r in c.execute(summary, args)]
    if metric == "transfers":
        for r in rows:
            r["volume"] = transfer_volume(c, r["service"], start, stamp - int(exclusive))
    return dict(metric=metric, hours=hours, service=service, alertTypes=options, start=local_hour(start),
                end=local_hour(stamp - int(exclusive)), tz=tz.key, rows=rows,
                heat={r["slot"]: dict(r) for r in c.execute(heat, args)})
