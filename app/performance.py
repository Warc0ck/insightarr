"""Per-instance observations, UTC rollups and half-open performance windows.

Aggregate counts and millisecond histograms. Combining percentiles directly
would give a lightly sampled hour the same weight as a busy one.
"""
from collections import Counter
import json
from math import ceil

from . import journey

HOUR = 3600
DAY = 86400
SCHEMA = """
CREATE TABLE IF NOT EXISTS performance_checks(
 service INTEGER NOT NULL REFERENCES services ON DELETE CASCADE,
 at INTEGER NOT NULL, status INTEGER NOT NULL, latency_ms INTEGER,
 disconnected INTEGER NOT NULL, workload INTEGER,
 requests INTEGER, succeeded INTEGER, timeouts INTEGER, created REAL, task_available INTEGER);
CREATE INDEX IF NOT EXISTS performance_at ON performance_checks(service,at);
CREATE TABLE IF NOT EXISTS download_progress(
 service INTEGER NOT NULL REFERENCES services ON DELETE CASCADE,
 minute INTEGER NOT NULL, token BLOB NOT NULL, at INTEGER NOT NULL,
 added INTEGER, progress REAL NOT NULL, size INTEGER, completed INTEGER, rate INTEGER,
 PRIMARY KEY(service,minute,token)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS performance_summary(
 service INTEGER NOT NULL REFERENCES services ON DELETE CASCADE,
 period INTEGER NOT NULL, start INTEGER NOT NULL, stats TEXT NOT NULL,
 PRIMARY KEY(service,period,start)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS performance_dirty(
 service INTEGER NOT NULL REFERENCES services ON DELETE CASCADE,
 start INTEGER NOT NULL, checks INTEGER NOT NULL, PRIMARY KEY(service,start)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS performance_runs ON runs(service,end);
CREATE INDEX IF NOT EXISTS samples_at ON samples(at);
CREATE INDEX IF NOT EXISTS coverage_at ON coverage_minutes(minute);
CREATE TRIGGER IF NOT EXISTS performance_check AFTER INSERT ON performance_checks
 BEGIN
   INSERT INTO performance_dirty VALUES(NEW.service,NEW.at/3600*3600,1)
   ON CONFLICT(service,start) DO UPDATE SET checks=1 WHERE checks=0;
 END;
CREATE TRIGGER IF NOT EXISTS performance_run AFTER INSERT ON runs WHEN NEW.end IS NOT NULL
 BEGIN
   INSERT INTO performance_dirty VALUES(NEW.service,CAST(NEW.end/3600 AS INTEGER)*3600,0)
   ON CONFLICT(service,start) DO NOTHING;
 END;
CREATE TRIGGER IF NOT EXISTS performance_correction AFTER UPDATE OF end,result ON runs
 WHEN OLD.end IS NOT NEW.end OR OLD.result IS NOT NEW.result
 BEGIN
   INSERT INTO performance_dirty VALUES(OLD.service,CAST(OLD.end/3600 AS INTEGER)*3600,0)
   ON CONFLICT(service,start) DO NOTHING;
   INSERT INTO performance_dirty VALUES(NEW.service,CAST(NEW.end/3600 AS INTEGER)*3600,0)
   ON CONFLICT(service,start) DO NOTHING;
 END;
"""


def install(c):
    # Existing task spans are evidence. Prior poll timing, latency and download
    # progress cannot be inferred from the last snapshot or from task records.
    if not c.execute("SELECT 1 FROM settings WHERE k='performance_installed'").fetchone():
        c.execute("""INSERT OR IGNORE INTO performance_dirty
                     SELECT DISTINCT service,CAST(end/3600 AS INTEGER)*3600,0
                     FROM runs WHERE end IS NOT NULL AND service IS NOT NULL""")
        c.execute("INSERT INTO settings VALUES('performance_installed','1')")


def _number(value):
    return value if type(value) is int and 0 <= value < 2**63 else None


def _downloads(c, sid, data, stamp):
    # Keep one point per minute and active transfer. Aliases of a hybrid
    # torrent refer to the same item. Neither raw IDs nor names are copied.
    seen = set()
    for ref, row in sorted(data.get("torrents", {}).items(), key=lambda item: len(item[0])):
        key = journey.download_key(ref)
        item = row.get("_item", key)
        value = row.get("progress")
        if (not key or item in seen or journey._transfer_stage(row) != "Downloading"
                or type(value) not in (int, float) or not 0 <= value <= 1):
            continue
        seen.add(item)
        c.execute("""INSERT OR IGNORE INTO download_progress VALUES(?,?,?,?,?,?,?,?,?)""",
                  (sid, stamp//60*60, bytes.fromhex(key), stamp, _number(row.get("added")),
                   value, _number(row.get("_size")), _number(row.get("bytesDone")),
                   _number(row.get("speed"))))


