"""Jellyfin observations. Keep only times, counters, enums and private join keys."""
import asyncio
import datetime as dt
import hmac
import json
import os
from pathlib import Path
import re
import stat

SCHEMA = """
CREATE TABLE IF NOT EXISTS import_links(
 service INTEGER NOT NULL, remote TEXT NOT NULL, match TEXT, at REAL NOT NULL,
 PRIMARY KEY(service,remote),
 FOREIGN KEY(service,remote) REFERENCES events(service,remote) ON DELETE CASCADE
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS jelly_watch(
 service INTEGER PRIMARY KEY REFERENCES services ON DELETE CASCADE,
 checked INTEGER NOT NULL, gap INTEGER, revision TEXT, active TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS jelly_play(
 id INTEGER PRIMARY KEY, service INTEGER NOT NULL REFERENCES services ON DELETE CASCADE,
 task TEXT NOT NULL, start INTEGER NOT NULL, end INTEGER NOT NULL, count INTEGER, match TEXT);
CREATE INDEX IF NOT EXISTS play_period ON jelly_play(service,end);
CREATE TABLE IF NOT EXISTS jelly_jobs(
 id INTEGER PRIMARY KEY, service INTEGER NOT NULL REFERENCES services ON DELETE CASCADE,
 start REAL NOT NULL, end REAL NOT NULL, source TEXT NOT NULL, fingerprint TEXT NOT NULL,
 result TEXT NOT NULL, trigger TEXT NOT NULL, scanStart REAL,
 processed INTEGER, skipped INTEGER, bytes INTEGER, sized INTEGER,
 decode TEXT NOT NULL, encode TEXT NOT NULL, match TEXT,
 UNIQUE(service,source,start,end,fingerprint));
CREATE INDEX IF NOT EXISTS jobs_period ON jelly_jobs(service,end);
"""

UNKNOWN = "Unknown"
RETENTION = 90 * 86400
LOG_ROOT = Path("/evidence")
LOG_LIMIT = 1024 * 1024
LOG_ENV = "INSIGHTARR_JELLYFIN_LOG_"


def join_key():
    from . import store
    return (store.ROOT / "secret.key").read_bytes()


def digest(label, value, key=None):
    # Domain separate from Fernet and from other joins. Never expose the result
    # to the client. A path match does not establish file identity or causality.
    return hmac.digest(key or join_key(), (label + "\0" + value).encode(), "sha256").hex()


def path_key(path, key=None):
    if (isinstance(path, str) and 1 < len(path) <= 4096
            and re.match(r"^(?:/|[A-Za-z]:[\\/]|\\\\)", path)
            and not re.search(r"[\x00-\x1f\ud800-\udfff]", path)):
        return digest("path", path, key)
    return None


def playback(sessions):
    """Distinguish a pause from an idle player and from a missing response."""
    groups = {}
    counts = dict(Playback=0, Transcode=0, Paused=0)
    for session in sessions:
        item = session.get("NowPlayingItem")
        if not item:
            continue
        paused = (session.get("PlayState") or {}).get("IsPaused", False)
        transcode = session.get("TranscodingInfo")
        if (not isinstance(item, dict) or type(paused) is not bool
                or (transcode is not None and not isinstance(transcode, dict))):
            raise ValueError
        link = path_key(item.get("Path"))
        for task in (["Paused"] if paused else ["Playback", "Transcode"] if transcode else ["Playback"]):
            counts[task] += 1
            groups.setdefault((task, link), []).append(json.dumps([session.get("Id"), item.get("Id")]))
    # Only the current set of players is needed for continuity. A player or
    # item change splits the sampled interval even if the total is unchanged.
    observations = []
    for (task, link), players in groups.items():
        key = digest("sample", json.dumps([task, link, sorted(players)]))
        observations.append((key, task, len(players), link))
    return dict(playing=counts["Playback"], transcoding=counts["Transcode"],
                paused=counts["Paused"], _play=observations)


