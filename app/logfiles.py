"""Private event projections. Never copy stdout, request data or arbitrary text."""
import base64
import io
import json
import os
import re
import shutil
import stat
import sqlite3
import threading
import zipfile
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, ConfigDict

from . import VERSION, capabilities, operations, store

router = APIRouter(prefix="/api/system")
MIB = 1024 ** 2
ROTATE = MIB
RESERVE = 16 * MIB
LOCK = threading.Lock()
FILENAME = re.compile(r"insightarr-([0-9]{10})-([0-9]{6})\.log")
REFERENCE = re.compile(r"(op-[0-9]{1,19}|rss-[0-9]{1,19}-[0-9]{1,12})")
DEFAULTS = dict(days=14, mib=100, debugUntil=0, revision=0)
RSS = ("Blackout", "Would run", "Submitted", "Missed", "Paused", "Unavailable", "Blocked",
       "Unconfirmed", "Pending", "Sending", "Skipped")
EVIDENCE = ("Accepted", "Running", "Completed", "Failed", "Unconfirmed")
# Only tuples in this immutable vocabulary can enter a file or leave the server.
VOCAB = set(operations.KINDS.values())
for outcome in RSS:
    for state in ("", *EVIDENCE):
        level = ("Error" if state == "Failed" else "Warning" if state == "Unconfirmed"
                 or outcome not in ("Blackout", "Would run", "Submitted") else "Info")
        VOCAB.add((level, "Scheduler", "RSS decision · " + outcome + (" · " + state if state else "")))
DEBUG = {("Debug", component, "Heartbeat " + status) for component in ("Collector", "Scheduler")
         for status in ("current", "overdue", "pending")}
VOCAB.update(DEBUG)
COMPONENTS = sorted({x[1] for x in VOCAB})
MESSAGES = {entry[2]: entry for entry in VOCAB}
for action in operations.ACTIONS:
    key = operations.KINDS["schedule"]
    MESSAGES[key[2] + " · " + action] = key


def safe_message(message):
    # Exclude recipient numbers even in the event summary. Match fixed messages
    # rather than attempting to redact an unknown string after the fact.
    return MESSAGES.get(message.partition(" · Destination #")[0])


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    days: Literal[7, 14, 30]
    mib: Literal[25, 50, 100, 150, 200, 250]
    debugMinutes: Literal[0, 15, 60, 240] | None = None
    revision: int


def settings(c):
    return json.loads(store.get(c, "log_settings", "null")) or DEFAULTS.copy()


@contextmanager
def directory():
    # Keep every operation relative to one directory descriptor. Never traverse
    # caller-provided paths, even when the persistent volume has been altered.
    path = store.ROOT / "logs"
    path.mkdir(mode=0o700, exist_ok=True)
    folder = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        yield folder
    finally:
        os.close(folder)


def inventory(folder):
    files = []
    for name in sorted(os.listdir(folder), reverse=True):
        match = FILENAME.fullmatch(name)
        if not match:
            continue
        meta = os.stat(name, dir_fd=folder, follow_symlinks=False)
        if not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1:
            continue
        files.append(dict(name=name, start=int(match[1]), end=int(meta.st_mtime), size=meta.st_size))
    return files


def prune(folder, files, cfg, now, incoming=0):
    size = sum(f["size"] for f in files) + incoming
    cutoff = now - cfg["days"] * 86400
    while files and (files[-1]["start"] <= cutoff or size > cfg["mib"] * MIB):
        old = files.pop()
        os.unlink(old["name"], dir_fd=folder)
        size -= old["size"]


@contextmanager
def opened(folder, name, writing=False, create=False):
    flags = os.O_WRONLY | os.O_APPEND if writing else os.O_RDONLY
    if create:
        flags |= os.O_CREAT | os.O_EXCL
    fd = os.open(name, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=folder)
    with os.fdopen(fd, "ab" if writing else "rb") as stream:
        meta = os.fstat(fd)
        if not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1 or meta.st_size > ROTATE:
            raise OSError("Unrecognized log")
        yield stream


