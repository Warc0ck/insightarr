"""Private per-instance Jellyfin inventory and measured video work.

The inventory and evidence stream are independent: an available preview never
creates a generation event. Only opaque, local row numbers leave the API.
"""
import asyncio
from collections import Counter
import json
import logging
import re
from urllib.parse import urlencode

from . import jellyfin

SCHEMA = """
CREATE TABLE IF NOT EXISTS jelly_inventory(
 service INTEGER PRIMARY KEY REFERENCES services ON DELETE CASCADE,
 server TEXT, revision TEXT, checked INTEGER, status TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS jelly_libraries(
 id INTEGER PRIMARY KEY AUTOINCREMENT, service INTEGER NOT NULL REFERENCES services ON DELETE CASCADE,
 ref TEXT NOT NULL, kind TEXT NOT NULL, checked INTEGER NOT NULL, partial INTEGER NOT NULL,
 UNIQUE(service,ref));
CREATE TABLE IF NOT EXISTS jelly_virtual_counts(
 service INTEGER NOT NULL REFERENCES services ON DELETE CASCADE,
 library INTEGER NOT NULL, kind TEXT NOT NULL, skipped INTEGER NOT NULL,
 PRIMARY KEY(service,library,kind)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS jelly_items(
 id INTEGER PRIMARY KEY AUTOINCREMENT, service INTEGER NOT NULL REFERENCES services ON DELETE CASCADE,
 ref TEXT NOT NULL, match TEXT, kind TEXT NOT NULL, available REAL NOT NULL, present INTEGER NOT NULL,
 preview TEXT NOT NULL, checked INTEGER NOT NULL, width INTEGER, height INTEGER, hdr TEXT,
 bytes INTEGER, year INTEGER, season INTEGER, episode INTEGER, valid_from INTEGER, UNIQUE(service,ref));
CREATE INDEX IF NOT EXISTS jelly_item_path ON jelly_items(match,service) WHERE present=1;
CREATE TABLE IF NOT EXISTS jelly_members(
 library INTEGER NOT NULL REFERENCES jelly_libraries ON DELETE CASCADE,
 item INTEGER NOT NULL REFERENCES jelly_items ON DELETE CASCADE,
 PRIMARY KEY(library,item)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS jelly_member_item ON jelly_members(item);
CREATE TABLE IF NOT EXISTS jelly_video_jobs(
 id INTEGER PRIMARY KEY AUTOINCREMENT, service INTEGER NOT NULL REFERENCES services ON DELETE CASCADE,
 uid TEXT NOT NULL, ref TEXT, match TEXT, kind TEXT NOT NULL, source TEXT NOT NULL,
 start REAL, end REAL, observed REAL NOT NULL, result TEXT NOT NULL, progress REAL,
 decode TEXT NOT NULL, encode TEXT NOT NULL, available REAL, conflict INTEGER NOT NULL DEFAULT 0,
 metadata TEXT,
 UNIQUE(service,uid));
CREATE INDEX IF NOT EXISTS jelly_video_item ON jelly_video_jobs(service,ref,start);
CREATE INDEX IF NOT EXISTS jelly_video_time ON jelly_video_jobs(service,observed);
"""

# Bound both the largest response and the whole scan. A server may clamp
# the requested page size, so advance by the actual response length.
PAGE = 1000
PAGES = 300
ITEMS = 60000
SCAN_TIMEOUT = 240
INTERVAL = 600
FRESH = 900
KINDS = ("Movie", "Episode")
UNKNOWN = "Unknown"
DETAILS = "kind", "width", "height", "hdr", "bytes", "year", "season", "episode"
# Only the collector owns raw GUIDs. They must be rediscovered after a restart.
# Never put this short-lived reverse lookup into an API response or snapshot.
_aliases = {}


def guid(value):
    if isinstance(value, str) and re.fullmatch(
            r"[0-9a-f]{32}|[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}", value, re.I):
        value = value.lower().replace("-", "")
        if value != "0"*32:
            return value


def server(info, secret=None):
    value = info.get("Id")
    if (isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9._-]{1,128}", value)
            and value.replace("-", "") != "0"*32):
        return jellyfin.digest("jelly-server", guid(value) or value, secret)


def pinned_server(sid):
    """Release the database before network I/O. Writers recheck the pin at commit."""
    from . import collector, store
    with store.db() as c:
        return collector.known_identity(c, sid, "Jellyfin")


