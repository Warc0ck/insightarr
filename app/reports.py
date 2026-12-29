"""Report definitions, local calendar slots and immutable, recipient-safe projections."""
import asyncio
import datetime as dt
import json
import logging
from typing import Literal

from cryptography.fernet import InvalidToken
from fastapi import HTTPException
from pydantic import Field, model_validator

from . import analytics, anomaly_routes, messages, notification_rules as clocks, store, users

TEMPLATES = {
    "Overview": ["health", "incidents", "rss", "search", "transfers", "library", "coverage"],
    "Overnight": ["health", "incidents", "rss", "scheduling", "search", "library", "coverage"],
    "Performance": ["health", "performance", "anomalies", "coverage"],
    "Incidents": ["incidents", "anomalies", "annotations", "coverage"],
    "Downloads & Library": ["transfers", "downloads", "library", "coverage"],
    "Daily summary": ["health", "rss", "incidents", "annotations", "coverage"],
}
class Schedule(clocks.Input):
    id: clocks.ServiceId | None = None
    revision: clocks.ServiceId | None = None
    destination: int = Field(ge=0, lt=2**63)
    destinationRevision: int | None = None
    name: str = Field(default="", max_length=64)
    enabled: bool = True
    template: str = "Overview"
    sections: list[str] = Field(min_length=1, max_length=12)
    services: list[clocks.ServiceId] = Field(default_factory=list, max_length=256)
    period: Literal["1h","6h","12h","24h","yesterday","night","week","previousWeek","30d","custom"] = "24h"
    starts: str = "00:00"
    ends: str = "08:00"
    comparison: Literal["none","previous","lastWeek"] = "none"
    excludeMaintenance: bool = False
    frequency: Literal["Daily","Selected days","Weekly"] = "Daily"
    days: list[int] = Field(default_factory=list, max_length=7)
    time: str = "08:00"
    format: Literal["Default","Compact","Standard","Detailed"] = "Default"
    legacy: bool = False
    confirmed: bool = False
    previewToken: str = Field(default="",max_length=32768)

    @model_validator(mode="after")
    def check(self):
        from .report_metrics import SECTIONS
        self.name = self.name.strip()
        if self.template not in TEMPLATES or not set(self.sections) <= set(SECTIONS):
            raise ValueError("Invalid content")
        for values in (self.sections,self.days,self.services):
            if len(set(values)) != len(values):
                raise ValueError("Duplicate selection")
        if "coverage" not in self.sections:
            self.sections = [*self.sections, "coverage"]
        if not set(self.days) <= set(range(7)) or (self.frequency != "Daily" and not self.days):
            raise ValueError("Select start days")
        if self.frequency == "Weekly" and len(self.days) != 1:
            raise ValueError("Select one day")
        if not all(clocks.CLOCK.fullmatch(t) for t in (self.starts,self.ends,self.time)):
            raise ValueError("Check times")
        if self.period == "custom":
            clocks.check_clocks(self.starts,self.ends)
        return self

    def options(self):
        return self.model_dump(exclude={"id","revision","destination","destinationRevision","name","legacy","confirmed","previewToken"})


def daily(did):
    return Schedule(destination=did, name="Daily report", template="Daily summary",
                    sections=TEMPLATES["Daily summary"], legacy=True)


def _decode(row):
    return Schedule(id=row["id"], revision=row["revision"], destination=row["destination"],
                    name=store.crypto().decrypt(row["title"]).decode(), legacy=bool(row["legacy"]),
                    **json.loads(row["options"]))


def decode(row):
    try:
        return _decode(row)
    except (InvalidToken, ValueError, TypeError, KeyError):
        raise HTTPException(409,"Blocked report. Verify the database and matching key.") from None


def insert(c, item, stamp):
    return c.execute("""INSERT INTO report_schedules(destination,title,options,legacy,effective)
        VALUES(?,?,?,?,?)""", (item.destination,store.crypto().encrypt(item.name.encode()),
        json.dumps(item.options()),item.legacy,stamp)).lastrowid


