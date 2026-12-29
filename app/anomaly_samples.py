"""Derive privacy-safe measurements from the existing observation store."""
from collections import defaultdict
from itertools import groupby
from statistics import median
from typing import NamedTuple

PERIOD = 300
DAY = 86400
REQUESTS = 10
IMPORTS = ("DownloadedMoviesScan", "DownloadedEpisodesScan", "ManualImport")
JELLY = ("RefreshLibrary", "RefreshTrickplayImages")
MANAGERS = ("Sonarr", "Radarr", "Whisparr")
SEARCH = {"Unknown": "", "RSS": "RSS", "Manual": "Manual"}
QUERY_METRICS = tuple(metric+suffix for suffix in SEARCH.values() for metric in ("search", "searchSuccess"))


class Sample(NamedTuple):
    at: float
    value: float | None
    load: float | None = None
    size: float | None = None
    count: int | None = None


def continuous(kind):
    return ("api",) + {"Prowlarr": QUERY_METRICS, "Byparr": ("byparrSuccess",),
                       "qBittorrent": ("progress",)}.get(kind, ())


def tasks(kind):
    if kind == "Jellyfin":
        return JELLY
    if kind in MANAGERS:
        return ("RssSync", *IMPORTS)
    return ()


SCHEMA = """
CREATE TABLE IF NOT EXISTS anomaly_windows(
 service INTEGER REFERENCES services ON DELETE CASCADE, metric TEXT,
 at INTEGER, value REAL NOT NULL, load REAL, size REAL, count INTEGER,
 PRIMARY KEY(service,metric,at)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS anomaly_new(
 service INTEGER REFERENCES services ON DELETE CASCADE, metric TEXT,
 start REAL, end REAL NOT NULL, PRIMARY KEY(service,metric,start)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS anomaly_import ON journey_commands(service,kind,start);
CREATE INDEX IF NOT EXISTS anomaly_size ON download_progress(token,at);
"""
# One insert per task identity. A repeated snapshot or corrected end time
# changes only the underlying history. No Python function is needed on rollback.
for _table, _keys in (("import_runs", IMPORTS), ("runs", ("RssSync", *JELLY))):
    SCHEMA += f"""
CREATE TRIGGER IF NOT EXISTS anomaly_{_table} AFTER INSERT ON {_table}
 WHEN NEW.end IS NOT NULL AND NEW.end>=NEW.start AND NEW.task IN {_keys}
 BEGIN
   INSERT OR IGNORE INTO anomaly_new VALUES(NEW.service,NEW.task,NEW.start,NEW.end);
 END;
"""


def _download(c, sid, at):
    groups = defaultdict(list)
    for token, added, size, stamp, fraction in c.execute("""
            SELECT token,added,size,at,progress FROM download_progress
            WHERE service=? AND minute>=? AND minute<? ORDER BY minute""", (sid, at, at+PERIOD)):
        groups[token, added, size].append((stamp, fraction))
    rates, sizes = [], []
    for (_, _, size), readings in groups.items():
        # Require the same active transfer in all five minutes. A disappearing
        # download, a reset or a gap is never a measured stall.
        if len(readings) != 5 or any(not 0 < b-a < 90 or y < x
                                    for (a,x),(b,y) in zip(readings, readings[1:])):
            continue
        first, last = readings[0], readings[-1]
        rates.append(6000*(last[1]-first[1])/(last[0]-first[0]))
        if size:
            sizes.append(size)
    return Sample(at, median(rates) if rates else None, len(rates),
                  median(sizes) if sizes and len(sizes) == len(rates) else None, len(rates))


def _search(c, sid, at):
    # A truncated page matters only where it can hide this interval.
    if c.execute("""SELECT 1 FROM coverage_minutes WHERE service=? AND minute>=? AND minute<?
                    AND (history_boundary>=? OR unknown_page>0 OR failed>0) LIMIT 1""",
                 (sid, at, at+PERIOD, at)).fetchone():
        return {}
    elapsed = defaultdict(list)
    known, passed = defaultdict(int), defaultdict(int)
    for kind, ms, ok in c.execute("""SELECT kind,elapsed,success FROM prowlarr_queries
                                    WHERE service=? AND at>=? AND at<?""", (sid, at, at+PERIOD)):
        if ms is not None:
            elapsed[kind].append(ms)
        if ok is not None:
            known[kind] += 1
            passed[kind] += ok
    result = {}
    for kind, suffix in SEARCH.items():
        n = len(elapsed[kind])
        latency = median(elapsed[kind]) if n >= REQUESTS else None
        result["search"+suffix] = Sample(at, latency, n, count=n)
        total = known[kind]
        rate = 100*passed[kind]/total if total >= REQUESTS else None
        result["searchSuccess"+suffix] = Sample(at, rate, total, count=total)
    return result


