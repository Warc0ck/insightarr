"""Scoped download and import observations. No search terms, paths or client IDs in responses."""
from collections import Counter
import hashlib
import re

MANAGERS = ("Sonarr", "Radarr", "Whisparr")
IMPORTS = ("downloadfolderimported", "moviefileimported", "episodefileimported")
FAILURES = ("downloadfailed", "importfailed", "downloadfolderimportfailed")
WARNINGS = ("Stalled download", "Unmatched client", "Repeated failures", "Growing queue",
            "Delayed import", "Late library update")
DEFAULTS = dict(stall=60, unmatched=30, failures=5, backlog=5, importDelay=60, libraryDelay=60)
RETENTION = 90 * 86400
# A manager normally reports every 15 seconds and the client every five.
# A failure, skipped poll or interrupted observation sequence resets timers.
CADENCE = 35
CLIENT_CADENCE = 15
SCHEMA = """
CREATE TABLE IF NOT EXISTS journey_limits(
 service INTEGER PRIMARY KEY REFERENCES services ON DELETE CASCADE,
 version INTEGER NOT NULL, stall INTEGER, unmatched INTEGER, failures INTEGER,
 backlog INTEGER, importDelay INTEGER, libraryDelay INTEGER);
CREATE TABLE IF NOT EXISTS journey_watch(
 service INTEGER PRIMARY KEY REFERENCES services ON DELETE CASCADE,
 revision TEXT, baseline INTEGER, checked INTEGER, complete INTEGER,
 continuous INTEGER, total INTEGER, growing INTEGER, absenceSince INTEGER);
CREATE TABLE IF NOT EXISTS journey_queue(
 service INTEGER REFERENCES services ON DELETE CASCADE, item INTEGER,
 token TEXT, first INTEGER, seen INTEGER, since INTEGER, stage TEXT,
 progress REAL, advanced INTEGER, absent INTEGER,
 PRIMARY KEY(service,item));
CREATE INDEX IF NOT EXISTS journey_queue_seen ON journey_queue(service,seen);
CREATE TABLE IF NOT EXISTS journey_clients(
 service INTEGER REFERENCES services ON DELETE CASCADE, token TEXT,
 added INTEGER, finished INTEGER, seen INTEGER, first INTEGER, moving INTEGER,
 progress REAL, size INTEGER, advanced INTEGER, idle INTEGER, stage TEXT,
 PRIMARY KEY(service,token));
CREATE INDEX IF NOT EXISTS journey_client_key ON journey_clients(token,seen);
CREATE TABLE IF NOT EXISTS journey_events(
 id INTEGER PRIMARY KEY AUTOINCREMENT, service INTEGER REFERENCES services ON DELETE CASCADE,
 remote TEXT, token TEXT, target TEXT, at REAL, action TEXT, fresh INTEGER,
 UNIQUE(service,remote));
CREATE INDEX IF NOT EXISTS journey_attempts ON journey_events(service,token,at);
CREATE INDEX IF NOT EXISTS journey_retries ON journey_events(service,target,at);
CREATE INDEX IF NOT EXISTS journey_recent ON journey_events(service,fresh,action,at);
CREATE INDEX IF NOT EXISTS journey_paths ON import_links(match,at);
CREATE TABLE IF NOT EXISTS journey_arrivals(
 event INTEGER REFERENCES journey_events ON DELETE CASCADE,
 service INTEGER REFERENCES services ON DELETE CASCADE, available REAL NOT NULL,
 item INTEGER NOT NULL,
 PRIMARY KEY(event,service)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS journey_inventory_checks(
 manager INTEGER REFERENCES services ON DELETE CASCADE,
 service INTEGER REFERENCES services ON DELETE CASCADE, checked INTEGER, last_event INTEGER,
 PRIMARY KEY(manager,service)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS journey_commands(
 service INTEGER REFERENCES services ON DELETE CASCADE, kind TEXT, token TEXT,
 start REAL, end REAL, state TEXT, observed INTEGER,
 PRIMARY KEY(service,kind,token,start));
CREATE TABLE IF NOT EXISTS journey_queries(
 service INTEGER, remote INTEGER, token TEXT NOT NULL, PRIMARY KEY(service,remote),
 FOREIGN KEY(service,remote) REFERENCES prowlarr_queries(service,remote) ON DELETE CASCADE);
CREATE INDEX IF NOT EXISTS journey_query_key ON journey_queries(token);
"""


def prune(c, stamp):
    for table, field in (("journey_events", "at"), ("journey_commands", "observed"),
                         ("journey_queue", "seen"), ("journey_clients", "seen")):
        c.execute(f"DELETE FROM {table} WHERE {field}<?", (stamp-RETENTION,))


def limits(c, sid):
    row = c.execute("SELECT * FROM journey_limits WHERE service=?", (sid,)).fetchone()
    return dict(row) if row else dict(service=sid, version=0, **DEFAULTS)


def save(c, values):
    """Call inside an IMMEDIATE transaction. A settings save never touches the RSS revision."""
    sid = values["service"]
    service = c.execute("SELECT kind FROM services WHERE id=?", (sid,)).fetchone()
    if not service or service["kind"] not in MANAGERS:
        raise LookupError("Select an existing download manager.")
    previous = limits(c, sid)
    if previous["version"] != values["version"]:
        raise ValueError("Journey thresholds changed. Reopen the editor to review current values.")
    if any(type(values[k]) is not int or not 1 <= values[k] <= 1440 for k in DEFAULTS):
        raise ValueError("Choose whole numbers between 1 and 1440.")
    if previous != values:
        c.execute("INSERT OR REPLACE INTO journey_limits VALUES(?,?,?,?,?,?,?,?)",
                  (sid, previous["version"] + 1, *(values[k] for k in DEFAULTS)))
    return limits(c, sid)


