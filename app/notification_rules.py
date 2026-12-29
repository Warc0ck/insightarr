"""Non-secret routing inputs shared by preview, queueing and delivery."""
import datetime as dt
import os
import re
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .diagnostics import LEVELS
from . import anomaly_routes


ServiceId = Annotated[int, Field(gt=0, lt=2**63)]
Level = Literal["notice", "warning", "error"]
EVENTS = {"Alert": "alerts", "Recovery": "recoveries", "Daily": "daily"}
CLOCK = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


def check_clocks(start, end):
    if not CLOCK.fullmatch(start) or not CLOCK.fullmatch(end) or start == end:
        raise ValueError("Choose different start and end times in HH:MM format.")


class Rules(Input):
    services: list[ServiceId] = Field(default_factory=list)
    severity: Level = "notice"
    quietStart: str = ""
    quietEnd: str = ""
    groupRecoveries: bool = False
    anomalies: bool = False

    @model_validator(mode="after")
    def check(self):
        if self.quietStart or self.quietEnd:
            check_clocks(self.quietStart, self.quietEnd)
        if len(set(self.services)) != len(self.services):
            raise ValueError("Select each instance once.")
        return self


def saved_rules(encoded, *, anomalies=False):
    # Quarantine this route only. Bad stored data must not prevent collection
    # or turn a restricted subscription into a global one.
    try:
        rules = Rules.model_validate_json(encoded)
        # Consent has its own table. Even a stray JSON field cannot enable it.
        rules.anomalies = anomalies
        return rules
    except ValueError:
        return None


def required_rules(encoded, *, anomalies=False):
    rules = saved_rules(encoded, anomalies=anomalies)
    if rules is None:
        raise HTTPException(409, "Invalid stored routing rules. Verify the backup before restoring.")
    return rules


class Draft(Input):
    enabled: bool
    alerts: bool
    recoveries: bool
    daily: bool
    rules: Rules


class Preview(Input):
    event: Literal["Alert", "Recovery", "Daily"]
    anomaly: bool = False
    service: ServiceId | None = None
    severity: Level = "warning"
    incident: ServiceId | None = None
    at: str = ""
    draft: Draft | None = None


def check_services(c, selected):
    if selected and not set(selected).issubset({r[0] for r in c.execute("SELECT id FROM services")}):
        raise HTTPException(409, "A selected service has been removed. Review the service selection.")


def timezone():
    return ZoneInfo(os.getenv("TZ", "Europe/Helsinki"))


def local_stamp(value):
    """Reject ambiguous or imaginary manual wall times, including DST changes."""
    try:
        wall = dt.datetime.fromisoformat(value)
        if (wall.tzinfo is not None or not 1 < wall.year < 9999
                or wall.isoformat(timespec="minutes") != value):
            raise ValueError()
    except ValueError:
        raise HTTPException(400, "Enter a local date and time to the minute.") from None
    zone = timezone()
    instants = {int(wall.replace(tzinfo=zone, fold=fold).timestamp()) for fold in (0, 1)}
    if len(instants) != 1 or dt.datetime.fromtimestamp(min(instants), zone).replace(tzinfo=None) != wall:
        raise HTTPException(400, "This local time is skipped or repeated. Choose a different time.")
    return min(instants)


def boundary(day, text, zone, *, end=False):
    """For recurring windows include both folds and advance skipped times to the next valid minute."""
    wall = dt.datetime.combine(day, dt.time.fromisoformat(text))
    for _ in range(1441):
        times = [int(wall.replace(tzinfo=zone, fold=i).timestamp()) for i in (0, 1)]
        if dt.datetime.fromtimestamp(times[0], zone).replace(tzinfo=None) == wall:
            return max(times) if end else min(times)
        wall += dt.timedelta(minutes=1)
    raise ValueError("Missing calendar day")


