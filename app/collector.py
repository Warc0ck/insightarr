import asyncio
import datetime as dt
import hmac
import json
import logging
import smtplib
from time import perf_counter
import ssl
import sqlite3
from email.message import EmailMessage
from itertools import combinations
from typing import Literal, get_args
from zoneinfo import ZoneInfo
import os
import secrets
import httpx
from .store import db, get, put, crypto, now, backup
from .sources import Invalid, SEARCH, probe, validate_url
from .diagnostics import GROUP, PREFIX, LEVELS
from . import reports, byparr, prowlarr, jellyfin, capabilities, operations, coverage, messages, rss_view, rss as scheduler
from . import anomalies, anomaly_routes
from . import journey, journey_actions, videos, notification_rules, alert_actions, instability, delivery, performance, history

CHANNELS = ("Telegram", "Discord", "ntfy", "Gotify", "Webhook", "SMTP")
log = logging.getLogger("uvicorn.error")
wake = asyncio.Event()
heartbeat = 0


def notify(c, message, category="Alert", day=None, service_id=None, incident_id=None, *,
           severity="warning", previous=None, reminder=False, suppressed=()):
    stamp = now()
    flag = notification_rules.EVENTS[category]
    anomaly = False
    if incident_id is not None:
        source = c.execute("SELECT code FROM incidents WHERE id=?", (incident_id,)).fetchone()
        anomaly = bool(source and source[0].startswith(anomaly_routes.PREFIX))
        if anomaly and anomaly_routes.duplicate(c, incident_id):
            return
    rows = c.execute(
        f"SELECT id,message_format,include_links,enabled,alerts,recoveries,daily,rules FROM destinations WHERE enabled=1 AND {flag}=1 AND (? IS NULL OR last_day IS NOT ?)",
        (day, day),
    ).fetchall()
    for row in rows:
        rules = notification_rules.saved_rules(row["rules"], anomalies=anomaly_routes.subscribed(c, row["id"]))
        if rules is None or row["id"] in suppressed:
            continue
        if day and not reports.daily_allowed(c,row["id"],rules):
            continue
        if not notification_rules.evaluate(row, rules, category, service_id, severity, anomaly=anomaly)[0]:
            continue
        if category == "Alert" and incident_id is not None:
            if not reminder and anomaly_routes.forwarded(c, incident_id, row["id"]):
                continue
            if previous and LEVELS[rules.severity] <= LEVELS[previous]:
                continue
            if reminder:
                if not delivery.needs_reminder(c, incident_id, row["id"]):
                    continue
            elif not c.execute("INSERT OR IGNORE INTO routed_alerts VALUES(?,?)",
                             (incident_id, row["id"])).rowcount:
                continue
        held, _ = alert_actions.pause(c, rules, category, service_id, incident_id, stamp)
        group = None
        if category == "Recovery":
            if held and delivery.silent_recovery(c, rules, row["id"], service_id, incident_id):
                continue
            if rules.groupRecoveries:
                group = delivery.group_end(c, row, stamp)
        fmt = row["message_format"] if callable(message) else None
        text = message(fmt, rules) if fmt else message
        queued = c.execute("""INSERT INTO outbox(msg,due,destination,category,message_format,service_id,include_links,
                                      incident_id,rules_applied,occurrence,held_until,group_until,reminder)
                     VALUES(?,?,?,?,?,?,?,?,1,(SELECT occurrence FROM incident_keys WHERE incident=?),?,?,?)""",
                  (text, stamp, row["id"], category, fmt, service_id, row["include_links"] if fmt else 0,
                   incident_id, incident_id, held, group, reminder))
        if anomaly or (category == "Daily" and rules.anomalies):
            c.execute("INSERT INTO anomaly_outbox VALUES(?)", (queued.lastrowid,))
        if day:
            reports.record_daily(c,row["id"],stamp,queued.lastrowid,held)
            c.execute("UPDATE destinations SET last_day=? WHERE id=?", (day, row["id"]))


def incident(c, service, code, present, *, observed=None, severity="warning",
             reason="", silent=False, affected=()):
    ts = observed or now()
    sid = service["id"]
    cur = c.execute(
        """SELECT i.id,coalesce(p.peak,d.severity,'warning') AS peak FROM incidents i
           LEFT JOIN incident_details d ON d.incident=i.id
           LEFT JOIN incident_routing p ON p.incident=i.id
           WHERE i.service=? AND i.code=? AND i.closed IS NULL""",
        (sid, code),
    ).fetchone()
    previous = cur["peak"] if cur and cur["peak"] in LEVELS else "warning"
    escalated = bool(cur and present and LEVELS.get(severity, 2) > LEVELS[previous])
    if present:
        iid = cur[0] if cur else c.execute(
            "INSERT INTO incidents(service,code,opened) VALUES(?,?,?)",
            (sid, code, ts),
        ).lastrowid
        c.execute(
            """INSERT INTO incident_details(incident,severity,reason,last_seen)
               VALUES(?,?,?,?) ON CONFLICT(incident) DO UPDATE SET
               severity=excluded.severity, reason=excluded.reason,
               last_seen=excluded.last_seen""",
            (iid, severity, reason, ts),
        )
        if not cur or escalated or severity != previous:
            # Keep the latest level for the UI, and the peak for matching a later recovery.
            peak = severity if escalated or not cur else previous
            c.execute("""INSERT INTO incident_routing VALUES(?,?)
                         ON CONFLICT(incident) DO UPDATE SET peak=excluded.peak
                         WHERE peak!=excluded.peak""", (iid, peak))
    elif cur:
        c.execute("UPDATE incidents SET closed=? WHERE id=?", (ts, cur[0]))
    if (bool(cur) != present or escalated) and not silent:
        number = iid if present else cur[0]
        if present and not cur:
            anomaly_routes.overlaps(c, sid, code, number, ts, affected)
        if code == instability.OUTAGE and not escalated:
            operations.record(c, "offline" if present else "online", sid, number, stamp=ts)
        suppressed = () if present else supersede(c, number, ts)
        announce(c, service, number, code, ts, previous if not present or escalated else None,
                 suppressed=suppressed)
    return iid if present else None


def snooze(c, iid, stamp, until):
    c.execute("""UPDATE outbox SET held_until=? WHERE incident_id=? AND category='Alert'
                 AND occurrence=(SELECT occurrence FROM incident_keys WHERE incident=?)
                 AND sent IS NULL AND cancelled IS NULL AND attempts<5""", (until, iid, iid))
    service = c.execute("""SELECT s.id,s.name,i.code FROM services s
                           JOIN incidents i ON i.service=s.id WHERE i.id=?""", (iid,)).fetchone()
    announce(c, service, iid, service["code"], stamp, reminder=True)