def append(folder, files, cfg, now, data):
    if len(data) > ROTATE:
        raise OSError("Log batch exceeds rotation size")
    prune(folder, files, cfg, now, len(data))
    if shutil.disk_usage(store.ROOT).free < RESERVE + len(data):
        raise OSError("Log reserve reached")
    latest = files[0] if files else None
    new = not latest or latest["size"] + len(data) > ROTATE or latest["start"] // 86400 != now // 86400
    if new:
        seq = int(FILENAME.fullmatch(latest["name"])[2]) + 1 if latest and latest["start"] == now else 0
        name = f"insightarr-{now:010d}-{seq:06d}.log"
    else:
        name = latest["name"]
    with opened(folder, name, writing=True, create=new) as stream:
        stream.write(data)


def line(stamp, ref, fields):
    if fields not in VOCAB or (not REFERENCE.fullmatch(ref) and not (ref == "-" and fields in DEBUG)):
        return b""
    return ("\t".join((str(stamp), ref, *fields)) + "\n").encode()


def rows(folder, name):
    # Revalidate on read. A broken final record or foreign data is never echoed.
    with opened(folder, name) as stream:
        data = stream.read(ROTATE + 1)
    if len(data) > ROTATE:
        raise OSError("Oversize log")
    for raw in reversed(data.split(b"\n")):
        if not raw or len(raw) > 256:
            continue
        parts = raw.decode("utf-8", "replace").split("\t")
        if len(parts) != 5 or not re.fullmatch("[0-9]{10}", parts[0]):
            continue
        at, ref, level, component, message = parts
        if line(at, ref, tuple(parts[2:])):
            yield dict(at=int(at), ref=ref, level=level, component=component, message=message)


def collect(c, now, cfg):
    """Project committed events only. An interrupted write can repeat a reference."""
    from . import collector, rss
    from .rss_health import UNCERTAIN_AFTER
    state = json.loads(store.get(c, "log_cursor", "{}"))
    output = bytearray()
    last = state.get("op", 0)
    for ident, message in c.execute(
            "SELECT id,message FROM operations WHERE id>? AND at>=? ORDER BY id LIMIT 500",
            (last, now - cfg["days"] * 86400 if state else operations.started)):
        last = ident
        fields = safe_message(message)
        if fields:
            output.extend(line(now, f"op-{ident}", fields))
    # Revisit recent decisions to pick up delayed acknowledgements and completions.
    recent = {}
    for sid, due, outcome, evidence in c.execute(f"""
        SELECT r.service, r.due, r.outcome, {operations.EVIDENCE}
        FROM rss_slots r LEFT JOIN rss_execution e USING(service,due)
        WHERE r.due BETWEEN ? AND ?""", (now - UNCERTAIN_AFTER, now - 7200, now)):
        ref = f"rss-{sid}-{due}"
        if outcome not in RSS or (evidence and evidence not in EVIDENCE):
            continue
        recent[ref] = [outcome, evidence]
        if state.get("rss", {}).get(ref) != recent[ref]:
            msg = "RSS decision · " + outcome + (" · " + evidence if evidence else "")
            output.extend(line(now, ref, MESSAGES[msg]))
    if cfg["debugUntil"] > now:
        for component, beat in (("Collector", collector.heartbeat), ("Scheduler", rss.heartbeat)):
            status = "pending" if not beat else "overdue" if now - beat >= 90 else "current"
            output.extend(line(now, "-", ("Debug", component, "Heartbeat " + status)))
    cursor = dict(op=last, rss=recent)
    return output, cursor if cursor != state else None


# A full disk, read-only log directory or missed tick must not block collection.
unavailable = False


def flush():
    global unavailable
    with LOCK:
        try:
            now = store.now()
            with store.db() as c:
                c.execute("BEGIN")
                cfg = settings(c)
                data, cursor = collect(c, now, cfg)
            with directory() as folder:
                files = inventory(folder)
                if data:
                    append(folder, files, cfg, now, data)
                else:
                    prune(folder, files, cfg, now)
            if cursor:
                with store.db() as c:
                    store.put(c, "log_cursor", json.dumps(cursor))
            unavailable = False
        except (OSError, sqlite3.Error):
            unavailable = True


