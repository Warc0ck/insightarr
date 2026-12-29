"""Personal opt-ins. Queue only opaque references, render after a fresh grant check."""
import asyncio
import datetime as dt
import json
import logging
from fastapi import APIRouter, HTTPException
from . import alert_actions, anomaly_routes, collector, messages, notification_rules as rules, oidc, store, users

router=APIRouter()


def available(c,uid):
    row=c.execute("SELECT destinations FROM accounts WHERE id=? AND enabled=1",(uid,)).fetchone()
    return json.loads(row[0]) if row else []


@router.get("/api/subscriptions")
def listing():
    uid=users.current()["id"]
    with store.db() as c:
        return {"destinations":[dict(id=id,name=name,revision=revision,alerts=bool(alerts),reports=bool(reports))
                for id,name,revision,alerts,reports in c.execute("""SELECT d.id,d.name,d.revision,s.alerts,s.reports
                FROM destinations d LEFT JOIN subscriptions s ON s.owner=? AND s.destination=d.id
                WHERE d.id IN (SELECT value FROM json_each(?)) ORDER BY d.name""",
                (uid,json.dumps(available(c,uid))))]}


class Selection(rules.Input):
    id: rules.ServiceId
    revision: rules.ServiceId
    alerts: bool
    reports: bool


@router.post("/api/subscriptions")
def save(item:Selection):
    uid=users.current()["id"]
    with store.db() as c:
        c.execute("BEGIN IMMEDIATE")
        users.recheck_session(c)
        grants=users.load(c,uid)["permissions"]
        if item.id not in available(c,uid) or (item.alerts and "alerts" not in grants
                                               or item.reports and "reports" not in grants):
            raise HTTPException(403,"Subscription unavailable.")
        if not c.execute("SELECT 1 FROM destinations WHERE id=? AND revision=?", (item.id,item.revision)).fetchone():
            raise HTTPException(409,"Destination changed. Review your subscriptions.")
        c.execute("""INSERT INTO subscriptions(owner,destination,alerts,reports,since)
          VALUES(?,?,?,?,?) ON CONFLICT(owner,destination) DO UPDATE SET
          alerts=excluded.alerts,reports=excluded.reports,since=excluded.since""",
          (uid,item.id,item.alerts,item.reports,store.now()))
        c.execute("DELETE FROM personal_delivery WHERE owner=? AND destination=? AND state='pending'",(uid,item.id))
    return {"ok":True}


def reroute(c, did):
    # Keep terminal history, including requests whose outcome is unknown.
    c.execute("UPDATE personal_delivery SET state='cancelled' WHERE destination=? AND state='pending'",(did,))
    c.execute("UPDATE subscriptions SET alerts=0,reports=0 WHERE destination=?",(did,))


def queue(c,stamp):
    local=dt.datetime.fromtimestamp(stamp,rules.timezone())
    if local.hour>=8:
        day=local.date().isoformat()
        c.execute("""INSERT OR IGNORE INTO personal_delivery
            SELECT owner,destination,?,NULL,?,'pending' FROM subscriptions s JOIN accounts a ON a.id=s.owner
            WHERE enabled AND reports AND since<=? AND day IS NOT ?
            AND EXISTS(SELECT 1 FROM destinations d WHERE d.id=s.destination AND d.enabled)""",
            ("daily:"+day,stamp,int(local.replace(hour=8,minute=0,second=0,microsecond=0).timestamp()),day))
        c.execute("UPDATE subscriptions SET day=? WHERE reports AND day IS NOT ?",(day,day))
    for uid,did,encoded in c.execute("""SELECT s.owner,s.destination,d.rules
            FROM subscriptions s JOIN accounts a ON a.id=s.owner JOIN destinations d ON d.id=s.destination
            WHERE a.enabled AND d.enabled AND s.alerts"""):
        grant=rules.saved_rules(encoded)
        allowed=instances(c,uid,did,grant,"alerts")
        if not allowed:
            continue
        c.execute("""INSERT OR IGNORE INTO personal_delivery
            SELECT s.owner,s.destination,k.occurrence,i.service,?,'pending'
            FROM subscriptions s JOIN monitored_incidents i JOIN incident_keys k ON k.incident=i.id
            WHERE s.owner=? AND s.destination=? AND i.opened>=s.since AND i.closed IS NULL AND i.opened>=?
            AND i.service IN (SELECT value FROM json_each(?))
            AND (i.code NOT IN ('Unmatched client','Late library update') OR ?=(SELECT count(*) FROM services))
            AND NOT EXISTS(SELECT 1 FROM routed_alerts r WHERE r.incident=i.id AND r.destination=s.destination)""",
            (stamp,uid,did,stamp-86400,json.dumps(sorted(allowed)),len(allowed)))
    c.execute("DELETE FROM personal_delivery WHERE created<?",(stamp-30*86400,))