def scoped(sid, host, value, secret):
    if value and host:
        return jellyfin.digest("jelly-item", f"{sid}:{host}:{value}", secret)


def integer(value, low=0, high=2**53-1):
    if type(value) is int and low <= value <= high:
        return value


def preview(item):
    # A missing field, null descriptor or unrecognized shape is inconclusive.
    data = item.get("Trickplay")
    if not isinstance(data, dict):
        return UNKNOWN
    if not data or all(guid(key) and widths == {} for key, widths in data.items()):
        return "Missing"
    for widths in data.values():
        if isinstance(widths, dict):
            for desc in widths.values():
                if isinstance(desc, dict) and integer(desc.get("Width"), 1):
                    return "Available"
    return UNKNOWN


def metadata(item, secret):
    sources = item.get("MediaSources")
    # A multi-version item does not identify a single file or its encoding.
    many = isinstance(sources, list) and len(sources) > 1
    source = sources[0] if not many and isinstance(sources, list) and sources else {}
    if not isinstance(source, dict):
        raise ValueError
    streams = source.get("MediaStreams") or item.get("MediaStreams") or []
    videos = [s for s in streams if isinstance(s, dict) and s.get("Type") == "Video"]
    stream = videos[0] if not many and len(videos) == 1 else {}
    hdr = stream.get("VideoRange")
    return dict(match=None if many else jellyfin.path_key(source.get("Path") or item.get("Path"), secret),
                width=integer(stream.get("Width"), 1), height=integer(stream.get("Height"), 1),
                hdr=hdr if hdr in ("HDR", "SDR") else UNKNOWN,
                bytes=integer(source.get("Size"), 1), preview=preview(item),
                kind=item["Type"], year=integer(item.get("ProductionYear"), 1800, 9999),
                season=integer(item.get("ParentIndexNumber"), 0, 99999),
                episode=integer(item.get("IndexNumber"), 0, 99999))


def verify(row, host, secret):
    token = guid(row.get("Id"))
    if (not token or row.get("Type") not in KINDS or
            row.get("ServerId") is not None and server({"Id":row["ServerId"]}, secret) != host):
        raise ValueError
    return token


def virtual(row):
    # A missing path alone is insufficient to exclude an actual video.
    return row.get("LocationType") == "Virtual" or row.get("IsVirtualItem") is True


def page(batch, library, rows, sid, expected, secret, received):
    for row in rows:
        try:
            token = verify(row, batch["server"], secret)
            if expected in KINDS and row["Type"] != expected:
                raise ValueError
            key = scoped(sid, batch["server"], jellyfin.digest("jelly-token", token, secret), secret)
            fields = None if virtual(row) else metadata(row, secret)
        except (ValueError, KeyError, TypeError, AttributeError):
            library["partial"] = True
            continue
        if key in library["members"]:
            library["partial"] = True
        # Count every verified source row for pagination. Only playable
        # records can supply aliases, path matches or preview information.
        library["members"].add(key)
        if fields is None:
            if key in batch["items"] or batch["virtual"].setdefault(key, row["Type"]) != row["Type"]:
                batch["conflicts"].add(key)
            continue
        prior = batch["items"].get(key)
        if key in batch["virtual"] or prior and prior != fields:
            batch["conflicts"].add(key)
        batch["items"][key] = fields
        batch["aliases"][key] = token
        batch["seen"].setdefault(key, received)