def download_key(value):
    """Only join complete high-entropy download IDs. Never retain the ID again here."""
    if (isinstance(value, str) and value not in ("0"*40, "0"*64)
            and re.fullmatch(r"[a-fA-F0-9]{40}|[a-fA-F0-9]{64}", value)):
        return hashlib.sha256(value.lower().encode()).hexdigest()


def media_key(field, number):
    if type(number) is int and 0 < number < 2**53:
        return f"{field}.{number}"


def event_fields(event, raw):
    # IDs are local to the manager. Do not retain nested metadata.
    for field in ("movieId", "episodeId"):
        target = media_key(field, raw.get(field))
        if target:
            event["_target"] = target
            return


def _positive(value, stamp):
    if type(value) in (int, float) and 0 < value <= stamp + 1:
        return value


def _transfer_stage(row):
    state = str(row.get("status", "")).lower()
    if state.endswith("up") or row.get("progress") == 1 or row.get("source") == "Completed":
        return "Completed"
    if state in ("pauseddl", "stoppeddl"):
        return "Paused"
    if state in ("downloading", "forced dl", "forcedl", "forceddl", "stalleddl"):
        return "Downloading"
    return "Unknown"


def _transfers(c, sid, data, stamp, previous):
    rows = []
    for ref, row in data["torrents"].items():
        key = download_key(ref)
        if not key:
            continue
        old = c.execute("SELECT * FROM journey_clients WHERE service=? AND token=?", (sid, key)).fetchone()
        stage = _transfer_stage(row)
        added = _positive(row.get("added"), stamp)
        finished = _positive(row.get("finished"), stamp) if stage == "Completed" else None
        progress, size = row.get("progress"), row.get("bytesDone")
        comparable = old and added == old["added"]
        same = comparable and old["seen"] == previous
        moved = comparable and ((progress is not None and old["progress"] is not None and progress > old["progress"])
                          or (size is not None and old["size"] is not None and size > old["size"]))
        active = stage == "Downloading" and (row.get("speed") or 0) > 0
        advanced = stamp if moved or active else old["advanced"] if comparable else None
        moving = old["moving"] if same else None
        if not moving and (active or moved):
            moving = stamp
        idle = None
        if stage == "Downloading" and row.get("speed") == 0 and progress is not None:
            stable = same and progress == old["progress"] and size == old["size"]
            idle = old["idle"] if stable and old["idle"] is not None else stamp
        first = old["first"] if same else stamp
        rows.append((sid, key, added, finished, stamp, first, moving, progress, size, advanced, idle, stage))
    c.executemany("INSERT OR REPLACE INTO journey_clients VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", rows)


def _clients(c, stamp):
    """Active lists establish positive matches. Absence also needs every completed page."""
    clients = list(c.execute("""SELECT s.id,s.error,s.revision AS current,w.*
        FROM services s LEFT JOIN journey_watch w ON w.service=s.id
        WHERE s.enabled=1 AND s.kind='qBittorrent'"""))
    if not clients or any(not r["complete"] or r["error"] or r["revision"] != r["current"]
                          or not 0 <= stamp-r["checked"] <= CLIENT_CADENCE for r in clients):
        return None, None
    absent = [r["absenceSince"] for r in clients]
    return max(r["continuous"] for r in clients), None if None in absent else max(absent)


def _client(c, key, *, live):
    clause = "AND t.seen=w.checked" if live else ""
    return c.execute(f"""SELECT t.* FROM journey_clients t JOIN journey_watch w USING(service)
        JOIN services s ON s.id=t.service WHERE t.token=? AND s.enabled=1
        AND s.revision IS w.revision {clause} LIMIT 2""", (key,)).fetchall()


def _events(c, sid, data, stamp, baseline):
    for event in data.get("events", []):
        at = event.get("at")
        action = event["action"].lower()
        if (not at or not stamp-RETENTION <= at <= stamp+1
                or action not in (*IMPORTS, *FAILURES, "grabbed")):
            continue
        # The first poll may contain months of history. Never alert on a backfill.
        c.execute("""INSERT OR IGNORE INTO journey_events(service,remote,token,target,at,action,fresh)
                     VALUES(?,?,?,?,?,?,?)""",
                  (sid, str(event["id"]), download_key(event.get("ref")), event.get("_target"),
                   at, action, int(at > baseline)))
    commands = data.pop("_journeyCommands", [])
    c.executemany("""INSERT INTO journey_commands VALUES(?,?,?,?,?,?,?)
                     ON CONFLICT(service,kind,token,start) DO UPDATE SET
                     end=excluded.end,state=excluded.state,observed=excluded.observed
                     WHERE journey_commands.end IS NULL""", ((sid, *row, stamp) for row in commands))


def _importing(c, sid, key, stamp):
    if key:
        return c.execute("""SELECT start FROM journey_commands WHERE service=? AND kind='Import'
            AND token=? AND end IS NULL AND observed>=? ORDER BY start DESC LIMIT 1""",
            (sid, key, stamp-65)).fetchone()


