"""Read-only comparison of Jellyfin work and independent activity intervals."""
import json
import math
import os
from bisect import bisect_left, bisect_right
from zoneinfo import ZoneInfo

from . import imports, incidents, jellyfin, review, schedule, videos


class Duration:
    """Integral of a union of half-open spans. Each second counts only once."""
    def __init__(self, spans):
        self.edges, self.totals = [], []
        duration = 0
        for a, b in sorted(spans):
            if b <= a:
                continue
            if self.edges and a <= self.edges[-1]:
                if b <= self.edges[-1]:
                    continue
                duration += b - self.edges[-1]
                self.edges[-1] = b
                self.totals[-1] = duration
            else:
                self.edges.extend((a, b))
                self.totals.extend((duration, duration+b-a))
                duration += b-a

    def before(self, stamp):
        i = bisect_right(self.edges, stamp)
        if i % 2:
            return self.totals[i-1] + stamp - self.edges[i-1]
        return self.totals[i-1] if i else 0

    def within(self, a, b):
        return round(self.before(b) - self.before(a), 3)


def import_points(c, start, end, selected):
    points, limited = query(c, """SELECT 'event-'||e.rowid AS id,e.service,e.remote,s.name,s.kind,
        coalesce(l.at,e.at) AS at,e.action,l.match
        FROM events e JOIN services s ON s.id=e.service
        LEFT JOIN import_links l USING(service,remote)
        WHERE e.at>=cast(? AS INTEGER) AND e.at<=? AND coalesce(l.at,e.at) BETWEEN ? AND ? AND lower(e.action) IN (?,?,?)
        AND s.kind IN ('Radarr','Sonarr','Whisparr')""", start, end, selected, "coalesce(l.at,e.at)", (start,end,*imports.EVENTS))
    for point in points:
        point.update(review.event_reference(point["kind"], point.pop("remote")))
    return points, limited


def commands(c, start, end, selected):
    return query(c, """SELECT 'import-'||i.rowid AS id,i.service,s.name,s.kind,i.task,i.start,i.end
        FROM import_runs i JOIN services s ON s.id=i.service
        WHERE i.end>=? AND i.start<=?""", start, end, selected, "i.start")


def query(c, sql, start, end, selected, order, params=()):
    if selected:
        sql += " AND s.id IN (SELECT value FROM json_each(?))"
    args = [start, end, *params] + ([json.dumps(selected)] if selected else [])
    rows = c.execute(sql + f" ORDER BY {order} DESC LIMIT ?", (*args, schedule.LIMIT+1)).fetchall()
    return [dict(r) for r in rows[:schedule.LIMIT]], len(rows) > schedule.LIMIT


def gap_count(c, start, end, selected, rows, include_arr=False, windows=None):
    # A missing Sessions panel can also generate a service interruption.
    # Merge touching outages for one instance, never across services.
    spans = [(r["service"], r["start"], r["end"]) for r in rows if r["task"] == "PlaybackGap"]
    for sid, kind, a, b in c.execute("""SELECT g.service,s.kind,g.at,g.until
            FROM gaps g JOIN services s ON s.id=g.service WHERE g.until>? AND g.at<?""", (start,end)):
        if not selected or sid in selected or (include_arr and kind in ("Radarr","Sonarr","Whisparr")):
            spans.append((sid, a, b))
    count, previous, stop = 0, None, 0
    names = dict(c.execute("SELECT id,name FROM services")) if windows is not None else {}
    for sid, a, b in sorted(spans):
        if previous != sid or stop < a:
            count += 1
            previous, stop = sid, b
            if windows is not None and count <= schedule.LIMIT:
                windows.append(dict(service=sid, name=names[sid], start=max(a, start), end=min(b, end)))
        else:
            stop = max(stop, b)
            if windows is not None and count <= schedule.LIMIT:
                windows[-1]["end"] = min(stop, end)
    return count


