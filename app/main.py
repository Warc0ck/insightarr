import asyncio
from collections import deque
from contextlib import asynccontextmanager
import json
import hmac
import logging
import os
import re
import secrets
from fastapi import FastAPI, Request, HTTPException, Response
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from typing import Literal
from . import VERSION, review, coverage, operations, recovery, rss_health, collector, schedule, rss, rss_edit, rss_control, messages, statistics
from . import incidents, journey_actions, service_map, trickplay, journey, videos, notification_rules, alert_actions
from . import reports, report_api, analytics, history, performance, replay, anomalies, anomaly_routes, saved_views
from . import modes, demo, external, logfiles, users, oidc, subscriptions, access as grants
from .admin import local_admin
from .store import db, get, put, init, crypto, now, ROOT, password_hash, backup
from .sources import IdentityChanged, KINDS, TITLE_KINDS, fetch, probe, Invalid, validate_url, validate_url_format

auth_log = logging.getLogger("uvicorn.error")
sessions = {}
attempts = deque()
auth_lock = asyncio.Lock()


@asynccontextmanager
async def lifespan(app):
    init()
    operations.started = now()
    with db() as c:
        operations.record(c, "startup")
    async def start_workers():
        while True:
            with db() as c:
                mode = get(c, "operating_mode")
            if mode not in ("pending","demo_setup"):
                break
            collector.heartbeat = rss.heartbeat = now()
            await asyncio.sleep(0.5)
        tasks = (demo.loop,operations.watchdog) if mode == "demo" else (
            collector.loop, rss.loop, collector.delivery_loop, reports.loop, subscriptions.loop, operations.watchdog, videos.loop)
        await asyncio.gather(*(fn() for fn in tasks))

    collector.heartbeat = rss.heartbeat = now()
    workers = [asyncio.create_task(start_workers())]
    try:
        async with local_admin(local_account):
            yield
    finally:
        for worker in workers:
            worker.cancel()
        await asyncio.gather(*workers, return_exceptions=True)


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


for module in (report_api, modes, demo, external, logfiles, users, oidc, subscriptions):
    app.include_router(module.router)


@app.exception_handler(RequestValidationError)
async def validation(req, exc):
    if req.url.path == "/api/auth":
        auth_log.warning("Authentication rejected: invalid_input")
        return JSONResponse({"detail": "Check the form fields. Passwords may contain up to 256 characters."}, 422)
    return JSONResponse({"detail": "Check all required fields"}, 422)


