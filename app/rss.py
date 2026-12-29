"""Persistent fixed-minute RSS decisions. The default is off. No external I/O in Dry Run."""
import asyncio
from collections import Counter
import datetime as dt
import ipaddress
import json
import logging
import os
import re
import secrets
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo
from pydantic import BaseModel, ConfigDict, Field
from .store import db, get, put, now

DEFAULTS = {"Radarr": "15,45", "Sonarr": "05,20,35,50", "Whisparr": "25,55"}
GRACE = 15
heartbeat = 0


class Rule(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    service: int
    minutes: str = Field(max_length=60)


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    version: str = Field(max_length=32)
    enabled: bool
    windows: str = Field(max_length=200)
    rules: list[Rule] = Field(max_length=50)


def timezone():
    return os.getenv("TZ", "Europe/Helsinki")


def read(c):
    return json.loads(get(c, "rss_plan", "{}"))


def sources(c):
    return {s["id"]: s for s in c.execute(
        """SELECT id,name,kind,revision,success,error,snapshot,url,
                  coalesce(length(fingerprint)>0,0) AS identified
           FROM services LEFT JOIN service_identity ON service=id WHERE enabled=1 ORDER BY name""")
        if s["kind"] in DEFAULTS}


def endpoint_key(url):
    """Compare HTTP origins without folding case-sensitive application base paths."""
    parts = urlsplit((url or "").strip())
    host = parts.hostname
    if not host:
        return None
    try:
        host = ipaddress.ip_address(host).compressed
    except ValueError:
        host = host.casefold()
    port = parts.port or (443 if parts.scheme == "https" else 80)
    path = "/".join(segment for segment in parts.path.split("/") if segment != ".")
    return parts.scheme, host, port, path.rstrip("/")


def duplicate_targets(services, rules):
    seen, duplicates = {}, set()
    for key in rules:
        sid = int(key)
        if sid not in services:
            continue
        try:
            target = endpoint_key(services[sid]["url"])
        except ValueError:
            # A malformed legacy URL must not break status or prevent other
            # instances from being restored. The client refuses that address.
            continue
        if target is not None and target in seen:
            duplicates.update((seen[target], sid))
        seen[target] = sid
    return duplicates


def control_errors(plan, services):
    """A read-only rehearsal may continue while an instance is not yet identified."""
    issues = []
    if plan.get("tz") != timezone():
        issues.append("Time zone changed. Check the saved time zone and start a new rehearsal before activation.")
    if duplicate_targets(services, plan["rules"]):
        issues.append("Duplicate RSS endpoint. Select each application endpoint only once.")
    for key in plan["rules"]:
        service = services.get(int(key))
        if service is None:
            issues.append("Scheduled service missing or disabled.")
        elif not service["identified"]:
            help_text = ("Keep dispatch suspended. Verify native timers and recover the original identity from a trusted backup."
                         if plan.get("mode") in ("Managed","Recovery")
                         else "Verify the original service and wait for a successful check.")
            issues.append(f'{service["name"]} · Instance identity unavailable. {help_text}')
    return list(dict.fromkeys(issues))


def periods(spec):
    result = []
    for value in spec.split(",") if spec.strip() else []:
        if not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]-(?:[01][0-9]|2[0-3]):[0-5][0-9]", value.strip()):
            raise ValueError("Use daily windows such as 01:55-02:15")
        a,b = value.strip().split("-")
        if a == b:
            raise ValueError("Start and end must differ")
        result.append((a,b))
    return result


def blocked(clock, windows):
    return any((a <= clock < b) if a < b else (clock >= a or clock < b) for a,b in windows)


def rehearsal(c, data, stamp):
    if get(c, "operating_mode") != "scheduling":
        raise ValueError("Scheduling is disabled in this operating mode.")
    old = read(c)
    if old.get("mode") in ("Managed","Recovery") or old.get("version","") != data.version:
        raise ValueError("Schedule changed or locked. Reload before editing.")
    return build(c, data, stamp)