@router.post("/logs/settings")
def update(value: Settings):
    global unavailable
    with LOCK:
        with store.db() as c:
            c.execute("BEGIN IMMEDIATE")
            from . import users
            users.recheck(c)
            cfg = settings(c)
            if value.revision != cfg["revision"]:
                raise HTTPException(409, "Settings changed in another session. Cancel and reopen Settings.")
            cfg.update(days=value.days, mib=value.mib, revision=cfg["revision"] + 1)
            if value.debugMinutes is not None:
                cfg["debugUntil"] = store.now() + value.debugMinutes * 60 if value.debugMinutes else 0
            store.put(c, "log_settings", json.dumps(cfg))
        try:
            with directory() as folder:
                prune(folder, inventory(folder), cfg, store.now())
        except OSError:
            unavailable = True
        return cfg


@router.get("/logs")
def logs(file: str = "", ref: str = "", hours: int = 0, level: str = "", component: str = "",
         offset: int = 0, desc: bool = True):
    if (hours not in (0, 1, 24, 168, 720) or not 0 <= offset < 10_000_000 or
            (ref and not REFERENCE.fullmatch(ref)) or (component and component not in COMPONENTS) or
            level not in ("", "Debug", "Info", "Warning", "Error")):
        raise HTTPException(400, "Invalid log filter")
    now = store.now()
    with store.db() as c:
        cfg = settings(c)
        summary = operations.events(c, now, hours=2160, ref=ref)["rows"] if ref else []
    event = safe_message(summary[0]["message"]) if summary else None
    result = dict(settings=cfg, files=[], rows=[], more=False, components=COMPONENTS,
                  event=event[2] if event else None, unavailable=unavailable, now=now)
    try:
        with LOCK, directory() as folder:
            files = inventory(folder)
            result["files"] = files
            if file and file not in {f["name"] for f in files}:
                raise HTTPException(404, "Log expired or unavailable. Reset the filters.")
            since = now - hours * 3600 if hours else 0
            for f in files if desc else reversed(files):
                if (file and file != f["name"]) or f["end"] < since:
                    continue
                entries = rows(folder, f["name"])
                for entry in entries if desc else reversed(list(entries)):
                    if (entry["at"] < since or (ref and entry["ref"] != ref) or
                            (level and entry["level"] != level) or
                            (component and entry["component"] != component)):
                        continue
                    if offset:
                        offset -= 1
                    elif len(result["rows"]) == 100:
                        result["more"] = True
                        return result
                    else:
                        result["rows"].append(entry)
    except OSError:
        result["unavailable"] = True
    return result


@router.get("/logs/download")
def download(file: str):
    try:
        with LOCK, directory() as folder:
            if file not in {f["name"] for f in inventory(folder)}:
                raise HTTPException(404, "Log expired or unavailable")
            lines = []
            for item in rows(folder, file):
                at = datetime.fromtimestamp(item["at"], tz=timezone.utc).isoformat()
                lines.append("\t".join((at, item["level"], item["component"], item["ref"], item["message"])))
    except OSError:
        raise HTTPException(503, "Log unavailable") from None
    return Response("\n".join(reversed(lines)) + "\n", media_type="text/plain",
                    headers={"Content-Disposition": f'attachment; filename="{file}"'})


GROUPS = ("application", "services", "collection", "coverage", "scheduler", "errors", "compatibility")
TYPES = {"Radarr", "Sonarr", "Whisparr", "qBittorrent", "Jellyfin", "Prowlarr", "Byparr"}


def service_version(value):
    # Drop free-form build suffixes. Treat a plausible IPv4 literal as unknown.
    if not isinstance(value, str) or not re.fullmatch(r"v?[0-9]{1,6}(\.[0-9]{1,6}){1,3}", value):
        return None
    if value.count(".") == 3 and all(int(part) <= 255 for part in value.lstrip("v").split(".")):
        return None
    return value