def observe(c, service, data, stamp, failure):
    from . import videos
    videos.observe(c, service, data, stamp, failure)
    sid = service["id"]
    samples = data.pop("_play", None)
    jobs = data.pop("_jobs", [])
    previous = c.execute("SELECT * FROM jelly_watch WHERE service=?", (sid,)).fetchone()
    last = previous["checked"] if previous else stamp
    if previous and stamp < last:
        return
    gap = previous["gap"] if previous else None
    if previous and (stamp - last > 30 or service["revision"] != previous["revision"]):
        gap = last if gap is None else gap
    active = {}
    if failure or samples is None:
        gap = last if gap is None else gap
    else:
        if gap is not None:
            c.execute("""INSERT INTO jelly_play(service,task,start,end)
                         VALUES(?,'PlaybackGap',?,?)""", (sid, gap, stamp))
        continuing = json.loads(previous["active"]) if previous and gap is None else {}
        gap = None
        for key, task, count, link in samples:
            if key in continuing and c.execute("""UPDATE jelly_play SET end=?
                    WHERE service=? AND id=? AND end=?""", (stamp, sid, continuing[key], last)).rowcount:
                active[key] = continuing[key]
            else:
                active[key] = c.execute("""INSERT INTO jelly_play(service,task,start,end,count,match)
                     VALUES(?,?,?,?,?,?)""", (sid, task, stamp, stamp, count, link)).lastrowid
    c.execute("INSERT OR REPLACE INTO jelly_watch VALUES(?,?,?,?,?)",
              (sid, stamp, gap, service["revision"], json.dumps(active)))
    for job in jobs:
        if not failure and stamp - RETENTION <= job["end"] <= stamp:
            c.execute("""INSERT OR IGNORE INTO jelly_jobs(
                service,start,end,source,fingerprint,result,trigger,scanStart,
                processed,skipped,bytes,sized,decode,encode,match) VALUES(
                :service,:start,:end,:source,:fingerprint,:result,:trigger,:scanStart,
                :processed,:skipped,:bytes,:sized,:decode,:encode,:match)""", dict(job, service=sid))


def intervals(c, service, start, end, limit=20000):
    """Return bounded internal evidence. Callers must remove match before serialization."""
    rows = c.execute("""
        SELECT 'run-'||rowid AS id,service,task,start,end,result,'API' AS source,
               'Unknown' AS trigger,
               NULL AS scanStart,NULL AS processed,NULL AS skipped,NULL AS bytes,NULL AS sized,
               'Unknown' AS decode,'Unknown' AS encode,NULL AS count,NULL AS match
        FROM runs WHERE service=:sid AND task IN ('RefreshLibrary','RefreshTrickplayImages')
             AND end>=:start AND start<=:end
        UNION ALL
        SELECT 'play-'||id,service,task,start,end,
               CASE task WHEN 'PlaybackGap' THEN 'Missing samples' ELSE 'Sampled' END,
               'API','Unknown',NULL,NULL,NULL,NULL,NULL,'Unknown','Unknown',count,match
        FROM jelly_play WHERE service=:sid AND end>=:start AND start<=:end
        UNION ALL
        SELECT 'gap-'||service,service,'PlaybackGap',gap,checked,'Missing samples',
               'API','Unknown',NULL,NULL,NULL,NULL,NULL,'Unknown','Unknown',NULL,NULL
        FROM jelly_watch WHERE service=:sid AND gap IS NOT NULL AND checked>=:start AND gap<=:end
        UNION ALL
        SELECT 'job-'||id,service,'Trickplay',start,end,result,source,trigger,
               scanStart,processed,skipped,bytes,sized,decode,encode,NULL,match
        FROM jelly_jobs WHERE service=:sid AND end>=:start AND start<=:end
        ORDER BY start DESC,id LIMIT :n""", dict(sid=service, start=start, end=end, n=limit+1)).fetchall()
    return [dict(row, exact=not row["id"].startswith(("play-", "gap-"))) for row in rows[:limit]], len(rows)>limit