async def inventory(read, info, sid):
    """Bounded scan. No database transaction or media names survive a page."""
    from . import store
    secret = jellyfin.join_key()
    host = server(info, secret)
    if not host:
        raise ValueError
    batch = dict(server=host, status="Complete", libraries={}, items={}, aliases={}, conflicts=set(),
                 began=store.now(), seen={}, virtual={})
    folders = await read("Library/MediaFolders?EnableImages=false&EnableUserData=false")
    rows = folders["Items"]
    if not isinstance(rows, list) or len(rows) > 200:
        raise ValueError
    if integer(folders.get("TotalRecordCount")) != len(rows):
        batch["status"] = "Partial"
    remaining, budget = PAGES, ITEMS
    for folder in rows:
        kind = {"movies":"Movie", "tvshows":"Episode"}.get(folder.get("CollectionType"), "Mixed")
        parent = guid(folder.get("Id"))
        if not parent or (folder.get("ServerId") is not None and
                          server({"Id":folder["ServerId"]}, secret) != host):
            batch["status"] = "Partial"
            continue
        libkey = jellyfin.digest("jelly-library", f"{sid}:{host}:{parent}", secret)
        if libkey in batch["libraries"]:
            batch["status"] = "Partial"
            continue
        library = dict(kind=kind, partial=False, members=set())
        batch["libraries"][libkey] = library
        index, total = 0, None
        while remaining and budget:
            remaining -= 1
            limit = min(PAGE, budget)
            # Jellyfin can otherwise replace individual movies with BoxSet
            # folders even when the response is filtered by item type.
            query = urlencode(dict(ParentId=parent, IncludeItemTypes="Movie,Episode", Recursive="true",
                                   CollapseBoxSetItems="false",
                                   Fields="Trickplay,Path,MediaSources,MediaStreams,DateCreated",
                                   EnableImages="false", EnableUserData="false", EnableTotalRecordCount="true",
                                   StartIndex=index, Limit=limit))
            payload = await read("Items?" + query)
            items = payload["Items"]
            if not isinstance(items, list) or len(items) > limit:
                raise ValueError
            count = len(items)
            budget -= count
            n = integer(payload.get("TotalRecordCount"))
            if (n is None or total is not None and n != total or
                    integer(payload.get("StartIndex", index)) != index):
                library["partial"] = True
                del payload, items
                break
            total = n
            before = len(library["members"])
            await asyncio.to_thread(page, batch, library, items, sid, kind, secret, store.now())
            del payload, items
            index += count
            if index >= total or not count or len(library["members"]) == before:
                break
        if total is None or index != total or len(library["members"]) != total:
            library["partial"] = True
    placeholders = batch.pop("virtual")
    for key in batch["conflicts"]:
        for mapping in (batch["items"], batch["aliases"], batch["seen"], placeholders):
            mapping.pop(key, None)
    batch["skipped"] = Counter(placeholders.values())
    for lib in batch["libraries"].values():
        if lib["members"] & batch["conflicts"]:
            lib["members"] -= batch["conflicts"]
            lib["partial"] = True
        skipped = lib["members"].intersection(placeholders)
        lib["skipped"] = Counter(placeholders[key] for key in skipped)
        lib["members"].difference_update(skipped)
        if lib["partial"]:
            batch["status"] = "Partial"
    return batch


def identity_changed(c, sid, stamp):
    """Keep the original pin and history, but stop serving live observations."""
    c.execute("UPDATE jelly_inventory SET status='Identity changed',checked=? WHERE service=?",
              (stamp, sid))
    _aliases.pop(sid, None)