def announce(c, service, number, code, ts, previous=None, *, suppressed=(), reminder=False):
    record = c.execute("""SELECT i.opened,i.closed,d.last_seen,d.severity FROM incidents i
                          LEFT JOIN incident_details d ON d.incident=i.id WHERE i.id=?""",
                       (number,)).fetchone()
    present = record["closed"] is None
    sid = service["id"]
    count = c.execute("""SELECT count(*) FROM monitored_incidents WHERE service=? AND code=?
                         AND opened>? AND opened<=?""", (sid, code, ts-86400, ts)).fetchone()[0]
    indexer_checks = None
    if code == byparr.WARNING and not present:
        indexer_checks = c.execute(
            "SELECT count(*) FROM incidents WHERE closed IS NULL AND code LIKE ?",
            (PREFIX + "Indexer%",)).fetchone()[0]

    def render(fmt, rules):
        checks = None if rules.services else indexer_checks
        text = messages.incident_text(fmt, name=service["name"], code=code, number=number,
                                      count=count, indexer_checks=checks, **dict(record))
        if code == instability.WARNING:
            text += (" · " if fmt == "Compact" else "\n") + instability.describe(c, number, ts)
        return text

    notify(c, render, "Alert" if present else "Recovery", service_id=sid, incident_id=number,
           severity=(record["severity"] or "warning") if present else previous,
           previous=previous if present else None, reminder=reminder, suppressed=suppressed)


def reconcile_health(c, s, checks, ts):
    """Reconcile only a fresh, complete health response for this service."""
    sid = s["id"]
    grouped = c.execute(
        """SELECT i.id, d.dismissed FROM incidents i
           LEFT JOIN incident_dismissals d ON i.id=d.incident
           WHERE i.service=? AND i.code=? AND i.closed IS NULL""", (sid, GROUP)
    ).fetchone()
    if grouped:
        # A split is not a recovery. Do not send duplicate alerts on upgrade.
        incident(c, s, GROUP, False, observed=ts, silent=bool(checks))
        if checks:
            c.execute(
                """INSERT OR REPLACE INTO incident_details
                   (incident,severity,reason,last_seen,split) VALUES(?,?,?,NULL,1)""",
                (grouped["id"], "warning", "Replaced by individual health checks at upgrade."),
            )
    active = {r[0] for r in c.execute(
        "SELECT code FROM incidents WHERE service=? AND closed IS NULL AND code LIKE ?",
        (sid, PREFIX + "%"),
    )}
    for code in active - checks.keys():
        incident(c, s, code, False, observed=ts)
    for code, detail in checks.items():
        iid = incident(c, s, code, True, observed=ts, silent=bool(grouped), **detail)
        if grouped and grouped["dismissed"] is not None and code not in active:
            c.execute("INSERT INTO incident_dismissals VALUES(?,?)", (iid, grouped["dismissed"]))


def _detect(c, service, stamp, import_gap=False):
    # A comparison failure must never turn a valid service check into an
    # outage or interfere with the RSS control loop. Roll back only detection.
    c.execute("SAVEPOINT detection")
    try:
        anomalies.observe(c, service, stamp, incident, import_gap=import_gap)
    except Exception as exc:
        c.execute("ROLLBACK TO detection")
        c.execute("UPDATE anomaly_state SET checked=0 WHERE service=?", (service["id"],))
        failed = True
        log.error("Anomaly comparison failed for service %d (%s)", service["id"], type(exc).__name__)
    else:
        failed = False
    finally:
        c.execute("RELEASE detection")
    key = f'anomaly_error_{service["id"]}'
    if bool(get(c, key)) != failed:
        operations.record(c, "comparison_failed" if failed else "comparison_ok", service["id"], stamp=stamp)
        put(c, key, "1" if failed else "")


def known_identity(c, sid, kind):
    """Use the existing inventory pin for Jellyfin, including upgraded stores."""
    query = ("SELECT server FROM jelly_inventory WHERE service=?" if kind == "Jellyfin"
             else "SELECT fingerprint FROM service_identity WHERE service=?")
    row = c.execute(query, (sid,)).fetchone()
    return row[0] if row else None


