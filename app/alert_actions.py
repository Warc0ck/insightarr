"""Private operator actions on occurrences. Only the notification worker reads pauses."""
import datetime as dt
import json
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import Field

from . import history, notification_rules as rules

SCHEMA = """
CREATE TABLE IF NOT EXISTS alert_actions(
 incident INTEGER PRIMARY KEY REFERENCES incidents ON DELETE CASCADE,
 acknowledged INTEGER, snoozed_until INTEGER, version INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS alert_notes(
 id INTEGER PRIMARY KEY AUTOINCREMENT, incident INTEGER NOT NULL REFERENCES incidents ON DELETE CASCADE,
 at INTEGER NOT NULL, content BLOB NOT NULL);
CREATE INDEX IF NOT EXISTS notes_by_incident ON alert_notes(incident,id);
CREATE TABLE IF NOT EXISTS notification_windows(
 id INTEGER PRIMARY KEY AUTOINCREMENT, created INTEGER NOT NULL, removed INTEGER,
 starts TEXT NOT NULL, ends TEXT NOT NULL, days TEXT NOT NULL, services TEXT NOT NULL,
 once_start INTEGER, once_end INTEGER);
"""


class Change(rules.Input):
    revision: str
    action: Literal["acknowledge", "unacknowledge", "note", "snooze", "resume"]
    text: str = Field(default="", max_length=1000)
    duration: Literal["15m", "1h", "4h", "morning", "custom"] | None = None
    until: str = ""


class Window(rules.Input):
    annotation: history.Text | None = None
    occurrence: str
    services: list[rules.ServiceId] = Field(min_length=1)
    start: str
    end: str
    days: list[Annotated[int, Field(ge=0, le=6)]] = Field(max_length=7)


def lookup(c, iid, occurrence=None):
    row = c.execute("""SELECT i.*,k.occurrence,a.version,a.acknowledged,a.snoozed_until
        FROM monitored_incidents i JOIN incident_keys k ON k.incident=i.id
        LEFT JOIN alert_actions a ON a.incident=i.id WHERE i.id=?""", (iid,)).fetchone()
    if not row or occurrence is not None and row["occurrence"] != occurrence:
        raise HTTPException(404, "Incident no longer available.")
    return row


def revision(row):
    return f'{row["occurrence"]}.{row["version"] or 0}.{row["closed"] or 0}'


def expiry(change, stamp):
    duration = change.duration
    periods = {"15m": 900, "1h": 3600, "4h": 14400}
    if duration in periods:
        return stamp + periods[duration]
    if duration == "morning":
        zone = rules.timezone()
        day = dt.datetime.fromtimestamp(stamp, zone).date()
        end = rules.boundary(day, "08:00", zone)
        return end if end > stamp else rules.boundary(day + dt.timedelta(days=1), "08:00", zone)
    if duration == "custom":
        end = rules.local_stamp(change.until)
        if end > stamp:
            return end
    raise HTTPException(400, "Choose a future end time.")


def change_action(c, iid, change, stamp):
    from .store import crypto
    row = lookup(c, iid)
    if change.revision != revision(row):
        raise HTTPException(409, "This incident changed. Reopen it before saving.")
    action = change.action
    if row["closed"] is not None and action != "note":
        raise HTTPException(409, "This incident has already closed.")
    ack, until = row["acknowledged"], row["snoozed_until"]
    if action == "note":
        text = change.text.strip()
        if not text:
            raise HTTPException(400, "Enter a note.")
        c.execute("INSERT INTO alert_notes(incident,at,content) VALUES(?,?,?)",
                  (iid, stamp, crypto().encrypt(text.encode())))
    elif action == "snooze":
        until = expiry(change, stamp)
    elif action == "resume":
        until = None
    else:
        ack = stamp if action == "acknowledge" else None
    c.execute("""INSERT INTO alert_actions(incident,acknowledged,snoozed_until,version)
        VALUES(?,?,?,1) ON CONFLICT(incident) DO UPDATE SET version=version+1,
        acknowledged=excluded.acknowledged, snoozed_until=excluded.snoozed_until""", (iid, ack, until))
    return dict(ok=True, until=until)


def notes(c, iid, occurrence):
    from .store import crypto
    lookup(c, iid, occurrence)
    cipher = crypto()
    return dict(notes=[dict(at=r["at"], text=cipher.decrypt(r["content"]).decode())
                       for r in c.execute("SELECT at,content FROM alert_notes WHERE incident=? ORDER BY id", (iid,))])


def create_window(c, iid, request, stamp):
    lookup(c, iid, request.occurrence)
    rules.check_services(c, request.services)
    if len(set(request.days)) != len(request.days) or len(set(request.services)) != len(request.services):
        raise HTTPException(400, "Select each day and service only once.")
    left = right = None
    if request.days:
        try:
            rules.check_clocks(request.start, request.end)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
    else:
        left, right = rules.local_stamp(request.start), rules.local_stamp(request.end)
        if right <= max(stamp, left):
            raise HTTPException(400, "End must be after the start and in the future.")
    values = (request.start, request.end, json.dumps(sorted(request.days)), json.dumps(sorted(request.services)))
    if c.execute("""SELECT 1 FROM notification_windows WHERE removed IS NULL
                    AND starts=? AND ends=? AND days=? AND services=?""", values).fetchone():
        raise HTTPException(409, "This maintenance window already exists.")
    window = c.execute("""INSERT INTO notification_windows(created,starts,ends,days,services,once_start,once_end)
                 VALUES(?,?,?,?,?,?,?)""", (stamp, *values, left, right)).lastrowid
    if request.annotation:
        if request.days:
            left, right = rules.interval(stamp, request.start, request.end, request.days)
        history.save(c, history.Annotation(**request.annotation.model_dump(), start=left, end=right,
                                           services=request.services), window)
    return {"ok": True}


def windows(c, stamp, service=None, *, historical=False):
    result = []
    for row in c.execute("""SELECT * FROM notification_windows
                            WHERE (removed IS NULL OR (? AND removed>?))
                            AND (NOT ? OR created<=?) AND (once_end IS NULL OR once_end>?) ORDER BY id""",
                         (historical, stamp, historical, stamp, stamp)):
        services = json.loads(row["services"])
        if service is not None and service not in services:
            continue
        days = json.loads(row["days"])
        left, right = (rules.interval(stamp, row["starts"], row["ends"], days) if days
                       else (row["once_start"], row["once_end"]))
        if historical and row["removed"] is not None and right is not None:
            right = min(right, row["removed"])
        linked = c.execute("SELECT id FROM annotations WHERE window=?", (row["id"],)).fetchone()
        result.append(dict(id=row["id"], annotation=linked[0] if linked else None, services=services, start=row["starts"], end=row["ends"],
                           days=days, active=left is not None and left <= stamp < right,
                           nextStart=left, nextEnd=right))
    return result


def pause(c, rule, event, service, incident, stamp):
    """Return the next reevaluation time and all current reasons. A report only follows quiet hours."""
    reasons = []
    until = rules.quiet_until(rule, stamp)
    if until:
        reasons.append("Quiet hours")
    if event not in ("Daily","Report"):
        if incident:
            row = c.execute("""SELECT snoozed_until FROM alert_actions
                               WHERE incident=? AND snoozed_until>?""", (incident, stamp)).fetchone()
            if row:
                reasons.append("Snoozed")
                until = max(until or 0, row[0])
        for window in windows(c, stamp, service):
            if window["active"]:
                reasons.append("Maintenance window #" + str(window["id"]))
                until = max(until or 0, window["nextEnd"])
    return until, reasons