def save_inventory(c, service, batch, stamp):
    """Replace only the selected instance, after checking the connection revision."""
    sid = service["id"]
    revision = service["revision"]
    stored = c.execute("""SELECT i.server,i.checked FROM services s
        LEFT JOIN jelly_inventory i ON s.id=i.service
        WHERE s.id=? AND s.kind='Jellyfin' AND s.enabled=1 AND s.revision IS ?""",
                       (sid, revision)).fetchone()
    # A missing item can only be evidence against imports predating the scan.
    # A positive observation, in contrast, is timed at the page that showed it.
    began = batch.get("began", stamp)
    if not stored or began > stamp or (stored["checked"] and stored["checked"] > began):
        return
    host = stored["server"] or batch.get("server")
    status = batch["status"]
    if status == "Identity changed" or batch.get("server") and host != batch["server"]:
        identity_changed(c, sid, stamp)
        # A long inventory may detect a replacement before the next poll.
        c.execute("UPDATE services SET error='Service identity changed',checked=? WHERE id=?", (stamp, sid))
        batch["status"] = "Identity changed"
        return
    c.execute("""INSERT OR REPLACE INTO jelly_inventory(service,server,revision,checked,status)
                 VALUES(?,?,?,?,?)""", (sid, host, revision, began, status))
    if status not in ("Complete", "Partial"):
        _aliases.pop(sid, None)
        return
    # Replacements may reuse a GUID. Retire the prior local ID so an open row
    # can never acquire the new title. Preserve the measured work anonymously.
    replaced = {}
    for row in c.execute("SELECT id,ref,match,kind,bytes,width,height FROM jelly_items WHERE service=?", (sid,)):
        ref = row["ref"]
        current = batch["items"].get(ref)
        if current and (current["kind"] != row["kind"] or row["match"] and current["match"] != row["match"]
                        or any(row[k] and current[k] and row[k] != current[k] for k in ("bytes","width","height"))):
            replaced[ref] = row["id"]
    for ref, item in replaced.items():
        c.execute("""UPDATE jelly_video_jobs SET ref=NULL,conflict=1,available=NULL
                     WHERE service=? AND ref=?""", (sid,ref))
        c.execute("DELETE FROM jelly_items WHERE id=?", (item,))
    c.execute("UPDATE jelly_items SET present=0 WHERE service=? AND present=1", (sid,))
    c.executemany("""INSERT INTO jelly_items(service,ref,match,kind,available,present,preview,
            checked,width,height,hdr,bytes,year,season,episode,valid_from)
            VALUES(:service,:ref,:match,:kind,:seen,1,:preview,:seen,:width,:height,:hdr,
                   :bytes,:year,:season,:episode,:valid_from)
            ON CONFLICT(service,ref) DO UPDATE SET
            available=CASE WHEN match IS excluded.match AND kind=excluded.kind THEN available
                           ELSE excluded.available END,
            match=excluded.match,kind=excluded.kind,present=1,preview=excluded.preview,
            checked=excluded.checked,width=excluded.width,height=excluded.height,hdr=excluded.hdr,
            bytes=excluded.bytes,year=excluded.year,season=excluded.season,episode=excluded.episode""",
            (dict(fields, service=sid, ref=ref, seen=batch["seen"][ref],
                  valid_from=batch["seen"][ref] if ref in replaced else None)
             for ref, fields in batch["items"].items()))
    # Keep numeric IDs stable for the current inventory, including across restart.
    ids = dict(c.execute("SELECT ref,id FROM jelly_items WHERE service=? AND present=1", (sid,)))
    old = dict(c.execute("SELECT ref,id FROM jelly_libraries WHERE service=?", (sid,)))
    # Store counts only. Zero denotes the deduplicated instance total.
    c.execute("DELETE FROM jelly_virtual_counts WHERE service=?", (sid,))
    counts = [(sid, 0, k, n) for k, n in batch.get("skipped", {}).items()]
    for ref, lib in batch["libraries"].items():
        c.execute("""INSERT INTO jelly_libraries(service,ref,kind,checked,partial) VALUES(?,?,?,?,?)
                     ON CONFLICT(service,ref) DO UPDATE SET kind=excluded.kind,
                     checked=excluded.checked,partial=excluded.partial""",
                  (sid, ref, lib["kind"], stamp, int(lib["partial"])))
        library = old.pop(ref, None)
        if library is None:
            library = c.execute("SELECT last_insert_rowid()").fetchone()[0]
        counts.extend((sid, library, k, n) for k, n in lib.get("skipped", {}).items())
        c.execute("DELETE FROM jelly_members WHERE library=?", (library,))
        c.executemany("INSERT INTO jelly_members VALUES(?,?)",
                      ((library, ids[key]) for key in lib["members"]))
    c.executemany("DELETE FROM jelly_libraries WHERE id=?", ((n,) for n in old.values()))
    c.executemany("INSERT INTO jelly_virtual_counts VALUES(?,?,?,?)", counts)
    _aliases[sid] = (host, revision, batch["aliases"])
    confirm(c, sid)
    from . import journey
    journey.inventory(c, sid, stamp)


def confirm(c, sid):
    # Bind the first verified source observation once. Removing an item or
    # changing its metadata must never rewrite an earlier generation result.
    unbound = c.execute("""SELECT v.id AS job,i.* FROM jelly_video_jobs v
        JOIN jelly_items i ON i.service=v.service AND i.ref=v.ref
        WHERE v.service=? AND v.conflict=0 AND v.metadata IS NULL AND i.present=1
        AND (v.kind=i.kind OR v.kind='Unknown') AND (v.match IS NULL OR v.match=i.match)
        AND (i.valid_from IS NULL OR i.valid_from<=coalesce(v.start,v.observed))""", (sid,)).fetchall()
    c.executemany("""UPDATE jelly_video_jobs SET metadata=?,match=?,kind=? WHERE id=?""",
        ((json.dumps({k:r[k] for k in DETAILS}), r["match"], r["kind"], r["job"]) for r in unbound))
    # A measured observation can precede the periodic inventory scan.
    c.execute("""UPDATE jelly_items AS i SET available=min(i.available,coalesce((
        SELECT min(v.available) FROM jelly_video_jobs v WHERE v.service=i.service AND v.ref=i.ref
        AND (v.kind=i.kind OR v.kind='Unknown') AND (v.match IS NULL OR v.match=i.match)
        AND v.conflict=0),i.available))
        WHERE i.service=? AND present=1 AND i.ref IN (
            SELECT ref FROM jelly_video_jobs WHERE service=? AND available IS NOT NULL
            AND ref IS NOT NULL AND conflict=0)""", (sid, sid))