def sync_daily(c, did):
    """The existing 08:00 subscription remains the sole producer until customized."""
    row = c.execute("SELECT daily FROM destinations WHERE id=?", (did,)).fetchone()
    old = c.execute("SELECT * FROM report_schedules WHERE destination=? AND legacy=1", (did,)).fetchone()
    try:
        existing = decode(old) if old else None
    except HTTPException:
        return
    if row and row[0] and not old:
        insert(c, daily(did), 0)
    elif old and bool(row[0]) != existing.enabled:
        options = json.loads(old["options"])
        options["enabled"] = bool(row[0])
        c.execute("UPDATE report_schedules SET options=?,revision=revision+1 WHERE id=?",
                  (json.dumps(options),old["id"]))
        if not row[0]:
            cancel(c, store.now(), did=did, daily_only=True)


def recover(c):
    # A process may have exited after provider acceptance, before committing the result.
    c.execute("""UPDATE report_occurrences SET status='Delivery unknown',at=unixepoch()
                 WHERE delivery IN (SELECT id FROM outbox WHERE sending=1 AND cancelled IS NULL AND sent IS NULL)""")
    c.execute("""UPDATE outbox SET cancelled_attempts=attempts+1,attempts=5,sending=0 WHERE sending=1
                 AND category IN ('Report','Daily') AND cancelled IS NULL AND sent IS NULL""")
    for did, in c.execute("SELECT id FROM destinations WHERE daily OR id IN (SELECT destination FROM report_schedules WHERE legacy)"):
        sync_daily(c, did)


def cancel(c, stamp, *, did=None, schedule=None, daily_only=False):
    c.execute("""UPDATE outbox SET cancelled=?,cancelled_attempts=attempts,attempts=5
        WHERE category IN ('Report','Daily') AND sent IS NULL AND cancelled IS NULL AND attempts<5
        AND (? IS NULL OR destination=?) AND (?=0 OR category='Daily')
        AND (? IS NULL OR id IN (SELECT delivery FROM report_occurrences WHERE schedule=?))""",
        (stamp,did,did,daily_only,schedule,schedule))


def bounds(item, stamp):
    zone = clocks.timezone()
    local = dt.datetime.fromtimestamp(stamp, zone)
    def edge(days, clock="00:00", last=False):
        return clocks.boundary(local.date()+dt.timedelta(days=days),clock,zone,end=last)
    period = item.period
    if period in analytics.ROLLING:
        length = analytics.ROLLING[period]
        a,b = stamp-length,stamp
        if item.comparison == "lastWeek":
            y = edge(-7,local.strftime("%H:%M:%S"))
            x = y-length
        else:
            x,y = a-length,a
    else:
        if period in ("night","custom"):
            start,end = ("00:00","08:00") if period == "night" else (item.starts,item.ends)
            last = 0 if stamp >= edge(0,end,True) else -1
            def span(offset):
                return edge(last+offset-int(start>end),start),edge(last+offset,end,True)
            step = 1
        else:
            step = 1 if period == "yesterday" else 7
            last = -local.weekday() if period == "previousWeek" else 0
            def span(offset):
                return edge(last+offset-step),edge(last+offset)
        a,b = span(0)
        x,y = span(-7 if item.comparison == "lastWeek" else -step)
    return (a,b,None,None) if item.comparison == "none" else (a,b,x,y)


def slots(item, stamp, upcoming=True):
    zone = clocks.timezone()
    today = dt.datetime.fromtimestamp(stamp, zone).date()
    # Scan at most five weeks to bound work for sparse weekly schedules.
    for delta in range(36 if upcoming else 8):
        day = today+dt.timedelta(days=delta if upcoming else -delta)
        if item.frequency == "Daily" or day.weekday() in item.days:
            point = clocks.boundary(day,item.time,zone)
            if (point>stamp) == upcoming:
                yield point


def check_scope(c, item, *, revision=True):
    if not item.destination:
        dest,rule = None,clocks.Rules(anomalies=True)
    else:
        dest = c.execute("SELECT * FROM destinations WHERE id=?", (item.destination,)).fetchone()
        if not dest or (revision and dest["revision"] != item.destinationRevision):
            raise HTTPException(409,"Destination changed. Reopen this report.")
        rule = clocks.required_rules(dest["rules"], anomalies=anomaly_routes.subscribed(c,item.destination))
        if rule.services and not set(item.services).issubset(rule.services):
            raise HTTPException(409,"Select only services allowed by this destination.")
    clocks.check_services(c, item.services or rule.services)
    return dest,rule