def persist(c, s, data, failure=None):
    sid = s["id"]
    ts = now()
    if not c.execute(
        "SELECT 1 FROM services WHERE id=? AND revision=? AND enabled=1",
        (sid, s["revision"]),
    ).fetchone():
        return
    identity = data.pop("_identity", None)
    known = known_identity(c, sid, s["kind"])
    if s["kind"] == "Jellyfin":
        # Older observations use _videoServer. Keep a single durable identity,
        # shared with inventory scans and both kinds of live title lookup.
        host = data.setdefault("_videoServer", identity)
        if not failure and identity and host != identity:
            failure = "Service identity changed"
        identity = host
    elif not failure and not known:
        # A locked timer must never learn whom to trust from a later poll.
        # Only an identity recorded before activation can authorize recovery.
        plan = scheduler.read(c) if s["kind"] in scheduler.DEFAULTS else {}
        if plan.get("mode") in ("Managed", "Recovery") and str(sid) in plan["rules"]:
            failure = "Service identity changed"
        elif identity:
            c.execute("INSERT OR IGNORE INTO service_identity VALUES(?,?)", (sid, identity))
    if not failure and known and known != identity:
        failure = "Service identity changed"
    if s["kind"] == "Jellyfin" and failure == "Service identity changed":
        videos.identity_changed(c, sid, ts)
    performance.observe(c, s, data, ts, failure)
    if s["kind"] == "Byparr":
        byparr.observe(c, s, data, ts, failure, incident)
    if s["kind"] == "Prowlarr" and not failure:
        prowlarr.observe(c, sid, data, ts)
    if s["kind"] == "Jellyfin":
        jellyfin.observe(c, s, data, ts, failure)
    journey.observe(c, s, data, ts, failure)
    # Journey counters belong to the observation store, not every dashboard response.
    for entry in data.get("torrents", {}).values():
        entry.pop("added", None)
        entry.pop("bytesDone", None)
        entry.pop("_size", None)
    for entry in data.get("queue", []):
        entry.pop("downloadState", None)
    coverage.observe(c, s, data, ts, failure)
    # Preserve the existing failure gate for required endpoints, including for
    # older schedulers reading this volume. Only complete checks advance success.
    error = failure or (capabilities.PARTIAL if data.get("partial") else None)
    c.execute("UPDATE services SET checked=?,error=? WHERE id=?", (ts, error, sid))
    start = s["success"]
    if not error and s["error"] and not start:
        first = c.execute("""SELECT opened FROM incidents WHERE service=? AND
                          code='Service unavailable' AND closed IS NULL""", (sid,)).fetchone()
        start = first[0] if first else s["checked"]
    instability.observe(c, s, ts, error, incident)
    if failure:
        _detect(c, s, ts)
        return
    if not error and start and (s["error"] or ts - start > 90):
        c.execute("INSERT INTO gaps VALUES(?,?,?)", (sid, start, ts))
    import_gap = False
    if s["kind"] in scheduler.DEFAULTS:
        rss_view.observe_timer(c,s,data,ts)
        from . import imports
        import_gap = bool(data.get("importCheck") and "_importRuns" not in data and
                          data["importCheck"] != json.loads(s["snapshot"]).get("importCheck"))
        imports.save(c, sid, data, ts)
    for task in data.get("tasks", []):
        a, b = task["start"], task["end"]
        if a and b and a <= b and b >= ts - 90 * 86400:
            c.execute(
                """INSERT INTO runs VALUES(?,?,?,?,?) ON CONFLICT(service,task,start)
                   DO UPDATE SET end=excluded.end,result=excluded.result""",
                (sid, task["key"], a, b, task["result"]),
            )
    for e in data.pop("events", []):
        if e["at"] and e["at"] >= ts - 90 * 86400:
            c.execute(
                "INSERT OR IGNORE INTO events VALUES(?,?,?,?,?)",
                (sid, str(e["id"]), int(e["at"]), e["action"], e["ref"]),
            )
            if "match" in e:
                c.execute("""INSERT OR IGNORE INTO import_links
                          SELECT service,remote,?,? FROM events WHERE service=? AND remote=?
                          AND at=? AND action=?""",
                          (e["match"], e["at"], sid, str(e["id"]), int(e["at"]), e["action"]))
    if "down" in data:
        c.execute(
            "INSERT OR REPLACE INTO samples VALUES(?,?,?,?,?)",
            (sid, ts, data["down"], data["up"], data.get("active")),
        )
        # Keep raw counters out of the dashboard snapshot. Old clients can still report rates.
        pair = data.pop("counters", None)
        if pair and all(type(v) is int and 0 <= v < 2**63 for v in pair):
            c.execute("INSERT INTO transfer_counters VALUES(?,?,?,?)", (sid, ts, *pair))
    if "queue" in data:
        warning = any(x["warning"] for x in data["queue"])
        if warning or not data.get("truncated"):
            incident(c, s, "Queue warning", warning)
    if "healthChecks" in data:
        reconcile_health(c, s, data.pop("healthChecks"), data["checksAt"])
    if error and not all(k in data for k in ("missing", "cutoff", "health")):
        # 0.2.6 assumes a complete slow-check cache whenever checksAt is set.
        data.pop("checksAt", None)
    if data.get("tasks"):
        incident(c, s, "Task failed", any(x["result"] == "Failed" for x in data["tasks"]),
                 severity="error")
        for task in data["tasks"]:
            if task["key"] == "RssSync" and task["interval"] and task["interval"] > 0 and task["end"]:
                incident(c, s, "RSS sync overdue", ts - task["end"] > 120 * task["interval"] + 300)
    c.execute(
        "UPDATE services SET snapshot=?,success=? WHERE id=?",
        (json.dumps(data), s["success"] if error else ts, sid),
    )
    if not error and s["kind"] in scheduler.DEFAULTS:
        # A missing check means evidence is incomplete. Only an explicit empty
        # result clears that type of warning and releases a recovery.
        summaries = {}
        for code, items in journey.alerts(c, s, ts, summaries=summaries).items():
            iid = incident(c, s, code, bool(items), observed=ts,
                           reason=messages.EVENTS[code][1])
            if iid:
                # Keep the first evidence for each affected row. Queue IDs can be
                # reused and live observations can expire before an alert closes.
                pending = set(items)
                old = c.execute("""SELECT j.id,j.item,j.token,q.token AS current,
                        EXISTS (SELECT 1 FROM journey_events e WHERE e.service=? AND e.token=j.token
                            AND e.action='grabbed' AND e.at>j.captured) AS retry
                    FROM incident_journeys j LEFT JOIN journey_queue q ON q.service=? AND q.item=j.item
                    WHERE j.incident=? AND j.active=1""", (sid, sid, iid)).fetchall()
                removed = False
                for row in old:
                    same = row["current"] is None or row["current"] == row["token"] and not row["retry"]
                    if row["item"] in pending and same:
                        pending.remove(row["item"])
                    else:
                        removed = True
                        c.execute("UPDATE incident_journeys SET active=0 WHERE id=?", (row["id"],))
                for item in sorted(pending):
                    detail = journey.detail(c, sid, item, ts, summaries=summaries)
                    c.execute("""INSERT INTO incident_journeys(incident,item,token,evidence,captured,active)
                        VALUES(?,?,(SELECT token FROM journey_queue WHERE service=? AND item=?),?,?,1)""",
                              (iid, item, sid, item, json.dumps(dict(detail, captured=ts)), ts))
                if removed or (old and pending):
                    # An earlier group action never covers a later attempt.
                    journey_actions.sync(c, iid)
    _detect(c, s, ts, import_gap)
    return not error


def _commit_observation(s, data, failure=None):
    # Inventory and collector writes may contend. Keep the wait off the
    # event loop that runs RSS dispatch and acquire the lock before reading.
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        return persist(c, s, data, failure)


async def collect(s, force=False):
    started = perf_counter()
    try:
        pin = videos.pinned_server(s["id"]) if s["kind"] == "Jellyfin" else None
        data = await probe(
            s["kind"],
            s["url"],
            crypto().decrypt(s["token"]).decode(),
            dict(json.loads(s["snapshot"]), checksAt=None) if force else json.loads(s["snapshot"]),
            identity=pin,
        )
        if s["kind"] == "Jellyfin":
            await jellyfin.optional_log(s["id"], data)
        data["_collectionSeconds"] = perf_counter() - started
        accepted = await asyncio.to_thread(_commit_observation, s, data)
        if accepted and s["kind"] in ("Radarr","Sonarr","Whisparr"):
            from .rss_control import reconcile
            await asyncio.to_thread(reconcile, s)
    except Invalid as exc:
        await asyncio.to_thread(_commit_observation, s, {}, str(exc))
    except Exception:
        log.error("Collection failed for service %d", s["id"])
        await asyncio.to_thread(_commit_observation, s, {}, "Collection failed")