def observe(c, service, data, stamp, failure):
    """Call only for current enabled revisions. Poll results are not time-weighted."""
    sid = service["id"]
    latency = data.pop("_latencyMs", None)
    status = -1 if failure else 0 if data.get("partial") else 1
    # Only a recent observed transition establishes a disconnect. An initial
    # failed check or a failed check after a collection gap is still a failure.
    disconnected = bool(failure and service["checked"] is not None
                        and 0 <= stamp-service["checked"] < 90 and not service["error"])
    metrics = data.get("byparr", {})
    codes = metrics.get("requests", {})
    # A missing exporter series or an inconsistent histogram leaves the
    # denominator unknown. Store counters with the restart marker for 0.5.1.
    complete = "successRate" in metrics or ("200" in codes and "408" in codes and not any(codes.values()))
    load = metrics.get("queue") if service["kind"] == "Byparr" else data.get("total", data.get("active"))
    created = data.get("_created408")
    values = (None,) * 6 if failure else (
        _number(latency), _number(load), _number(sum(codes.values())) if complete else None,
        _number(codes.get("200")), _number(codes.get("408")),
        created if type(created) in (float, int) and 0 <= created < 2**53 else None)
    task_key = "RefreshTrickplayImages" if service["kind"] == "Jellyfin" else "RssSync"
    available = status == 1 and any(t.get("key") == task_key for t in data.get("tasks", []))
    c.execute("INSERT INTO performance_checks VALUES(?,?,?,?,?,?,?,?,?,?,?)",
              (sid, stamp, status, values[0], int(disconnected), *values[1:], int(available)))
    if not failure and service["kind"] == "qBittorrent":
        _downloads(c, sid, data, stamp)


