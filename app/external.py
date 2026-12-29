"""Scoped clients read stored observations. Management uses the administrator session."""
from contextlib import contextmanager, closing
from dataclasses import dataclass
import hashlib
import json
import re
import secrets
import sqlite3

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from . import external_observations as observations
from . import rss_view, analytics, capabilities, collector, journey, report_api, report_metrics, rss, store, users

router = APIRouter()
SCOPES = ["status", "health", "services", "alerts", "activity", "statistics", "scheduling", "metrics", "live", "service_names"]
PROFILES = {
    "Homepage": ["status"],
    "Health Check": ["health"],
    "Home Assistant": ["status", "services", "alerts"],
    "Home Assistant Extended": ["status", "services", "alerts", "health", "scheduling", "live"],
    "Prometheus": ["metrics"],
    "Statistics": ["statistics"],
    "Full Read Access": SCOPES,
}
DAY = 86400
KINDS = analytics.MANAGERS | {"Prowlarr", "Byparr", "Jellyfin", "qBittorrent"}


def install(c):
    c.execute("INSERT OR IGNORE INTO settings(k,v) VALUES('external_installation',lower(hex(randomblob(16))))")
    c.execute("""CREATE TABLE IF NOT EXISTS read_credentials(
        id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, digest BLOB UNIQUE NOT NULL,
        scopes TEXT NOT NULL, services TEXT, created INTEGER NOT NULL, expires INTEGER,
        last_used INTEGER, revoked INTEGER)""")


def revision(c):
    # A connection deleted while the form is open must not silently change its effect.
    rows = list(map(tuple, c.execute("SELECT id, revision, name FROM services ORDER BY id")))
    return hashlib.sha256(json.dumps([store.get(c, "access_revision"), rows]).encode()).hexdigest()