def commit_scan(service, batch):
    from . import store
    with store.db() as c:
        c.execute("BEGIN IMMEDIATE")
        save_inventory(c, service, batch, store.now())


async def scan(service):
    from . import sources, store
    try:
        key = store.crypto().decrypt(service["token"]).decode()
        batch = await asyncio.wait_for(sources.fetch("Jellyfin", service["url"], key,
                                                    identity=pinned_server(service["id"]),
                                                    inventory=service["id"]), SCAN_TIMEOUT)
    except sources.Invalid as e:
        batch = dict(status={"Authentication failed": "Permission denied",
                             "Service identity changed": "Identity changed"}.get(str(e), "Unavailable"))
    except Exception:
        batch = dict(status="Unavailable")
    await asyncio.to_thread(commit_scan, service, batch)
    return batch["status"]


async def loop():
    """Keep long inventories separate from session sampling and scheduling."""
    from . import store
    due = {}
    while True:
        try:
            with store.db() as c:
                services = c.execute("""SELECT id,revision,url,token FROM services
                                         WHERE enabled=1 AND kind='Jellyfin'""").fetchall()
            active = {s["id"] for s in services}
            for sid in set(due) - active:
                due.pop(sid, None)
                _aliases.pop(sid, None)
            for service in services:
                sid = service["id"]
                revision, stamp = due.get(sid, (None, 0))
                if revision != service["revision"] or stamp <= store.now():
                    started = store.now()
                    status = await scan(service)
                    # Freshness is measured from the first request. Avoid
                    # extending the next interval by the entire scan time.
                    next_start = started + INTERVAL if status in ("Complete", "Partial") else store.now() + 120
                    due[sid] = service["revision"], next_start
        except Exception:
            logging.getLogger("uvicorn.error").error("Video inventory unavailable")
            await asyncio.sleep(30)
        await asyncio.sleep(2)


def prune(c, stamp):
    cutoff = stamp - jellyfin.RETENTION
    c.execute("DELETE FROM jelly_video_jobs WHERE observed<?", (cutoff,))
    c.execute("DELETE FROM jelly_items WHERE present=0 AND checked<?", (cutoff,))


async def titles(read, sid, items, credential):
    """Revalidate both ends of a live request. Never request every title."""
    from . import store
    from .sources import live_title
    alias = _aliases.get(sid)
    if not alias or not 1 <= len(items) <= 100:
        return {}
    host, revision, identifiers = alias
    with store.db() as c:
        rows = c.execute("""SELECT i.id,i.ref,i.kind,i.match FROM jelly_items i
            JOIN jelly_inventory v ON i.service=v.service JOIN services s ON s.id=i.service
            WHERE i.service=? AND i.present=1 AND v.server=? AND s.revision IS ?
            AND s.enabled=1 AND s.error IS NOT 'Service identity changed'
            AND v.status IN ('Complete','Partial') AND v.checked>=?
            AND i.id IN (SELECT value FROM json_each(?))""",
            (sid, host, revision, store.now()-FRESH, json.dumps(items))).fetchall()
    requested = {identifiers[row["ref"]]: row for row in rows if row["ref"] in identifiers}
    if not requested or server(await read("System/Info")) != host:
        return {}
    query = urlencode(dict(Ids=",".join(requested), EnableImages="false", EnableUserData="false",
                           Fields="Path", CollapseBoxSetItems="false", Limit=len(requested)))
    payload = await read("Items?" + query)
    result, seen = {}, set()
    secret = jellyfin.join_key()
    for entry in payload["Items"]:
        try:
            token = verify(entry, host, secret)
        except (ValueError, AttributeError):
            continue
        row = requested.get(token)
        if row is None:
            continue
        item = row["id"]
        if item in seen:
            result.pop(item, None)
            continue
        seen.add(item)
        if virtual(entry) or entry["Type"] != row["kind"] or (row["match"] and entry.get("Path") and
                                           jellyfin.path_key(entry["Path"], secret) != row["match"]):
            continue
        title = live_title(entry.get("Name"), credential)
        series = live_title(entry.get("SeriesName"), credential) if row["kind"] == "Episode" else None
        if title:
            result[item] = f"{series} · {title}" if series else title
    if alias is not _aliases.get(sid) or server(await read("System/Info")) != host:
        return {}
    return result