def report(c, ts):
    from .report_metrics import calculate
    def render(fmt, rules=None):
        data = calculate(c,ts-86400,ts,services=rules.services if rules else [],
                         sections=reports.TEMPLATES["Daily summary"],
                         includeAnomalies=bool(rules and rules.anomalies), stamp=ts)
        return reports.daily_body(data,fmt)
    return render


def mail(config, msg):
    addr = config["target"]
    envelope = EmailMessage()
    envelope["Subject"] = msg.splitlines()[0][:180]
    envelope["From"] = config["user"]
    envelope["To"] = config["recipient"]
    envelope.set_content(msg)
    accepted = False
    try:
        with smtplib.SMTP_SSL(addr,465,timeout=8,context=ssl.create_default_context()) as server:
            server.login(config["user"], config["secret"])
            server.send_message(envelope)
            accepted = True
    except (OSError,smtplib.SMTPException):
        # QUIT cannot undo acceptance of DATA. Do not retry a delivered message.
        if not accepted:
            raise


class Rejected(ValueError):
    pass


async def send(config, msg):
    kind, target, key = config["kind"], config["target"], config["secret"]
    buttons = config.get("_buttons",[])
    msg = "Insightarr · " + msg
    if kind != "Telegram" and buttons:
        msg += "\n\n" + "\n".join(f"{label} · {url}" for label,url in buttons)
    if kind == "SMTP":
        await asyncio.to_thread(mail, config, msg)
        return
    headers = {}
    if kind=="Webhook" and config.get("_report_id"):
        headers["Idempotency-Key"] = config["_report_id"]
    if kind == "Telegram":
        url = f"https://api.telegram.org/bot{key}/sendMessage"
        payload = {"chat_id": target, **messages.telegram(msg,buttons)}
    else:
        url = target
        await asyncio.to_thread(validate_url, url)
        if kind == "Discord":
            payload = {"content": msg, "allowed_mentions": {"parse": []}}
        elif kind == "Gotify":
            headers["X-Gotify-Key"] = key
            payload = {"message": msg, "title": "Insightarr"}
        else:
            if key:
                headers["Authorization"] = "Bearer " + key
            payload = {"message": msg}
    async with httpx.AsyncClient(
        follow_redirects=False, timeout=8, trust_env=False
    ) as client:
        fields = {"content": msg.encode()} if kind == "ntfy" else {"json": payload}
        r = await client.post(url, headers=headers, **fields)
        # A confirmed button rejection means no message was sent. Never resend on timeout.
        if kind=="Telegram" and buttons and r.status_code==400 and "button" in str(r.json().get("description","")).lower():
            payload.pop("reply_markup",None)
            r = await client.post(url,headers=headers,json=payload)
        if not (200 <= r.status_code < 300) or (
            kind == "Telegram" and r.json().get("ok") is not True
        ):
            if r.status_code>=500 or r.status_code==408:
                raise RuntimeError("Delivery unconfirmed")
            raise Rejected("Delivery rejected")


def supersede(c, incident_id, stamp):
    suppressed = set()
    for row in c.execute("""UPDATE outbox SET cancelled=?,cancelled_attempts=attempts,attempts=5
            WHERE incident_id=? AND category='Alert'
            AND occurrence=(SELECT occurrence FROM incident_keys WHERE incident=outbox.incident_id)
            AND sending=0 AND (attempts BETWEEN 1 AND 4 OR (attempts=0 AND (held_until IS NOT NULL OR reminder)))
            AND sent IS NULL AND cancelled IS NULL RETURNING service_id,destination,held_until""",
            (stamp, incident_id)).fetchall():
        if row["held_until"] and not delivery.announced(c, incident_id, row["destination"]):
            suppressed.add(row["destination"])
        operations.record(c, "superseded", row[0], incident_id, destination=row[1])
    return suppressed


def ready_deliveries(busy=()):
    with db() as c:
        return [batch[0] for batch in delivery.batches(c, now(), busy).values()]


async def deliver():
    await asyncio.gather(*(deliver_one(row) for row in ready_deliveries()))


async def delivery_loop():
    # Only one sender per destination. Do not join slow channels to the poll cycle.
    jobs = {}
    try:
        while True:
            try:
                for did, task in list(jobs.items()):
                    if task.done():
                        del jobs[did]
                        task.result()
                for row in await asyncio.to_thread(ready_deliveries, tuple(jobs)):
                    jobs[row["destination"]] = asyncio.create_task(deliver_one(row))
            except Exception:
                log.error("Delivery worker cycle failed")
            await asyncio.sleep(2)
    finally:
        for task in jobs.values():
            task.cancel()
        await asyncio.gather(*jobs.values(), return_exceptions=True)


def reserve(row):
    did = row["destination"]
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        stamp = now()
        batch = delivery.batches(c, stamp, destination=did).get(did)
        if not batch or any(batch[0][key] != row[key] for key in
                            ("id", "config", "revision", "rules", "occurrence", "attempts")):
            return
        text = delivery.body(c, batch, stamp)
        c.executemany("UPDATE outbox SET sending=1 WHERE id=?", [(item["id"],) for item in batch])
        for item in batch:
            if item["category"] in ("Daily","Report"):
                reports.transition(c,item["id"],"Sending",stamp)
            if item["attempts"]:
                delivery_event(c, item, "retry")
    return batch, text


def delivery_event(c, item, code):
    operations.record(c, code, item["service_id"], item["incident_id"], destination=item["destination"])


async def deliver_one(row):
    prepared = await asyncio.to_thread(reserve, row)
    if not prepared:
        return
    batch, text = prepared
    try:
        config = json.loads(crypto().decrypt(row["config"]))
        config["include_links"] = bool(row["include_links"] and row["links_enabled"])
        single = len({item["service_id"] for item in batch}) == 1
        config["_buttons"] = messages.links(config, batch[0] if single and batch[0]["url"] else None)
        if row["category"] in ("Daily","Report"):
            config["_report_id"] = row["occurrence"]
        await send(config, text)
    except Exception as exc:
        # A lost response cannot tell us whether the receiver accepted a report.
        known = isinstance(exc,(httpx.ConnectError,httpx.ConnectTimeout,httpx.PoolTimeout,
                                smtplib.SMTPResponseException,smtplib.SMTPRecipientsRefused,Rejected))
        accepted = None if row["category"] in ("Daily","Report") and not known else False
    else:
        accepted = True
    stamp = now()
    # Persist the same provider result after transient SQLite contention.
    # This task retains its channel, without repeating the network call.
    while True:
        try:
            await asyncio.to_thread(finish_delivery, batch, accepted, stamp)
            return
        except sqlite3.OperationalError:
            log.error("Retrying delivery status update")
            await asyncio.sleep(2)