def _queues(c, sid, data, stamp, previous):
    available, coverage = _clients(c, stamp)
    rows = data["queue"]
    counts = Counter(download_key(row.get("ref")) for row in rows)
    for row in rows:
        number = row.get("id")
        if type(number) is not int or number < 0:
            continue
        key = download_key(row.get("ref"))
        old = c.execute("SELECT * FROM journey_queue WHERE service=? AND item=?", (sid, number)).fetchone()
        attempt = _attempt(c, sid, key, stamp) if key else None
        comparable = (old and old["token"] == key and (not attempt or attempt["at"] <= old["seen"])
                      and (previous is None or old["seen"] == previous))
        same = comparable and old["seen"] == previous
        progress = row.get("progress")
        advanced = old["advanced"] if comparable else None
        if comparable and progress is not None and old["progress"] is not None and progress > old["progress"]:
            advanced = stamp
        states = {str(row.get(k, "")).lower() for k in ("status", "downloadState")}
        matches = _client(c, key, live=True) if key else []
        transfer = matches[0] if available is not None and len(matches) == 1 else None
        if states & {"paused", "stopped", "pauseddl", "stoppeddl"}:
            stage = "Paused"
        elif "importing" in states or _importing(c, sid, key, stamp):
            stage = "Importing"
        elif "imported" in states:
            stage = "Imported"
        elif states & {"importpending", "importblocked", "importfailed", "importqueued"}:
            stage = "Waiting for import"
        elif "downloading" in states:
            stage = "Downloading"
        else:
            stage = "Queued"
        if transfer and transfer["stage"] == "Paused" and stage in ("Queued", "Downloading"):
            stage = "Paused"
        if counts[key] > 1 and key:
            stage = "Ambiguous"
        unchanged = same and old["stage"] == stage
        since = old["since"] if unchanged else stamp
        first = old["first"] if comparable else stamp
        absent = None
        if key and coverage is not None and not matches and stage == "Downloading":
            # Any evidence of a match since the last poll also breaks the absence timer.
            last = c.execute("SELECT max(seen) FROM journey_clients WHERE token=?", (key,)).fetchone()[0]
            absent = max(coverage, old["absent"] if unchanged and old["absent"] else stamp, last or 0)
        c.execute("INSERT OR REPLACE INTO journey_queue VALUES(?,?,?,?,?,?,?,?,?,?)",
                  (sid, number, key, first, stamp, since, stage, progress, advanced, absent))


def observe(c, s, data, stamp, failure=None):
    """A missing page invalidates observation clocks, not retained history."""
    sid, kind = s["id"], s["kind"]
    if kind not in (*MANAGERS, "qBittorrent"):
        return
    client = kind == "qBittorrent"
    watch = c.execute("SELECT * FROM journey_watch WHERE service=?", (sid,)).fetchone()
    previous = None
    cadence = CLIENT_CADENCE if client else CADENCE
    baseline = watch["baseline"] if watch and watch["revision"] == s["revision"] else stamp
    if (watch and watch["revision"] == s["revision"] and watch["complete"]
            and 0 <= stamp-watch["checked"] <= cadence):
        previous = watch["checked"]
    if not failure and not client:
        _events(c, sid, data, stamp, baseline)
    key = "torrents" if client else "queue"
    known = not failure and key in data
    truncated = data.get("truncated", False)
    active_truncated = data.pop("_downloadingTruncated", truncated) if client else truncated
    complete = bool(known and not data.get("partial") and not active_truncated)
    absence = None
    if client and complete and not truncated:
        absence = watch["absenceSince"] if previous is not None and watch["absenceSince"] is not None else stamp
    total = data.get("total", len(data[key])) if known else None
    growing = 0
    if known:
        if client:
            _transfers(c, sid, data, stamp, previous)
        else:
            _queues(c, sid, data, stamp, previous)
            if complete and watch and watch["total"] is not None:
                # Before triggering, flat polls break a growth sequence.
                # Once triggered, keep it open until an observed reduction.
                threshold = limits(c, sid)["backlog"]
                if total >= watch["total"] and watch["growing"] >= threshold:
                    growing = watch["growing"]
                elif previous is not None and total > watch["total"]:
                    growing = watch["growing"] + 1
    if not client and not complete and watch and watch["growing"] >= limits(c, sid)["backlog"]:
        total, growing = watch["total"], watch["growing"]
    continuous = watch["continuous"] if complete and previous is not None else stamp
    c.execute("INSERT OR REPLACE INTO journey_watch VALUES(?,?,?,?,?,?,?,?,?)",
              (sid, s["revision"], baseline, stamp, complete, continuous, total, growing, absence))


def _duration(start, end):
    return round(end-start, 3) if start is not None and end is not None and end >= start else None


def _summary(stage, since, stamp, evidence, advanced=None):
    return dict(stage=stage, since=since, elapsed=_duration(since, stamp), lastProgress=advanced,
                evidence=evidence, warnings=[])


def _unknown():
    return _summary("Unknown", None, None, "No current observation. The transfer cannot be assessed.")


def _import_for(c, sid, key, after=0):
    if not key:
        return None
    return c.execute("""SELECT e.*,l.match FROM journey_events e
        LEFT JOIN import_links l USING(service,remote)
        WHERE e.service=? AND e.token=? AND e.at>=?
        AND e.action IN (?,?,?) ORDER BY e.at DESC LIMIT 1""", (sid, key, after, *IMPORTS)).fetchone()