def _byparr(checks, at):
    # Only use deltas inside the same window and exporter lifetime. Validate
    # every consecutive pair, including the residual non-200/non-408 series.
    previous = None
    requests = succeeded = 0
    for row in checks:
        total, good, timeout, created = row[4:]
        if None in (total, good, timeout) or total < good + timeout:
            return Sample(at, None)
        current = (good, timeout, total-good-timeout, created)
        if previous is not None:
            if current[3] != previous[3] or any(a < b for a,b in zip(current[:3], previous[:3])):
                return Sample(at, None)
            requests += total - sum(previous[:3])
            succeeded += good - previous[0]
        previous = current
    return Sample(at, 100*succeeded/requests if requests >= REQUESTS else None,
                  requests, count=requests)


def _window(c, sid, kind, at, checks):
    if (len({r[0]//60 for r in checks}) != 5 or any(r[1] != 1 for r in checks)
            or any(b[0]-a[0] >= 90 for a,b in zip(checks, checks[1:]))):
        return {}
    values = {}
    if all(r[2] is not None for r in checks):
        loads = [r[3] for r in checks if r[3] is not None]
        values["api"] = Sample(at, median(r[2] for r in checks),
                               median(loads) if loads else None, count=len(checks))
    if kind == "Prowlarr":
        values.update(_search(c, sid, at))
    elif kind == "Byparr":
        values["byparrSuccess"] = _byparr(checks, at)
    elif kind == "qBittorrent":
        values["progress"] = _download(c, sid, at)
    return values


def windows(c, sid, kind, start, end):
    """Stream complete UTC windows once, including retained pre-upgrade data."""
    checks = c.execute("""SELECT at,status,latency_ms,workload,requests,succeeded,timeouts,created
                          FROM performance_checks WHERE service=? AND at>=? AND at<? ORDER BY at""",
                       (sid, start, end))
    latest = {}
    for at, rows in groupby(checks, key=lambda row: row[0]//PERIOD*PERIOD):
        values = _window(c, sid, kind, at, list(rows))
        c.executemany("INSERT OR REPLACE INTO anomaly_windows VALUES(?,?,?,?,?,?,?)",
                      ((sid, key, *sample) for key,sample in values.items() if sample.value is not None))
        if at == end-PERIOD:
            latest = values
    return latest


def _size(c, sid, start):
    # Require one exact command and one unambiguous client identity. Timestamps
    # alone cannot associate a media file with a command.
    matches = c.execute("""SELECT token FROM journey_commands
                           WHERE service=? AND kind='Import' AND start=? LIMIT 2""",
                        (sid, start)).fetchall()
    if len(matches) != 1 or not matches[0][0] or len(matches[0][0]) != 64:
        return None
    try:
        token = bytes.fromhex(matches[0][0])
    except ValueError:
        return None
    rows = c.execute("""SELECT DISTINCT service,added,size FROM download_progress
                        WHERE token=? AND at>=? AND at<=? LIMIT 2""",
                     (token, start-31*DAY, start)).fetchall()
    if len(rows) == 1:
        return rows[0][2]


def run(c, sid, key, start, end):
    row = c.execute("""SELECT workload FROM performance_checks WHERE service=?
                       AND at<=? AND at>? AND status=1 ORDER BY at DESC LIMIT 1""",
                    (sid, start, start-90)).fetchone()
    return Sample(start, end-start, row[0] if row else None, _size(c,sid,start) if key in IMPORTS else None)


def recent(c, sid, key, stamp):
    table = "import_runs" if key in IMPORTS else "runs"
    return c.execute(f"""SELECT start,end FROM {table} WHERE service=? AND task=?
                         AND start>=? AND end>=start AND end<=? ORDER BY start DESC LIMIT 1""",
                     (sid, key, stamp-30*DAY, stamp)).fetchone()


def history(c, sid, key, start, stop):
    if key in (*IMPORTS, "RssSync", *JELLY):
        table = "import_runs" if key in IMPORTS else "runs"
        for a,b in c.execute(f"""SELECT start,end FROM {table} WHERE service=? AND task=?
                                 AND start>=? AND start<? AND end>=start AND end<=?""",
                             (sid, key, start, stop, stop)):
            yield run(c, sid, key, a, b)
    else:
        for row in c.execute("""SELECT at,value,load,size,count FROM anomaly_windows
                                WHERE service=? AND metric=? AND at>=? AND at<?""",
                             (sid, key, start, stop)):
            yield Sample(*row)