def timestamp(value):
    if type(value) not in (int, float) or not 0 < value < 2**40:
        raise ValueError
    return value


def measurement(item, source="Feed"):
    """One version 2 feed observation, or the equivalent parsed native event."""
    key = item.get("jobId")
    if type(item.get("version")) is not int or item["version"] != 2 or not isinstance(key, str) or not 0 < len(key) <= 512:
        raise ValueError
    result = item.get("status")
    if result not in ("Processing", "Completed", "Skipped", "Failed", UNKNOWN):
        raise ValueError
    start = timestamp(item["start"]) if item.get("start") is not None else None
    end = timestamp(item["end"]) if item.get("end") is not None else None
    observed = timestamp(item.get("observed", end))
    if ((result == "Processing" and end is not None) or
            (start is not None and start > (end or observed)) or end and end > observed):
        raise ValueError
    available = timestamp(item["available"]) if item.get("available") is not None else None
    if available and available > observed:
        raise ValueError
    progress = item.get("progress")
    if type(progress) not in (int, float) or not 0 <= progress <= 100:
        progress = None
    token = guid(item.get("itemId"))
    def mode(value):
        return value if value in ("Hardware", "Software") else UNKNOWN
    kind = item.get("kind")
    return dict(job=jellyfin.digest("jelly-job", key),
                video=jellyfin.digest("jelly-token", token) if token else None,
                match=jellyfin.path_key(item.get("path")),
                kind=kind if kind in KINDS else UNKNOWN, source=source,
                start=start, end=end, observed=observed, result=result, progress=progress,
                decode=mode(item.get("decode")), encode=mode(item.get("encode")), available=available)


def observe(c, service, data, stamp, failure):
    """Consume private fields before the normal collector writes a snapshot."""
    host = data.pop("_videoServer", None)
    records = data.pop("_videoJobs", [])
    sid = service["id"]
    if failure:
        return
    inventory_row = c.execute("SELECT server FROM jelly_inventory WHERE service=?", (sid,)).fetchone()
    if inventory_row and inventory_row[0] and inventory_row[0] != host:
        identity_changed(c, sid, stamp)
        return
    if host and (not inventory_row or not inventory_row[0]):
        c.execute("""INSERT INTO jelly_inventory(service,server,status) VALUES(?,?,'Pending')
                     ON CONFLICT(service) DO UPDATE SET server=excluded.server""", (sid, host))
    if not records:
        return
    secret = jellyfin.join_key()
    update = False
    for record in records:
        if not stamp-jellyfin.RETENTION <= record["observed"] <= stamp:
            continue
        uid = jellyfin.digest("jelly-work", f"{sid}:{host}:{record['source']}:{record['job']}", secret)
        ref = scoped(sid, host, record["video"], secret)
        previous = c.execute("SELECT * FROM jelly_video_jobs WHERE service=? AND uid=?", (sid, uid)).fetchone()
        if previous:
            if previous["conflict"]:
                continue
            # A reused job ID can never inherit a different video's title.
            if (previous["ref"] and ref and previous["ref"] != ref or
                    previous["match"] and record["match"] and previous["match"] != record["match"] or
                    previous["kind"] in KINDS and record["kind"] in KINDS and previous["kind"] != record["kind"] or
                    previous["start"] and record["start"] and previous["start"] != record["start"]):
                c.execute("""UPDATE jelly_video_jobs SET ref=NULL,match=NULL,conflict=1,available=NULL
                             WHERE id=?""", (previous["id"],))
                continue
            if (previous["observed"] > record["observed"] or
                    previous["result"] in ("Failed", "Completed", "Skipped") or
                    previous["observed"] == record["observed"] and previous["result"] == record["result"]):
                continue
        if ref and c.execute("""SELECT 1 FROM jelly_items WHERE service=? AND ref=?
                                AND valid_from>?""", (sid,ref,record["start"] or record["observed"])).fetchone():
            ref = None
        c.execute("""INSERT INTO jelly_video_jobs(service,uid,ref,match,kind,source,start,end,observed,
                     result,progress,decode,encode,available)
                     VALUES(:sid,:uid,:ref,:match,:kind,:source,:start,:end,:observed,
                     :result,:progress,:decode,:encode,:available)
                     ON CONFLICT(service,uid) DO UPDATE SET
                     ref=coalesce(ref,excluded.ref),match=coalesce(match,excluded.match),
                     kind=CASE WHEN kind='Unknown' THEN excluded.kind ELSE kind END,
                     start=coalesce(start,excluded.start),end=excluded.end,observed=excluded.observed,
                     result=excluded.result,progress=excluded.progress,
                     decode=CASE WHEN excluded.decode='Unknown' THEN decode ELSE excluded.decode END,
                     encode=CASE WHEN excluded.encode='Unknown' THEN encode ELSE excluded.encode END,
                     available=coalesce(available,excluded.available)""", dict(record, sid=sid, uid=uid, ref=ref))
        update = True
    if update:
        confirm(c, sid)