def _destinations(c, manager, stamp):
    """A required but offline server still constrains attribution."""
    rows = c.execute("""SELECT s.id,l.mode,i.checked FROM services s
        LEFT JOIN jelly_inventory i ON s.id=i.service AND s.revision IS i.revision
            AND i.status='Complete' AND i.checked BETWEEN ? AND ? AND s.error IS NULL AND s.enabled=1
        LEFT JOIN service_links l ON l.source=? AND l.target=s.id
        WHERE s.kind='Jellyfin' AND l.mode IS NOT 'Excluded'
        AND (s.enabled=1 OR l.mode='Required')""", (stamp-900, stamp, manager)).fetchall()
    return [s for s in rows if s["mode"] == "Required"] or rows


def _library(c, manager, stamp):
    """Negative evidence requires a fresh, complete inventory and a known destination."""
    servers = _destinations(c, manager, stamp)
    if len(servers) != 1 or not servers[0]["checked"]:
        return None
    target = servers[0]
    if c.execute("""SELECT 1 FROM jelly_items WHERE service=? AND present=1
                 AND match IS NULL LIMIT 1""", (target["id"],)).fetchone():
        return None
    # Without an explicit mapping, a successful earlier path link provides
    # evidence that a common namespace exists between the two instances.
    proof = c.execute("""SELECT 1 FROM journey_arrivals a JOIN journey_events e ON a.event=e.id
                         WHERE e.service=? AND a.service=? LIMIT 1""", (manager, target["id"])).fetchone()
    return target if target["mode"] == "Required" or proof else None


def inventory(c, sid, stamp):
    """Capture positive evidence during a manager outage, before the next scan can replace it."""
    for row in c.execute("SELECT id FROM services WHERE kind IN (?,?,?)", MANAGERS):
        _record_arrivals(c, row[0], stamp, refreshed=sid)


def _record_arrivals(c, manager, stamp, refreshed=None):
    # This runs only in the collector's write transaction. Retain the first
    # positive observation independently of the current inventory, including
    # after the video is moved, renamed or intentionally removed.
    for server in _destinations(c, manager, stamp):
        if refreshed is not None and server["id"] != refreshed:
            continue
        scan = c.execute("""SELECT v.checked FROM jelly_inventory v JOIN services s ON s.id=v.service
                       AND s.revision IS v.revision AND s.enabled=1 WHERE v.service=?
                       AND v.status IN ('Complete','Partial') AND v.checked BETWEEN ? AND ?""",
                       (server["id"], stamp-900, stamp)).fetchone()
        if not scan:
            continue
        # A scan can discover old imports, a manager poll only adds new events.
        # Do not rescan 90 days of history at the manager's 15-second cadence.
        earlier = c.execute("""SELECT last_event FROM journey_inventory_checks
                            WHERE manager=? AND service=? AND checked=?""",
                            (manager, server["id"], scan[0])).fetchone()
        latest = c.execute("SELECT coalesce(max(id),0) FROM journey_events").fetchone()[0]
        after = earlier[0] if earlier and refreshed is None else 0
        if earlier and after == latest:
            continue
        c.execute("""INSERT INTO journey_arrivals(event,service,available,item)
            SELECT e.id,i.service,i.available,i.id FROM journey_events e NOT INDEXED
            CROSS JOIN import_links l USING(service,remote)
            CROSS JOIN jelly_items i ON i.match=l.match AND i.service=?
            WHERE e.id>? AND e.service=? AND e.action IN (?,?,?) AND i.present=1 AND i.available>=l.at
              AND NOT EXISTS (SELECT 1 FROM jelly_items t WHERE t.service=i.service
                  AND t.present=1 AND t.match=i.match AND t.id!=i.id)
              AND NOT EXISTS (SELECT 1 FROM import_links j WHERE j.match=l.match
                  AND (j.remote!=l.remote OR j.service!=l.service))
            ON CONFLICT(event,service) DO UPDATE SET available=excluded.available
              WHERE excluded.item=journey_arrivals.item AND excluded.available<journey_arrivals.available""",
            (server["id"], after, manager, *IMPORTS))
        c.execute("INSERT OR REPLACE INTO journey_inventory_checks VALUES(?,?,?,?)",
                  (manager, server["id"], scan[0], latest))


def _available(c, imported, stamp):
    """One current or historical endpoint, scoped to the destinations of this manager."""
    links = []
    for server in _destinations(c, imported["service"], stamp):
        matched = c.execute("""SELECT i.* FROM jelly_items i JOIN services s ON s.id=i.service
            JOIN jelly_inventory v ON i.service=v.service AND s.revision IS v.revision
            WHERE i.service=? AND i.match=? AND i.present=1 AND s.enabled=1
              AND v.status IN ('Complete','Partial') AND v.checked BETWEEN ? AND ? LIMIT 2""",
            (server["id"], imported["match"], stamp-900, stamp)).fetchall()
        # A local video ID is never reused. Keep it even after deletion so a
        # replacement at the same path cannot inherit the original import.
        saved = c.execute("SELECT item,available FROM journey_arrivals WHERE event=? AND service=?",
                          (imported["id"], server["id"])).fetchone()
        if saved and (len(matched) != 1 or matched[0]["id"] != saved["item"]):
            links.append((None, saved["available"]))
        elif len(matched) > 1:
            return None, None
        elif matched and matched[0]["available"] >= imported["at"]:
            links.append((matched[0], None))
        elif saved:
            links.append((None, saved["available"]))
    return links[0] if len(links) == 1 else (None, None)