def schedule_preview(item, rule, stamp, c=None):
    result = []
    seen = set()
    for point in slots(item,stamp):
        a,b,_,_ = bounds(item,point)
        if (a,b) in seen or a>=b:
            continue
        if c and item.id and c.execute("""SELECT 1 FROM report_occurrences WHERE schedule=?
               AND (slot>=? OR (start=? AND end=?))""",(item.id,point,a,b)).fetchone():
            continue
        seen.add((a,b))
        result.append(dict(next=point,delivery=clocks.quiet_until(rule,point) or point,start=a,end=b))
        if len(result)==5:
            break
    return result


def display_time(stamp):
    return dt.datetime.fromtimestamp(stamp,clocks.timezone()).strftime("%d %b %Y %H:%M %Z")


def number(v):
    return "—" if v is None else f"{v:,.2f}".rstrip("0").rstrip(".")


def render(result, fmt, template, kind):
    current,baseline = result["current"],result["baseline"]
    compact = fmt == "Compact"
    lines = [template+" · "+result["timeZone"]]
    for title,span in (("Period",current),("Compared with",baseline)):
        if not span:
            continue
        lines.append(f"{title} · {display_time(span['start'])} – {display_time(span['end'])}")
        lines.append(f"Coverage · {number(span['coverage'])}% · {span['status']} · "+
                     f"{number(span['seconds']/3600)} h · Excluded {number(span['excludedSeconds']/60)} min")
        if span["excludedSeconds"] or fmt=="Detailed":
            lines.append(f"Original coverage · {number(span['originalCoverage'])}% · "+
                         f"{span['samples']} samples · {span['excludedSamples']} excluded")
    if result.get("generatedAt"):
        lines.append("As of "+display_time(result["generatedAt"]))
    if current["partial"] or baseline and baseline["partial"]:
        lines.append("Incomplete observations may affect totals and comparisons.")
    if current["status"]=="No data":
        lines.append("No collection data available.")
    sections = set()
    for m in result["metrics"]:
        if m["section"] == "coverage" or m.get("status") == "Not applicable":
            continue
        if compact and m["section"] in sections:
            continue
        sections.add(m["section"])
        line = f"{m['label']} · {number(m['current'])} {m['unit']}"
        if m["current"] is None:
            line += " · "+m.get("status","No data")
        if baseline and m["delta"] is not None:
            line += f" ({'+' if m['delta'] > 0 else ''}{number(m['delta'])})"
            if fmt=="Detailed":
                line += " vs "+number(m["baseline"])
                if m["percent"] is not None:
                    line += " · "+number(m["percent"])+"%"
        lines.append(line)
    if fmt=="Detailed":
        for row in current["serviceCoverage"]:
            detail = f"{row['kind']} #{row['service']} · {row['samples']} samples"
            if "availability" in row:
                detail += f" · Availability {number(row['availability'])}%"
            if "rssStarts" in row:
                detail += f" · RSS starts {number(row['rssStarts'])}"
            lines.append(detail)
    if not compact:
        for a,b in current.get("annotationTimes",[]):
            lines.append("Annotation · "+display_time(a)+(" – "+display_time(b) if b else ""))
    # Reserve space for the transport prefix, test marker and optional dashboard link.
    limit = 1300 if kind == "Discord" else 3100
    sep = " · " if compact else "\n"
    if len(sep.join(lines).encode())>limit:
        while lines and len(sep.join(lines).encode())>limit-50:
            lines.pop()
        lines.append("Shortened · Review Reports in Insightarr.")
    return sep.join(lines)