def job(start, end, source, result, fingerprint):
    if not all(type(v) in (int, float) and 0 < v < 2**40 for v in (start, end)) or end < start:
        raise ValueError
    return dict(start=start, end=end, source=source, result=result, fingerprint=fingerprint,
                trigger=UNKNOWN, scanStart=None, processed=None, skipped=None, bytes=None,
                sized=None, decode=UNKNOWN, encode=UNKNOWN, match=None)


def measured(line):
    """Optional operator-generated JSONL. Only accept explicit completed-job evidence."""
    item = json.loads(line)
    if type(item.get("version")) is not int or item["version"] != 1:
        raise ValueError
    videos = item["videos"]
    if not isinstance(videos, list) or len(videos) > 1024:
        raise ValueError
    handled = [v for v in videos if v["status"] == "processed"]
    skipped = sum(v["status"] == "skipped" for v in videos)
    if len(handled) + skipped != len(videos):
        raise ValueError
    sizes = [v.get("bytes") for v in handled if type(v.get("bytes")) is int and 0 < v["bytes"] < 2**53]
    if sum(sizes) >= 2**63:
        raise ValueError
    link = path_key(handled[0].get("path")) if len(handled) == 1 else None
    job_id = item.get("id")
    if job_id is not None and not isinstance(job_id, str):
        raise ValueError
    row = job(item["start"], item["end"], "Feed", "Completed", digest("job", job_id or link or ""))
    trigger = item.get("trigger")
    if trigger in ("Scheduled", "Library scan"):
        row["trigger"] = trigger
    scan = item.get("scanStart")
    if trigger == "Library scan" and type(scan) in (int, float) and 0 < scan <= row["start"]:
        row["scanStart"] = scan
    row.update(processed=len(handled), skipped=skipped, match=link, sized=len(sizes),
               bytes=sum(sizes) if sizes or not handled else None)
    for field in ("decode", "encode"):
        for mode in ("Hardware", "Software"):
            if handled and all(v.get(field) == mode for v in handled):
                row[field] = mode
    return row


# Serilog file sink. Times without an explicit UTC offset are ambiguous.
PREFIX = re.compile(r'^\[(\d{4}-\d\d-\d\d[ T]\d\d:\d\d:\d\d(?:\.\d+)? ?(?:[+-]\d\d:\d\d|Z))\]'
                    r' \[(?:INF|DBG|ERR|WRN)\] (?:\[\d+\] )?'
                    r'Jellyfin.Server.Implementations.Trickplay.TrickplayManager: (.+)$')
GUID = r'[\da-fA-F]{8}(?:-?[\da-fA-F]{4}){3}-?[\da-fA-F]{12}'
CREATING = re.compile(r'Creating trick ?play files at \d+ width, for (.+) \[ID: (' + GUID + r')\]')
FINISHED = re.compile(r'Finished creation of trick ?play files for (.+)')
EXISTING = re.compile(r'(?:Found|Imported) existing trick ?play files for (' + GUID + r')\.')