def _late(c, sid, stamp, settings, summary):
    due = settings["libraryDelay"] * 60
    target = _library(c, sid, stamp)
    if target is None:
        return False
    checked = target["checked"]
    # Current import IDs outlive their queue rows. Use a negative local row
    # number so an upstream item reusing a positive number cannot inherit them.
    for event in c.execute("""SELECT e.id,e.at,l.match FROM journey_events e
        JOIN import_links l USING(service,remote)
        WHERE e.service=? AND e.fresh=1 AND e.action IN (?,?,?) AND e.at<=?
          AND l.match IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM jelly_items i WHERE i.service=? AND i.present=1 AND i.match=l.match)
          AND NOT EXISTS (SELECT 1 FROM journey_arrivals a WHERE a.event=e.id AND a.service=?)
          AND NOT EXISTS (SELECT 1 FROM import_links j WHERE j.match=l.match
                           AND (j.at>l.at OR (j.at=l.at AND (j.service!=l.service OR j.remote!=l.remote))))
        ORDER BY e.at DESC LIMIT 100""", (sid, *IMPORTS, checked-due, target["id"], target["id"])):
        row = _summary("Waiting for library", event["at"], checked,
                       "Imported path absent from the last complete Jellyfin inventory.")
        row["warnings"].append("Late library update")
        summary[-event["id"]] = row
    return True


def _failures(c, sid, key):
    # A single failed event can recur in many polls. The unique event row
    # counts once. A successful import resets the attempt chain.
    if not key:
        return 0
    target = c.execute("""SELECT target FROM journey_events WHERE service=? AND token=?
        AND target IS NOT NULL ORDER BY at DESC LIMIT 1""", (sid, key)).fetchone()
    count = 0
    # Keep both lookups indexed by this attempt or target. A single OR can
    # cause a scan of all retained events for every queued transfer.
    for event in c.execute("""SELECT action,at,id FROM journey_events
             WHERE service=? AND token=? AND fresh=1 AND action!='grabbed'
             UNION ALL
             SELECT action,at,id FROM journey_events
             WHERE service=? AND target=? AND token IS NOT ? AND fresh=1 AND action!='grabbed'
             ORDER BY at DESC,id DESC LIMIT 1440""",
             (sid, key, sid, target[0] if target else None, key)):
        if event["action"] not in FAILURES:
            break
        count += 1
    return count


def _evaluate(c, sid, stamp, settings):
    watch = c.execute("""SELECT w.* FROM journey_watch w JOIN services s ON s.id=w.service
        WHERE w.service=? AND s.enabled=1 AND s.revision IS w.revision
        AND s.error IS NULL AND w.complete=1 AND w.checked BETWEEN ? AND ?""",
                      (sid, stamp-CADENCE, stamp)).fetchone()
    if not watch:
        return {}, {}
    samples = list(c.execute("SELECT * FROM journey_queue WHERE service=? AND seen=? ORDER BY item",
                             (sid, watch["checked"])))
    clients, coverage = _clients(c, stamp)
    # Gaps restart the clock for a new alert. Existing alerts require
    # evidence of recovery for their own rows, even in a mixed queue.
    opened = {}
    uncertain = {code: [] for code in WARNINGS}
    for r in c.execute("""SELECT i.code,j.item,j.captured AS opened,j.token,q.token AS current
        FROM incidents i JOIN incident_journeys j ON j.incident=i.id
        JOIN journey_queue q ON q.service=i.service AND q.item=j.item AND q.seen=?
        WHERE i.service=? AND i.closed IS NULL AND j.active=1 AND (q.token IS j.token OR q.token IS NULL)
          AND NOT EXISTS (SELECT 1 FROM journey_events e WHERE e.service=i.service
              AND e.token=j.token AND e.action='grabbed' AND e.at>j.captured)""",
        (watch["checked"], sid)):
        if r["current"] is None and r["code"] in WARNINGS[:3]+("Delayed import",):
            uncertain[r["code"]].append(r["item"])
        elif r["token"] == r["current"]:
            opened[r["code"], r["item"]] = r["opened"]
    known = set(WARNINGS)
    summary = {}
    if not _late(c, sid, stamp, settings, summary):
        known.discard("Late library update")
    for row in samples:
        key, stage, number = row["token"], row["stage"], row["item"]
        matches = _client(c, key, live=True) if key else []
        ambiguous = stage == "Ambiguous" or len(matches) > 1
        transfer = matches[0] if clients is not None and len(matches) == 1 and not ambiguous else None
        advanced = row["advanced"]
        if transfer and transfer["advanced"] is not None:
            advanced = max(advanced or 0, transfer["advanced"])
        since = row["since"]
        evidence = "Observed in the manager queue."
        flags = []
        stalled = opened.get(("Stalled download", number))
        unmatched = opened.get(("Unmatched client", number))
        delayed = opened.get(("Delayed import", number))
        moved = advanced is not None and stalled is not None and advanced > stalled
        if ambiguous:
            stage, evidence = "Ambiguous", "Several rows share this download ID."
        elif stage == "Importing":
            evidence = "The manager reports active import work."
        elif stage == "Waiting for import":
            evidence = "The manager reports a pending import."
            attempt = _attempt(c, sid, key, stamp)
            imported = _import_for(c, sid, key, attempt["at"] if attempt else row["first"])
            if imported:
                stage, since = "Imported", imported["at"]
                evidence = "A linked file import was recorded."
            elif transfer and transfer["stage"] == "Completed" and transfer["finished"]:
                since = max(since, transfer["finished"])
                evidence = "Client completion and a pending import were both observed."
            if key and stage != "Imported" and not _importing(c, sid, key, stamp):
                if delayed is not None or watch["checked"]-since >= settings["importDelay"]*60:
                    flags.append("Delayed import")
        elif stage == "Downloading":
            if not key:
                evidence = "No usable download ID. The client match is unknown."
            elif clients is None:
                evidence = "Client observations are missing, incomplete or stale."
            elif transfer is None and coverage is None:
                evidence = "Incomplete client lists. Absence cannot be confirmed."
            elif transfer is None:
                evidence = "No match in the current client lists."
                if row["absent"] is not None and (unmatched is not None or
                        watch["checked"]-max(row["absent"], coverage) >= settings["unmatched"]*60):
                    flags.append("Unmatched client")
            elif transfer["stage"] == "Completed":
                stage = "Download complete"
                since = transfer["finished"]
                evidence = "The client reports completion. Seeding can continue."
            elif transfer["stage"] == "Paused":
                stage, evidence = "Paused", "The client reports a paused transfer."
            elif transfer["stage"] != "Downloading":
                stage, evidence = "Unknown", "The client is not reporting an active download."
            elif transfer["idle"] is not None:
                pause = max(transfer["idle"], since, clients, advanced or 0)
                evidence = f"No progress and zero speed for {max(0, transfer['seen']-pause)} s."
                if transfer["seen"]-pause >= settings["stall"]*60 or (stalled is not None and not moved):
                    flags.append("Stalled download")
            else:
                evidence = "Exact client match with an active download."
        elif stage == "Paused":
            evidence = "The transfer is paused. Stall checks are suspended."
        completed = stage in ("Download complete", "Waiting for import", "Importing", "Imported")
        if stalled is not None and not (completed or stage == "Paused" or moved):
            uncertain["Stalled download"].append(number)
        if unmatched is not None and not (transfer or completed):
            uncertain["Unmatched client"].append(number)
        if delayed is not None and stage not in ("Importing", "Imported"):
            uncertain["Delayed import"].append(number)
        if ("Repeated failures", number) in opened and (ambiguous or not key):
            uncertain["Repeated failures"].append(number)
        if stage != "Imported" and not ambiguous:
            failures = _failures(c, sid, key)
            if failures >= settings["failures"]:
                flags.append("Repeated failures")
                evidence += f" {failures} distinct failures since the last successful import."
        if watch["growing"] >= settings["backlog"] and row is samples[0]:
            flags.append("Growing queue")
            evidence += (" Queue grew in the last poll." if watch["growing"] == 1
                         else f" Queue grew in {watch['growing']} consecutive polls.")
        summary[row["item"]] = dict(_summary(stage, since, stamp, evidence, advanced), warnings=flags)
    evaluated = {}
    for code in WARNINGS:
        items = [number for number, result in summary.items() if code in result["warnings"]]
        if items:
            evaluated[code] = sorted(set(items).union(uncertain[code]))
        elif code in known and not uncertain[code]:
            evaluated[code] = []
    return summary, evaluated