def state(c, sid, stamp):
    row = c.execute("""SELECT i.status,i.checked,s.enabled,s.error,i.revision=s.revision AS current,
            (SELECT max(end) FROM jelly_play WHERE service=s.id AND task='PlaybackGap') AS gap,
            (SELECT max(until) FROM gaps WHERE service=s.id) AS outage
            FROM services s LEFT JOIN jelly_inventory i ON i.service=s.id
            WHERE s.id=? AND s.kind='Jellyfin'""", (sid,)).fetchone()
    if not row:
        return None
    status, checked = row["status"] or "Pending", row["checked"]
    if row["error"] == "Service identity changed":
        status = "Identity changed"
    if status in ("Complete", "Partial") and (
            not row["enabled"] or not row["current"] or not checked or stamp-checked > FRESH):
        status = "Stale"
    fresh = max(stamp-45, row["gap"] or 0, row["outage"] or 0)
    if row["error"] or not row["enabled"] or status == "Identity changed":
        fresh = stamp+1
    return status, checked, fresh


def coverage(c, sid, status, checked, fresh):
    rows = c.execute("""SELECT l.id,l.kind,l.partial,l.checked FROM jelly_libraries l
                        WHERE l.service=? ORDER BY l.id""", (sid,)).fetchall()
    groups = [(f"Library {l['id']}", l["id"], kind, l["partial"], l["checked"]) for l in rows
              for kind in KINDS if l["kind"] in (kind, "Mixed")]
    # Use item IDs directly for an instance-wide count. A library may include
    # an item that is also visible from another library.
    for kind in KINDS:
        if sum(l["kind"] in (kind, "Mixed") for l in rows) > 1:
            groups.append(("All libraries", None, kind, False, checked))
    skipped = {(r[0], r[1]): r[2] for r in c.execute(
        "SELECT library,kind,skipped FROM jelly_virtual_counts WHERE service=?", (sid,))}
    result = []
    for label, library, kind, partial, last in groups:
        counters = c.execute("""SELECT count(*) AS total,
            coalesce(sum(preview='Available'),0) AS available,
            coalesce(sum(preview='Missing'),0) AS missing,
            coalesce(sum(preview='Unknown'),0) AS unknown,
            coalesce(sum(EXISTS(SELECT 1 FROM jelly_video_jobs j WHERE j.service=i.service
                AND j.ref=i.ref AND j.result='Processing' AND j.observed>=:fresh
                AND (j.match IS NULL OR j.match=i.match) AND (j.kind='Unknown' OR j.kind=i.kind))),0)
                AS processing
            FROM jelly_items i WHERE i.service=:sid AND i.kind=:kind AND present=1
            AND (:library IS NULL OR i.id IN (SELECT item FROM jelly_members WHERE library=:library))""",
            dict(sid=sid, kind=kind, library=library, fresh=fresh)).fetchone()
        limited = bool(partial or status != "Complete" or counters["unknown"])
        percent = round(counters["available"]*100/counters["total"], 2) if counters["total"] and not limited else None
        result.append(dict(counters, library=label, kind=kind, partial=limited, percent=percent,
                           checked=last, skippedVirtual=skipped.get((library or 0, kind), 0)))
    return result