def native(lines, video_events=None):
    # The manager serializes each width. Do not equate parallel scan times
    # with a confirmed trigger or infer run totals from a bounded log tail.
    pending = None
    def observe_video(source_id, start, end, result, path=None):
        if video_events is None:
            return
        from . import videos
        if path and path.startswith('"') and path.endswith('"'):
            path = path[1:-1]
        try:
            video_events.append(videos.measurement(dict(version=2, jobId=f"{source_id}:{start or end}",
                itemId=source_id, start=start, end=end, observed=end or start,
                status=result, path=path), "Log"))
        except ValueError:
            pass
    for line in lines:
        if len(line) > 16384:
            continue
        entry = PREFIX.fullmatch(line)
        if not entry:
            continue
        try:
            stamp = dt.datetime.fromisoformat(entry[1].replace(" +", "+").replace(" -", "-")).timestamp()
        except (ValueError, OverflowError, OSError):
            continue
        message = entry[2]
        if begin := CREATING.fullmatch(message):
            pending = stamp, begin[1], begin[2]
            observe_video(begin[2], stamp, None, "Processing", begin[1])
        elif done := FINISHED.fullmatch(message):
            if pending and pending[1] == done[1] and pending[0] <= stamp:
                path = done[1]
                if path.startswith('"') and path.endswith('"'):
                    path = path[1:-1]
                row = job(pending[0], stamp, "Log", "Completed", digest("video", pending[2]))
                row.update(match=path_key(path), processed=1, sized=0)
                observe_video(pending[2], pending[0], stamp, "Completed", path)
                yield row
            pending = None
        elif existing := EXISTING.fullmatch(message):
            observe_video(existing[1], None, stamp, "Skipped")
            row = job(stamp, stamp, "Log", "Skipped", digest("video", existing[1]))
            row.update(processed=0, skipped=1, sized=0, bytes=0)
            yield row
        elif message.startswith(("Error ", "Skipping ")):
            if pending and pending[0] <= stamp and pending[1] in message:
                observe_video(pending[2], pending[0], stamp,
                              "Failed" if message.startswith("Error ") else "Skipped", pending[1])
            pending = None


def read_log(filename, video_events=None):
    path = Path(filename)
    if (path.parent != LOG_ROOT or path.suffix not in (".log", ".jsonl")
            or sum(Path(v) == path for k, v in os.environ.items() if k.startswith(LOG_ENV)) != 1):
        raise ValueError
    # Refuse indirect, writable and non-regular inputs, including FIFOs.
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        props = os.fstat(stream.fileno())
        if not stat.S_ISREG(props.st_mode) or not os.fstatvfs(stream.fileno()).f_flag & os.ST_RDONLY:
            raise PermissionError
        offset = max(0, props.st_size - LOG_LIMIT)
        stream.seek(offset)
        block = stream.read(LOG_LIMIT)
    lines = block.decode("utf8", errors="replace").splitlines()
    if offset and lines:
        lines = lines[1:]
    clipped = len(lines) > (16000 if path.suffix == ".log" else 512)
    if path.suffix == ".log":
        jobs = list(native(lines[-16000:], video_events))
        incomplete = False
    else:
        jobs, incomplete = [], False
        for line in lines[-512:]:
            if not line.strip():
                continue
            try:
                item = json.loads(line)
                if item.get("version") == 2:
                    from . import videos
                    if video_events is not None:
                        video_events.append(videos.measurement(item))
                else:
                    jobs.append(measured(line))
            except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
                incomplete = True
    if video_events and len(video_events) > 1024:
        del video_events[:-1024]
        clipped = True
    return jobs[-512:], bool(offset or clipped or incomplete or len(jobs)>512)


async def optional_log(sid, data):
    from . import store, capabilities as caps
    filename = os.getenv(LOG_ENV + str(sid))
    if not filename:
        return
    status, detail = caps.SUPPORTED, "Read-only input available. Only recognized evidence is retained."
    try:
        video_events = []
        data["_jobs"], limited = await asyncio.wait_for(asyncio.to_thread(read_log, filename, video_events), 2)
        data["_videoJobs"] = video_events
        if limited:
            detail = "Limited log coverage. Some lines were outside the read limit or could not be parsed."
        elif not data["_jobs"] and not video_events:
            detail = "No recognized Trickplay observations. Check the source format and time range."
    except PermissionError:
        status, detail = caps.DENIED, "Check the read-only mount and collector access."
    except (OSError, ValueError, TimeoutError):
        status, detail = caps.UNAVAILABLE, "Check the instance's dedicated read-only input."
    features = data["capabilities"]["features"]
    for row in features:
        if row["id"] == "trickplayLog":
            row.update(status=status, detail=detail, checked=store.now())