def timeline(c, hours, selected, stamp, spec, *, bounds=None, current=None):
    data = schedule.timeline(c, hours, selected, stamp, bounds=bounds)
    start, rows = data["start"], data["runs"]
    through = math.nextafter(stamp, -math.inf) if bounds else stamp
    planned = schedule.windows(spec, start, stamp, ZoneInfo(data["tz"]))
    for s in c.execute("SELECT id,name,kind FROM services WHERE kind='Jellyfin'"):
        if selected and s["id"] not in selected:
            continue
        extra, limited = jellyfin.intervals(c, s["id"], start, through, schedule.LIMIT)
        data["limited"] |= limited
        for row in extra:
            if row["task"] in ("RefreshLibrary", "RefreshTrickplayImages"):
                continue  # Already present in the shared task history.
            row.pop("match", None)
            rows.append(dict(row, name=s["name"], kind=s["kind"]))
    points, limited = import_points(c, start, through, selected)
    spans, more = commands(c, start, through, selected)
    for point in points:
        point.pop("match")
        rows.append(dict(point, task="File import", start=point["at"], end=point["at"],
                         result="Event only", source="History"))
    for span in spans:
        rows.append(dict(span, result="Completed", source="API"))
    for i, (a, b) in enumerate(planned):
        rows.append(dict(id=f"window-{i}", service=0, kind="Plan", name="Backup", task="Planned window",
                         start=a, end=b, result="Planned", source="Plan"))
    if bounds:
        rows = [r for r in rows if r["end"] > start or r["start"] == start]
    data["gapWindows"] = []
    data["gaps"] = gap_count(c, start, stamp, selected, rows, windows=data["gapWindows"])
    rows.sort(key=lambda r: r["start"], reverse=True)
    data.update(runs=rows[:schedule.LIMIT], windows=spec,
                limited=data["limited"] or more or limited or len(rows)>schedule.LIMIT or data["gaps"]>schedule.LIMIT)
    for row in data["runs"]:
        if row["task"] == "RssSync" and row["id"].startswith("run-"):
            row["trigger"] = incidents.trigger(c, row)
        else:
            row.setdefault("trigger", "Planned" if row.get("source") == "Plan" else "Unknown")
    data["now"] = current if current is not None else stamp
    data["forecasts"] = (schedule.timeline_forecasts(c, selected, data["now"])
                         if 0 <= data["now"] - stamp < 90 else [])
    return data


def link_imports(rows, points):
    # Only match events during observed intervals. No arbitrary look-back
    # after a rename, a replacement at the same path or a playback gap.
    points.reverse()
    times = [p["at"] for p in points]
    keys = [p.pop("match") for p in points]
    for point in points:
        point["links"] = []
    remaining = schedule.LIMIT
    limited = False
    for row in rows:
        key = row.pop("match", None)
        row["importMatches"] = []
        if row["task"] == "PlaybackGap":
            continue
        a, b = row["start"], row["end"]
        left = bisect_left(times, a)
        # Exact tasks have an exclusive end. The final session sample is
        # itself an observation, even if it is the only one.
        right = (bisect_left if row["exact"] else bisect_right)(times, b)
        if right-left > remaining:
            limited = True
        for i in range(left, min(right, left+remaining)):
            point = points[i]
            relation = "Exact path" if key and key == keys[i] else "Time only"
            point["links"].append(dict(task=row["task"], start=a, end=b, relation=relation))
            # Only the import event can carry an *arr title reference, never this Jellyfin run.
            match = dict(at=point["at"], name=point["name"], service=point["service"], relation=relation)
            if "remote" in point:
                match["remote"] = point["remote"]
            row["importMatches"].append(match)
            remaining -= 1
    points.reverse()
    return limited


def report(c, service, hours, spec, stamp, *, bounds=None, current=None):
    s = c.execute("SELECT name,kind FROM services WHERE id=? AND kind='Jellyfin'", (service,)).fetchone()
    if not s:
        return None
    start = bounds[0] if bounds else stamp-hours*3600
    tz = os.getenv("TZ", "Europe/Helsinki")
    through = math.nextafter(stamp, -math.inf) if bounds else stamp
    rows, limited = jellyfin.intervals(c, service, start, through, schedule.LIMIT)
    if bounds:
        rows = [r for r in rows if r["end"] > start or r["start"] == start]
    points, more = import_points(c, start, through, [])
    spans, truncated = commands(c, start, through, [])
    tasks, capped = query(c, """SELECT r.task,r.start,r.end FROM runs r
        JOIN services s ON s.id=r.service WHERE r.end>=? AND r.start<=?
        AND s.kind IN ('Radarr','Sonarr','Whisparr','Jellyfin')
        AND r.task IN ('RssSync','Backup','BackupDatabase','DownloadedMoviesScan',
                       'DownloadedEpisodesScan','ManualImport')""", start, through, [], "r.start")
    periods = dict(planned=schedule.windows(spec, start, stamp, ZoneInfo(tz)),
                   observed=[], rss=[], imports=[(r["start"], r["end"]) for r in spans])
    for task in tasks:
        name = task["task"]
        label = "rss" if name == "RssSync" else "imports" if name in imports.TASKS else "observed"
        periods[label].append((task["start"], task["end"]))
    totals = {k: Duration(v) for k,v in periods.items()}
    scans = {r["start"]: r["end"] for r in rows if r["task"] == "RefreshLibrary"}
    times = sorted(scans)
    gaps = gap_count(c, start, stamp, [service], rows, include_arr=True)
    for r in rows:
        a, b = max(start, r["start"]), min(stamp, r["end"])
        r.update(s, scanEnd=scans.get(r["scanStart"]),
                 overlap={k: span.within(a,b) for k,span in totals.items()})
        if r["task"] == "Trickplay" and r["scanStart"] is None:
            i = bisect_left(times, b)
            if i and scans[times[i-1]] > a:
                r["scanEnd"] = scans[times[i-1]]
    links_limited = link_imports(rows, points)
    return dict(start=start, end=stamp, hours=hours, tz=tz, windows=spec, gaps=gaps,
                limited=limited or more or truncated or capped or links_limited, runs=rows, imports=points,
                videos=videos.report(c, service, start, current or stamp, through=through))