def finish_delivery(batch, accepted, stamp):
    row = batch[0]
    did = row["destination"]
    with db() as c:
        if row["category"] in ("Daily","Report"):
            c.execute("BEGIN IMMEDIATE")
            if not c.execute("""SELECT 1 FROM outbox WHERE id=? AND destination=? AND category=?
                    AND occurrence IS ? AND sent IS NULL AND sending=1 AND attempts=? AND cancelled IS NULL""",
                    (row["id"],did,row["category"],row["occurrence"],row["attempts"])).fetchone():
                c.execute("""UPDATE outbox SET sending=0 WHERE id=? AND destination=? AND occurrence IS ?
                             AND cancelled IS NOT NULL""",(row["id"],did,row["occurrence"]))
                return
            status = ("Accepted" if accepted else "Delivery unknown" if accepted is None else
                      "Failed" if row["attempts"]>=4 else "Retry due")
            reports.transition(c,row["id"],status,stamp)
            if accepted is None:
                c.execute("UPDATE outbox SET cancelled_attempts=attempts+1,attempts=5,sending=0 WHERE id=?", (row["id"],))
                return
        if not accepted:
            due = stamp + min(3600, 30 * 4 ** row["attempts"])
            for item in batch:
                if not c.execute("""UPDATE outbox SET sending=0,attempts=attempts+1,due=? WHERE id=?
                        AND destination=? AND sent IS NULL AND cancelled IS NULL AND occurrence IS ?""",
                        (due, item["id"], did, item["occurrence"])).rowcount:
                    continue
                delivery_event(c, item, "failed" if item["attempts"] >= 4 else "retry_due")
                if item["category"] == "Alert" and c.execute(
                        """SELECT 1 FROM incidents i JOIN incident_keys k ON k.incident=i.id
                           WHERE i.id=? AND k.occurrence=? AND i.closed IS NOT NULL""",
                        (item["incident_id"], item["occurrence"])).fetchone():
                    suppressed = supersede(c, item["incident_id"], stamp)
                    if did in suppressed:
                        c.execute("""UPDATE outbox SET cancelled=?,cancelled_attempts=attempts,attempts=5
                                     WHERE destination=? AND occurrence=? AND category='Recovery'
                                     AND sent IS NULL AND cancelled IS NULL""", (stamp, did, item["occurrence"]))
            return
        for item in batch:
            if not c.execute("""UPDATE outbox SET sending=0,attempts=coalesce(cancelled_attempts,attempts),
                    cancelled_attempts=NULL,cancelled=NULL,sent=?
                    WHERE id=? AND destination=? AND occurrence IS ?""",
                    (stamp, item["id"], did, item["occurrence"])).rowcount:
                continue
            if item["category"] == "Alert":
                c.execute("""INSERT OR IGNORE INTO announced_alerts
                             SELECT incident,? FROM incident_keys WHERE occurrence=?""",
                          (did, item["occurrence"]))
                anomaly_routes.accepted(c, item, stamp)
                pause = c.execute("""SELECT a.snoozed_until FROM alert_actions a
                           JOIN incident_keys k ON k.incident=a.incident JOIN incidents i ON i.id=k.incident
                           WHERE k.occurrence=? AND i.closed IS NULL AND a.snoozed_until>?""",
                           (item["occurrence"], stamp)).fetchone()
                if pause:
                    snooze(c, item["incident_id"], stamp, pause[0])
            if item["attempts"] or item["category"] == "Recovery":
                delivery_event(c, item, "delivered")


def maintenance():
    stamp = now()
    local = dt.datetime.fromtimestamp(
        stamp, ZoneInfo(os.getenv("TZ", "Europe/Helsinki"))
    )
    with db() as c:
        if local.hour == 8:
            # Keep destination selection and queueing atomic with concurrent edits.
            c.execute("BEGIN IMMEDIATE")
            notify(c, report(c, stamp), "Daily", str(local.date()))
        if int(get(c, "cleanup", "0")) > stamp - 3600:
            return
        c.execute("DELETE FROM report_occurrences WHERE at<? AND delivery IS NULL",(stamp-90*86400,))
        performance.maintain(c, stamp)
        c.execute("DELETE FROM audit_events WHERE at<?", (stamp-90*86400,))
        history.prune(c, stamp)
        anomalies.prune(c, stamp)
        for table, field, days in (
            ("runs", "end", 90),
            ("import_runs", "end", 90),
            ("jelly_play", "end", 90),
            ("jelly_jobs", "end", 90),
            ("events", "at", 90),
            ("prowlarr_queries", "at", 90),
            ("samples", "at", 31),

            ("gaps", "until", 90),
            ("rss_origins", "start", 90),
            ("rss_slots", "due", 90),
            ("coverage_minutes", "minute", 31),
            ("operations", "at", 90),
            ("incidents", "closed", 90),
        ):
            c.execute(f"DELETE FROM {table} WHERE {field}<?", (stamp - days * 86400,))
        c.execute("""DELETE FROM outbox WHERE sending=0 AND coalesce(sent,cancelled,due)<?
                     AND (sent IS NOT NULL OR cancelled IS NOT NULL OR attempts>=5 OR held_until IS NULL)""",
                  (stamp-30*86400,))
        byparr.prune(c, stamp - 90 * 86400)
        videos.prune(c, stamp)
        journey.prune(c, stamp)
        operations.record(c, "cleanup", stamp=stamp)
        put(c, "cleanup", str(stamp))
        due = int(get(c, "backup", "0")) < stamp - 86400
    if due:
        backup()
        with db() as c:
            put(c, "backup", str(stamp))


async def loop():
    # A slow metrics endpoint or history page must not delay the next poll
    # of other services. Keep at most one search poll per instance in flight.
    pending = {}
    try:
        await poll_services(pending)
    finally:
        for task in pending.values():
            task.cancel()
        await asyncio.gather(*pending.values(), return_exceptions=True)


