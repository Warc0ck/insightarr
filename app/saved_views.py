"""Personal shortcuts. Persist only typed selectors and an explicit, encrypted label."""
import json
import re
from typing import Annotated, Literal

from cryptography.fernet import InvalidToken
from fastapi import HTTPException
from pydantic import Field

from . import analytics, anomalies, byparr, diagnostics, instability, journey, notification_rules, store
from .notification_rules import Input

KEY = "saved_views_060"
Id = Annotated[int, Field(gt=0, lt=2**53)]
Occurrence = Annotated[str, Field(min_length=32, max_length=32, pattern=r"^[a-f0-9]{32}$")]
ALERTS = {diagnostics.GROUP, byparr.WARNING, instability.OUTAGE, instability.WARNING, *journey.WARNINGS,
          "Queue warning", "Task failed", "RSS sync overdue",
          *(diagnostics.PREFIX + code for code in diagnostics.REASONS),
          *(anomalies.PREFIX + entry[0] for entry in anomalies.METRICS.values())}


class Filters(Input):
    status: Literal["Open", "Closed", "Dismissed", "Acknowledged", "Handled", "Split", "Unknown", "unknown", "queued", "paused",
                    "downloading", "downloaded", "completed", "failed", "warning", "delay", "importPending",
                    "importing", "imported", "failedPending", "failedDownload", "ignored", "removed", "pending",
                    "missing"] | None = None
    severity: Literal["Notice", "Warning", "Error", "Unknown"] | None = None
    direction: Literal["down", "up"] | None = None
    sort: Literal["Service", "Item", "Status", "Progress", "Download", "Time Left", "Client",
                  "Check / Incident", "First seen", "Duration", "Severity", "Last seen", "Dismissed", "Closed"] | None = None
    order: Literal["ascending", "descending"] | None = None
    alert: str | None = Field(default=None, max_length=128)
    rss: bool | None = None
    exclude: bool | None = None


class View(Input):
    id: Id | None = None
    name: str = Field(min_length=1, max_length=64)
    pinned: bool = False
    page: Literal["Overview", "Service Map", "Monitoring", "Statistics", "Queue", "History",
                  "Now Playing", "Activity Tasks", "Timeline", "Alerts"]
    service: Id | None = None
    services: list[Id] | None = Field(default=None, max_length=256)
    tab: Literal["Health", "Queue", "RSS Sync", "Tasks", "History", "Transfers", "Observed Torrents", "Playback",
                 "Library Scans", "Trickplay", "Indexers", "Queries", "Capacity", "Requests", "Timeouts"] | None = None
    metric: Literal["overlaps", "tasks", "transfers", "events", "alerts", "compare", "performance",
                    "configuration", "annotations"] | None = None
    period: Literal["15m", "1h", "6h", "12h", "24h", "7d", "14d", "30d", "today", "yesterday",
                    "night", "week", "fixed"] | None = None
    start: Id | None = None
    end: Id | None = None
    beforeStart: Id | None = None
    beforeEnd: Id | None = None
    filters: Filters | None = None
    incident: Id | None = None
    occurrence: Occurrence | None = None
    unavailable: bool | None = None  # Computed on each read. Never trust a browser's copy.


class Collection(Input):
    revision: int = Field(ge=0, lt=2**53)
    views: list[View] = Field(max_length=100)


class Stored(Collection):
    last_id: int = Field(ge=0, lt=2**53)
    occurrences: dict[str, Occurrence]


def write_selectors(c, key, data):
    """Omit new selectors from 0.9.2 settings. Save their encrypted extensions atomically."""
    extra = {}
    for name, entry in data.items():
        new = {}
        if entry.get("tab") == "Health":
            new["tab"] = entry.pop("tab")
        if entry.get("filters", {}).get("status") in {"Acknowledged", "Handled"}:
            new["status"] = entry["filters"].pop("status")
        if new:
            extra[name] = {"base": entry, **new}
    if extra or store.get(c, key):
        store.put(c, key, store.crypto().encrypt(json.dumps(extra).encode()).decode("ascii"))


def read_selectors(c, key, data):
    saved = store.get(c, key)
    if not saved:
        return
    extra = json.loads(store.crypto().decrypt(saved.encode()))
    # An edit in a rollback image supersedes the newer selector. Never
    # recreate a deleted view, or transfer filters to a different view.
    for name in data.keys() & extra.keys():
        item = extra[name]
        if data[name] == item["base"]:
            if item.get("tab") == "Health":
                data[name]["tab"] = "Health"
            if item.get("status") in {"Acknowledged", "Handled"}:
                data[name]["filters"]["status"] = item["status"]


def read(c):
    value = store.get(c, KEY, None)
    if value is None:
        return Stored(revision=0, views=[], last_id=0, occurrences={})
    try:
        raw = json.loads(store.crypto().decrypt(value))
        read_selectors(c, "view_selectors_093", {str(v["id"]): v for v in raw["views"]})
        return Stored.model_validate(raw)
    except (InvalidToken, OSError, TypeError, ValueError, KeyError, AttributeError):
        # Do not echo validation input or let a damaged setting be replaced
        # with an empty list, even if an old browser still holds revision 0.
        raise HTTPException(503, "Cannot read Saved Views. Verify the database and matching key.") from None