def save(c, data, stamp):
    c.execute("BEGIN IMMEDIATE")
    from . import users
    users.recheck(c, "scheduling")
    plan = rehearsal(c, data, stamp)
    store_plan(c,plan,stamp,"Save")
    put(c,"rss_cursor",str(stamp//60*60))


def history(c):
    rows=json.loads(get(c,"rss_history","[]"))
    from . import access
    if access.restricted():
        allowed={s[0] for s in c.execute("SELECT id FROM services")}
        for entry in rows:
            entry["rows"]=[r for r in entry["rows"] if r["service"] in allowed]
        rows=[entry for entry in rows if entry["rows"]]
    return rows


def store_plan(c,plan,stamp,action):
    log=json.loads(get(c,"rss_history","[]"))
    from . import operations
    operations.record(c, "schedule", stamp=stamp, detail=action)
    log.insert(0,dict(at=stamp,action=action,version=plan["version"],tz=plan["tz"],
                      pausedAt=plan.get("pausedAt"),mode=plan["mode"],windows=plan["windows"],
                      rows=[dict(service=int(k),kind=r["kind"],minutes=r["minutes"],
                                 interval=plan.get("fallback",{}).get(str(k)) if plan["mode"]=="Managed" else None)
                            for k,r in plan["rules"].items()]))
    if plan["mode"] == "Dry Run":
        plan.pop("pausedAt", None)
    put(c,"rss_history",json.dumps(log[:100]))
    put(c,"rss_plan",json.dumps(plan))


def build(c,data,stamp):
    windows = periods(data.windows)
    services = sources(c)
    rules, occupied = {}, {}
    for rule in data.rules:
        sid = rule.service
        if sid not in services or sid in rules:
            raise ValueError("Choose each enabled RSS service once")
        values = [v.strip() for v in rule.minutes.split(",")]
        if not all(re.fullmatch("[0-5]?[0-9]", v) for v in values):
            raise ValueError("Enter minutes from 00 to 59, separated by commas")
        minutes = sorted(map(int,values))
        for m in minutes:
            for n, other in occupied.items():
                if min(abs(m-n),60-abs(m-n)) < (10 if other == sid else 5):
                    raise ValueError("Allow 10 minutes per service and 5 minutes between services")
            occupied[m] = sid
        if all(blocked(f"{hour:02}:{minute:02}",windows) for hour in range(24) for minute in minutes):
            raise ValueError("Blackouts cover all runs for a service")
        s = services[sid]
        rules[sid] = dict(minutes=minutes, revision=s["revision"], kind=s["kind"])
    if data.enabled and not rules:
        raise ValueError("Select an RSS service")
    if duplicate_targets(services, rules):
        raise ValueError("Duplicate RSS endpoint. Select each application endpoint only once.")
    plan = dict(mode="Dry Run" if data.enabled else "Off", version=secrets.token_hex(8),
                since=stamp, tz=timezone(), windows=data.windows.strip(), rules=rules)
    return json.loads(json.dumps(plan))


def slots(plan, start, end):
    """Exclusive start, inclusive end. Each real UTC minute has a single identity."""
    if not plan or plan["mode"] == "Off":
        return
    zone = ZoneInfo(plan["tz"])
    windows = periods(plan["windows"])
    minutes = {m:int(sid) for sid,r in plan["rules"].items() for m in r["minutes"]}
    for due in range(start//60*60+60,end+1,60):
        local = dt.datetime.fromtimestamp(due,zone)
        sid = minutes.get(local.minute)
        if sid is not None:
            yield sid, due, blocked(local.strftime("%H:%M"),windows)


def ready(s, rule, stamp):
    if not s or s["revision"] != rule["revision"] or s["kind"] != rule["kind"]:
        return False
    if s["error"] or not s["success"] or not 0 <= stamp-s["success"] < 90:
        return False
    return any(t["key"]=="RssSync" and (t.get("interval") or 0)>0
               for t in json.loads(s["snapshot"]).get("tasks",[]))


def tick(stamp):
    pending = []
    with db() as c:
        cursor = int(get(c,"rss_cursor","0"))
        if cursor >= stamp//60*60:
            return
        c.execute("BEGIN IMMEDIATE")
        c.execute("UPDATE rss_slots SET outcome='Unconfirmed' WHERE outcome IN ('Sending','Pending') AND due<?",
                  (stamp-60,))
        plan = read(c)
        cursor = int(get(c,"rss_cursor","0"))
        if get(c, "operating_mode") != "scheduling" or not plan or plan["mode"]=="Off" or cursor >= stamp//60*60:
            return
        services = sources(c)
        for sid,due,excluded in slots(plan,max(cursor,stamp-90*86400),stamp):
            if sid not in services and not c.execute("SELECT 1 FROM services WHERE id=?",(sid,)).fetchone():
                continue
            if stamp-due > GRACE:
                outcome = "Missed"
            elif excluded:
                outcome = "Blackout"
            elif plan["tz"] != timezone() or not all(
                ready(services.get(int(key)),rule,stamp) for key,rule in plan["rules"].items()
            ):
                outcome = "Unavailable"
            elif plan["mode"]=="Managed":
                outcome = "Pending"
            else:
                outcome = "Would run" if plan["mode"]=="Dry Run" else "Paused"
            inserted=c.execute("INSERT OR IGNORE INTO rss_slots VALUES(?,?,?,?,?)",
                               (sid,due,stamp,plan["version"],outcome))
            if inserted.rowcount and plan["mode"] == "Managed":
                from . import rss_health
                rss_health.decision(c, plan, services, sid, due, stamp, outcome)
            if inserted.rowcount and outcome=="Pending":
                pending.append((plan["version"],sid,due))
        put(c,"rss_cursor",str(stamp//60*60))

    if pending:
        from .rss_control import dispatch
        for claim in pending:
            dispatch(*claim)


async def loop():
    global heartbeat
    last = -1
    while True:
        stamp = now()
        try:
            if stamp//60 != last:
                await asyncio.to_thread(tick,stamp)
                last = stamp//60
            heartbeat = stamp
        except Exception:
            logging.getLogger("uvicorn.error").error("RSS scheduler tick failed")
        await asyncio.sleep(1)


def report(c, stamp):
    plan = read(c)
    services = sources(c)
    rules = plan.get("rules",{})
    from .rss_control import minimum_fallbacks
    fallback = minimum_fallbacks(plan) if rules else {}
    rows = []
    for sid,s in services.items():
        rule = rules.get(str(sid))
        minutes = ",".join(f"{m:02}" for m in rule["minutes"]) if rule else DEFAULTS[s["kind"]]
        rows.append(dict(service=sid,name=s["name"],minutes=minutes,selected=bool(rule),
                         native=next((t.get("interval") for t in json.loads(s["snapshot"]).get("tasks",[])
                                      if t.get("key")=="RssSync"),None), fallback=fallback.get(str(sid)),
                         ready=ready(s,rule or s,stamp)))
    upcoming = []
    for sid,due,excluded in slots(plan,stamp,stamp+86400):
        if sid in services:
            upcoming.append(dict(name=services[sid]["name"],due=due,excluded=excluded))
        if len(upcoming)>=8:
            break
    recent = [dict(r) for r in c.execute("""SELECT service,name,due,seen,outcome FROM rss_slots
        JOIN services ON id=service ORDER BY due DESC LIMIT 200""")]
    for row in recent:
        if row["outcome"]=="Unconfirmed":
            row["observed"]=bool(c.execute(
                "SELECT 1 FROM rss_confirmations WHERE service=? AND due=?",
                (row["service"],row["due"])).fetchone())
    from .rss_view import enrich, warnings
    issues = control_errors(plan, services) if rules and plan.get("mode") != "Off" else []
    return dict(summary=enrich(c,plan,services,rows,stamp,issues), mode=plan.get("mode","Off"), version=plan.get("version",""), tz=timezone(),
                planTz=plan.get("tz",timezone()), blocked=bool(issues),
                warnings=issues + warnings(plan,services,stamp,fallback),
                windows=plan.get("windows",""), since=plan.get("since"), rows=rows,
                history=history(c), previous=bool(plan.get("previous")), original=plan.get("original",{}),
                missing=len(rules)-sum(r["selected"] for r in rows), upcoming=upcoming if plan.get("tz") == timezone() else [], recent=recent)


def audit(c, stamp):
    plan = read(c)
    if not plan or plan["mode"]!="Dry Run":
        return {"ok":False,"reason":"No active rehearsal"}
    start = plan["since"]
    if stamp-start > 90*86400:
        return {"ok":False,"reason":"Outside retention"}
    expected = {(sid,due):"Blackout" if excluded else "Would run"
                for sid,due,excluded in slots(plan,start,stamp)}
    records = c.execute("SELECT * FROM rss_slots WHERE plan=?",(plan["version"],)).fetchall()
    observed = {(r["service"],r["due"]):r["outcome"] for r in records}
    late = sum(not 0<=r["seen"]-r["due"]<=GRACE for r in records)
    services = sources(c)
    current = all(ready(services.get(int(sid)),r,stamp) for sid,r in plan["rules"].items())
    covered = {sid for (sid,_),decision in observed.items() if decision=="Would run"}
    complete = covered==set(map(int,plan["rules"])) and plan["tz"]==timezone()
    gaps=c.execute("""SELECT count(*) FROM gaps WHERE until>=? AND at<? AND service IN
                      (SELECT value FROM json_each(?))""",
                   (start,stamp,json.dumps(list(map(int,plan["rules"]))))).fetchone()[0]
    evidence_ok = not gaps
    return dict(ok=complete and current and not late and evidence_ok and expected==observed and len(records)==len(observed),
                evidence_ok=evidence_ok,
                gaps=gaps,
                since=start, through=stamp, expected=len(expected), counts=dict(Counter(observed.values())),
                late=late, missing=len(expected.keys()-observed.keys()), ready=current, version=plan["version"])


if __name__=="__main__":
    import sys
    with db() as connection:
        if sys.argv[1:]==["audit"]:
            connection.execute("BEGIN")
            print(json.dumps(audit(connection,now())))
        elif sys.argv[1:]==["configure"]:
            save(connection,Settings.model_validate_json(sys.stdin.read()),now())
            print("Saved",read(connection)["mode"])
        else:
            raise SystemExit("Use audit or configure with JSON on stdin")