def project(c,item,dest,rule,point,stamp):
    from .report_metrics import calculate
    a,b,x,y = bounds(item,point)
    if a>=b:
        raise HTTPException(400,"The clock change removed the entire window. Choose another period.")
    skipped = x is not None and x>=y
    if skipped:
        x = y = None
    result = calculate(c,a,b,x,y,services=item.services or rule.services,sections=item.sections,
                       excludeMaintenance=item.excludeMaintenance,includeAnomalies=rule.anomalies,stamp=stamp)
    fmt = item.format if item.format!="Default" else dest["message_format"] if dest else "Standard"
    text = render(result,fmt,item.template,dest["kind"] if dest else "")
    if skipped:
        text += "\nComparison unavailable · Clock change removed the comparison period."
        result["comparisonUnavailable"] = True
    if item.legacy and dest:
        text = daily_body(result,fmt)
    return result,text,fmt


def original(c, item):
    if not item.id:
        item.legacy = False
        return None
    row = c.execute("SELECT * FROM report_schedules WHERE id=? AND revision=?", (item.id,item.revision)).fetchone()
    if not row:
        raise HTTPException(409,"Report changed. Reopen this report.")
    old = decode(row)
    if old.destination != item.destination:
        raise HTTPException(409,"Duplicate the report to change its destination.")
    item.legacy = old.legacy and all(v==old.options()[k] for k,v in item.options().items() if k!="enabled")
    return old


def save(c, item, stamp):
    c.execute("BEGIN IMMEDIATE")
    users.recheck(c)
    old = original(c,item)
    if not item.destination or not item.name or not item.name.isprintable():
        raise HTTPException(400,"Choose a destination and a report name.")
    if not (old and not item.enabled and (old.options() | {"enabled": False}) == item.options()):
        check_scope(c,item)
    else:
        row = c.execute("SELECT revision FROM destinations WHERE id=?", (item.destination,)).fetchone()
        if not row or row[0]!=item.destinationRevision:
            raise HTTPException(409,"Destination changed. Reopen this report.")
    if not old:
        return insert(c,item,stamp)
    if old.legacy:
        c.execute("UPDATE destinations SET daily=?,revision=revision+1 WHERE id=?",
                  (int(item.enabled and item.legacy),item.destination))
    if not item.enabled or old.services!=item.services or old.sections!=item.sections or old.legacy!=item.legacy:
        cancel(c,stamp,schedule=item.id)
        if old.legacy:
            cancel(c,stamp,did=item.destination,daily_only=True)
    c.execute("""UPDATE report_schedules SET revision=revision+1,title=?,options=?,legacy=?,effective=?
                 WHERE id=?""",(store.crypto().encrypt(item.name.encode()),json.dumps(item.options()),
                                item.legacy,stamp,item.id))
    return item.id


class Remove(clocks.Input):
    id: clocks.ServiceId
    revision: clocks.ServiceId


def remove(c, item, stamp):
    c.execute("BEGIN IMMEDIATE")
    users.recheck(c)
    row = c.execute("SELECT * FROM report_schedules WHERE id=? AND revision=?", (item.id,item.revision)).fetchone()
    if not row:
        raise HTTPException(409,"Report changed. Reopen this report.")
    cancel(c,stamp,schedule=item.id)
    if row["legacy"]:
        c.execute("UPDATE destinations SET daily=0,revision=revision+1 WHERE id=?", (row["destination"],))
        cancel(c,stamp,did=row["destination"],daily_only=True)
    c.execute("DELETE FROM report_schedules WHERE id=?", (item.id,))


def listing(c, stamp):
    rows,history = [],[]
    for row in c.execute("""SELECT r.*,d.revision AS destVersion,d.enabled AS active
        FROM report_schedules r JOIN destinations d ON d.id=r.destination ORDER BY r.id"""):
        try:
            item = decode(row)
        except HTTPException:
            item = daily(row["destination"])
            rows.append(dict(item.model_dump(exclude={"id","revision","name","confirmed","previewToken"}), id=row["id"],
                             revision=row["revision"],name=f"Blocked report #{row['id']}",blocked=True,
                             destinationRevision=row["destVersion"],next=None,delivery=None,lastStatus=None,lastAt=None))
            continue
        data = item.model_dump(exclude={"confirmed","previewToken"})
        data.update(destinationRevision=row["destVersion"],next=None,delivery=None,lastStatus=None,lastAt=None)
        try:
            dest,rule = check_scope(c,item,revision=False)
            if item.enabled and row["active"]:
                future = schedule_preview(item,rule,stamp,c)
                if future:
                    data.update(next=future[0]["next"],delivery=future[0]["delivery"])
        except HTTPException as error:
            data["blocked"] = error.detail
        for line in c.execute("""SELECT r.at,r.start,r.end,r.status,max(o.due,coalesce(o.held_until,0)) AS due
                FROM report_occurrences r LEFT JOIN outbox o ON r.delivery=o.id
                WHERE schedule=? ORDER BY r.at DESC,r.slot DESC LIMIT 30""", (item.id,)):
            if data["lastAt"] is None:
                data.update(lastAt=line["at"],lastStatus=line["status"])
            history.append(dict(line,name=item.name,destination=item.destination))
        rows.append(data)
    return dict(rows=rows,templates=TEMPLATES,history=sorted(history,key=lambda r:-r["at"])[:30])