def occurrence(c, view):
    row = c.execute("""SELECT k.occurrence FROM incident_keys k JOIN monitored_incidents i ON i.id=k.incident
                       WHERE i.id=? AND (? IS NULL OR i.service=?)""",
                    (view.incident, view.service, view.service)).fetchone()
    return row[0] if row else None


def public(c, saved):
    result = saved.model_dump(include={"revision", "views"}, exclude_none=True)
    for view, item in zip(saved.views, result["views"]):
        if view.incident:
            # SQLite may reuse an incident number after pruning or service deletion.
            item["occurrence"] = saved.occurrences[str(view.id)]
            if occurrence(c, view) != item["occurrence"]:
                item["unavailable"] = True
    from . import access
    if access.restricted():
        allowed={s[0] for s in c.execute("SELECT id FROM services")}
        result["views"]=[v for view,v in zip(saved.views,result["views"]) if selection(view)<=allowed]
    return result


def selection(view):
    ids = set(view.services or [])
    if view.service:
        ids.add(view.service)
    return ids


def check(view, old, stamp):
    view.name = view.name.strip()
    if (not re.fullmatch(r"[\w .,()&+–-]{1,64}", view.name) or
            re.search(r"api.?key|password|token|secret|bearer |[a-z0-9_-]{32}|(?:\d+\.){3}\d+", view.name, re.I)):
        raise HTTPException(400, "Use a short label without links, credentials, titles or searches.")
    if ((view.page == "Monitoring" and not view.service) or
            (view.incident and view.page != "Alerts") or (view.tab and view.page != "Monitoring") or
            (view.metric and view.page != "Statistics") or
            (view.services and (view.page != "Timeline" or len(view.services) != len(set(view.services))))):
        raise HTTPException(400, "Check the page and service selection.")
    alert = view.filters and view.filters.alert
    if alert is not None and alert not in ALERTS and not re.fullmatch(r"Health · Check [a-f0-9]{12}", alert):
        raise HTTPException(400, "Choose a known alert type.")
    bounds = (view.start, view.end, view.beforeStart, view.beforeEnd)
    if view.period == "fixed":
        # A retained favorite can outlive the observation store. Keep it
        # renameable, reorderable and removable without widening its scope.
        if not old or old.period != "fixed" or bounds != (old.start, old.end, old.beforeStart, old.beforeEnd):
            analytics.validate(view.start, view.end, stamp)
            if view.beforeStart or view.beforeEnd:
                analytics.validate(view.beforeStart, view.beforeEnd, stamp)
    elif any(bounds):
        raise HTTPException(400, "Choose a fixed window to save exact dates.")


def save(c, body, stamp):
    saved = read(c)
    if body.revision != saved.revision:
        raise HTTPException(409, "Saved Views changed on another device. Close and reopen Saved Views.")
    # Saving an edited list after a scope reduction must neither return nor
    # delete shortcuts that are temporarily out of scope.
    visible={v["id"] for v in public(c,saved)["views"]}
    previous = {v.id: v for v in saved.views if v.id in visible}
    hidden = [v for v in saved.views if v.id not in visible]
    if len(hidden)+len(body.views)>100:
        raise HTTPException(409,"The account has reached the saved view limit.")
    last = saved.last_id
    labels, occurrences, views = set(), {}, []
    for item in body.views:
        # Retain the single guard in Stored.occurrences so older saved lists
        # can still be opened and edits never create a second source of truth.
        view = item.model_copy(update={"unavailable": None, "occurrence": None})
        old = previous.pop(view.id, None)
        if view.id is not None and not old:
            raise HTTPException(400, "Unknown or duplicate saved view.")
        check(view, old, stamp)
        if view.name.casefold() in labels:
            raise HTTPException(400, "Choose a different name for each saved view.")
        labels.add(view.name.casefold())
        notification_rules.check_services(c, selection(view) - (selection(old) if old else set()))
        if not old:
            last += 1
            view.id = last
        if view.incident:
            key = str(view.id)
            if old and old.incident == view.incident:
                # A stale shortcut remains renameable and removable. A
                # recycled number must never pick up the newer occurrence.
                if item.occurrence is not None and item.occurrence != saved.occurrences[key]:
                    raise HTTPException(409, "The original alert has changed. Reopen Saved Views.")
                occurrences[key] = saved.occurrences[key]
            if not old or old.incident != view.incident or old.service != view.service:
                token = occurrence(c, view)
                if not token or token != item.occurrence:
                    raise HTTPException(409, "This alert is no longer available.")
                occurrences[key] = token
        elif item.occurrence is not None:
            raise HTTPException(400, "Choose an alert for this occurrence.")
        views.append(view)
    for view in hidden:
        if view.name.casefold() in labels:
            raise HTTPException(409,"Choose a different name for this view.")
        if view.incident:
            occurrences[str(view.id)]=saved.occurrences[str(view.id)]
        views.append(view)
    if views == saved.views:
        return public(c, saved)
    result = Stored(revision=saved.revision + 1, views=views, last_id=last, occurrences=occurrences)
    # Both encrypted settings are committed in the same SQLite transaction.
    raw = result.model_dump(exclude_none=True)
    write_selectors(c, "view_selectors_093", {str(v["id"]): v for v in raw["views"]})
    store.put(c, KEY, store.crypto().encrypt(json.dumps(raw).encode()).decode("ascii"))
    return public(c, result)