class Change(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    revision: str = Field(max_length=64)


class Create(Change):
    name: str = Field(min_length=1, max_length=80)
    scopes: list[str] = Field(min_length=1, max_length=len(SCOPES))
    services: list[int] | None = Field(default=None, min_length=1, max_length=256)
    expires: int | None = Field(default=None, gt=0, le=253402300799)


class Revoke(Change):
    id: int = Field(gt=0, lt=2**63)


class Metrics(Change):
    enabled: bool


@contextmanager
def edit(item):
    with store.db() as c:
        c.execute("BEGIN IMMEDIATE")
        users.recheck(c)
        if revision(c) != item.revision:
            raise HTTPException(409, "Access or services changed. Refresh and review your changes.")
        yield c
        store.put(c, "access_revision", secrets.token_hex(16))


@router.get("/api/access")
def settings():
    with store.db() as c:
        c.execute("BEGIN")
        keys = [dict(row) for row in c.execute("""SELECT id,name,scopes,services,created,expires,
                last_used AS lastUsed,revoked FROM read_credentials ORDER BY id DESC""")]
        for row in keys:
            row["scopes"] = json.loads(row["scopes"])
            if row["services"] is not None:
                row["services"] = json.loads(row["services"])
        return dict(revision=revision(c), profiles=PROFILES, keys=keys, now=store.now(),
                    metrics=store.get(c, "expose_metrics") == "1",
                    services=[dict(s) for s in c.execute("SELECT id,name FROM services ORDER BY name")])


@router.post("/api/access/create")
def create(item: Create):
    with edit(item) as c:
        stamp = store.now()
        expires = item.expires if "expires" in item.model_fields_set else stamp + 365 * DAY
        if expires is not None and expires <= stamp:
            raise HTTPException(400, "Choose a future expiration.")
        if not item.name.strip() or set(item.scopes).difference(SCOPES):
            raise HTTPException(400, "Choose a name and valid read permissions.")
        if {"live","service_names"}.intersection(item.scopes) and "services" not in item.scopes:
            raise HTTPException(400, "Live measurements and configured names require service status.")
        if item.services is not None and set(item.services).difference(
                row[0] for row in c.execute("SELECT id FROM services")):
            raise HTTPException(409, "Services changed. Refresh and review your changes.")
        token = "ia_" + secrets.token_urlsafe(32)
        key = c.execute("""INSERT INTO read_credentials(name,digest,scopes,services,created,expires)
               VALUES(?,?,?,?,?,?)""", (item.name.strip(), hashlib.sha256(token.encode()).digest(),
               json.dumps(sorted(set(item.scopes))),
               json.dumps(sorted(set(item.services))) if item.services is not None else None,
               stamp, expires)).lastrowid
    return dict(id=key, token=token)


@router.post("/api/access/revoke")
def revoke(item: Revoke):
    with edit(item) as c:
        if not c.execute("UPDATE read_credentials SET revoked=? WHERE id=? AND revoked IS NULL",
                         (store.now(), item.id)).rowcount:
            raise HTTPException(409, "Key unavailable. Refresh before continuing.")
    return {"ok": True}


@router.post("/api/access/metrics")
def metrics_enabled(item: Metrics):
    with edit(item) as c:
        store.put(c, "expose_metrics", "1" if item.enabled else "0")
    return {"ok": True}


async def access(req, call_next):
    """External credentials never substitute for a browser session."""
    if req.method != "GET":
        response = JSONResponse({"detail": "Read-only endpoint."}, 405, headers={"Allow": "GET"})
    else:
        response = await call_next(req)
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@dataclass(frozen=True)
class Access:
    """An empty selection means no instances. Only a null grant includes future instances."""
    scopes: frozenset[str]
    services: frozenset[int] | None

    def select(self, available, requested=None):
        allowed = set(available)
        if self.services is not None:
            allowed.intersection_update(self.services)
        if requested is not None:
            if not set(requested).issubset(allowed):
                raise HTTPException(403, "Service outside this grant.")
            allowed.intersection_update(requested)
        return sorted(allowed)


def touch(key, stamp):
    # Separate, best-effort audit write. Never run configuration capture or block a collector.
    try:
        with closing(sqlite3.connect(store.DB, timeout=0)) as audit, audit:
            changed=audit.execute("""UPDATE read_credentials SET last_used=? WHERE id=? AND revoked IS NULL
                             AND (last_used IS NULL OR last_used<?)""", (stamp, key, stamp-59))
            if changed.rowcount:
                from . import users
                users.audit(audit,"Scoped read",actor=f"api:{key}")
    except sqlite3.OperationalError:
        pass


@contextmanager
def read(req, permission, requested=None):
    unauthorized = HTTPException(401, "Valid bearer token required.", headers={"WWW-Authenticate": "Bearer"})
    headers = req.headers.getlist("authorization")
    if len(headers) != 1 or not re.fullmatch(r"(?i:Bearer) ia_[a-zA-Z0-9_-]{43}", headers[0]):
        raise unauthorized
    digest = hashlib.sha256(headers[0][7:].encode()).digest()
    with store.db() as c:
        c.execute("BEGIN")
        stamp = store.now()
        row = c.execute("""SELECT id,scopes,services,last_used FROM read_credentials
                WHERE digest=? AND revoked IS NULL AND (expires IS NULL OR expires>?)""",
                (digest, stamp)).fetchone()
        if row is None:
            raise unauthorized
        grant = Access(frozenset(json.loads(row["scopes"])),
                       frozenset(json.loads(row["services"])) if row["services"] is not None else None)
        if permission not in grant.scopes:
            raise HTTPException(403, "Insufficient read permissions.")
        if permission == "metrics" and store.get(c, "expose_metrics") != "1":
            raise HTTPException(404, "Metrics disabled.")
        ids = grant.select((s[0] for s in c.execute("SELECT id FROM services")), requested)
        # A read credential has no personal dismissals. Never inherit account 1.
        c.execute("CREATE TEMP VIEW incident_dismissals AS SELECT incident,dismissed FROM main.incident_dismissals WHERE 0")
        if grant.services is not None:
            from . import access as policy, users
            policy.install(c,grant.services,users.ALL,external=True)
        c.execute("PRAGMA query_only=ON")
        req.state.read_scopes = grant.scopes
        yield c, stamp, ids
    if row["last_used"] is None or stamp - row["last_used"] >= 60:
        touch(row["id"], stamp)


def observed(c, stamp, ids):
    """Build a bounded projection, never return a snapshot, address, name or upstream text."""
    for s in c.execute("""SELECT id,kind,checked,success,error,
            json_extract(snapshot,'$.total') AS total, json_array_length(snapshot,'$.queue') AS visible
            FROM services WHERE enabled=1 AND id IN (SELECT value FROM json_each(?)) ORDER BY id""",
            (json.dumps(ids),)):
        partial = s["error"] == capabilities.PARTIAL
        at = s["checked"] if partial else s["success"]
        fresh = s["checked"] is not None and 0 <= stamp - s["checked"] < 90
        online = bool(fresh and (partial or not s["error"]) and at is not None and 0 <= stamp - at < 90)
        state = ("Missing" if s["checked"] is None else "Stale" if not fresh else
                 "Offline" if not online else "Partial" if partial else "Online")
        queue = online and s["kind"] in analytics.MANAGERS and type(s["total"]) is int
        yield dict(id=s["id"], kind=s["kind"] if s["kind"] in KINDS else "Other", checked=s["checked"],
                   online=online, state=state, queue=s["total"] if queue else None,
                   visible=s["visible"] if queue else None)


def counts(c, ids):
    return {s: (active, opened) for s, active, opened in c.execute("""
        SELECT i.service,count(*) FILTER(WHERE d.dismissed IS NULL),count(*)
        FROM monitored_incidents i LEFT JOIN incident_dismissals d ON d.incident=i.id
        WHERE i.closed IS NULL AND i.service IN (SELECT value FROM json_each(?)) GROUP BY i.service""",
        (json.dumps(ids),))}


def schedule(c, stamp, rows):
    plan = rss.read(c)
    managers = {r["id"] for r in rows if r["kind"] in analytics.MANAGERS}
    affected = managers.intersection(map(int, plan.get("rules", {})))
    mode = plan.get("mode", "Off") if affected else "Off"
    state = mode
    reliability = None
    if mode == "Managed":
        health = report_metrics._schedule(c, [(stamp-86400, stamp+1)], affected, stamp)
        timers = []
        sources = rss.sources(c)
        for sid, service in sources.items():
            if sid not in affected:
                continue
            tasks = json.loads(service["snapshot"]).get("tasks", [])
            interval = next((t.get("interval") for t in tasks if t.get("key")=="RssSync"), None)
            timers.append(rss_view.timer_state(plan, service, plan["rules"][str(sid)], interval, stamp))
        # Scope the instance checks to this grant. A server time-zone change
        # prevents all Managed dispatch, even before the first missed slot.
        selected = {str(sid):plan["rules"][str(sid)] for sid in affected}
        if (rss.control_errors(dict(plan, rules=selected), sources)
                or any(t in ("Service changed","Mismatch") for t in timers)):
            state = "Degraded"
        elif any(t != "Verified" for t in timers):
            state = "Unknown"
        elif not 0 <= stamp-rss.heartbeat < 90 or any(
                r["id"] in affected and r["state"] != "Online" for r in rows):
            state = "Degraded"
        else:
            state = "Healthy"
        if health is not None:
            due = health.get("expected", 0)
            done = health.get("completed", 0)
            failed = health.get("failed", 0)
            waiting = due-done-health["missed"]-health["unconfirmed"]
            reliability = dict(due=due, completed=done, failed=failed, pending=waiting,
                               skipped=health["missed"]-failed, unconfirmed=health["unconfirmed"],
                               confirmedPercent=round(100*done/due, 2) if due else None)
    # Keep the original v1 indicator for existing automations. Only the
    # scheduling grant receives the separate current and historical readings.
    combined = state
    if mode == "Managed" and state == "Healthy":
        if reliability is None:
            combined = "Unknown"
        elif reliability["failed"] or reliability["skipped"] or reliability["unconfirmed"]:
            combined = "Degraded"
    return dict(mode=mode, rss=combined, schedulerHealth=state, reliability24h=reliability,
                services=sorted(affected))


@router.get("/api/v1/status")
def status(request: Request):
    with read(request, "status") as (c, stamp, ids):
        rows = list(observed(c, stamp, ids))
        issues = counts(c, ids)
        enabled, online = len(rows), sum(r["online"] for r in rows)
        checks = [r["checked"] for r in rows if r["checked"] is not None]
        freshness = ("Missing" if not checks else "Stale" if any(r["state"] == "Stale" for r in rows)
                     else "Partial" if any(r["state"] != "Online" for r in rows) else "Fresh")
        managers = [r for r in rows if r["kind"] in analytics.MANAGERS]
        queues = [r["queue"] for r in managers if r["queue"] is not None]
        visible = [r["visible"] for r in managers if r["visible"] is not None]
        queue = sum(queues) if queues else None
        incomplete = len(queues) < len(managers)
        display = f"{online} / {enabled}"
        if freshness != "Fresh":
            display += " · " + freshness
        age = f"{stamp-min(checks)}s ago" if checks and max(checks) <= stamp else "Unknown"
        return dict(generatedAt=stamp, updatedAt=min(checks, default=None), freshness=freshness,
                    serviceDisplay=display, updated=age,
                    services=f"{online} / {enabled}", online=online, enabled=enabled,
                    alerts=sum(i[0] for i in issues.values()), openIncidents=sum(i[1] for i in issues.values()),
                    queue=queue, visibleQueue=sum(visible) if visible else None, queuePartial=incomplete,
                    queueDisplay="Unknown" if queue is None else str(queue) + ("+" if incomplete else ""),
                    rss=schedule(c, stamp, rows)["rss"])


@router.get("/api/v1/health")
def health(request: Request):
    with read(request, "health") as (_, stamp, ids):
        ok = all(0 <= stamp-t < 90 for t in (collector.heartbeat, rss.heartbeat))
        return JSONResponse(dict(generatedAt=stamp, healthy=ok), 200 if ok else 503)


@router.get("/api/v1/scheduling/status")
def scheduling(request: Request, service: report_api.Services = None):
    with read(request, "scheduling", service) as (c, stamp, ids):
        rows = list(observed(c, stamp, ids))
        summary = schedule(c, stamp, rows)
        return dict(generatedAt=stamp, **summary, items=observations.schedule_details(c, stamp, summary, rows))


@router.get("/api/v1/services")
def services(request: Request, service: report_api.Services = None, names: bool = False,
             offset: int = Query(0, ge=0, le=2**31-1), limit: int = Query(50, ge=1, le=100)):
    with read(request, "services", service) as (c, stamp, ids):
        rows = list(observed(c, stamp, ids))
        page = rows[offset:offset+limit]
        scopes = request.state.read_scopes
        observations.enrich(c, stamp, page, scopes, names)
        return dict(generatedAt=stamp, items=page, offset=offset, total=len(rows),
                    installation=store.get(c, "external_installation"), scopes=sorted(scopes))


@router.get("/api/v1/alerts")
def alerts(request: Request, service: report_api.Services = None,
           offset: int = Query(0, ge=0, le=2**31-1), limit: int = Query(50, ge=1, le=100)):
    with read(request, "alerts", service) as (c, stamp, ids):
        rows = c.execute("""SELECT i.service,i.opened,i.code,d.dismissed,h.severity,a.acknowledged
             FROM monitored_incidents i LEFT JOIN incident_dismissals d ON d.incident=i.id
             LEFT JOIN incident_details h ON h.incident=i.id
             LEFT JOIN alert_actions a ON a.incident=i.id
             WHERE i.closed IS NULL AND i.service IN (SELECT value FROM json_each(?))
             ORDER BY i.opened DESC, i.id DESC LIMIT ? OFFSET ?""", (json.dumps(ids), limit, offset)).fetchall()
        items = [dict(service=r["service"], opened=r["opened"], dismissed=r["dismissed"],
                      type=observations.category(r["code"]), acknowledged=r["acknowledged"] is not None,
                      severity=r["severity"] if r["severity"] in {"warning","error","notice"} else "unknown")
                 for r in rows]
        total, unack, snoozed = c.execute("""SELECT count(*), count(*) FILTER(WHERE a.acknowledged IS NULL),
             count(*) FILTER(WHERE a.snoozed_until > ?)
             FROM monitored_incidents i LEFT JOIN alert_actions a ON a.incident=i.id
             WHERE i.closed IS NULL AND i.service IN (SELECT value FROM json_each(?))""",
             (stamp, json.dumps(ids))).fetchone()
        return dict(generatedAt=stamp, items=items, offset=offset, total=total, unacknowledged=unack,
                    needsAttention=unack, acknowledged=total-unack, snoozed=snoozed)


@router.get("/api/v1/activity")
def activity(request: Request, service: report_api.Services = None,
             offset: int = Query(0, ge=0, le=2**31-1), limit: int = Query(50, ge=1, le=100)):
    with read(request, "activity", service) as (c, stamp, ids):
        rows = c.execute("""SELECT service,at,lower(action) FROM events
                 WHERE service IN (SELECT value FROM json_each(?))
                 ORDER BY at DESC,rowid DESC LIMIT ? OFFSET ?""", (json.dumps(ids), limit+1, offset))
        categories = {"grabbed": "Grabbed", **dict.fromkeys(journey.IMPORTS, "Imported"),
                      **dict.fromkeys(journey.FAILURES, "Failed")}
        items = [dict(service=sid, at=at, action=categories.get(action, "Other")) for sid, at, action in rows]
        return dict(generatedAt=stamp, items=items[:limit], offset=offset, more=len(items)>limit)


@router.get("/api/v1/statistics")
@router.get("/api/v1/reports/summary")
@router.get("/api/v1/reports/compare")
def statistics(request: Request, start: int | None = None, end: int | None = None,
               beforeStart: int | None = None, beforeEnd: int | None = None,
               service: report_api.Services = None, section: report_api.Sections = None,
               excludeMaintenance: bool = False, includeAnomalies: bool = False):
    with read(request, "statistics", service) as (c, stamp, ids):
        if not ids:  # report_metrics treats [] as all services.
            raise HTTPException(404, "No services in scope.")
        if request.url.path.endswith("/compare") and (beforeStart is None or beforeEnd is None):
            raise HTTPException(400, "Choose a comparison period.")
        end = stamp if end is None else end
        start = end-DAY if start is None else start
        return report_metrics.calculate(c, start, end, beforeStart, beforeEnd, services=ids,
                                        sections=section, excludeMaintenance=excludeMaintenance,
                                        includeAnomalies=includeAnomalies, stamp=stamp,
                                        strictAnnotations=True)


@router.get("/metrics")
def metrics(request: Request):
    with read(request, "metrics") as (c, stamp, ids):
        rows = list(observed(c, stamp, ids))
        issues = counts(c, ids)
        samples = {}
        for r in rows:
            sid = r["id"]
            sample = samples[sid] = {"active_incidents": issues.get(sid, (0, 0))[0]}
            if r["state"] not in ("Missing", "Stale"):
                sample["service_up"] = int(r["online"])
                sample["collection_partial"] = int(r["state"] == "Partial")
                duration = c.execute("SELECT json_extract(snapshot,'$._collectionSeconds') FROM services WHERE id=?",
                                     (sid,)).fetchone()[0]
                if r["online"] and type(duration) in (float,int) and 0 <= duration < 86400:
                    sample["collector_duration_seconds"] = duration
                last = c.execute("""SELECT timeouts FROM performance_checks
                        WHERE at=? AND service=? ORDER BY rowid DESC LIMIT 1""", (r["checked"], sid)).fetchone()
                if last and r["kind"] == "Byparr" and last["timeouts"] is not None:
                    sample["byparr_timeouts_total"] = last["timeouts"]
            if r["queue"] is not None:
                sample["queue_size"] = r["queue"]
            if r["kind"] in analytics.MANAGERS:
                runs = report_metrics._schedule(c, [(stamp-DAY, stamp+1)], {sid}, stamp)
                if runs is not None:
                    sample["rss_runs_24h"] = runs["completed"]
                    sample["rss_misses_24h"] = runs["missed"]
        lines = []

        def family(name, values, kind="gauge"):
            name = "insightarr_" + name
            lines.append(f"# TYPE {name} {kind}")
            for labels, value in values:
                lines.append(f"{name}{labels} {value}")

        family("services_enabled", [("", len(rows))])
        for metric in sorted(set().union(*(s.keys() for s in samples.values()))):
            values = [(f'{{service_id="{sid}"}}', s[metric]) for sid,s in samples.items() if metric in s]
            counter = metric.endswith("_total")
            family(metric, values, "counter" if counter else "gauge")
            # Sum only observed samples. A changing population cannot be a counter.
            aggregate = metric.removesuffix("_total")
            if metric == "collector_duration_seconds":
                family("max_" + aggregate, [("", max(v for _, v in values))])
            else:
                family("sum_" + aggregate, [("", sum(v for _, v in values))])
        return Response("\n".join(lines)+"\n", media_type="text/plain; version=0.0.4; charset=utf-8")