async def poll_services(pending):
    global heartbeat
    while True:
        try:
            for sid, task in list(pending.items()):
                if task.done():
                    del pending[sid]
                    if not task.cancelled() and task.exception() is not None:
                        log.error("Search collection failed for service %d", sid)
            force = wake.is_set()
            wake.clear()
            with db() as c:
                rows = c.execute("SELECT * FROM services WHERE enabled=1").fetchall()
            due = [
                r
                for r in rows
                if force
                or not r["checked"]
                or now() - r["checked"]
                >= (30 if r["error"] else 5 if r["kind"] == "qBittorrent" else 15)
            ]
            for s in due:
                if s["kind"] in SEARCH and s["id"] not in pending:
                    pending[s["id"]] = asyncio.create_task(collect(s, force))
            await asyncio.gather(*(collect(s, force) for s in due if s["kind"] not in SEARCH))
            try:
                await asyncio.to_thread(maintenance)
            except Exception:
                operations.transition("maintenance_failed", True)
            else:
                operations.transition("maintenance_failed", False)
            heartbeat = now()
        except Exception as exc:
            log.error("Collector cycle: %s", type(exc).__name__)
        try:
            await asyncio.wait_for(wake.wait(), timeout=5)
        except TimeoutError:
            pass


def analyze(runs, service=None, bounds=None):
    recent = []
    overlaps = []
    tz = ZoneInfo(os.getenv("TZ", "Europe/Helsinki"))
    if bounds:
        first = dt.datetime.fromtimestamp(bounds[0], tz).date()
        last = dt.datetime.fromtimestamp(bounds[1]-1, tz).date()
    else:
        last = dt.datetime.now(tz).date()
        first = last - dt.timedelta(days=6)
    heat = [[0] * 24 for _ in range((last-first).days+1)]
    for r in sorted(runs, key=lambda v: v["start"]):
        if r["task"] != "RssSync":
            continue
        recent = [s for s in recent if s["end"] > r["start"]]
        for s in recent:
            if service is not None and service not in (r["service"], s["service"]):
                continue
            duration = min(r["end"], s["end"]) - r["start"]
            if r["service"] == s["service"] or duration <= 0:
                continue
            overlaps.append(
                dict(a=s["name"], b=r["name"], at=r["start"], duration=duration)
            )
            when = dt.datetime.fromtimestamp(r["start"], tz)
            ix = (when.date() - first).days
            if 0 <= ix < len(heat):
                heat[ix][when.hour] += 1
        recent.append(r)
    return overlaps, heat


def media_overlaps(runs, service=None):
    recent = []
    matches = []
    for r in sorted(runs, key=lambda v: v["start"]):
        recent = [s for s in recent if s["end"] > r["start"]]
        for s in recent:
            if service is not None and service not in (r["service"], s["service"]):
                continue
            if (s["kind"] == "Jellyfin") == (r["kind"] == "Jellyfin"):
                continue
            j, a = (s, r) if s["kind"] == "Jellyfin" else (r, s)
            duration = min(r["end"], s["end"]) - r["start"]
            if duration > 0 and a["kind"] in ("Sonarr", "Radarr", "Whisparr"):
                matches.append(
                    dict(
                        jelly=j["name"] + " · " + j["task"],
                        arr=a["name"] + " · " + a["task"],
                        at=r["start"],
                        duration=duration,
                    )
                )
        recent.append(r)
    return matches


DEFAULT_PANELS = ["speeds", "attention", "upcoming"]
Panel = Literal["speeds", "attention", "rss", "queue", "volume", "tasks", "events", "upcoming", "review",
                "health", "search", "library", "incidents", "coverage", "daily"]
PANELS = get_args(Panel)


def save_panels(c, panels):
    # A downgrade reads only its supported panels. An edit on 0.5.1
    # replaces the layout object, taking precedence on re-upgrade.
    older = [k for k in panels if k not in ("health", "search", "library", "incidents", "coverage", "daily")]
    legacy = [k for k in older if k not in ("review", "upcoming")]
    put(c, "overview_panels", json.dumps(legacy))
    put(c, "overview_layout", json.dumps({"legacy":legacy, "panels":older, "ordered":panels}))


def overview_panels(c):
    legacy = json.loads(get(c, "overview_panels", json.dumps(DEFAULT_PANELS)))
    layout = json.loads(get(c, "overview_layout", "{}"))
    return layout.get("ordered", layout["panels"]) if layout.get("legacy") == legacy else legacy


def privacy(c):
    # Existing installations have no preference. Only an explicit opt-in can reveal titles.
    return dict(showTitles=get(c, "show_titles") == "1",
                privacyVersion=int(get(c, "privacy_version", "0")))


def edit_version(service):
    import hashlib
    return hashlib.sha256(json.dumps([service[k] for k in ("id","name","revision","enabled")]).encode()).hexdigest()


def client_evidence(c, stamp):
    row = c.execute("""SELECT count(*), max(checked), max(checked) FILTER (
        WHERE (error IS NULL OR error=?) AND checked BETWEEN ? AND ?
        AND json_type(snapshot, '$.torrents')='object')
        FROM services WHERE enabled=1 AND kind='qBittorrent'""",
        (capabilities.PARTIAL, stamp-89, stamp)).fetchone()
    if not row[0]:
        return capabilities.feature("client", capabilities.UNCONFIGURED, None,
                                    "Enable a qBittorrent connection for optional transfer matching.")
    if not row[2]:
        return capabilities.feature("client", capabilities.UNAVAILABLE, row[1],
                                    "No current torrent list. Check the qBittorrent connection.")
    return capabilities.feature("client", capabilities.SUPPORTED, row[2],
                                "Only exact, unique matches appear in the queue.")


def with_client(c, report, client=None):
    queue = next((f for f in report["features"] if f["id"] == "queue"), None)
    if queue:
        client = client or client_evidence(c, now())
        if client["status"] == capabilities.SUPPORTED and queue["status"] != capabilities.SUPPORTED:
            client = capabilities.feature("client", capabilities.UNAVAILABLE, queue["checked"],
                                          "Check Queue access before matching transfers.")
        report["features"].append(client)
    return report


# Process-local links for the live, instance-specific torrent view. Nothing to migrate or back up.
_title_key = secrets.token_bytes(32)