def prepare(item, test=False):
    with store.db() as c:
        c.execute("PRAGMA query_only=ON")
        c.execute("BEGIN")
        stamp = store.now()
        original(c,item)
        dest,rule = check_scope(c,item)
        if test and (not item.confirmed or not dest or not dest["enabled"]):
            raise HTTPException(400,"Confirm the test and choose an enabled destination.")
        # A test must reproduce exactly what the administrator saw. The browser
        # carries a short-lived sealed copy, never arbitrary outbound message text.
        binding = dict(draft=item.model_dump(exclude={"confirmed","previewToken"}),
                       scope=rule.services, anomalies=rule.anomalies,zone=clocks.timezone().key)
        if test:
            try:
                payload = json.loads(store.crypto().decrypt(item.previewToken.encode(),ttl=600))
                if payload["reportPreview"]==binding:
                    return {"text":payload["text"]}, dest
            except (InvalidToken,ValueError,TypeError,KeyError):
                pass
            raise HTTPException(400,"Preview expired or changed. Preview the report again.")
        summary,text,_ = project(c,item,dest,rule,stamp,stamp)
        preview = dict(text=text,zone=clocks.timezone().key,slots=schedule_preview(item,rule,stamp,c),summary=summary)
        if dest:
            payload = dict(reportPreview=binding,text=text)
            preview["previewToken"] = store.crypto().encrypt(json.dumps(payload).encode()).decode()
        return preview, dest


def remember(c, sid, point, a, b, status, stamp, delivery=None):
    c.execute("""INSERT INTO report_occurrences(schedule,slot,start,end,status,at,delivery)
                 VALUES(?,?,?,?,?,?,?)""",(sid,point,a,b,status,stamp,delivery))


def daily_allowed(c,did,rule):
    try:
        clocks.check_services(c,rule.services)
        row = c.execute("SELECT * FROM report_schedules WHERE destination=? AND legacy=1",(did,)).fetchone()
        return not row or decode(row).enabled
    except HTTPException:
        return False


def record_daily(c,did,stamp,delivery,held):
    row = c.execute("SELECT id FROM report_schedules WHERE destination=? AND legacy=1",(did,)).fetchone()
    if row:
        c.execute("UPDATE outbox SET occurrence=lower(hex(randomblob(16))) WHERE id=?",(delivery,))
        remember(c,row[0],stamp,stamp-86400,stamp,"Held until" if held else "Queued",stamp,delivery)


def transition(c, delivery, status, stamp):
    c.execute("UPDATE report_occurrences SET status=?,at=? WHERE delivery=?", (status,stamp,delivery))


