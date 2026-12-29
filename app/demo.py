"""Private, synthetic observation source. No network clients, credentials or delivery targets."""
import asyncio
import json
import logging
import secrets
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict

from . import anomalies, byparr, capabilities, collector, jellyfin, journey, rss, store

router = APIRouter(prefix="/api/demo")
DAY = 86400
KINDS = {1: "Sonarr", 2: "Radarr", 3: "Whisparr", 4: "qBittorrent",
         5: "Jellyfin", 6: "Prowlarr", 7: "Byparr"}
SCANS = {"scan": "RefreshLibrary", "trickplay": "RefreshTrickplayImages"}


class Scenario(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action: Literal["offline", "stalled", "timeout", "conflict", "scan", "trickplay", "recover", "reset"]
    confirm: bool = False
    revision: str | None = None


def _check(c, *, initial=False):
    """Fail closed even if invoked outside the web middleware, or on a mixed volume."""
    if store.get(c, "operating_mode") != "demo":
        raise HTTPException(403, "Demo Mode is not enabled.")
    revision = store.get(c, "demo_revision")
    expected = {} if initial else {sid: (kind, kind, "", revision, 1) for sid, kind in KINDS.items()}
    actual = {sid: tuple(values) for sid, *values in
              c.execute("SELECT id,kind,name,url,revision,enabled FROM services")}
    wrong_revision = bool(revision) if initial else not revision
    if (actual != expected or wrong_revision or rss.read(c)
            or c.execute("SELECT 1 FROM destinations UNION ALL SELECT 1 FROM outbox LIMIT 1").fetchone()):
        raise HTTPException(409, "Demo storage mismatch. Check the dedicated demo volume.")


def _job(start, end):
    return dict(jellyfin.job(start, end, "Demo", "Completed", str(start)),
                processed=4, skipped=1, sized=4, bytes=7_800_000_000,
                trigger="Scheduled task", decode="Hardware", encode="Software")


def _history(c, now):
    """Build bounded example history directly in the new demo database."""
    end = now // 60 * 60
    start = end - 30 * DAY
    c.execute("""WITH RECURSIVE ticks(t) AS (
        SELECT ? UNION ALL SELECT t+60 FROM ticks WHERE t+60<?)
        INSERT INTO coverage_minutes SELECT id,t,t+5,0,0,0,0 FROM services CROSS JOIN ticks""",
              (start, end))
    c.execute("""INSERT INTO performance_checks(service,at,status,latency_ms,disconnected,task_available)
        SELECT service,sampled,1,10+service*2+minute/600%25,0,service IN (1,2,3,5)
        FROM coverage_minutes WHERE minute%600=0""")
    # Use the same sample and counter keys. The live generator continues these counters.
    c.executemany("INSERT INTO samples VALUES(4,?,?,?,2)",
                  ((at, *_rates(at)) for at in range(start, end, 300)))
    c.execute("INSERT INTO transfer_counters SELECT service,at,at*9000000,at*500000 FROM samples")
    for day in range(30):
        base = start + day*DAY
        sid = 1 + day%3
        outage = base + 2400
        c.execute("INSERT INTO gaps VALUES(?,?,?)", (sid, outage, outage+300))
        c.execute("""UPDATE coverage_minutes SET failed=sampled,sampled=0
                     WHERE service=? AND minute>=? AND minute<?""", (sid, outage, outage+300))
        c.execute("""UPDATE performance_checks SET status=-1,disconnected=1,latency_ms=NULL
                     WHERE service=? AND at>=? AND at<?""", (sid, outage, outage+300))
        c.execute("""INSERT INTO incidents(service,code,opened,closed)
                     VALUES(?,'Service unavailable',?,?)""", (sid, outage, outage+300))
        c.execute("""INSERT INTO byparr_intervals(service,start,at,amount) VALUES(7,?,?,?)""",
                  (base+4200, base+4260, 1+day%4))
        for hour in range(24):
            at = base + hour*3600
            c.execute("""INSERT INTO prowlarr_queries VALUES(6,?,?,1,'Sonarr',1,'RSS',?,?,'TV')""",
                      (at, at, hour != 5, 120+hour*12))
            for source in (1, 2, 3):
                due = at + (source-1)*600 + 300
                skipped = hour == 1
                c.execute("INSERT INTO rss_slots VALUES(?,?,?,'demo',?)",
                          (source, due, due, "Blackout" if skipped else "Would run"))
                # Simulated native observations are separate from hypothetical decisions.
                begin = at+300 if source == 2 and hour%6 == 0 else due
                c.execute("INSERT INTO runs VALUES(?,'RssSync',?,?,'Observed')",
                          (source, begin, begin+10+hour%9))
            if hour % 3 == 0:
                c.executemany("INSERT INTO events VALUES(?,?,?,?,?)", (
                    (sid, str(at+i), at+1200+i*240, action, f"{at:040x}")
                    for i, action in enumerate(("grabbed", "downloadFolderImported"))))
                c.execute("INSERT INTO runs VALUES(5,'RefreshLibrary',?,?,'Completed')", (at+1500, at+1540))
                c.execute("INSERT INTO runs VALUES(5,'RefreshTrickplayImages',?,?,'Completed')",
                          (at+1560, at+1690))
                c.execute("""INSERT INTO jelly_jobs(service,start,end,source,result,fingerprint,
                            processed,skipped,sized,bytes,trigger,decode,encode)
                            VALUES(5,:start,:end,:source,:result,:fingerprint,:processed,:skipped,
                                   :sized,:bytes,:trigger,:decode,:encode)""", _job(at+1570, at+1680))
    c.execute("INSERT INTO byparr_baseline VALUES(7,?,?,0,NULL)", (end, end-900))


def seed(c):
    """Run once, after setting operating_mode, in the setup transaction."""
    _check(c, initial=True)
    revision = secrets.token_hex(16)
    stamp = store.now()
    cipher = store.crypto()
    c.executemany("""INSERT INTO services(id,kind,name,url,token,enabled,revision)
                     VALUES(?,?,?,'',?,1,?)""",
                  ((sid, kind, kind, cipher.encrypt(b""), revision) for sid, kind in KINDS.items()))
    store.put(c, "demo_revision", revision)
    store.put(c, "demo_controls", secrets.token_hex(16))
    store.put(c, "demo_origin", str(stamp))
    store.put(c, "demo_rss_cursor", str(stamp//60*60))
    store.put(c, "demo_pruned", str(stamp))
    _history(c, stamp)
    _advance(c, stamp, {})


def _rates(at):
    return 7_000_000 + (at//10 % 19)*220_000, 310_000 + (at//10 % 11)*38_000


def _transfer(sid, at, stalled):
    start = at - (at + sid*70) % 300
    progress = (at - start) / 300
    ref = f"{start:040x}"
    speed = 0 if stalled else _rates(at)[0]//2
    return (dict(id=start, ref=ref, added=start, status="Stalled" if stalled else "Downloading",
                 downloadState="downloading", progress=progress, warning=stalled),
            dict(_item=sid, added=start, source="Downloading", progress=progress, finished=None,
                 speed=speed, eta=None if stalled else 300-(at-start),
                 status="stalledDL" if stalled else "downloading"))


def _manager(sid, stamp, state, queue):
    conflict = stamp < state.get("conflict", 0) and sid in (1, 2)
    offset = 300 if conflict else 300+(sid-1)*600
    start = stamp - (stamp-offset-20)%3600 - 20
    if conflict:
        start = state["conflict"]-120-20
    events = []
    for row in queue:
        at = row["added"]
        events.extend([dict(id=at, action="grabbed", at=at, ref=row["ref"]),
                       dict(id=at-1, action="downloadFolderImported", at=at-1, ref=f"{at-300:040x}")])
    return dict(queue=queue, total=len(queue), missing=2*sid, cutoff=sid, checksAt=stamp,
                events=events, health=0, tasks=[dict(key="RssSync", start=start, end=start+15,
                result="Observed", interval=60, next=start+3600, state=None, progress=None)])


def _library(stamp, state):
    tasks, jobs = [], []
    for action, key in SCANS.items():
        started = state.get(action, 0)
        duration = 40 if action == "scan" else 90
        running = started <= stamp < started+duration
        # A fresh example starts part-way through so the effect is visible immediately.
        latest = stamp - (stamp-duration)%3600 - duration
        if started and not running:
            latest = max(latest, started)
        if action == "trickplay":
            jobs.append(_job(latest, latest+duration))
        tasks.append(dict(key=key, start=latest, end=latest+duration, result="Completed",
                          interval=60, next=latest+3600, state="Running" if running else "Idle",
                          progress=round(100*(stamp-started)/duration) if running else None))
    return dict(tasks=tasks, _jobs=jobs, playing=2, transcoding=1, paused=0,
                _play=[("demo-play", "Playback", 2, None), ("demo-transcode", "Transcode", 1, None)])


def _advance(c, stamp, state):
    """Only call the collector's local observation writer, never its service client."""
    age = stamp - int(store.get(c, "demo_origin"))
    if state.get("offline", 0) > stamp:
        offline = True
    else:
        offline = stamp >= state.get("recovered", 0) and 510 <= age%1200 < 555
    stalled = stamp < state.get("stalled", 0)
    transfers = {1: _transfer(1, state["stalled"]-120 if stalled else stamp, stalled),
                 2: _transfer(2, stamp, False)}
    down, up = _rates(stamp)
    timeouts = state.get("timeouts", 0)
    requests = max(1, 600 + age//10)
    data = {
        4: dict(down=down, up=up, active=2, connection="connected",
                counters=(stamp*9_000_000, stamp*500_000),
                torrents={q["ref"]: t for q, t in transfers.values()}),
        5: _library(stamp, state),
        6: dict(prowlarr=dict(indexers=[dict(id=1, name="Demo indexer", state="Available", blockedUntil=None)]),
                _queries=[(stamp, stamp, 1, "Sonarr", 1, "RSS", 1, 140, "TV")]),
        7: dict(byparr=dict(active=1, capacity=4, queue=0, queueLimit=15, waitSeconds=.02,
                           durationSeconds=2, requests={"200": requests, "408": timeouts},
                           successRate=100*requests/(requests+timeouts), memoryBytes=190_000_000,
                           memoryLimit=512_000_000, stops=0)),
    }
    for sid in (1, 2, 3):
        data[sid] = _manager(sid, stamp, state, [transfers[sid][0]] if sid in transfers else [])
    for s in c.execute("SELECT * FROM services ORDER BY id=4 DESC,id").fetchall():
        sid = s["id"]
        report = capabilities.Report(s["kind"], "Demo")
        for key in report.keys:
            report.record(key)
        sample = report.finish(data[sid])
        sample["_latencyMs"] = 12 + sid*2 + stamp//10%13
        failure = "Simulated connection failure" if sid == 3 and offline else None
        collector.persist(c, s, sample, failure)
    # Continue the hypothetical decisions in the demo timeline with no runnable
    # plan or control worker. Do not invent observations during a restart gap.
    cursor = int(store.get(c, "demo_rss_cursor"))
    origin = int(store.get(c, "demo_origin"))//60*60
    if stamp//60*60 > cursor:
        minute = stamp//60*60
        offset = minute - origin
        for sid in (1, 2, 3):
            if offset%3600 == 300 + (sid-1)*600:
                decision = "Blackout" if offset//3600%24 == 1 else "Would run"
                c.execute("INSERT OR IGNORE INTO rss_slots VALUES(?,?,?,'demo',?)",
                          (sid, minute, stamp, decision))
        store.put(c, "demo_rss_cursor", str(minute))
    store.put(c, "demo_state", json.dumps(state))


def _prune(c, stamp):
    cutoff = stamp - 30*DAY
    for table, field in (("coverage_minutes", "minute"), ("performance_checks", "at"),
                         ("download_progress", "minute"), ("performance_dirty", "start"),
                         ("runs", "end"), ("samples", "at"), ("events", "at"),
                         ("incidents", "closed"), ("operations", "at"), ("gaps", "until"),
                         ("jelly_jobs", "end"), ("jelly_play", "end"), ("rss_slots", "due"),
                         ("prowlarr_queries", "at")):
        c.execute(f"DELETE FROM {table} WHERE {field}<?", (cutoff,))
    anomalies.prune(c, stamp)
    byparr.prune(c, cutoff)
    journey.prune(c, stamp)
    store.put(c, "demo_pruned", str(stamp))


def tick():
    with store.db() as c:
        c.execute("BEGIN IMMEDIATE")
        if store.get(c, "operating_mode") != "demo" or not store.get(c, "demo_revision"):
            return
        _check(c)
        stamp = store.now()
        _advance(c, stamp, json.loads(store.get(c, "demo_state")))
        if stamp - int(store.get(c, "demo_pruned")) >= 3600:
            _prune(c, stamp)
        collector.heartbeat = rss.heartbeat = stamp


async def loop():
    while True:
        try:
            await asyncio.to_thread(tick)
        except Exception:
            logging.getLogger("uvicorn.error").error("Demo update failed. Check demo storage.")
        await asyncio.sleep(10)


@router.get("/state")
def controls():
    with store.db() as c:
        c.execute("BEGIN")
        _check(c)
        return {"revision": store.get(c, "demo_controls"), "now": store.now()}


@router.post("/scenario")
def scenario(item: Scenario):
    with store.db() as c:
        c.execute("BEGIN IMMEDIATE")
        _check(c)
        if (item.action == "reset" or item.revision is not None) and item.revision != store.get(c, "demo_controls"):
            raise HTTPException(409, "Demo changed. Reopen Demo controls to review the latest state.")
        if item.action == "reset":
            if not item.confirm:
                raise HTTPException(409, "Confirm the reset of demo observations.")
            cipher = store.crypto()
            if any(cipher.decrypt(row[0]) for row in c.execute("SELECT token FROM services")):
                raise HTTPException(409, "Unexpected credentials. Check demo storage.")
            # Foreign-key cascades only touch the verified synthetic services.
            c.execute("DELETE FROM services")
            c.execute("DELETE FROM settings WHERE k='demo_revision'")
            seed(c)
        else:
            stamp = store.now()
            state = json.loads(store.get(c, "demo_state"))
            if item.action == "timeout":
                state["timeouts"] = state.get("timeouts", 0) + 3
            elif item.action == "recover":
                state.update(offline=0, stalled=0, conflict=0, recovered=stamp+60)
            elif item.action in SCANS:
                state[item.action] = stamp-10
            else:
                state[item.action] = stamp+120
            _advance(c, stamp, state)
            store.put(c, "demo_controls", secrets.token_hex(16))
        return {"ok": True, "revision": store.get(c, "demo_controls"), "now": store.now()}