def interval(stamp, start, end, days):
    """Current or next weekly interval. Weekdays apply to the start, including overnight."""
    zone = timezone()
    today = dt.datetime.fromtimestamp(stamp, zone).date()
    for delta in range(-1, 9):
        day = today + dt.timedelta(days=delta)
        if day.weekday() not in days:
            continue
        left = boundary(day, start, zone)
        right = boundary(day + dt.timedelta(days=int(end < start)), end, zone, end=True)
        if right > max(stamp, left):
            return left, right
    return None, None


def quiet_until(rules, stamp):
    if rules.quietStart:
        left, right = interval(stamp, rules.quietStart, rules.quietEnd, range(7))
        if left is not None and left <= stamp:
            return right


def evaluate(subscription, rules, event, service, severity, *, anomaly=False):
    reasons = []
    matches = True
    if not subscription["enabled"]:
        reasons.append("Destination disabled")
        matches = False
    subscribed = bool(subscription[EVENTS[event]])
    reasons.append(event + (" enabled" if subscribed else " disabled"))
    matches &= subscribed
    if anomaly or event == "Daily":
        reasons.append("Anomaly alerts " + ("included" if rules.anomalies else "excluded"))
        if event != "Daily":
            matches &= rules.anomalies
    if event != "Daily":
        eligible = not rules.services or service in rules.services
        matches &= eligible
        reasons.append("Service included" if eligible else "Service outside selected scope")
        allowed = LEVELS.get(severity, LEVELS["warning"]) >= LEVELS[rules.severity]
        matches &= allowed
        reasons.append("Severity " + ("meets " if allowed else "below ") + rules.severity.title() + " threshold")
    return matches, reasons


def preview(c, sample, now):
    stamp = local_stamp(sample.at) if sample.at else now
    service, severity, anomaly = sample.service, sample.severity, sample.anomaly
    if sample.incident is not None:
        row = c.execute("""SELECT i.service,i.code,h.severity,p.peak FROM incidents i
                           LEFT JOIN incident_details h ON h.incident=i.id
                           LEFT JOIN incident_routing p ON p.incident=i.id WHERE i.id=?""",
                        (sample.incident,)).fetchone()
        if not row or service not in (None, row["service"]):
            raise HTTPException(404, "Incident no longer available for this service.")
        anomaly = row["code"].startswith(anomaly_routes.PREFIX)
        service, severity = row["service"], row["severity"] or "warning"
        if sample.event == "Recovery" and row["peak"]:
            severity = row["peak"]
    if anomaly:
        severity = "warning"
    if sample.event != "Daily":
        if not service:
            raise HTTPException(400, "Select a service for this event.")
        check_services(c, [service])
    routes = []
    if sample.draft:
        check_services(c, sample.draft.rules.services)
        routes.append((None, "Draft", sample.draft.model_dump(), sample.draft.rules))
    for row in c.execute("SELECT id,name,enabled,alerts,recoveries,daily,rules FROM destinations ORDER BY id"):
        routes.append((row["id"], row["name"], row, saved_rules(row["rules"],
                       anomalies=anomaly_routes.subscribed(c, row["id"]))))
    results = []
    for did, name, sub, rules in routes:
        if rules is None:
            results.append(dict(id=did, name=name, match=False, until=None, reasons=["Invalid routing rules"]))
            continue
        match, reasons = evaluate(sub, rules, sample.event, service, severity, anomaly=anomaly)
        if sample.incident and sample.event != "Daily" and (
                anomaly_routes.duplicate(c, sample.incident) or
                (sample.event == "Alert" and anomaly_routes.forwarded(c, sample.incident, did))):
            match = False
            reasons.append("Covered by an overlapping warning")
        if sample.incident and sample.event == "Recovery":
            reasons.append("Highest observed severity · " + severity.title())
        from .alert_actions import pause
        until, pauses = pause(c, rules, sample.event, service, sample.incident, stamp)
        reasons.extend(pauses)
        if sample.event == "Daily":
            reasons.append(f"Report for {len(rules.services)} selected services" if rules.services else "All services")
        if sample.event == "Recovery" and rules.groupRecoveries:
            reasons.append("Group recoveries for five minutes")
        results.append(dict(id=did, name=name, match=match, reasons=reasons, until=until if match else None))
    return dict(at=stamp, results=results)
