"""Administrator operations for the currently approved schedule."""
import datetime as dt
import json
from contextlib import ExitStack
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from . import rss, rss_control as ctl, rss_view, users
from .store import db, get, now, put
from .sources import epoch


class Request(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action: Literal["test", "apply", "previous", "restore", "pause", "activate"]
    version: str = Field(max_length=32)
    draft: rss.Settings | None = None
    original: dict[str, int] | None = None


class Invalid(ValueError):
    """Only these messages are safe to return to the browser."""


def require(ok, message):
    if not ok:
        raise Invalid(message)


def candidate(c, current, request, stamp):
    require(current.get("mode") == "Managed", "Managed mode required. Reload the schedule.")
    if request.action in ("previous", "restore"):
        rules = current.get("previous")
        require(rules, "No previous approved schedule.")
        draft = rss.Settings(
            version=request.version, windows=current["windows"], enabled=True,
            rules=[dict(service=int(k), minutes=",".join(map(str, r["minutes"])))
                   for k, r in rules.items()])
    else:
        draft = request.draft
        require(draft and draft.enabled and draft.version == request.version, "Reload the schedule.")
    require(draft.windows == current["windows"], "Pause and rehearse a change to daily blackouts.")
    try:
        updated = rss.build(c, draft, stamp)
    except ValueError as exc:
        raise Invalid(str(exc)) from None
    old, new = current["rules"], updated["rules"]
    require(set(old) == set(new), "Pause and rehearse changes to the service list.")
    require(current["tz"] == updated["tz"], "Time zone changed. Start a new rehearsal.")
    require(new != old, "No changes to apply.")
    for key, rule in new.items():
        require(all(rule[v] == old[key][v] for v in ("revision", "kind")),
                "A service changed. Reload the schedule.")
        if request.action in ("previous", "restore"):
            require(rule == rules[key], "Previous schedule no longer matches.")
        else:
            require(set(rule["minutes"]) <= set(old[key]["minutes"]),
                    "Only existing minutes can be removed live. Pause and rehearse new minutes.")
    fallback = ctl.minimum_fallbacks(updated)
    for k, v in fallback.items():
        issue = rss_view.interval_reason(current["original"][k], v)
        if issue:
            raise Invalid(f'{new[k]["kind"]} · {issue}')
    updated.update(mode="Managed", previous=old, original=current["original"], fallback=fallback)
    return updated


def project(c, draft, stamp):
    """Project wall-clock slots only. Never run the live guard or open a service client."""
    current = rss.read(c)
    if current.get("mode") == "Managed":
        require(get(c, "operating_mode") == "scheduling" and draft.version == current["version"],
                "Schedule changed or locked. Reload before editing.")
        request = Request(action="test", version=draft.version, draft=draft)
        plan = candidate(c, current, request, stamp)
    else:
        plan = rss.rehearsal(c, draft, stamp)
    services = rss.sources(c)
    fallback = ctl.minimum_fallbacks(plan)
    rows = {int(key): dict(service=int(key), name=services[int(key)]["name"],
                           minutes=rule["minutes"], fallback=fallback[key], skipped=[], next=None)
            for key, rule in plan["rules"].items()}
    upcoming = []
    # A switched-off draft may contain rules. Show their hypothetical times explicitly.
    simulation = dict(plan, mode="Dry Run")
    for sid, due, excluded in rss.slots(simulation, stamp, stamp + 86400):
        row = rows[sid]
        if excluded:
            row["skipped"].append(due)
        elif row["next"] is None:
            row["next"] = due
        if len(upcoming) < 8:
            upcoming.append(dict(service=sid, name=row["name"], due=due, excluded=excluded))
    return dict(mode=plan["mode"], tz=plan["tz"], planTz=plan["tz"], rows=list(rows.values()),
                upcoming=upcoming, warnings=rss_view.warnings(plan,services,stamp,fallback))


def metrics(new):
    times = sorted(m for r in new["rules"].values() for m in r["minutes"])
    windows = rss.periods(new["windows"])
    return dict(spacing=min(b-a for a,b in zip(times,times[1:]+[times[0]+60])),
                hourly=len(times),
                daily=sum(not rss.blocked(f"{h:02}:{m:02}",windows)
                          for h in range(24) for m in times),
                skipped=sum(rss.blocked(f"{h:02}:{m:02}",windows)
                            for h in range(24) for m in times))


def preview(old, new):
    return dict(**metrics(new), current=metrics(old),
                rows=[dict(service=int(k), minutes=r["minutes"], current=old["rules"][k]["minutes"],
                           before=old["fallback"][k], after=new["fallback"][k])
                      for k,r in new["rules"].items()])


def guard(c, current, updated, stamp):
    services = rss.sources(c)
    require(not rss.control_errors(current, services), "Check the time zone, instance identities and endpoints.")
    require(all(rss.ready(services.get(int(k)), r, stamp) for k,r in current["rules"].items()),
            "Wait for fresh successful checks from every service.")
    require(int(get(c,"rss_cursor","0")) == stamp//60*60, "Wait for the scheduler tick.")
    local = dt.datetime.fromtimestamp(stamp, rss.ZoneInfo(current["tz"]))
    require(not rss.blocked(local.strftime("%H:%M"),rss.periods(current["windows"])),
            "Wait until the blackout ends.")
    for plan in (current, updated):
        require(not list(rss.slots(plan, stamp-60, stamp+90)), "Wait for a safe gap between RSS slots.")
    require(not c.execute("SELECT 1 FROM rss_slots WHERE outcome IN ('Pending','Sending')").fetchone(),
            "Wait for the pending command.")


def change(request):
    with ctl.lock(), ExitStack() as stack:
        with db() as c:
            require(get(c,"operating_mode")=="scheduling", "Scheduling is disabled.")
            current = rss.read(c)
            require(current.get("version") == request.version, "Schedule changed. Reload before editing.")
            updated = candidate(c, current, request, now())
            services = rss.sources(c)
            require(not rss.control_errors(current, services), "Check the time zone, instance identities and endpoints.")
            require(all(rss.ready(services.get(int(k)), r, now()) for k,r in current["rules"].items()),
                    "Wait for fresh successful checks from every service.")
        from .recovery import check_identity
        apis = ctl.clients(stack,current)
        for k,api in apis.items():
            check_identity(int(k),api)
            require(ctl.fetch(api,"config/indexer")["rssSyncInterval"] == current["fallback"][k],
                    "A native timer changed outside Insightarr.")
        if request.action in ("test","previous"):
            return dict(preview(current, updated), warnings=rss_view.warnings(
                updated, services, now(), updated["fallback"]))
        for k,api in apis.items():
            task = ctl.check_idle(api)
            if updated["fallback"][k] < current["fallback"][k]:
                last = epoch(task.get("lastExecution")) or 0
                require(last + updated["fallback"][k]*60 > now()+90,
                        "Wait for the next successful run before shortening its backup timer.")
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            users.recheck(c, "scheduling")
            stamp = now()
            ctl.ensure(rss.read(c) == current)
            guard(c,current,updated,stamp)
            # If interrupted mid-write, recovery accepts either known backup value.
            staged = dict(current,mode="Recovery",pausedAt=stamp,pending_fallback=updated["fallback"])
            put(c,"rss_plan",json.dumps(staged))
        try:
            for k,api in apis.items():
                if updated["fallback"][k] != current["fallback"][k]:
                    check_identity(int(k),api)
                    ctl.write_interval(api,current["fallback"][k],updated["fallback"][k])
            for k,api in apis.items():
                check_identity(int(k),api)
                ctl.ensure(ctl.fetch(api,"config/indexer")["rssSyncInterval"] == updated["fallback"][k])
            with db() as c:
                c.execute("BEGIN IMMEDIATE")
                end = now()
                ctl.ensure(rss.read(c) == staged and 0 <= end-stamp < 45)
                services = rss.sources(c)
                ctl.ensure(not rss.control_errors(updated, services))
                ctl.ensure(all(rss.ready(services.get(int(k)),r,end) for k,r in current["rules"].items()))
                if not rss.history(c):
                    rss.store_plan(c,current,current.get("activated",current["since"]),"Previous schedule")
                updated.update(since=end,activated=end)
                rss.store_plan(c,updated,end,"Restore previous" if request.action=="restore" else "Apply changes")
        except Exception:
            failed = False
            for k,api in apis.items():
                try:
                    check_identity(int(k),api)
                    ctl.write_interval(api,updated["fallback"][k],current["fallback"][k])
                except Exception:
                    failed = True
            if failed:
                raise Invalid("Recovery required. Check the services and restore native timers.") from None
            ctl.record(current)
            raise Invalid("Change failed. Previous schedule and native timers verified.") from None


def execute(request):
    if request.action == "pause":
        ctl.switch("restore",request.version)
    elif request.action == "activate":
        require(request.original, "Verify original intervals before activation.")
        ctl.switch("activate",request.version,request.original)
    else:
        result = change(request)
        if result is not None:
            return result
    with db() as c:
        c.execute("BEGIN")
        return rss.report(c, now())