def alerts(c, s, stamp, summaries=None):
    sid = s["id"]
    _record_arrivals(c, sid, stamp)
    rows, result = _evaluate(c, sid, stamp, limits(c, sid))
    if summaries is not None:
        summaries.update(rows)
    return result


def annotate(c, queue, stamp, service=None, controls=None):
    settings, warnings, results = [], [], {}
    for sid, name in c.execute("""SELECT id,name FROM services WHERE kind IN (?,?,?)
                               AND (? IS NULL OR id=?) ORDER BY id""", (*MANAGERS, service, service)):
        config = limits(c, sid)
        settings.append(config)
        summaries, _ = _evaluate(c, sid, stamp, config)
        # Current warnings and historical evidence are separate. A personal
        # dismissal changes only the presentation, never the detector inputs.
        for number, summary in summaries.items():
            items = (controls or {}).get((sid, number), [])
            if items:
                summary["controls"] = items
                handled = {item["code"] for item in items
                           if item["acknowledged"] is not None or item["dismissed"] is not None}
                summary["warnings"] = [code for code in summary["warnings"] if code not in handled]
        results[sid] = summaries
        warnings.extend(dict(service=sid, name=name, id=number, journey=row)
                        for number, row in summaries.items() if row["warnings"])
    for row in queue:
        row["journey"] = results.get(row["service"], {}).get(row.get("id"), _unknown())
    return dict(journeyWarnings=warnings, journeyThresholds=settings)


def _phase(stage, evidence, start=None, end=None, state="Confirmed"):
    return dict(stage=stage, start=start, end=end, elapsed=_duration(start, end),
                evidence=evidence, state=state)


def _missing(stage, reason):
    return _phase(stage, reason, state="Unknown")


def _attempt(c, sid, key, until):
    return c.execute("""SELECT * FROM journey_events WHERE service=? AND token=?
                       AND action='grabbed' AND at<=? ORDER BY at DESC LIMIT 1""",
                     (sid, key, until)).fetchone()