@app.middleware("http")
async def access(req: Request, call_next):
    path = req.url.path
    if path.startswith(("/api/v1/", "/metrics")):
        return await external.access(req,call_next)
    if req.method not in ("GET", "HEAD"):
        if path!="/api/auth/oidc/logout" and req.headers.get("x-insightarr") != "1":
            return JSONResponse({"detail": "Missing request header"}, 403)
    token = None
    if path.startswith("/api/") and path not in grants.PUBLIC:
        prune_sessions()
        state = sessions.get(req.cookies.get("sid"))
        if not state or req.headers.get("x-insightarr-session",state["ref"])!=state["ref"]:
            return JSONResponse({"detail": "Sign in required"}, 401, headers={"Cache-Control":"no-store"})
        state["last"] = now()
        req.state.session_ref = state["ref"]
        with db() as c:
            mode = get(c, "operating_mode")
            try:
                me = users.load(c,state["uid"])
            except (HTTPException,KeyError):
                return JSONResponse({"detail":"Sign in required"},401,headers={"Cache-Control":"no-store"})
        if not grants.allowed(me,path,req.method):
            return JSONResponse({"detail":"Unavailable for this account."},403)
        if mode != "scheduling" and path.startswith("/api/rss") and req.method != "GET":
            return JSONResponse({"detail":"Scheduling is disabled in this operating mode."},403)
        if mode == "demo":
            if path.startswith(("/api/users","/api/oidc","/api/account/oidc","/api/subscriptions","/api/titles", "/api/services/", "/api/service/", "/api/destination",
                                "/api/report-settings/", "/api/access", "/api/notifications/", "/api/mode/")):
                return JSONResponse({"detail":"Unavailable in Demo Mode."},403)
        elif path.startswith("/api/demo/"):
            return JSONResponse({"detail":"Demo Mode is not enabled."},403)
        token = users.identity.set(me)
        reference = users.request_session.set(state["ref"])
    try:
        r = await call_next(req)
        if token and req.method not in ("GET","HEAD") and path not in ("/api/users","/api/account/password","/api/rss/preview"):
            # Only record fixed route templates. No query strings or form values.
            route=getattr(req.scope.get("route"),"path","")
            if route and not path.startswith(("/api/titles","/api/oidc","/api/account/oidc")):
                with db() as c:
                    target=str(req.path_params.get("incident_id",""))
                    users.audit(c,req.method+" "+route,target if re.fullmatch(r"[1-9][0-9]{0,18}",target) else "",
                                result="Success" if r.status_code<400 else "Denied")
        if token and req.method=="GET" and sessions.get(req.cookies.get("sid")) is not state:
            return JSONResponse({"detail":"Sign in required"},401,headers={"Cache-Control":"no-store"})
    finally:
        if token:
            users.request_session.reset(reference)
            users.identity.reset(token)
    r.headers["Cache-Control"] = "no-store"
    r.headers["X-Content-Type-Options"] = "nosniff"
    r.headers["Referrer-Policy"] = "no-referrer"
    r.headers["Content-Security-Policy"] = (
        "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    )
    return r


@app.get("/healthz")
def health():
    ok = now() - min(collector.heartbeat, rss.heartbeat) < 90
    return JSONResponse({"healthy": ok}, 200 if ok else 503)


@app.get("/api/setup")
def setup():
    with db() as c:
        return {"setup": not get(c, "password"), "allowDemo": modes.demo_available(c),
                "demoOnly": get(c,"operating_mode")=="demo_setup"}


class Credentials(BaseModel):
    username: users.Username = "admin"
    password: str = Field(max_length=256)
    code: str = Field(default="", max_length=512)
    create: bool = False
    mode: Literal["monitoring","scheduling","demo"] | None = None


def reject(reason: str, message: str, status: int = 400):
    # Only callers' fixed categories are logged. Never log inputs or request details.
    auth_log.warning("Authentication rejected: %s", reason)
    raise HTTPException(status, message)


def validate_setup(code: str, password: str, setup_file):
    if len(password) < 12:
        reject("password_short", "Use at least 12 characters for the password.")
    code = "".join(code.split())
    if not re.fullmatch(r"[a-zA-Z0-9_-]{32}", code):
        reject("code_format", "Enter all 32 characters of the setup code.")
    try:
        expected = setup_file.read_bytes().strip()
    except OSError:
        reject("code_unavailable", "Setup code unavailable. Refresh this page or check the container.", 503)
    if not hmac.compare_digest(code.encode(), expected):
        reject("code_mismatch", "Incorrect setup code. Copy the current code from this container.", 401)


def throttle():
    while attempts and attempts[0] < now() - 60:
        attempts.popleft()
    if len(attempts) >= 10:
        reject("rate_limit", "Wait a minute and try again.", 429)
    attempts.append(now())


def prune_sessions():
    stamp = now()
    for sid, state in list(sessions.items()):
        if state["expires"] <= stamp:
            sessions.pop(sid, None)


def issue_session(res, uid=1, secure=False, **extra):
    prune_sessions()
    sid = secrets.token_urlsafe(32)
    stamp = now()
    sessions[sid] = {
        "uid":uid, **extra,
        "ref": secrets.token_hex(12),
        "started": stamp, "last": stamp, "expires": stamp + 43200,
    }
    res.set_cookie(
        "sid", sid, max_age=43200, httponly=True, samesite="strict",
        secure=secure or os.getenv("INSIGHTARR_SECURE_COOKIE") == "true",
    )

    return sessions[sid]


def current_sid(req):
    prune_sessions()
    sid = req.cookies.get("sid")
    if sid not in sessions:
        raise HTTPException(401, "Please sign in again.")
    return sid


async def replace_password(password,uid=None,username=None):
    if not isinstance(password, str) or not 12 <= len(password) <= 256:
        raise ValueError("Invalid password length")
    salt = secrets.token_hex(16)
    digest = await asyncio.to_thread(password_hash, password, salt)
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        users.recheck_session(c, password_change=True)
        local = uid is None
        if local:
            row=c.execute("""SELECT id FROM accounts WHERE enabled AND role='Administrator'
                AND password IS NOT NULL AND (? IS NULL OR username=?) ORDER BY id LIMIT 1""",(username,username)).fetchone()
            if not row:
                raise ValueError("No account")
            uid=row[0]
        if not c.execute("""UPDATE accounts SET password=?,salt=?,changed=?,temporary=0,revision=revision+1
                    WHERE id=? AND enabled=1 AND password IS NOT NULL""",(digest,salt,now(),uid)).rowcount:
            raise ValueError("Invalid account")
        if uid==1:
            users.mirror(c)
        users.audit(c,"Local recovery" if local else "Password changed",uid)
    attempts.clear()
    return uid


async def local_account(command, password):
    async with auth_lock:
        prune_sessions()
        if command == "status":
            with db() as c:
                configured = "configured" if get(c, "password") else "pending"
                services = c.execute("SELECT COUNT(*) FROM services").fetchone()[0]
                events = c.execute("SELECT COUNT(*) FROM events").fetchone()[0]
            collector_state = "healthy" if now() - collector.heartbeat < 90 else "stale"
            return (f"Insightarr {VERSION} · Collector {collector_state}\n"
                    f"Administrator {configured} · Active sessions {len(sessions)}\n"
                    f"SQLite connected · Services {services} · Events {events}")
        if command == "logout-all":
            sessions.clear()
            return "All sessions signed out."
        if command=="disable-oidc":
            with db() as c:
                oidc.disable(c)
                users.audit(c,"Local OIDC recovery")
            return "External sign-in disabled."
        if command.split(":",1)[0] == "reset-password":
            uid=await replace_password(password,username=command.partition(":")[2] or None)
            users.invalidate(uid)
            auth_log.info("Local password recovery completed")
            return "Password updated. Account sessions signed out. Sign in through the browser."
        raise ValueError("Invalid command")


class NewPassword(BaseModel):
    current: str = Field(max_length=256)
    password: str = Field(min_length=12, max_length=256)
    confirm: str = Field(max_length=256)
    revoke_others: bool = True


@app.post("/api/account/password")
async def change_password(v: NewPassword, req: Request, res: Response):
    async with auth_lock:
        sid = current_sid(req)
        if v.password != v.confirm:
            reject("confirmation", "Passwords do not match.")
        if v.password == v.current:
            reject("unchanged", "Choose a different password.")
        throttle()
        with db() as c:
            uid=sessions[sid]["uid"]
            row=c.execute("SELECT * FROM accounts WHERE id=?",(uid,)).fetchone()
        if not row or not row["password"] or row["temporary"] and now()>=row["temporary"]:
            raise HTTPException(403,"Password change unavailable.")
        digest = await asyncio.to_thread(password_hash, v.current, row["salt"])
        if not hmac.compare_digest(row["password"], digest):
            reject("incorrect_current", "Current password is incorrect.", 403)
        current_sid(req)
        await replace_password(v.password,uid)
        if v.revoke_others or row["temporary"]:
            users.invalidate(uid)
        else:
            sessions.pop(sid, None)
        state=issue_session(res,uid)
        with db() as c:
            return dict(ok=True,me=users.load(c,uid),privacySession=state["ref"])


@app.get("/api/account")
async def account(req: Request):
    async with auth_lock:
        sid = current_sid(req)
        uid=sessions[sid]["uid"]
        with db() as c:
            changed=c.execute("SELECT changed FROM accounts WHERE id=?",(uid,)).fetchone()[0]
            return dict(changed=changed,me=users.load(c,uid),sessions=users.sessions(uid,sid))


@app.delete("/api/account/sessions/{ref}")
async def terminate(ref: str, req: Request):
    async with auth_lock:
        sid = current_sid(req)
        for key, item in list(sessions.items()):
            if key!=sid and item["uid"]==sessions[sid]["uid"] and (ref=="others" or ref==item["ref"]):
                sessions.pop(key,None)
        return {"ok":True}


@app.post("/api/auth")
async def login(v: Credentials, res: Response):
    async with auth_lock:
        throttle()
        with db() as c:
            configured=bool(get(c,"password"))
            row=c.execute("SELECT * FROM accounts WHERE username=?",(v.username,)).fetchone()
        setup_file=ROOT / "setup-code"
        if configured and (v.create or v.code):
            reject("already_configured","Administrator already created. Refresh and sign in.",409)
        if not configured:
            validate_setup(v.code,v.password,setup_file)
        salt=(row and row["salt"]) or secrets.token_hex(16)
        digest=await asyncio.to_thread(password_hash,v.password,salt)
        if configured and (not row or not row["enabled"] or not row["password"]
                           or not hmac.compare_digest(row["password"],digest)
                           or row["temporary"] and row["temporary"]<=now()):
            with db() as c:
                users.audit(c,"Sign in",actor="local",result="Denied")
            reject("invalid_password","Invalid username or password.",401)
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            if not configured:
                modes.register(c,v.mode)
                uid=c.execute("""INSERT INTO accounts(username,role,password,salt) VALUES(?,'Administrator',?,?)""",
                              (v.username,digest,salt)).lastrowid
                users.mirror(c)
            else:
                uid=row["id"]
            c.execute("UPDATE accounts SET last_login=? WHERE id=?",(now(),uid))
            users.audit(c,"Sign in",actor=f"user:{uid}")
            me=users.load(c,uid)
        if not configured:
            try:
                setup_file.unlink(missing_ok=True)
            except OSError:
                auth_log.warning("Setup completed but the inactive setup file could not be removed")
        attempts.clear()
        state=issue_session(res,uid)
        return dict(ok=True,me=me,privacySession=state["ref"])


@app.post("/api/logout")
async def logout(req: Request, res: Response):
    async with auth_lock:
        sessions.pop(req.cookies.get("sid"), None)
    res.delete_cookie("sid")
    return {}


@app.get("/api/system/status")
def system_status():
    with db() as c:
        c.execute("BEGIN")
        return operations.status(c, now())


@app.get("/api/system/events")
def system_events(hours: int = 24, service: int | None = None, component: str | None = None,
                  severity: Literal["Info","Warning","Error"] | None = None, ref: str | None = None,
                  sort: Literal["at","severity","component","name"] = "at",
                  desc: bool = True, offset: int = 0):
    if not 1 <= hours <= 2160 or not 0 <= offset < 2**31 or (service is not None and not 0 < service < 2**63):
        raise HTTPException(400,"Check the event range")
    with db() as c:
        c.execute("BEGIN")
        return operations.events(c, now(), hours, service, component, severity, ref, sort, desc, offset)


@app.get("/api/ranges")
def historical_ranges(period: str = "24h", revision: int | None = None,
                      start: str | None = None, end: str | None = None,
                      beforeStart: str | None = None, beforeEnd: str | None = None):
    with db() as c:
        return analytics.ranges(c, now(), period, revision, start, end, beforeStart, beforeEnd)


@app.get("/api/compare")
def compare(start: int, end: int, beforeStart: int, beforeEnd: int, exclude: bool = False,
            service: notification_rules.ServiceId | None = None):
    stamp = now()
    analytics.validate(start, end, stamp, future=True)
    analytics.validate(beforeStart, beforeEnd, stamp)
    with db() as c:
        c.execute("BEGIN")
        return analytics.compare(c, start, end, beforeStart, beforeEnd, exclude, service)


@app.get("/api/configuration")
def configuration(start: int, end: int):
    analytics.validate(start, end, now())
    with db() as c:
        return history.changes(c, start, end)


@app.get("/api/performance")
def service_performance(start: int, end: int):
    analytics.validate(start, end, now())
    with db() as c:
        c.execute("BEGIN")
        return performance.performance(c, start, end, notification_rules.timezone())


@app.get("/api/anomalies")
def anomaly_comparisons(incident: notification_rules.ServiceId | None = None, occurrence: str | None = None):
    with db() as c:
        c.execute("BEGIN")
        if occurrence is not None or incident is not None:
            row = alert_actions.lookup(c, incident, occurrence)
            if not row["code"].startswith(anomaly_routes.PREFIX):
                raise HTTPException(404, "Anomaly comparison no longer available.")
        return anomalies.view(c, now(), incident)


class ReplayInput(notification_rules.Input):
    start: int
    end: int
    proposal: replay.Proposal


@app.post("/api/replay")
def schedule_replay(body: ReplayInput):
    analytics.validate(body.start, body.end, now())
    with db() as c:
        c.execute("PRAGMA query_only=ON")
        c.execute("BEGIN")
        try:
            return replay.replay(c, body.start, body.end, notification_rules.timezone(), body.proposal)
        except replay.Invalid as exc:
            raise HTTPException(400, str(exc)) from None


@app.get("/api/annotations")
def list_annotations(start: int | None = None, end: int | None = None,
                     service: notification_rules.ServiceId | None = None,
                     window: notification_rules.ServiceId | None = None):
    if (start is None) != (end is None) or (start is not None and not 0 < start < end < 253402214400):
        raise HTTPException(400, "Check the annotation range.")
    with db() as c:
        return history.annotations(c, start, end, service, window)


@app.post("/api/annotations")
def save_annotation(body: history.Annotation):
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        users.recheck_session(c)
        return history.save(c, body)


@app.delete("/api/annotations/{ident}")
def delete_annotation(ident: notification_rules.ServiceId, revision: notification_rules.ServiceId):
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        users.recheck_session(c)
        return history.remove(c, ident, revision)


@app.get("/api/coverage")
def coverage_view(hours: int = 24, start: int | None = None, end: int | None = None):
    if hours not in (24,168):
        raise HTTPException(400,"Choose one or seven days")
    with db() as c:
        c.execute("BEGIN")
        if start is not None or end is not None:
            hours = analytics.validate(start, end, now())
            return coverage.report(c, end, hours, exclusive=True)
        return coverage.report(c, now(), hours)


@app.get("/api/rss/health")
def scheduler_health(hours: int = 24):
    if not 1 <= hours <= 168:
        raise HTTPException(400,"Choose between 1 and 168 hours")
    with db() as c:
        c.execute("BEGIN")
        grants.check_schedule(c)
        return rss_health.report(c, now(), hours)


@app.get("/api/rss/recovery")
def recovery_options():
    with db() as c:
        c.execute("BEGIN")
        return recovery.options(c)


@app.post("/api/rss/recovery")
def replace_key(request: recovery.Replacement):
    try:
        result = recovery.replace(request)
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(409, "Check Recovery mode, the rejected old key, saved instance, replacement key and timer. Reload after any change.") from None
    return result


@app.get("/api/rss")
def rss_status():
    with db() as c:
        c.execute("BEGIN")
        grants.check_schedule(c)
        return rss.report(c, now())


@app.post("/api/rss")
def rss_config(data: rss.Settings):
    with db() as c:
        try:
            grants.check_schedule(c)
            rss.save(c, data, now())
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        grants.check_schedule(c)
        return rss.report(c, now())


@app.post("/api/rss/preview")
def rss_preview(data: rss.Settings):
    with db() as c:
        c.execute("PRAGMA query_only=ON")
        c.execute("BEGIN")
        grants.check_schedule(c)
        try:
            return rss_edit.project(c, data, now())
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None


@app.post("/api/rss/control")
def rss_manage(request: rss_edit.Request):
    try:
        with db() as c:
            grants.check_schedule(c)
        return rss_edit.execute(request)
    except HTTPException:
        raise
    except rss_control.Busy:
        raise HTTPException(409, "Wait for idle RSS tasks, at least 60 seconds after completion and more than 30 seconds before the next native run.") from None
    except rss_edit.Invalid as exc:
        raise HTTPException(409, str(exc)) from None
    except Exception:
        raise HTTPException(409, "Check the current schedule, rehearsal, service connections and idle timers. Refresh before retrying.") from None


@app.get("/api/timeline")
def activity_timeline(hours: int = 1, services: str = "", until: float | None = None, windows: str = "",
                      start: int | None = None, end: int | None = None):
    stamp = now()
    if (hours not in (1, 6, 12, 24, 168) or len(services)>4096 or len(windows)>128 or
            (until is not None and not stamp-90*86400 <= until <= stamp+86400) or
            (services and not re.fullmatch(r"[1-9][0-9]{0,17}(,[1-9][0-9]{0,17})*", services))):
        raise HTTPException(400, "Check the period and service selection")
    ids = list(map(int, services.split(","))) if services else []
    if start is not None or end is not None:
        hours = analytics.validate(start, end, stamp)
        until = end
    with db() as c:
        c.execute("BEGIN")
        try:
            return trickplay.timeline(c, hours, ids, min(until or stamp, stamp), windows,
                                      bounds=(start, end) if start is not None else None, current=stamp)
        except ValueError:
            raise HTTPException(400, "Check the daily backup windows") from None


@app.get("/api/trickplay")
def preview_activity(service: int, hours: int = 24, windows: str = "",
                     start: int | None = None, end: int | None = None):
    if hours not in (1, 6, 12, 24, 168) or not 0 < service < 2**63 or len(windows)>128:
        raise HTTPException(400, "Check the period, service and backup windows")
    stamp = now()
    if start is not None or end is not None:
        hours = analytics.validate(start, end, stamp)
    with db() as c:
        c.execute("BEGIN")
        try:
            data = trickplay.report(c, service, hours, windows, end or stamp,
                                    bounds=(start, end) if start is not None else None, current=stamp)
        except ValueError:
            raise HTTPException(400, "Check the daily backup windows") from None
        if data is None:
            raise HTTPException(404, "Jellyfin connection not found")
        return data


@app.get("/api/trickplay/missing")
def video_list(service: int, library: str, kind: Literal["Movie", "Episode"], offset: int = 0, all: bool = False):
    if not 0 < service < 2**63 or not 1 <= len(library) <= 64 or not 0 <= offset < 2**31:
        raise HTTPException(400, "Check the service, library and page")
    with db() as c:
        c.execute("BEGIN")
        data = videos.missing(c, service, library, kind, offset, now(), all)
        if data is None:
            raise HTTPException(404, "Library not available")
        return data


@app.get("/api/journey")
def download_journey(service: int, item: int | None = None, video: int | None = None,
                     job: int | None = None, incident: int | None = None,
                     evidence: int | None = None):
    refs = [v for v in (item, video, job) if v is not None]
    if (not 0 < service < 2**63 or len(refs) != 1
            or (incident is not None and (item is None or not 0 < incident < 2**63))
            or (evidence is not None and (incident is None or not 0 < evidence < 2**63))
            or not -(2**63) < refs[0] < 2**63 or (item is None and refs[0] <= 0)):
        raise HTTPException(400, "Select a service and one queue item, video or job")
    with db() as c:
        c.execute("BEGIN")
        try:
            if incident is not None:
                saved = c.execute("""SELECT j.evidence FROM incident_journeys j
                    JOIN incidents i ON i.id=j.incident
                    WHERE i.service=? AND j.incident=? AND j.item=? AND (? IS NULL OR j.id=?)
                    ORDER BY j.id DESC LIMIT 1""", (service, incident, item, evidence, evidence)).fetchone()
                if not saved:
                    raise LookupError
                return json.loads(saved[0])
            if item is not None:
                return journey.detail(c, service, item, now())
            return journey.video(c, service, now(), item=video, job=job)
        except LookupError:
            raise HTTPException(404, "Journey no longer available. Reload the source page.") from None


class JourneyThresholds(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    service: int = Field(gt=0, lt=2**63)
    version: int = Field(ge=0, lt=2**63-1)
    stall: int = Field(ge=1, le=1440)
    unmatched: int = Field(ge=1, le=1440)
    failures: int = Field(ge=1, le=1440)
    backlog: int = Field(ge=1, le=1440)
    importDelay: int = Field(ge=1, le=1440)
    libraryDelay: int = Field(ge=1, le=1440)


@app.post("/api/journey/thresholds")
def save_thresholds(body: JourneyThresholds):
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        users.recheck_session(c)
        try:
            return journey.save(c, body.model_dump())
        except LookupError:
            raise HTTPException(404, "Media manager no longer available") from None
        except ValueError:
            raise HTTPException(409, "Thresholds changed. Reload before editing again.") from None


@app.get("/api/schedule")
def schedule_view(hours: int = 1, step: int = 5, windows: str = ""):
    if hours not in (1, 6, 12, 24) or not 0 <= step <= 60 or len(windows)>128:
        raise HTTPException(400, "Check the time range and stagger")
    try:
        with db() as c:
            c.execute("BEGIN")
            return schedule.calculate(c, hours, step, windows)
    except ValueError:
        raise HTTPException(400, "Enter daily windows as HH:MM-HH:MM, separated by commas") from None


@app.get("/api/views")
def read_views():
    with db() as c:
        c.execute("BEGIN")
        return saved_views.public(c, saved_views.read(c))


@app.post("/api/views")
def save_views(body: saved_views.Collection):
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        users.recheck_session(c)
        return saved_views.save(c, body, now())


class OverviewLayout(notification_rules.Input):
    panels: list[collector.Panel] = Field(max_length=len(collector.PANELS))
    previous: list[collector.Panel] = Field(max_length=len(collector.PANELS))


@app.post("/api/overview")
def save_overview(layout: OverviewLayout):
    if len(set(layout.panels)) != len(layout.panels):
        raise HTTPException(400, "Duplicate panel")
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        users.recheck_session(c)
        if layout.previous != collector.overview_panels(c):
            raise HTTPException(409, "Overview changed on another device. Cancel and reopen Customize.")
        collector.save_panels(c, layout.panels)
        return {"panels": layout.panels}


@app.get("/api/overview/summary")
def overview_summary():
    with db() as c:
        c.execute("BEGIN")
        if grants.restricted() and "statistics" not in users.current()["permissions"]:
            return {}
        return statistics.overview(c, collector.overview_panels(c), now())


@app.get("/api/statistics")
def statistics_view(metric: Literal["tasks", "events", "transfers", "alerts", "overlaps"], hours: int = 24,
                    service: int | None = None, alert: str | None = None, at: int | None = None,
                    start: int | None = None, end: int | None = None, heatmap: bool = False,
                    overlapHour: str | None = None):
    if metric == "events" and grants.restricted() and not {"activity","monitoring"}.intersection(users.current()["permissions"]):
        raise HTTPException(403, "Event statistics require Activity or Monitoring access.")
    if hours not in (24, 168):
        raise HTTPException(400, "Choose 24 hours or 7 days")
    if service is not None and not 0 < service <= 2**63-1:
        raise HTTPException(400, "Invalid service")
    if alert is not None and (metric != "alerts" or not 1 <= len(alert) <= 512):
        raise HTTPException(400, "Invalid alert type")
    with db() as c:
        c.execute("BEGIN")  # Same read snapshot for the totals and hourly cells.
        if at is not None and not 0 < at <= now():
            raise HTTPException(400, "Invalid observation time")
        if overlapHour is not None and metric != "overlaps":
            raise HTTPException(400, "Choose the overlap heatmap.")
        if start is None and end is None:
            if not heatmap and metric != "overlaps":
                return statistics.report(c, metric, hours, service, at or now(), alert)
            end = at or now()
            start = end - hours * 3600
        hours = analytics.validate(start, end, now())
        windows = statistics.hour_windows(start, end) if heatmap or overlapHour is not None else {}
        if metric == "overlaps":
            if service and not c.execute("SELECT 1 FROM services WHERE id=?", (service,)).fetchone():
                raise HTTPException(404, "Service no longer available")
            if overlapHour is not None and overlapHour not in windows:
                raise HTTPException(400, "Choose an hour inside the overlap heatmap.")
            result = collector.overlap_history(c, start, end, None, service, bounded=True,
                                               overlap_window=windows.get(overlapHour))
            del result["runs"]
            result["tz"] = os.getenv("TZ", "Europe/Helsinki")
        else:
            result = statistics.report(c, metric, hours, service, end, alert, exclusive=True)
        if heatmap:
            result["hourWindows"] = windows
        return result


@app.get("/api/service-map")
def dependency_map():
    with db() as c:
        c.execute("BEGIN")
        return service_map.report(c, now())


@app.post("/api/service-map")
def update_map(change: service_map.Change):
    with db() as c:
        try:
            service_map.save(c, change, now())
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        except LookupError as exc:
            raise HTTPException(400, str(exc)) from None

    return dependency_map()


@app.get("/api/investigate")
def investigate(service: int, hours: int = 24, incident: int | None = None,
                task: str | None = None, start: float | None = None, occurrence: str | None = None):
    if occurrence is not None and (incident is None or not re.fullmatch(r"[a-f0-9]{32}", occurrence)):
        raise HTTPException(400, "Check the alert reference.")
    with db() as c:
        c.execute("BEGIN")
        try:
            return incidents.investigate(c, service, hours, incident, task, start, occurrence)
        except ValueError:
            raise HTTPException(400, "Choose an alert or a recorded task and a valid time range.") from None
        except LookupError:
            raise HTTPException(404, "This event is no longer available. Reload the source page.") from None


@app.get("/api/view")
def view(service: int | None = None, hours: int | None = None, overlap: int | None = None,
         req: Request = None, light: bool = False, start: int | None = None, end: int | None = None,
         incident: int | None = None, occurrence: str | None = None):
    if hours not in (None, 24, 168):
        raise HTTPException(400, "Choose one or seven days")
    if incident is not None or occurrence is not None:
        if incident is None or not 0 < incident < 2**63 or not re.fullmatch(r"[a-f0-9]{32}", occurrence or ""):
            raise HTTPException(400, "Check the alert reference.")
    if service is not None and grants.restricted() and not {"monitoring","alerts","statistics"}.intersection(users.current()["permissions"]):
        history = ("activity" in users.current()["permissions"] and start is not None and end is not None
                   and overlap is None and incident is None and hours is None)
        if not history:
            raise HTTPException(403,"Monitoring is unavailable.")
    with db() as c:
        c.execute("BEGIN")
        for sid in (service, overlap):
            if sid is not None and (not 0 < sid < 2**63 or not c.execute(
                    "SELECT 1 FROM services WHERE id=?", (sid,)).fetchone()):
                raise HTTPException(404, "Service no longer available")
        bounds = None
        if start is not None or end is not None:
            analytics.validate(start, end, now())
            bounds = (start, end)
        data = collector.view(c, service, hours, overlap, title_refs=service is not None,
                              light=light, bounds=bounds, incident=incident, occurrence=occurrence)
        if incident is not None and not data["incidents"]:
            raise HTTPException(404, "This alert is no longer available in the selected range.")
        data["operatingMode"] = get(c, "operating_mode")
        data["alertCodes"] = sorted(saved_views.ALERTS)
        if req is not None:
            # The public account reference changes on sign-in or password rotation.
            data["privacySession"] = req.state.session_ref
            if me:=users.current():
                data["me"]=me
                data["preferences"]=users.preferences(c)
                data["reviewNamespace"]+=f'-{me["id"]}' if me["id"]!=1 else ""
                if grants.restricted():
                    data["reviewNamespace"]+="-scoped"
                grants.clean(data,me,c,service)
        return data


class Checkpoint(BaseModel):
    seq: int = Field(ge=0, lt=2**53, strict=True)
    at: int = Field(ge=0, lt=2**40, strict=True)


class MarkReviewed(BaseModel):
    through: Checkpoint


@app.get("/api/review")
def review_activity(after: int | None = None, since: int | None = None,
                    before: int | None = None, until: int | None = None, offset: int = 0):
    with db() as c:
        c.execute("BEGIN IMMEDIATE" if grants.restricted() else "BEGIN")
        latest = review.latest(c, now())
        start = review.shared(c) if after is None else None
        if after is not None and since is not None:
            start = {"seq":after, "at":since}
        end = latest if before is None else {"seq":before, "at":until}
        if (not 0 <= offset < 2**31 or (after is None and since is not None)
                or (after is not None and (after < 0 or (after and since is None)))
                or (before is None) != (until is None)
                or not 0 <= end["seq"] <= latest["seq"] or not 0 <= end["at"] <= latest["at"]
                or (start and not 0 <= start["at"] <= end["at"])):
            raise HTTPException(400, "Invalid review period")
        try:
            return review.report(c, start, end, offset)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None


@app.post("/api/review")
def mark_reviewed(data: MarkReviewed):
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        users.recheck_session(c)
        try:
            return review.mark(c, data.through.model_dump(), now())
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None


class Privacy(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    showTitles: bool
    version: int = Field(ge=0)


@app.post("/api/privacy")
def save_privacy(preference: Privacy):
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        users.recheck_session(c)
        if grants.restricted() and "titles" not in users.current()["permissions"] and preference.showTitles:
            raise HTTPException(403,"Media titles are unavailable.")
        current = collector.privacy(c)
        if current["privacyVersion"] != preference.version:
            raise HTTPException(409, "Privacy changed on another device. Reload before saving.")
        if current["showTitles"] == preference.showTitles:
            return current
        put(c, "show_titles", "1" if preference.showTitles else "0")
        put(c, "privacy_version", str(preference.version + 1))
        return collector.privacy(c)


class VideoTitleSelection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    items: list[int] = Field(min_length=1, max_length=100)


@app.post("/api/titles/videos")
async def video_titles(service: int, selection: VideoTitleSelection, req: Request):
    if any(not 0 < item < 2**63 for item in selection.items):
        raise HTTPException(400, "Check the video selection")
    return await _titles("videos", service, req, list(dict.fromkeys(selection.items)))


@app.get("/api/titles/{page}")
async def media_titles(page: str, service: int | None = None, req: Request = None):
    if page == "videos":
        raise HTTPException(405, "Select the videos to display")
    return await _titles(page, service, req)


async def _titles(page, service, req, items=None):
    if page not in TITLE_KINDS:
        raise HTTPException(404, "Unknown activity page")
    if page == "torrents" and service is None:
        raise HTTPException(400, "Choose one torrent client")
    if service is not None and not 0 < service < 2**63:
        raise HTTPException(400, "Invalid service")

    def eligible():
        with db() as c:
            rows = c.execute("""
                SELECT s.id,s.kind,s.url,s.token,s.revision,
                       CASE WHEN s.kind='Jellyfin' THEN j.server ELSE i.fingerprint END AS fingerprint,
                       CASE WHEN ? THEN s.snapshot END AS snapshot FROM services s
                LEFT JOIN service_identity i ON i.service=s.id
                LEFT JOIN jelly_inventory j ON j.service=s.id
                WHERE s.enabled=1 AND s.error IS NOT 'Service identity changed'
                AND (? IS NULL OR s.id=?)""", (page == "torrents", service, service))
            mixed={r[0] for r in c.execute("SELECT id FROM mixed_instances")} if grants.restricted() else set()
            return [s for s in rows if s["kind"] in TITLE_KINDS[page] and s["id"] not in mixed]

    services = eligible()
    if service is not None and not services:
        raise HTTPException(404, "Service not available for this view")

    async def lookup(s):
        try:
            key = crypto().decrypt(s["token"]).decode()
            refs = (s["id"], items) if page == "videos" else None
            if s["snapshot"]:
                refs = collector.torrent_refs(s["id"], json.loads(s["snapshot"]).get("torrents", {}))
            return s["id"], await asyncio.wait_for(
                fetch(s["kind"], s["url"], key, title_page=page, identity=s["fingerprint"], title_refs=refs),
                timeout=6
            )
        except Exception:
            # One offline source must not expose upstream data or block other results.
            return s["id"], None

    results = dict(await asyncio.gather(*(lookup(s) for s in services)))
    # Discard late responses from connections that changed while the requests were in flight.
    live = {s["id"]: (s["revision"], s["fingerprint"]) for s in eligible()}
    if req is not None:
        # A session can expire or be revoked while waiting for the source.
        current_sid(req)
    return {s["id"]: results[s["id"]] for s in services
            if live.get(s["id"]) == (s["revision"], s["fingerprint"])}


@app.get("/api/incidents/{incident_id}/notes")
def incident_notes(incident_id: notification_rules.ServiceId, occurrence: str | None = None):
    with db() as c:
        c.execute("BEGIN")
        return alert_actions.notes(c, incident_id, occurrence)


@app.post("/api/incidents/{incident_id}/journey")
def manage_journey(incident_id: notification_rules.ServiceId, change: journey_actions.Change):
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        users.recheck_session(c)
        return journey_actions.change(c, incident_id, change, now())


@app.post("/api/incidents/{incident_id}/manage")
def manage_incident(incident_id: notification_rules.ServiceId, change: alert_actions.Change):
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        users.recheck_session(c)
        stamp = now()
        if grants.restricted() and change.action not in ("acknowledge","unacknowledge"):
            raise HTTPException(403,"Administrator action required.")
        result = alert_actions.change_action(c, incident_id, change, stamp)
        if change.action == "snooze":
            collector.snooze(c, incident_id, stamp, result["until"])
        return result


@app.post("/api/incidents/{incident_id}/maintenance")
def create_window(incident_id: notification_rules.ServiceId, request: alert_actions.Window):
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        users.recheck_session(c)
        return alert_actions.create_window(c, incident_id, request, now())


@app.delete("/api/maintenance/{window_id}")
def end_window(window_id: notification_rules.ServiceId):
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        users.recheck(c)
        if not c.execute("UPDATE notification_windows SET removed=? WHERE id=? AND removed IS NULL",
                         (now(), window_id)).rowcount:
            raise HTTPException(404, "Maintenance window no longer available.")
    return {"ok": True}


@app.post("/api/incidents/{incident_id}/dismiss")
@app.delete("/api/incidents/{incident_id}/dismiss")
def visibility(incident_id: int, req: Request, occurrence: str | None = None, service: int | None = None,
               revision: str | None = None):
    # A dismissal is attached to one occurrence. Only the collector
    # determines when the incident has recovered.
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        users.recheck_session(c)
        row = c.execute(
            """SELECT i.closed FROM incidents i JOIN incident_keys k ON k.incident=i.id
               WHERE i.id=? AND (? IS NULL OR k.occurrence=?) AND (? IS NULL OR i.service=?)""",
            (incident_id, occurrence, occurrence, service, service)
        ).fetchone()
        if row is None:
            raise HTTPException(404, "Incident no longer available.")
        if row["closed"] is not None:
            raise HTTPException(409, "This incident has already closed.")
        if revision is not None and revision != alert_actions.revision(alert_actions.lookup(c, incident_id)):
            raise HTTPException(409, "This incident changed. Refresh and try again.")
        if users.current() and users.current()["id"]!=1:
            if req.method=="POST":
                c.execute("INSERT OR IGNORE INTO dismissals VALUES(?,?,?)",(users.current()["id"],incident_id,now()))
            else:
                c.execute("DELETE FROM dismissals WHERE owner=? AND incident=?",(users.current()["id"],incident_id))
        elif req.method == "POST":
            c.execute(
                "INSERT OR IGNORE INTO incident_dismissals(incident,dismissed) VALUES(?,?)",
                (incident_id, now()),
            )
        else:
            c.execute("DELETE FROM incident_dismissals WHERE incident=?", (incident_id,))
    return {"ok": True}


@app.post("/api/refresh")
async def refresh():
    with db() as c:
        if get(c, "operating_mode") == "demo":
            return {"ok": True}
    collector.wake.set()
    return {}


class Service(BaseModel):
    id: int | None = None
    editVersion: str | None = None
    kind: str
    name: str = Field(min_length=1, max_length=64)
    url: str = Field(min_length=5, max_length=400)
    key: str = Field(default="", max_length=512)
    enabled: bool = True


def check_service_unique(c, s, url):
    other = s.id or -1
    duplicate = c.execute("SELECT 1 FROM services WHERE id!=? AND name=?", (other,s.name.strip())).fetchone()
    key = rss.endpoint_key(url)
    for row in c.execute("SELECT url FROM services WHERE id!=? AND kind=?", (other,s.kind)):
        try:
            if key and key == rss.endpoint_key(row[0]):
                duplicate = True
                break
        except ValueError:
            continue  # A malformed legacy URL cannot equal a validated new URL.
    if duplicate:
        raise HTTPException(409, "Name or endpoint already in use")


def check_probe_identity(c, s, data):
    known = collector.known_identity(c, s.id, s.kind)
    if known and known != data.get("_identity"):
        raise HTTPException(409, "Service identity changed. Check the original instance.")


@app.post("/api/services/{action}")
async def connect(action: str, s: Service):
    if s.kind not in KINDS or action not in ("test", "save") or not s.name.strip():
        raise HTTPException(400, "Check the name and type")
    url = s.url.strip().rstrip("/")
    if s.id is None:
        # A disabled connection skips the probe, but its URL is still stored.
        try:
            validate_url_format(url)
        except Invalid as exc:
            raise HTTPException(400, str(exc)) from None
    unchanged = False
    key = s.key.strip()
    with db() as c:
        current = c.execute("SELECT * FROM services WHERE id=?", (s.id,)).fetchone()
        if s.id is not None and not current:
            raise HTTPException(404, "Unknown service")
        if current:
            if current["url"] != url or current["kind"] != s.kind:
                raise HTTPException(400, "Create a separate service for a new address")
            saved = crypto().decrypt(current["token"]).decode()
            key = key or saved
            if action == "save":
                if s.editVersion != collector.edit_version(current):
                    raise HTTPException(409, "Service changed. Review the current settings.")
                unchanged = key == saved and s.enabled == bool(current["enabled"])
                if unchanged and current["name"] == s.name.strip():
                    return {"id": s.id}
        check_service_unique(c, s, url)
        pin = collector.known_identity(c, s.id, s.kind) if current and s.kind == "Jellyfin" else None
    if s.kind == "Byparr":
        if key:
            raise HTTPException(400, "Byparr metrics do not use an API key")
    elif not key or not re.fullmatch(r"[!-~]+", key):
        raise HTTPException(400, "Enter a valid API key")
    data = None
    if action == "test" or (s.enabled and not unchanged):
        try:
            data = await probe(s.kind, url, key, identity=pin) if pin else await probe(s.kind, url, key)
        except IdentityChanged:
            raise HTTPException(409 if current else 400, "Unable to verify service identity. Check the original instance.") from None
        except Invalid as exc:
            raise HTTPException(400, str(exc)) from None
    if data:
        with db() as c:
            users.recheck(c)
            if current:
                check_probe_identity(c, s, data)
            if action == "test":
                if "capabilities" in data:
                    collector.with_client(c, data["capabilities"])
                return {k: data[k] for k in ("version", "capabilities", "partial") if k in data}
    if data and data.get("partial") and not any(
            f["id"] != "status" and f["status"] == "Supported"
            for f in data["capabilities"]["features"]):
        raise HTTPException(400, "No monitoring data available. Check access before saving.")
    values = (
        s.name.strip(),
        crypto().encrypt(key.encode()),
        int(s.enabled),
        secrets.token_hex(8),
    )
    with db() as c:
        protect_rss(c,s.id)
        users.recheck(c)
        if current and data:
            check_probe_identity(c, s, data)
        # A concurrent save may have won while the network check was running.
        check_service_unique(c, s, url)
        if current:
            live = c.execute("SELECT * FROM services WHERE id=?", (s.id,)).fetchone()
            if not live or collector.edit_version(live) != s.editVersion:
                raise HTTPException(409, "Service changed. Review the current settings.")
            if unchanged:
                c.execute("UPDATE services SET name=? WHERE id=?", (s.name.strip(), s.id))
                return {"id": s.id}
            c.execute(
                "UPDATE services SET name=?, token=?,enabled=?,revision=? WHERE id=?",
                values + (s.id,),
            )
            sid = s.id
        else:
            sid = c.execute(
                "INSERT INTO services(name,token,enabled,revision,kind,url) VALUES(?,?,?,?,?,?)",
                values + (s.kind, url),
            ).lastrowid
        if data:
            collector.persist(
                c,
                c.execute("SELECT * FROM services WHERE id=?", (sid,)).fetchone(),
                data,
            )
        else:
            if s.kind == "Byparr":
                from . import byparr
                byparr.disable(c, sid)
            c.execute(
                "UPDATE incidents SET closed=? WHERE service=? AND closed IS NULL",
                (now(), sid),
            )
            c.execute(
                "UPDATE services SET snapshot='{}',checked=NULL,error=NULL WHERE id=?",
                (sid,),
            )
    return {"id": sid}


def protect_rss(c, sid):
    c.execute("BEGIN IMMEDIATE")
    plan = rss.read(c)
    if plan.get("mode") in ("Managed","Recovery") and str(sid) in plan["rules"]:
        raise HTTPException(409,"Restore native RSS intervals before editing this service")


@app.delete("/api/service/{sid}")
def delete(sid: int, editVersion: str | None = None):
    with db() as c:
        protect_rss(c,sid)
        users.recheck(c)
        live = c.execute("SELECT * FROM services WHERE id=?", (sid,)).fetchone()
        if not live or collector.edit_version(live) != editVersion:
            raise HTTPException(409, "Service changed. Review the current settings.")
        c.execute("DELETE FROM services WHERE id=?", (sid,))
    return {}


class Destination(BaseModel):
    rules: notification_rules.Rules = Field(default_factory=notification_rules.Rules)
    id: int | None = None
    revision: int = 0
    kind: str
    name: str = Field(default="", max_length=64)
    enabled: bool = True
    alerts: bool = True
    recoveries: bool = True
    target: str = Field(default="", max_length=512)
    secret: str = Field(default="", max_length=512)
    user: str = Field(default="", max_length=254)
    recipient: str = Field(default="", max_length=254)
    daily: bool = False
    message_format: messages.Format = "Standard"
    test_event: Literal["Alert","Recovery","Daily"] | None = None
    include_links: bool = False
    dashboard_url: str = Field(default="", max_length=512)


def saved(c, did, revision=None):
    row = c.execute("SELECT * FROM destinations WHERE id=?", (did,)).fetchone()
    if not row:
        raise HTTPException(404, "Destination no longer exists")
    if revision is not None and row["revision"] != revision:
        raise HTTPException(409, "Settings changed. Reopen this destination.")
    return row


@app.get("/api/destinations/{did}")
def edit_destination(did: int):
    with db() as c:
        row = dict(saved(c, did))
        cfg = json.loads(crypto().decrypt(row.pop("config")))
        row["rules"] = notification_rules.required_rules(
            row["rules"], anomalies=anomaly_routes.subscribed(c, did)).model_dump()
    if row["kind"] in ("Telegram","SMTP"):
        row["target"] = cfg["target"]
    if row["kind"] == "SMTP":
        row.update(user=cfg["user"], recipient=cfg["recipient"])
    row["has_secret"] = bool(cfg.get("secret"))
    row["dashboard_url"] = cfg.get("dashboard_url","")
    return row


@app.post("/api/notifications/match")
def match_notifications(sample: notification_rules.Preview):
    with db() as c:
        c.execute("BEGIN")
        return notification_rules.preview(c, sample, now())


@app.get("/api/notifications/preview")
def preview(message_format: messages.Format):
    return messages.samples(message_format)


@app.post("/api/destination/{action}")
async def destination(action: str, d: Destination):
    if action not in ("save", "test") or d.kind not in collector.CHANNELS:
        raise HTTPException(400, "Unsupported channel")
    d.name = d.name.strip() or d.kind
    d.target = d.target.strip()
    d.dashboard_url = d.dashboard_url.strip().rstrip("/") if d.include_links else ""
    if d.dashboard_url and not messages.safe_url(d.dashboard_url):
        raise HTTPException(400,"Use an HTTP(S) Insightarr URL without credentials, query or fragment")
    explicit_anomalies = "anomalies" in d.rules.model_fields_set
    old = {}
    if d.id is not None:
        with db() as c:
            row = saved(c, d.id, d.revision)
            if "rules" not in d.model_fields_set:
                d.rules = notification_rules.required_rules(row["rules"], anomalies=anomaly_routes.subscribed(c, d.id))
            elif "anomalies" not in d.rules.model_fields_set:
                d.rules.anomalies = anomaly_routes.subscribed(c, d.id)
            if row["kind"] != d.kind:
                raise HTTPException(400, "Create a new destination for a different channel")
            old = json.loads(crypto().decrypt(row["config"]))
        if not d.target and d.kind not in ("Telegram","SMTP"):
            d.target = old["target"]
        if not d.secret:
            if old.get("secret") and d.kind != "Telegram" and (
                d.target != old["target"] or d.user != old.get("user","")
            ):
                raise HTTPException(400, "Re-enter the credential for the new endpoint or login")
            d.secret = old.get("secret","")
    if not d.target:
        raise HTTPException(400, "Enter a destination")
    if d.kind == "Telegram":
        if not re.fullmatch(r"-?\d+|@[A-Za-z0-9_]+", d.target) or not re.fullmatch(
            r"\d+:[a-zA-Z0-9_-]+", d.secret
        ):
            raise HTTPException(400, "Check chat ID and bot token")
    elif d.kind == "SMTP":
        if (
            not re.fullmatch(r"[\w.-]+", d.target)
            or not d.secret
            or "@" not in d.user
            or "@" not in d.recipient
        ):
            raise HTTPException(400, "Use an SMTP hostname, email login and recipient")
    else:
        try:
            await asyncio.to_thread(validate_url, d.target)
        except Invalid as e:
            raise HTTPException(400, str(e)) from None
    if action == "test":
        with db() as c:
            users.recheck(c)
            if d.id is not None:
                saved(c, d.id, d.revision)
        try:
            config = d.model_dump()
            config["_buttons"] = messages.links(config)
            sample = messages.samples(d.message_format)
            event = d.test_event or ("Alert" if d.alerts else "Recovery" if d.recoveries else "Daily")
            await collector.send(config, "Test notification · Sample data\n"+sample[event])
        except Exception:
            raise HTTPException(400, "Notification delivery failed") from None
    else:
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            users.recheck(c)
            if c.execute("SELECT 1 FROM destinations WHERE name=? AND id!=?",
                         (d.name, d.id or 0)).fetchone():
                raise HTTPException(409, "Choose a unique destination name")
            config = d.model_dump(include={"target","user","recipient","secret","kind","dashboard_url"})
            encoded = crypto().encrypt(json.dumps(config).encode()).decode()
            notification_rules.check_services(c, d.rules.services)
            values = (d.name, d.kind, encoded, d.enabled, d.alerts, d.recoveries, d.daily,
                      d.message_format, d.include_links, d.rules.model_dump_json(exclude_defaults=True, exclude={"anomalies"}))
            if d.id is None:
                created = c.execute("""INSERT INTO destinations(name,kind,config,enabled,alerts,recoveries,daily,message_format,include_links,rules)
                             VALUES(?,?,?,?,?,?,?,?,?,?)""", values)
                anomaly_routes.set_subscription(c, created.lastrowid, 1, d.rules.anomalies)
                reports.sync_daily(c,created.lastrowid)
            else:
                live = saved(c, d.id, d.revision)
                before = notification_rules.required_rules(live["rules"])
                if not live["enabled"] and d.enabled:
                    c.execute("UPDATE report_schedules SET effective=? WHERE destination=?",(now(),d.id))
                rerouted = ((d.kind == "Gotify" and d.secret != old.get("secret", "")) or
                            any(config[k] != old.get(k,"") for k in ("target","user","recipient")))
                if rerouted:
                    subscriptions.reroute(c, d.id)
                if rerouted and not explicit_anomalies:
                    d.rules.anomalies = False
                if set(before.services) != set(d.rules.services) or rerouted:
                    reports.cancel(c, now(), did=d.id)
                    if c.execute("SELECT 1 FROM outbox WHERE destination=? AND sent IS NULL AND attempts<5",
                                 (d.id,)).fetchone():
                        raise HTTPException(409, "Deliver pending messages first or create a new destination")
                anomaly_routes.set_subscription(c, d.id, live["revision"] + 1, d.rules.anomalies)
                c.execute("""UPDATE destinations SET name=?,kind=?,config=?,enabled=?,alerts=?,
                             recoveries=?,daily=?,message_format=?,include_links=?,rules=?,revision=revision+1 WHERE id=?""", values+(d.id,))
                reports.sync_daily(c,d.id)
    return {"ok": True}


@app.post("/api/destinations/{did}/toggle")
def toggle_destination(did: int, revision: int):
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        users.recheck(c)
        row = saved(c, did, revision)
        if not row["enabled"]:
            notification_rules.required_rules(row["rules"])
            c.execute("UPDATE report_schedules SET effective=? WHERE destination=?",(now(),did))
        c.execute("UPDATE destinations SET enabled=1-enabled, revision=revision+1 WHERE id=?", (did,))
    return {}


@app.delete("/api/destinations/{did}")
def disconnect(did: int, revision: int):
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        users.recheck(c)
        saved(c, did, revision)
        c.execute("DELETE FROM outbox WHERE destination=? AND sent IS NULL", (did,))
        c.execute("DELETE FROM destinations WHERE id=?", (did,))
    return {}


@app.post("/api/backup")
def snapshot():
    return {"file": backup()}


if os.path.isdir("static"):
    app.mount("/", StaticFiles(directory="static", html=True))