def torrent_refs(service, entries):
    aliases = {}
    for digest, row in entries.items():
        if row.get("_item") is not None:
            aliases.setdefault(row["_item"], []).append(digest)
    refs = {}
    for group in aliases.values():
        payload = json.dumps([service, sorted(group)]).encode()
        token = hmac.digest(_title_key, payload, "sha256").hex()
        refs.update(dict.fromkeys(group, token))
    return refs


def overlap_history(c, start, stop, service, overlap, *, bounded, light=False, overlap_window=None):
    """Reuse the original pair population and display limits for hourly drill-down."""
    bounds = (start, stop) if bounded else None
    runs, overlaps, heat, media = [], [], [], []
    if not light:
        span = "(r.end>?1 OR r.start=?1) AND r.start<?2" if bounds else "r.end BETWEEN ? AND ?"
        runs = [dict(r) for r in c.execute(
            f"""SELECT r.service,r.task,r.start,r.end,r.result,s.name,s.kind FROM runs r JOIN services s ON r.service=s.id
                WHERE {span} AND (? IS NULL OR r.service=?)
                ORDER BY r.start DESC LIMIT 20000""", (start, stop, service, service))]
        # Retain actual run timestamps in the response. Only count the part
        # of each intersection that occurred inside the requested window.
        spans = ([dict(r, start=max(start, r["start"]), end=min(stop, r["end"])) for r in runs]
                 if bounds else runs)
        overlaps, heat = analyze(spans, overlap, bounds)
        media = media_overlaps(spans, overlap)
        if overlap_window:
            # Use the same starts as the original heatmap. Re-clipping runs at
            # the hour boundary would count a continuing pair a second time.
            left, right = overlap_window
            overlaps = [row for row in overlaps if left <= row["at"] < right]
            media = [row for row in media if left <= row["at"] < right]
    gap_start, gap_end = overlap_window or (start, stop if bounded else stop + 1)
    return dict(
        runs=runs[:200],
        media=media[::-1][:100],
        mediaCount=len(media),
        overlaps=overlaps[::-1][:100],
        pairCount=len(overlaps),
        heat=heat,
        limited=len(runs) == 20000,
        gaps=[] if light else [dict(r) for r in c.execute(
            """SELECT s.name,g.service,g.at,g.until FROM gaps g JOIN services s ON g.service=s.id
               WHERE g.until>=? AND g.at<=? AND (? IS NULL OR g.service=?) ORDER BY g.at DESC LIMIT 100""",
            (gap_start, gap_end - 1, service or overlap, service or overlap))],
    )