def process(sid, stamp):
    # Compute expensive metrics under a read snapshot. Recheck both revisions and
    # service identities under the writer lock before atomically claiming the slot.
    with store.db() as c:
        c.execute("BEGIN")
        row = c.execute("""SELECT r.*,d.revision AS destVersion FROM report_schedules r
            JOIN destinations d ON d.id=r.destination WHERE r.id=? AND d.enabled AND NOT r.legacy""",(sid,)).fetchone()
        if not row:
            return
        item = decode(row)
        if not item.enabled:
            return
        point = next(slots(item,stamp,False))
        if point < row["effective"] or c.execute("SELECT 1 FROM report_occurrences WHERE schedule=? AND slot>=?",
                                                 (sid,point)).fetchone():
            return
        a,b,_,_ = bounds(item,point)
        if c.execute("SELECT 1 FROM report_occurrences WHERE schedule=? AND start=? AND end=?",(sid,a,b)).fetchone():
            return
        item.destinationRevision = row["destVersion"]
        dest,rule = check_scope(c,item)
        identities = list(c.execute("SELECT id FROM services ORDER BY id"))
        due = clocks.quiet_until(rule,point) or point
        expired = a>=b or stamp-due > (86400 if item.frequency=="Weekly" else 21600)
        if not expired:
            _,text,fmt = project(c,item,dest,rule,point,stamp)
    with store.db() as c:
        c.execute("BEGIN IMMEDIATE")
        if not c.execute("""SELECT 1 FROM report_schedules r JOIN destinations d ON r.destination=d.id
            WHERE r.id=? AND r.revision=? AND d.revision=? AND d.enabled
            AND NOT EXISTS(SELECT 1 FROM report_occurrences WHERE schedule=r.id AND
                           (slot>=? OR (start=? AND end=?)))""",
            (sid,item.revision,item.destinationRevision,point,a,b)).fetchone():
            return
        if identities != list(c.execute("SELECT id FROM services ORDER BY id")):
            return
        cancel(c,stamp,schedule=sid)
        if expired:
            remember(c,sid,point,a,b,"Skipped",stamp)
            return
        held = clocks.quiet_until(rule,stamp)
        oid = c.execute("""INSERT INTO outbox(msg,due,destination,category,message_format,include_links,
            rules_applied,held_until,occurrence) VALUES(?,?,?,'Report',?,?,1,?,lower(hex(randomblob(16))))""",
            (text,stamp,item.destination,fmt,dest["include_links"],held)).lastrowid
        if rule.anomalies:
            c.execute("INSERT INTO anomaly_outbox VALUES(?)",(oid,))
        remember(c,sid,point,a,b,"Held until" if held else "Queued",stamp,oid)


def stale(c,row,rule,stamp):
    """Also check previously queued deliveries before the first post-restart tick."""
    scheduled = c.execute("""SELECT r.*,o.slot,o.start,o.end FROM report_schedules r
        JOIN report_occurrences o ON o.schedule=r.id WHERE o.delivery=?""",(row["id"],)).fetchone()
    if not scheduled:
        return True
    try:
        item = decode(scheduled)
        check_scope(c,item,revision=False)
    except HTTPException:
        return True
    point = scheduled["slot"]
    release = max(row["held_until"] or 0, clocks.quiet_until(rule,point) or point)
    latest = next(slots(item,stamp,False))
    return (not item.enabled or stamp-release > (86400 if item.frequency=="Weekly" else 21600)
            or (latest>point and latest>=scheduled["effective"] and
                bounds(item,latest)[:2] != (scheduled["start"],scheduled["end"])))


def tick():
    with store.db() as c:
        ids = [row[0] for row in c.execute("SELECT id FROM report_schedules WHERE NOT legacy")]
    for sid in ids:
        try:
            process(sid,store.now())
        except HTTPException:
            continue  # invalidated service scope, shown as blocked
        except Exception:
            logging.getLogger("uvicorn.error").error("Cannot prepare report #%d",sid)


async def loop():
    while True:
        try:
            await asyncio.to_thread(tick)
        except Exception:
            logging.getLogger("uvicorn.error").error("Report scheduling cycle failed")
        await asyncio.sleep(10)

def daily_body(summary, fmt):
    """Preserve the recognizable daily layout, with shared cutoff and evidence."""
    values = {row["id"]:row["current"] for row in summary["metrics"]}
    side = summary["current"]
    def value(key):
        return number(values.get(key))
    annotation = dict(count=values.get("annotations.count"), times=side.get("annotationTimes",[]))
    text = messages.daily_text(fmt,stamp=side["end"],up=value("health.online"),total=value("health.enabled"),
                               runs=value("rss.starts"),alerts=value("incidents.opened"),gaps=value("health.gaps"),
                               recovered=value("incidents.resolved"),active=value("incidents.open"),annotations=annotation)
    sep = " · " if fmt=="Compact" else "\n"
    return text + sep + f"Coverage · {number(side['coverage'])}% · {side['status']} · Excluded 0 min"