def missing(c, service, library, kind, offset, stamp, include_all=False):
    current = state(c, service, stamp)
    if not current or current[0] == "Identity changed":
        return None
    lid = None
    if library != "All libraries":
        if not re.fullmatch(r"Library [1-9][0-9]{0,17}", library):
            return None
        lid = int(library.split()[1])
        if not c.execute("""SELECT 1 FROM jelly_libraries WHERE id=? AND service=?
                            AND kind IN (?,'Mixed')""", (lid, service, kind)).fetchone():
            return None
    condition = """FROM jelly_items i WHERE i.service=:sid AND i.kind=:kind AND present=1
            AND (:library IS NULL OR i.id IN (SELECT item FROM jelly_members WHERE library=:library))
            AND (:include OR preview='Missing')"""
    params = dict(sid=service, kind=kind, library=lid, include=include_all, offset=offset, fresh=current[2])
    count = c.execute("SELECT count(*) " + condition, params).fetchone()[0]
    rows = c.execute("""SELECT i.id AS item, i.service, i.kind, i.year, i.season, i.episode,
            i.width, i.height, i.hdr, i.bytes, i.available, i.preview,
            EXISTS(SELECT 1 FROM jelly_video_jobs j WHERE j.service=i.service AND j.ref=i.ref
                AND j.result='Processing' AND j.observed>=:fresh
                AND (j.match IS NULL OR j.match=i.match) AND (j.kind='Unknown' OR j.kind=i.kind)) AS processing
            """ + condition + " ORDER BY i.id LIMIT 100 OFFSET :offset", params)
    return dict(items=[dict(r, library=library, processing=bool(r["processing"])) for r in rows],
                total=count, offset=offset)


def overlaps(c, sid, history):
    spans = [(r["start"], r["end"] or r["observed"]) for r in history if r["start"]]
    if not spans:
        return False
    start, end = min(a for a, _ in spans), max(b for _, b in spans)
    work = c.execute("""SELECT service,task,start,end,1 AS exact,NULL AS job
          FROM runs WHERE start<:end AND end>:start
          UNION ALL SELECT service,task,start,end,1,NULL
          FROM import_runs WHERE start<:end AND end>:start
          UNION ALL SELECT service,task,start,end,0,NULL
          FROM jelly_play WHERE start<:end AND end>:start AND task!='PlaybackGap'
          UNION ALL SELECT service,'Trickplay',start,coalesce(end,observed),end IS NOT NULL,id
          FROM jelly_video_jobs WHERE start<:end AND coalesce(end,observed)>:start
          ORDER BY start DESC LIMIT 5001""", dict(start=start, end=end)).fetchall()
    limited = len(work) > 5000
    for row in history:
        if not row["start"]:
            continue
        for other in work[:5000]:
            if row["id"] == other["job"]:
                continue
            left = max(row["start"], other["start"])
            right = min(row["end"] or row["observed"], other["end"])
            if right <= left:
                continue
            if len(row["overlaps"]) == 100:
                limited = True
                break
            row["overlaps"].append(dict(task=other["task"], service=other["service"],
                                        start=left, end=right, seconds=round(right-left, 3),
                                        exact=bool(other["exact"] and row["end"])))
    return limited


def report(c, service, start, stamp, *, through=None):
    status, checked, fresh = state(c, service, stamp)
    rows = c.execute("""SELECT j.id,j.service,i.id AS item,j.kind,j.metadata,
            j.start,j.end,j.observed,j.progress,j.result,j.decode,j.encode,j.source
            FROM jelly_video_jobs j LEFT JOIN jelly_items i
            ON i.service=j.service AND i.ref=j.ref AND i.present=1 AND :trusted AND j.metadata IS NOT NULL
            AND (j.match IS NULL OR j.match=i.match) AND (j.kind='Unknown' OR j.kind=i.kind)
            WHERE j.service=:sid AND j.observed BETWEEN :start AND :stamp
            ORDER BY j.observed DESC,j.id DESC LIMIT 101""",
            dict(sid=service, start=start, stamp=stamp if through is None else through,
                 trusted=status!="Identity changed")).fetchall()
    history = []
    for row in rows[:100]:
        stale = row["result"] == "Processing" and row["observed"] < fresh
        end = row["end"]
        if row["result"] == "Processing":
            end = row["observed"] if stale else stamp
        duration = round(end-row["start"], 3) if end and row["start"] else None
        job = dict(row)
        details = job.pop("metadata")
        job.update(year=None, season=None, episode=None, width=None, height=None, hdr=UNKNOWN, bytes=None)
        if details:
            job.update(json.loads(details))
        history.append(dict(job, stale=stale, duration=duration, overlaps=[]))
    limited = overlaps(c, service, history)
    counts = [] if status == "Identity changed" else coverage(c, service, status, checked, fresh)
    return dict(status=status, checked=checked, history=history, coverage=counts,
                limited=limited or len(rows) > 100)