def view(c, service=None, hours=None, overlap=None, *, title_refs=False, light=False, bounds=None,
         incident=None, occurrence=None):
    stamp = now()
    # Explicit ranges are half-open. Current connection state, live tasks,
    # queue and playback always refer to the current snapshot.
    start, stop = bounds or (stamp - (hours or 168) * 3600, stamp)
    through = stop - 1 if bounds else stop
    plan = scheduler.read(c)
    fixed = rss_view.starts(plan, stamp, stamp + 2*86400)
    services = []
    tasks = []
    queue = []
    torrents = {}
    from . import access
    matches=access.matched_transfers(c)
    client = client_evidence(c, stamp)
    for s in c.execute("SELECT * FROM services ORDER BY id"):
        info = {
            k: s[k]
            for k in (
                "id",
                "kind",
                "name",
                "url",
                "enabled",
                "checked",
                "success",
                "error",
            )
        }
        observed = s["checked"] if s["error"] == capabilities.PARTIAL else s["success"]
        active = (s["enabled"] and s["error"] in (None, capabilities.PARTIAL)
                  and observed and 0 <= stamp - observed < 90)
        key = str(s["id"])
        info.update(editVersion=edit_version(s), scheduled=key in plan.get("rules",{}),
                    scheduleMode=plan.get("mode","Off"))
        saved = json.loads(s["snapshot"])
        info["capabilities"] = with_client(c, capabilities.present(s, saved), client)
        if not light and s["kind"] in SEARCH and (service is None or service == s["id"]):
            search_start = start if bounds else stamp - (hours or 24) * 3600
            if s["kind"] == "Prowlarr":
                info["prowlarr"] = prowlarr.summary(c, s["id"], search_start, through, saved)
            else:
                info["byparr"] = byparr.summary(c, s["id"], search_start, through)
        snap = saved if active else {}
        snap.pop("_historyHead", None)
        snap.pop("importHead", None)
        snap.pop("importCheck", None)
        snap.pop("capabilities", None)
        snap.pop("timerPlan", None)
        for task in snap.get("tasks", []):
            if task["key"] == "RssSync" and s["kind"] in scheduler.DEFAULTS:
                task["nativeNext"] = task.get("next")
                task["mode"],task["next"] = rss_view.effective(plan,s["id"],task["nativeNext"],fixed)
        entries = snap.pop("torrents", None)
        if matches is not None and s["kind"]=="qBittorrent" and active:
            for ref,entry in matches.get(s["id"],{}).items():
                torrents.setdefault(ref, []).append((s["name"],entry))
        refs = torrent_refs(service, entries) if title_refs and entries and service == s["id"] else {}
        transfers = {}
        for ref, entry in (entries or {}).items():
            item = entry.pop("_item", None)
            if item is not None:
                transfers[item] = dict(entry, titleRef=refs[ref]) if refs else entry
            if matches is None:
                torrents.setdefault(ref, []).append((s["name"], entry))
        if entries is not None and (not entries or transfers):
            snap["transfers"] = list(transfers.values())
        tasks.extend(
            dict(t, service=s["id"], name=s["name"]) for t in snap.pop("tasks", [])
        )
        queue.extend(
            dict(t, service=s["id"], name=s["name"]) for t in snap.pop("queue", [])
        )
        services.append(dict(info, stats=snap, online=bool(active)))
    if service is not None:
        # Keep cross-service transfer matching intact. Apply history filters
        # before each table limit so busy peers cannot displace this service.
        services = [s for s in services if s["id"] == service]
        tasks = [t for t in tasks if t["service"] == service]
        queue = [q for q in queue if q["service"] == service]
    controls, groups = {}, {}
    for sid, number, control in journey_actions.controls(c, service):
        controls.setdefault((sid, number), []).append(control)
        groups.setdefault(control["incident"], {})[control["evidence"]] = control
    journeys = (dict(journeyWarnings=[], journeyThresholds=[]) if light else
                journey.annotate(c, queue, stamp, service, controls))
    for row in queue:
        ref = row.pop("ref")
        possible = torrents.get(ref, [])
        if len(possible) == 1:
            row["client"], row["transfer"] = possible[0]
        if ref and not light:
            row["steps"] = [
                dict(e)
                for e in c.execute(
                    "SELECT at,action FROM events WHERE service=? AND ref=? ORDER BY at DESC LIMIT 10",
                    (row["service"], ref),
                )
            ]

    def query(sql, *args):
        return [dict(r) for r in c.execute(sql, args)]

    rss = sorted(
        [
            t
            for t in tasks
            if t["key"] == "RssSync"
            and t["next"]
            and t["interval"]
            and t["interval"] > 0
        ],
        key=lambda t: t["next"],
    )
    estimates = [
        dict(a=a["name"], b=b["name"], secs=b["next"] - a["next"])
        for a, b in combinations(rss, 2)
        if b["next"] - a["next"] < 300
    ]
    incidents = query(
        """SELECT i.id, i.service, s.name, i.code, i.opened, i.closed, d.dismissed, k.occurrence,
                  h.severity, h.reason, h.last_seen, h.split,a.version,a.acknowledged,
                  a.snoozed_until AS snoozedUntil,
                  (SELECT count(*) FROM alert_notes WHERE incident=i.id) AS noteCount
           FROM monitored_incidents i JOIN services s ON s.id=i.service
           JOIN incident_keys k ON k.incident=i.id
           LEFT JOIN incident_details h ON h.incident=i.id
           LEFT JOIN incident_dismissals d ON d.incident=i.id
           LEFT JOIN alert_actions a ON a.incident=i.id
           WHERE (?1 IS NULL OR i.service=?1)
             AND (?2 IS NULL OR (i.opened<?3 AND (i.closed IS NULL OR i.closed>?2 OR i.opened=?2)))
             AND (?5 IS NULL OR (i.id=?5 AND k.occurrence=?6))
             AND (?5 IS NOT NULL OR i.closed IS NULL OR (?4=0 AND i.id IN
             (SELECT id FROM monitored_incidents WHERE closed IS NOT NULL AND (?1 IS NULL OR service=?1)
              AND (?2 IS NULL OR (opened<?3 AND (closed>?2 OR opened=?2)))
              ORDER BY closed DESC, id DESC LIMIT 100)))
           ORDER BY i.closed IS NULL DESC, d.dismissed IS NULL DESC,
                    CASE h.severity WHEN 'error' THEN 0 WHEN 'notice' THEN 2 ELSE 1 END,
                    i.opened DESC, i.id DESC""", service, start if bounds else None, stop, light, incident, occurrence
    )
    for alert in incidents:
        alert["revision"] = alert_actions.revision(alert)
        del alert["version"]
        group = groups.get(alert["id"])
        alert["needsAttention"] = (journey_actions.needs_attention(group.values()) if group else
                                   all(alert[key] is None for key in ("closed", "acknowledged", "dismissed")))
        if alert["code"] == instability.WARNING:
            alert["instability"] = instability.summary(c, alert["id"], stamp)
        if alert["code"] in journey.WARNINGS:
            alert["journeyItems"] = [dict(r) for r in c.execute(
                """SELECT id,item,captured,active FROM incident_journeys WHERE incident=?
                   ORDER BY active DESC,captured DESC,item""", (alert["id"],))]
            for item in alert["journeyItems"]:
                item["active"] = bool(item["active"] and alert["closed"] is None)
                if group and item["id"] in group:
                    item["control"] = group[item["id"]]
    destinations = query(
        """SELECT id,kind,name,enabled,alerts,recoveries,daily,revision,message_format,include_links,rules,
               (SELECT count(*) FROM report_schedules WHERE destination=d.id) AS reportCount,
               (SELECT max(sent) FROM outbox WHERE destination=d.id) AS last_sent,
               (SELECT count(*) FROM outbox WHERE destination=d.id AND sent IS NULL AND cancelled IS NULL AND attempts<5) AS queued,
               (SELECT count(*) FROM outbox WHERE destination=d.id AND sent IS NULL AND cancelled IS NULL AND attempts>=5) AS failed
               FROM destinations d ORDER BY id"""
        )
    for dest in destinations:
        rules = notification_rules.saved_rules(dest["rules"], anomalies=anomaly_routes.subscribed(c, dest["id"]))
        dest["rules"] = rules.model_dump() if rules else None
        if rules is None:
            dest["rulesInvalid"] = True
    return dict(
        collectorDelayed=stamp - heartbeat >= 90,
        overview=overview_panels(c),
        **privacy(c),
        **journeys,
        reviewNamespace=get(c, "review_namespace"),
        services=services,
        tasks=tasks,
        queue=queue,
        **overlap_history(c, start, stop, service, overlap, bounded=bool(bounds), light=light),
        estimates=estimates,
        events=[] if light else query(
            """SELECT s.name,e.service,e.remote,e.at,e.action FROM events e JOIN services s ON s.id=e.service
               WHERE e.at BETWEEN ? AND ? AND (? IS NULL OR e.service=?)
               ORDER BY at DESC,e.service,e.remote LIMIT 150""", start if hours or bounds else 0, through, service, service
        ),
        incidents=incidents,
        maintenance=alert_actions.windows(c, stamp),
        samples=[] if light else query(
            """SELECT max(?4,at/300*300) AS at,service,avg(down) AS down,avg(up) AS up FROM samples
               WHERE at BETWEEN ?1 AND ?2 AND (?3 IS NULL OR service=?3) GROUP BY at/300,service ORDER BY at""",
            start if hours or bounds else stamp-28800, through, service, start if bounds else 0,
        ),
        destinations=destinations,
        backup=get(c, "backup"),
        tz=os.getenv("TZ", "Europe/Helsinki"),
        pending=c.execute("SELECT count(*) FROM outbox WHERE sent IS NULL AND cancelled IS NULL").fetchone()[
            0
        ],
        delivery=query(
            """SELECT o.id,max(o.due,coalesce(o.held_until,0),coalesce(o.group_until,0)) AS due,
                   coalesce(o.held_until>=max(o.due,coalesce(o.group_until,0)),0) AS held,
                   o.group_until IS NOT NULL AS grouped,
                   (SELECT status FROM report_occurrences WHERE delivery=o.id) AS reportStatus,
                   coalesce(o.cancelled_attempts,o.attempts) AS attempts,o.sent,o.cancelled,o.category,o.message_format,d.name,d.enabled FROM outbox o
                LEFT JOIN destinations d ON d.id=o.destination ORDER BY o.id DESC LIMIT 30"""
        ),
        now=stamp,
    )
