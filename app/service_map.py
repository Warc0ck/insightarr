"""Directed dependencies between configured instances. No upstream calls."""
from collections import defaultdict
import hashlib
import json
import secrets
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from . import capabilities, prowlarr


class Change(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    source: int = Field(gt=0, lt=2**53)
    target: int = Field(gt=0, lt=2**53)
    mode: Literal["Required", "Optional", "Excluded", "Automatic"]


def revision(c):
    # Background polls should not invalidate the editor. A new random revision
    # distinguishes successive corrections committed within the same second.
    services = c.execute("SELECT id,name,enabled,revision FROM services ORDER BY id")
    links = c.execute("SELECT source,target,revision FROM service_links ORDER BY source,target")
    snapshot = [[tuple(row) for row in rows] for rows in (services, links)]
    return hashlib.sha256(json.dumps(snapshot).encode()).hexdigest()


def save(c, change, stamp):
    c.execute("BEGIN IMMEDIATE")
    from . import users
    users.recheck(c)
    if change.revision != revision(c):
        raise ValueError("The map or service settings changed. Reopen the editor and review the current map.")
    pair = change.source, change.target
    if c.execute("SELECT count(*) FROM services WHERE id IN (?,?)", pair).fetchone()[0] != 2:
        raise LookupError("Select two different configured services.")
    c.execute("""INSERT INTO service_links(source,target,mode,updated,revision)
                 VALUES(?,?,?,?,?) ON CONFLICT(source,target) DO UPDATE SET
                 mode=excluded.mode,updated=excluded.updated,revision=excluded.revision
                 WHERE mode!=excluded.mode""", (*pair, change.mode, stamp, secrets.token_hex(16)))


def status(service, snapshot, active, stamp):
    checked = service["checked"]
    if not service["enabled"]:
        return "Unknown", "Disabled"
    if checked is None or not 0 <= stamp - checked < 90:
        return "Unknown", "No current collection"
    if service["error"] == capabilities.PARTIAL:
        return "Degraded", "Partial collection"
    if service["error"]:
        return "Failed", "Collection failed"
    if service["kind"] == "Byparr" and not any(
            row["id"] == "timeouts" and row["status"] == capabilities.SUPPORTED
            for row in snapshot.get("capabilities", {}).get("features", [])):
        return "Degraded", "HTTP 408 counter unavailable"
    if service["id"] in active:
        return "Degraded", "Open alert"
    if any(item.get("state") == "Blocked" and (item.get("blockedUntil") or 0) > stamp
           for item in snapshot.get("prowlarr", {}).get("indexers", [])):
        return "Degraded", "Indexer blocked"
    return "Healthy", "Current collection"


def observations(c, services, snapshots, stamp):
    observed, uncertain = {}, []
    # Historical query provenance was resolved at ingestion. Never rematch an
    # unknown or removed origin by guessing from the current list of services.
    for row in c.execute("""SELECT service,source,origin,max(at) AS last FROM prowlarr_queries
                           WHERE at BETWEEN ? AND ? GROUP BY service,source,origin
                           ORDER BY service,source,origin""", (stamp - 90*86400, stamp)):
        target, family, source, at = row
        if family not in prowlarr.ORIGINS:
            continue
        if source in services and services[source]["kind"] == family:
            observed[source, target] = ("Prowlarr query origin", at)
        elif source is None:
            candidates = [i for i, s in services.items() if s["kind"] == family]
            uncertain.append(dict(service=target, direction="Incoming", candidates=candidates,
                                  evidence=f"{family} query without a unique instance", at=at))

    clients = defaultdict(set)
    for sid, service in services.items():
        if service["kind"] != "qBittorrent" or not service["enabled"]:
            continue
        # An older list from a failed client can make a match ambiguous. It
        # cannot establish a fresh match or give a prior transfer a new date.
        for ref in snapshots[sid].get("torrents", {}):
            if ref:
                clients[ref].add(sid)
    for sid, service in services.items():
        if service["kind"] not in prowlarr.ORIGINS or not service["enabled"]:
            continue
        seen = set()
        for item in snapshots[sid].get("queue", []):
            matches = tuple(sorted(clients.get(item.get("ref"), ())))
            if not matches or matches in seen:
                continue
            seen.add(matches)
            dates = [s["checked"] if s["error"] in (None, capabilities.PARTIAL) else s["success"]
                     for s in (services[i] for i in (sid, *matches))]
            if None in dates:
                continue
            if len(matches) == 1:
                observed[sid, matches[0]] = ("Queue and transfer ID match", min(dates))
            else:
                uncertain.append(dict(service=sid, direction="Outgoing", candidates=list(matches),
                                      evidence="Transfer found on multiple clients", at=min(dates)))
    return observed, uncertain


def report(c, stamp):
    services = {s["id"]: s for s in c.execute(
        "SELECT id,kind,checked,success,enabled,error,snapshot FROM services ORDER BY id")}
    snapshots = {sid: json.loads(s["snapshot"]) for sid, s in services.items()}
    active, acknowledged = set(), set()
    from . import journey_actions
    groups = defaultdict(list)
    for _, _, control in journey_actions.controls(c):
        groups[control["incident"]].append(control)
    for iid, sid, code, ack, dismissed in c.execute("""SELECT i.id,i.service,i.code,a.acknowledged,d.dismissed
        FROM incidents i LEFT JOIN alert_actions a ON a.incident=i.id
        LEFT JOIN incident_dismissals d ON d.incident=i.id WHERE i.closed IS NULL"""):
        if code=="Stalled download" and (ack is not None or dismissed is not None or
                (iid in groups and not journey_actions.needs_attention(groups[iid]))):
            if dismissed is None and ack is not None:
                acknowledged.add(sid)
        else:
            active.add(sid)
    nodes = {}
    for sid, s in services.items():
        state, reason = status(s, snapshots[sid], active, stamp)
        nodes[sid] = dict(id=sid, state=state, checked=s["checked"], reason=reason,
                          acknowledged=state=="Healthy" and sid in acknowledged)
    from . import access, users
    matches=access.matched_transfers(c)
    if matches is not None:
        for sid,s in services.items():
            if s["kind"]=="qBittorrent":
                snapshots[sid]["torrents"]=matches.get(sid,{})
    if access.restricted() and "activity" not in users.current()["permissions"]:
        observed,uncertain={},[]
    else:
        observed, uncertain = observations(c, services, snapshots, stamp)
    settings = {(r[0], r[1]): (r[2], r[3]) for r in c.execute(
        "SELECT source,target,mode,updated FROM service_links")}
    links = []
    for source, target in sorted(observed.keys() | settings.keys()):
        mode, updated = settings.get((source, target), ("Automatic", None))
        evidence, at = observed.get((source, target), (None, None))
        states = {nodes[source]["state"], nodes[target]["state"]}
        stale = bool(mode == "Excluded" or states & {"Unknown", "Failed"}
                     or (at is not None and not 0 <= stamp - at < 86400))
        # Path status describes observed endpoint health, never inferred cause.
        if mode == "Excluded" or "Unknown" in states or (mode=="Automatic" and at is None):
            state = "Unknown"
        elif "Failed" in states:
            state = "Failed"
        elif stale and mode == "Automatic":
            state = "Unknown"
        else:
            state = "Degraded" if "Degraded" in states else "Healthy"
        links.append(dict(source=source, target=target, mode=mode, updated=updated,
                          observed=at, evidence=evidence, state=state, stale=stale))
    suggestions = []
    for source, manager in services.items():
        for target, dependency in services.items():
            if (source,target) in settings or (source,target) in observed:
                continue
            if manager["kind"] in prowlarr.ORIGINS and dependency["kind"] in ("qBittorrent","Prowlarr"):
                mode = "Required"
            elif manager["kind"]=="Prowlarr" and dependency["kind"]=="Byparr":
                mode = "Optional"
            else:
                continue
            suggestions.append(dict(source=source,target=target,mode=mode))
    return dict(revision=revision(c), at=stamp, nodes=list(nodes.values()), links=links, suggestions=suggestions,
                uncertain=uncertain)