def _search(c, sid, key, grab):
    # Stock indexer history often identifies a service but not a specific
    # download. Keep those observations separate from confirmed endpoints.
    at = grab["at"] if grab else None
    target = grab["target"] if grab else None
    commands = c.execute("""SELECT * FROM journey_commands
        WHERE service=? AND kind='Search' AND (token=? OR token=?) AND state='completed'
        AND start<=? AND end>=? ORDER BY start DESC LIMIT 2""",
        (sid, key, target, at, at-300 if at else None)).fetchall()
    if len(commands) == 1:
        row = commands[0]
        search = _phase("Search", "One manager search linked to this item.", row["start"], row["end"])
    else:
        search = _missing("Search", "No unique search command for this item.")
    start = search["start"] or (at-300 if at else None)
    matched = c.execute("""SELECT q.at,q.elapsed,q.kind FROM journey_queries x
        JOIN prowlarr_queries q USING(service,remote)
        WHERE q.origin=? AND x.token=? AND q.success=1 AND q.at BETWEEN ? AND ?
        ORDER BY q.at LIMIT 2""", (sid, key, start, at)).fetchall()
    if len(matched) == 1:
        row = matched[0]
        query = _phase("Indexer query", "Prowlarr reported a matching origin and download ID.",
                       row["at"], row["at"], "Confirmed")
        # A query timestamp alone does not say which endpoint of its measured interval it is.
        query["elapsed"] = row["elapsed"]/1000 if row["elapsed"] is not None else None
    else:
        count = c.execute("""SELECT count(*) FROM prowlarr_queries
                           WHERE origin=? AND at BETWEEN ? AND ?""", (sid, start, at)).fetchone()[0]
        query = (_phase("Indexer query", f"{count} nearby queries from the manager. No unique link.",
                        state="Uncertain") if count else
                 _missing("Indexer query", "No matching indexer query in retained history."))
    grabbed = (_phase("Grabbed", "Release accepted by the manager.", at, at) if grab else
               _missing("Grabbed", "No matching release event."))
    return [search, query, grabbed]


def _download(c, key, grab, imported, stamp):
    rows = _client(c, key, live=False)
    if len(rows) != 1:
        return _missing("Download", "No unique client observation for this download."), None
    transfer = rows[0]
    added, finished = transfer["added"], transfer["finished"]
    start = added or transfer["moving"]
    if ((grab and finished and finished < grab["at"]-1)
            or (grab and start and start < grab["at"]-60)
            or (finished and start and finished < start)
            or (imported and (finished or start or 0) > imported["at"]+1)):
        return _phase("Download", "Client timestamps conflict with this attempt.",
                      state="Uncertain"), None
    if start or finished:
        evidence = ("Client addition time. An exact first byte is unknown." if added else
                    "First observed transfer activity." if start else "Client reported the completion time.")
        state = "Observed" if finished or stamp-transfer["seen"] > CLIENT_CADENCE else "In progress"
        if transfer["stage"] == "Paused":
            evidence += " The client reports a pause."
            state = "Observed"
        return _phase("Download", evidence, start, finished, state), transfer
    return _missing("Download", "The client did not report a transfer interval."), transfer


def _import(c, sid, key, imported, finished, stamp):
    at = imported["at"] if imported else stamp
    runs = c.execute("""SELECT * FROM journey_commands WHERE service=? AND token=? AND kind='Import'
        AND start<=? AND start>=? AND ((end IS NOT NULL AND end>=? AND state='completed')
                OR (end IS NULL AND observed>=?))
        ORDER BY start DESC LIMIT 2""", (sid, key, at, finished or 0, at-1, stamp-65)).fetchall()
    command = runs[0] if len(runs) == 1 else None
    if command:
        start = command["start"]
        end = command["end"] or (at if imported else None)
        step = _phase("Import", "Manager import command with the same download ID.",
                      start, end, "Confirmed" if end else "In progress")
    elif imported:
        start = None
        step = _phase("Import", "File import event. The copy start is unknown.", None, at)
    else:
        start = None
        step = _missing("Import", "No identified import command or file event.")
    if finished and start is not None:
        wait = _phase("Waiting for import", "Client completion to the import command.", finished, start)
    else:
        wait = _missing("Waiting for import", "Both completion and import start are needed.")
    return [wait, step]


def _matching_imports(c, path):
    return c.execute("""SELECT e.*,l.match FROM import_links l
        JOIN journey_events e USING(service,remote)
        WHERE l.match=? ORDER BY l.at DESC LIMIT 2""", (path,)).fetchall()


def _verified(c, sid, *, item=None, job=None):
    if job is not None:
        work = c.execute("SELECT * FROM jelly_video_jobs WHERE service=? AND id=?", (sid, job)).fetchone()
        if not work:
            raise LookupError
        where, ref = "i.ref", work["ref"]
    else:
        work = None
        where, ref = "i.id", item
    video = c.execute(f"""SELECT i.* FROM jelly_items i JOIN services s ON s.id=i.service
        JOIN jelly_inventory v ON i.service=v.service AND s.revision IS v.revision
        WHERE i.service=? AND {where}=? AND i.present=1 AND s.enabled=1
        AND v.status IN ('Complete','Partial')""", (sid, ref)).fetchone()
    if work and (not video or work["conflict"] or work["kind"] not in ("Unknown", video["kind"])
                 or (work["start"] or work["observed"]) < (video["valid_from"] or 0)
                 or work["match"] and work["match"] != video["match"]):
        return None, work
    if not video:
        raise LookupError
    return video, work


def _latest_job(c, video, since):
    return c.execute("""SELECT * FROM jelly_video_jobs WHERE service=? AND ref=?
        AND conflict=0 AND (kind=? OR kind='Unknown') AND (match IS NULL OR match=?)
        AND coalesce(start,observed)>=? ORDER BY observed DESC,id DESC LIMIT 1""",
        (video["service"], video["ref"], video["kind"], video["match"],
         max(since, video["valid_from"] or 0))).fetchone()


def _scan(c, sid, start, end):
    rows = c.execute("""SELECT start,end FROM runs WHERE service=? AND task='RefreshLibrary'
                       AND start<? AND end>? ORDER BY start LIMIT 10""", (sid, end, start)).fetchall()
    return [_phase("Library scan", "Concurrent scan. Timing cannot attribute a scan to one file.",
                   r["start"], r["end"], "Observed") for r in rows]