def diagnostics_data(c, groups, now):
    from . import collector, rss
    output = {"generatedAt": datetime.fromtimestamp(now, tz=timezone.utc).isoformat()}
    if "application" in groups:
        mode = store.get(c,"operating_mode")
        output["application"] = dict(version=VERSION,
            operatingMode=mode if mode in ("monitoring","scheduling","demo") else "Unknown",
            schema=c.execute("PRAGMA user_version").fetchone()[0],
            databaseBytes=c.execute("PRAGMA page_size").fetchone()[0]*c.execute("PRAGMA page_count").fetchone()[0])
    if "scheduler" in groups:
        mode = rss.read(c).get("mode", "Off")
        output["scheduler"] = dict(mode=mode if mode in ("Managed", "Dry Run", "Recovery", "Off") else "Unknown",
                                   heartbeatAgeSeconds=now - rss.heartbeat if rss.heartbeat else None)
    if "collection" in groups:
        output["collection"] = dict(heartbeatAgeSeconds=now - collector.heartbeat if collector.heartbeat else None,
                                    instances={})
    for key in ("services", "coverage", "errors", "compatibility"):
        if key in groups:
            output[key] = {}
    stop = now // 60 * 60
    for i, row in enumerate(c.execute(
            "SELECT id,kind,enabled,checked,success,error,snapshot FROM services ORDER BY id"), 1):
        key = f"Instance {i}"
        error, age = row["error"], now - row["success"] if row["success"] else None
        if "collection" in groups:
            state = ("disabled" if not row["enabled"] else "partial" if error == capabilities.PARTIAL
                     else "failed" if error else "unknown" if age is None else "current" if 0 <= age < 90 else "stale")
            output["collection"]["instances"][key] = dict(state=state, lastSuccessAgeSeconds=age)
        if "errors" in groups and error:
            output["errors"][key] = ("PARTIAL" if error == capabilities.PARTIAL else {
                capabilities.DENIED: "DENIED", capabilities.UNSUPPORTED: "UNSUPPORTED"
            }.get(capabilities.failure(error), "UNAVAILABLE"))
        if "coverage" in groups:
            observed, failed = c.execute("""SELECT count(*) FILTER(WHERE sampled>0),
                   count(*) FILTER(WHERE failed>0) FROM coverage_minutes
                   WHERE service=? AND minute>=? AND minute<?""", (row["id"], stop-86400, stop)).fetchone()
            output["coverage"][key] = dict(observedMinutes=observed, failedMinutes=failed, windowMinutes=1440)
        if "services" in groups or "compatibility" in groups:
            snapshot = json.loads(row["snapshot"] or "{}")
            if "services" in groups:
                output["services"][key] = dict(type=row["kind"] if row["kind"] in TYPES else "Unknown",
                                                version=service_version(snapshot.get("version")))
            if "compatibility" in groups:
                report = capabilities.present(row, snapshot)
                output["compatibility"][key] = {f["id"]: f["status"] for f in report.get("features", [])
                    if f.get("id") in capabilities.LABELS and f.get("status") in capabilities.DETAILS}
    return output


def summary(data, depth=0):
    for key, value in data.items():
        name = "  " * depth + key
        if isinstance(value, dict) and value:
            yield name
            yield from summary(value, depth + 1)
        else:
            yield name + " · " + ("Unknown" if value is None else "None recorded" if value == {} else str(value))


@router.get("/diagnostics")
def diagnostics(groups: str = ",".join(GROUPS)):
    selected = set(groups.split(","))
    if not selected.issubset(GROUPS):
        raise HTTPException(400, "Select a diagnostic group")
    with store.db() as c:
        c.execute("BEGIN")
        data = diagnostics_data(c, selected, store.now())
    preview = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    text = "\n".join(summary(data)) + "\n"
    # The file downloaded in the browser contains these exact two previews.
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as packet:
        packet.writestr("diagnostics.json", preview)
        packet.writestr("summary.txt", text)
    return dict(json=preview, text=text, zip=base64.b64encode(archive.getvalue()).decode("ascii"))