def instances(c,uid,did,grant,permission):
    if not grant or did not in available(c,uid) or not oidc.delivery_allowed(c,uid):
        return set()
    account=users.load(c,uid)
    if account["temporary"] or permission not in account["permissions"]:
        return set()
    selected=account["services"]
    services={r[0]:r[1] for r in c.execute("SELECT id,kind FROM services")}
    allowed=set(services) if selected is None else set(services).intersection(selected)
    if grant.services:
        allowed.intersection_update(grant.services)
    if any(services[i] in ("Sonarr","Radarr","Whisparr") for i in services.keys()-allowed):
        allowed={i for i in allowed if services[i] in ("Sonarr","Radarr","Whisparr")}
    return allowed


def prepare(c,item,stamp):
    uid,did,event,sid=item
    row=c.execute("""SELECT s.alerts,s.reports,d.rules,d.config,d.enabled
       FROM subscriptions s JOIN destinations d ON d.id=s.destination
       WHERE s.owner=? AND d.id=?""",(uid,did)).fetchone()
    if not row:
        return
    grant=rules.saved_rules(row["rules"],anomalies=anomaly_routes.subscribed(c,did))
    allowed=instances(c,uid,did,grant,"reports" if sid is None else "alerts")
    if not allowed:
        return
    if sid is None:
        if not row["reports"]:
            return
        if not row["enabled"] or rules.quiet_until(grant,stamp):
            return "held"
        selection=json.dumps(sorted(allowed))
        count = grabs = "Restricted"
        if {"activity","monitoring"}.intersection(users.load(c,uid)["permissions"]):
            count,grabs=c.execute("""SELECT count(*),count(*) FILTER(WHERE lower(action)='grabbed')
                FROM events WHERE at>=? AND at<? AND service IN (SELECT value FROM json_each(?))""",
                (stamp-86400,stamp,selection)).fetchone()
        runs=c.execute("""SELECT count(*) FROM runs WHERE start>=? AND start<?
            AND service IN (SELECT value FROM json_each(?))""",(stamp-86400,stamp,selection)).fetchone()[0]
        text=f"Daily report · Last 24 hours\nServices: {len(allowed)}\nEvents: {count}\nGrabs: {grabs}\nTasks: {runs}"
    else:
        if not row["alerts"] or sid not in allowed:
            return
        entry=c.execute("""SELECT i.id,i.code,h.severity,s.name FROM monitored_incidents i
            JOIN incident_keys k ON k.incident=i.id JOIN services s ON s.id=i.service
            LEFT JOIN incident_details h ON h.incident=i.id
            WHERE k.occurrence=? AND i.service=? AND i.closed IS NULL""",(event,sid)).fetchone()
        if not entry or entry["code"] in ("Unmatched client","Late library update") and len(allowed)<c.execute("SELECT count(*) FROM services").fetchone()[0]:
            return
        if not row["enabled"]:
            return "held"
        if not rules.evaluate(row,grant,"Alert",sid,entry["severity"] or "warning",
                              anomaly=entry["code"].startswith("Anomaly: "))[0]:
            return
        if alert_actions.pause(c,grant,"Alert",sid,entry["id"],stamp)[0]:
            return "held"
        name = messages.label(entry["name"])
        title = messages.description(entry["code"], name)[0]
        text=f"Alert · {name}\n{title}"
    return json.loads(store.crypto().decrypt(row["config"])),text


def reserve():
    with store.db() as c:
        stamp=store.now()
        if not c.execute("SELECT 1 FROM subscriptions WHERE alerts OR reports").fetchone():
            return
        c.execute("BEGIN IMMEDIATE")
        queue(c,stamp)
        for row in c.execute("""SELECT owner,destination,event,service FROM personal_delivery
                        WHERE state='pending' ORDER BY created""").fetchall():
            payload=prepare(c,row,stamp)
            if payload=="held":
                continue
            key=tuple(row[:3])
            # An interrupted request stays unknown. Never repeat an uncertain delivery.
            c.execute("UPDATE personal_delivery SET state=? WHERE owner=? AND destination=? AND event=?",
                      ("unknown" if payload else "cancelled",*key))
            if payload:
                return key,payload


async def deliver():
    job=await asyncio.to_thread(reserve)
    if job:
        key,(config,text)=job
        await collector.send(config,text)
        with store.db() as c:
            c.execute("UPDATE personal_delivery SET state='sent' WHERE owner=? AND destination=? AND event=?",key)


async def loop():
    while True:
        try:
            await deliver()
        except Exception:
            logging.getLogger("uvicorn.error").warning("Personal delivery could not be confirmed")
        await asyncio.sleep(5)