def _history(c, sid, key, before):
    # Expose only fixed categories, never an arbitrary event or source message.
    result = []
    for row in c.execute("""SELECT at,action FROM journey_events WHERE service=? AND token=?
            AND action IN (?,?,?,'grabbed') AND at<? ORDER BY at DESC LIMIT 20""",
                         (sid, key, *FAILURES, before)):
        label = "Previous grab" if row["action"] == "grabbed" else "Failed attempt"
        result.append(_phase(label, "Earlier event with the same download ID.", row["at"], row["at"]))
    return result[::-1]


def _trace(c, stamp, summary, *, sid=None, key=None, imported=None, video=None, job=None, saved=None):
    stages = []
    sources = set()
    if sid:
        sources.add(sid)
    grab = _attempt(c, sid, key, imported["at"] if imported else stamp)
    if grab:
        stages.extend(_history(c, sid, key, grab["at"]))
    start = _search(c, sid, key, grab)
    stages.extend(start)
    download, transfer = _download(c, key, grab, imported, stamp)
    stages.append(download)
    if transfer:
        sources.add(transfer["service"])
    wait, copy = _import(c, sid, key, imported, download["end"], stamp)
    stages.extend([wait, copy])
    first = next((r["start"] for r in [*start, download, copy] if r["start"] is not None), None)
    available = video["available"] if video else saved
    if video:
        sources.add(video["service"])
        stages.append(_phase("Library available", "First confirmed Jellyfin observation of this item.",
                             available, available, "Observed"))
        if not job:
            job = _latest_job(c, video, imported["at"] if imported else 0)
    elif saved is not None:
        stages.append(_phase("Library available", "Previously verified in the target library.",
                             saved, saved, "Observed"))
    else:
        stages.append(_missing("Library available", "No unique item linked to this import."))
    scan_start = first or (imported["at"] if imported else None) or available
    observed_end = max(available or 0, job["observed"] if job else 0, copy["end"] or 0)
    if video and scan_start and observed_end:
        stages.extend(_scan(c, video["service"], scan_start-1, observed_end+1))
    generation = None
    if job:
        sources.add(job["service"])
        state = "Confirmed" if job["end"] else "In progress" if job["result"] == "Processing" else "Unknown"
        evidence = job["result"] + (". Verified Jellyfin video ID." if video else ". Video identity unverified.")
        work = _phase("Trickplay", evidence, job["start"], job["end"], state)
        generation = work["elapsed"]
        stages.append(work)
    else:
        stages.append(_missing("Trickplay", "No verified video job. A preview is not a recorded job."))
    last = max(available or 0, job["end"] if job and job["end"] else 0) or None
    # Never substitute a task percentage or sum parallel work durations.
    complete = last if not job or job["end"] else None
    left = first or scan_start or (job["start"] if job else None)
    if left:
        right = observed_end or stamp
        for service in sorted(sources):
            for gap in c.execute("""SELECT at,until FROM gaps WHERE service=? AND at<=? AND until>=?
                                 ORDER BY at LIMIT 20""", (service, right, left)):
                stages.append(_phase("Collection gap", "No continuous observations from this source.",
                                     max(left, gap["at"]), min(right, gap["until"]), "Gap"))
    return dict(summary, stages=stages, availabilityTime=_duration(first, available),
                generationTime=generation, totalTime=_duration(first, complete))


def detail(c, service, item, stamp, summaries=None):
    if summaries is None:
        summaries, _ = _evaluate(c, service, stamp, limits(c, service))
    summary = summaries.get(item, _unknown())
    video = None
    if item < 0:
        imported = c.execute("""SELECT e.*,l.match FROM journey_events e
            JOIN import_links l USING(service,remote) WHERE e.service=? AND e.id=?""",
                             (service, -item)).fetchone()
        if not imported:
            raise LookupError
        key = imported["token"]
    else:
        queue = c.execute("SELECT * FROM journey_queue WHERE service=? AND item=?",
                          (service, item)).fetchone()
        if not queue:
            raise LookupError
        key = queue["token"]
        grab = _attempt(c, service, key, stamp)
        imported = _import_for(c, service, key, grab["at"] if grab else 0)
        if imported and c.execute("""SELECT count(*) FROM journey_events WHERE service=? AND token=?
                 AND action IN (?,?,?) AND at>=?""", (service, key, *IMPORTS, grab["at"] if grab else 0)).fetchone()[0] != 1:
            imported = None
    saved = None
    if imported and imported["match"] and len(_matching_imports(c, imported["match"])) == 1:
        video, saved = _available(c, imported, stamp)
    return _trace(c, stamp, summary, sid=service, key=key, imported=imported, video=video, saved=saved)


def video(c, service, stamp, *, item=None, job=None):
    selected, work = _verified(c, service, item=item, job=job)
    imported = None
    if selected and selected["match"]:
        candidates = _matching_imports(c, selected["match"])
        if (len(candidates) == 1 and candidates[0]["at"] <= selected["available"]
                and (not work or candidates[0]["at"] <= (work["start"] or work["observed"]))):
            target, _ = _available(c, candidates[0], stamp)
            if target and target["id"] == selected["id"]:
                imported = candidates[0]
    if selected:
        summary = _summary("Library available", selected["available"], stamp,
                           "A preview may still be generating.")
    else:
        summary = _unknown()
    return _trace(c, stamp, summary, sid=imported["service"] if imported else None,
                  key=imported["token"] if imported else None, imported=imported, video=selected, job=work)