def _percentiles(histogram, divisor=1):
    count = sum(histogram.values())
    if not count:
        return None, None
    values = sorted(histogram.items())

    def at(rank):
        for value, n in values:
            rank -= n
            if rank <= 0:
                return value / divisor

    return (at((count+1)//2)+at((count+2)//2))/2, at(ceil(count*.95))


class Summary:
    def __init__(self, encoded=None):
        counts, latency, tasks = json.loads(encoded) if encoded else ({}, [], [])
        self.counts = Counter(counts)
        self.latency = Counter(dict(latency))
        self.tasks = Counter(dict(tasks))

    def encode(self):
        return json.dumps([self.counts, list(self.latency.items()), list(self.tasks.items())],
                          separators=(",", ":"))

    def merge(self, other, remove=False):
        for target, source in ((self.counts, other.counts), (self.latency, other.latency),
                               (self.tasks, other.tasks)):
            if remove:
                target -= source
            else:
                target.update(source)

    def format(self, start, end):
        n = self.counts
        definitive = n["successes"] + n["failures"]
        median, p95 = _percentiles(self.latency)
        d50, d95 = _percentiles(self.tasks, 1000)
        return dict(start=start, end=end, samples=definitive+n["partial"], successes=n["successes"],
                    failures=n["failures"], partial=n["partial"], disconnects=n["disconnects"],
                    minutes=n["minutes"], totalMinutes=ceil(end/60)-start//60,
                    availability=round(100*n["successes"]/definitive, 2) if definitive else None,
                    latencySamples=sum(self.latency.values()), medianMs=median, p95Ms=p95,
                    taskRuns=sum(self.tasks.values()), taskFailures=n["taskFailures"] if n["taskOutcomes"] else None,
                    medianSeconds=d50, p95Seconds=d95, downloads=n["downloads"])


def _detail(c, sid, start, end, prior=None):
    """Rebuild only task values on late runs, even after poll detail expired."""
    data = prior or Summary()
    if not prior:
        minute = None
        for at, status, latency, broken in c.execute(
                """SELECT at,status,latency_ms,disconnected FROM performance_checks
                   WHERE service=? AND at>=? AND at<? ORDER BY at""", (sid, start, end)):
            data.counts["failures" if status < 0 else "successes" if status else "partial"] += 1
            data.counts["disconnects"] += broken
            if latency is not None:
                data.latency[latency] += 1
            if at//60 != minute:
                minute = at//60
                data.counts["minutes"] += 1
        data.counts["downloads"] = c.execute(
            """SELECT count(*) FROM download_progress WHERE service=? AND minute>=? AND minute<?
               AND at>=? AND at<?""", (sid, start//60*60, end, start, end)).fetchone()[0]
    data.tasks.clear()
    data.counts["taskFailures"] = data.counts["taskOutcomes"] = 0
    for duration, result in c.execute(
            """SELECT end-start,result FROM runs WHERE service=? AND end>=? AND end<?
               AND start<=end""", (sid, start, end)):
        data.tasks[round(duration*1000)] += 1
        data.counts["taskFailures"] += result == "Failed"
        data.counts["taskOutcomes"] += result in ("Completed", "Failed", "Cancelled", "Aborted")
    return data


def _read(c, sid, period, start):
    row = c.execute("""SELECT stats FROM performance_summary
                       WHERE service=? AND period=? AND start=?""", (sid, period, start)).fetchone()
    return row[0] if row else None


def _write(c, sid, period, start, data):
    c.execute("INSERT OR REPLACE INTO performance_summary VALUES(?,?,?,?)",
              (sid, period, start, data.encode()))


def maintain(c, stamp):
    """Finalize completed UTC hours before pruning. No synthetic empty polls."""
    dirty = c.execute("""SELECT service,start,checks FROM performance_dirty
                         WHERE start<? ORDER BY service,start""", (stamp//HOUR*HOUR,)).fetchall()
    for sid, start, checks in dirty:
        previous = _read(c, sid, HOUR, start)
        hour = _detail(c, sid, start, start+HOUR,
                       Summary(previous) if previous and not checks else None)
        day_start = start//DAY*DAY
        day = Summary(_read(c, sid, DAY, day_start))
        if previous:
            day.merge(Summary(previous), remove=True)
        day.merge(hour)
        _write(c, sid, HOUR, start, hour)
        _write(c, sid, DAY, day_start, day)
        c.execute("DELETE FROM performance_dirty WHERE service=? AND start=?", (sid, start))
    for sid, in c.execute("SELECT id FROM services"):
        c.execute("DELETE FROM performance_checks WHERE service=? AND at<?", (sid, stamp-31*DAY))
        c.execute("DELETE FROM download_progress WHERE service=? AND minute<? AND at<?",
                  (sid, stamp-31*DAY, stamp-31*DAY))
        for period, keep in ((HOUR, 90), (DAY, 365)):
            c.execute("DELETE FROM performance_summary WHERE service=? AND period=? AND start<=?",
                      (sid, period, stamp-keep*DAY-period))
    c.execute("INSERT OR REPLACE INTO settings VALUES('performance_maintenance',?)", (str(stamp),))


def _parts(c, sid, start, end):
    """Prefer whole summaries, reading uncovered boundaries from detail only."""
    dirty = dict(c.execute("SELECT start,checks FROM performance_dirty WHERE service=? AND start>=? AND start<?",
                           (sid, start//DAY*DAY, end)))
    days = {t//DAY*DAY for t in dirty}
    cursor = start
    for at, period, stats in c.execute(
            """SELECT start,period,stats FROM performance_summary
               WHERE service=? AND period IN (?,?) AND start>=? AND start<? AND start+period<=?
               ORDER BY start,period DESC""", (sid, HOUR, DAY, start, end, end)):
        if at < cursor or (period == DAY and at in days):
            continue
        if at > cursor:
            yield 0, _detail(c, sid, cursor, at)
        if at in dirty:
            yield HOUR, _detail(c, sid, at, at+HOUR, None if dirty[at] else Summary(stats))
        else:
            yield period, Summary(stats)
        cursor = at+period
    if cursor < end:
        yield 0, _detail(c, sid, cursor, end)


def performance(c, start, end, zone):
    """Return no more than 48 trend points per instance, including empty bins."""
    if start >= end:
        raise ValueError("Choose a non-empty time range.")
    width = next((seconds for seconds in (60, 300, 900, 1800, HOUR, 2*HOUR, 4*HOUR,
                                          8*HOUR, 12*HOUR, DAY, 2*DAY, 7*DAY, 14*DAY)
                  if ceil(end/seconds)-start//seconds <= 48), ceil((end-start)/DAY/47)*DAY)
    if end-start >= DAY:
        width = max(width, HOUR)
    # Never split an archived hour/day to invent finer-grained measurements.
    # A boundary fragment with neither detail nor a whole bucket is missing.
    latest = c.execute("SELECT v FROM settings WHERE k='performance_maintenance'").fetchone()
    if latest and start < int(latest[0])-31*DAY:
        width = max(width, DAY if start < int(latest[0])-90*DAY else HOUR)
    rows = []
    resolution = 0
    for sid, name, kind, enabled in c.execute("SELECT id,name,kind,enabled FROM services ORDER BY name"):
        total = Summary()
        trend = []
        for point in range(start//width*width, end, width):
            left, right = max(start, point), min(end, point+width)
            group = Summary()
            for period, part in _parts(c, sid, left, right):
                resolution = max(resolution, period)
                group.merge(part)
            total.merge(group)
            trend.append(group.format(left, right))
        rows.append(dict(service=sid, name=name, kind=kind, enabled=bool(enabled),
                         trend=trend, **total.format(start, end)))
    return dict(start=start, end=end, rows=rows, tz=getattr(zone, "key", str(zone)),
                resolution={0: "detail", HOUR: "hour", DAY: "day"}[resolution])
