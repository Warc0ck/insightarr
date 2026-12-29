"""Guarded administrator switch and guarded execution for rehearsed RSS schedules."""
import sys
import json
import fcntl
import secrets
from contextlib import contextmanager, ExitStack
import httpx
from . import rss, store, rss_view, rss_health, users
from .store import db, put, crypto, now
from .sources import Invalid, validate_url, epoch


class Refused(Exception):
    pass


@contextmanager
def lock():
    with (store.ROOT / ".rss-control.lock").open("a") as handle:
        fcntl.flock(handle,fcntl.LOCK_EX)
        yield


def ensure(condition):
    if not condition:
        raise Refused()


def minimum_fallbacks(plan):
    # Largest gap on a recurring local day, plus a 15-minute safety margin.
    windows = rss.periods(plan["windows"])
    result = {}
    for sid,rule in plan["rules"].items():
        times = [hour*60+m for hour in range(24) for m in rule["minutes"]
                 if not rss.blocked(f"{hour:02}:{m:02}",windows)]
        result[sid] = max(b-a for a,b in zip(times,times[1:]+[times[0]+1440]))+15
    return result


def client(s):
    validate_url(s["url"])
    return httpx.Client(base_url=s["url"].rstrip("/")+"/api/v3/",
                        headers={"X-Api-Key":crypto().decrypt(s["token"]).decode()},
                        timeout=3,follow_redirects=False,trust_env=False)


def fetch(api, path):
    return api.get(path).raise_for_status().json()


class Busy(Refused):
    pass


def check_idle(api, target=False):
    try:
        return idle_task(api, target)
    except Refused:
        raise Busy() from None


def idle_task(api, target):
    for item in fetch(api,"command"):
        if (item.get("name") or (item.get("body") or {}).get("name"))=="RssSync":
            ensure(item.get("status") in ("completed","failed","aborted","cancelled","orphaned"))
    task=next(t for t in fetch(api,"system/task") if t["taskName"]=="RssSync")
    end = epoch(task.get("lastExecution")) or 0
    ensure((epoch(task.get("lastStartTime")) or 0)<=end)
    ensure(now()-end >= (300 if target else 60))
    ensure((epoch(task.get("nextExecution")) or 0)>now()+30)
    return task


def write_interval(api, expected, updated):
    config=fetch(api,"config/indexer")
    if config["rssSyncInterval"]==updated:
        return
    ensure(config["rssSyncInterval"]==expected)
    config["rssSyncInterval"]=updated
    api.put("config/indexer/"+str(int(config["id"])),json=config).raise_for_status()
    ensure(fetch(api,"config/indexer")==config)


def clients(stack, plan, *, restoring=False):
    with db() as c:
        rows=[dict(c.execute("SELECT * FROM services WHERE id=?",(int(sid),)).fetchone())
              for sid in plan["rules"]]
    result={}
    for s in rows:
        sid=str(s["id"])
        rule=plan["rules"][sid]
        ensure(s["enabled"] and s["revision"]==rule["revision"] and s["kind"]==rule["kind"])
        try:
            result[sid]=stack.enter_context(client(s))
        except Invalid:
            # DNS can disappear with a stopped service. Only a suspended restore
            # may proceed for other instances. Keep this entry unverified.
            if not restoring or plan["mode"] != "Recovery":
                raise
            result[sid]=None
    return result


def record(plan):
    with db() as c:
        put(c,"rss_plan",json.dumps(plan))


def restore(plan, apis, *, monitoring=False):
    from .recovery import check_identity
    # The durable recovery state suppresses all dispatch even after a crash.
    plan["mode"]="Recovery"
    plan.setdefault("pausedAt", now())
    plan["restored"]=[]
    record(plan)
    ensure(set(apis)==set(plan["original"])==set(plan["rules"]))
    with db() as c:
        duplicates = rss.duplicate_targets(rss.sources(c), plan["rules"])
    for sid,api in apis.items():
        # Never write conflicting originals to one endpoint. Independent
        # read-back below can still confirm a manually restored value.
        if api is None or int(sid) in duplicates:
            continue
        try:
            check_identity(int(sid), api)
            expected = plan["fallback"][sid]
            if "pending_fallback" in plan:
                live = fetch(api,"config/indexer")["rssSyncInterval"]
                if live == plan["pending_fallback"][sid]:
                    expected = live
            write_interval(api,expected,plan["original"][sid])
        except Exception:
            # A lost PUT response is not a reason to repeat the write.
            # Verify independently below and continue restoring the other services.
            continue
    for sid,api in apis.items():
        if api is None:
            continue
        try:
            check_identity(int(sid), api)
            if fetch(api,"config/indexer")["rssSyncInterval"] == plan["original"][sid]:
                plan["restored"].append(sid)
        except Exception:
            continue
        record(plan)
    ensure(set(plan["restored"]) == set(plan["original"]))
    for key in ("pending_fallback","previous","activated","fallback","original","restored"):
        plan.pop(key,None)
    plan.update(mode="Off" if monitoring else "Dry Run",since=now(),version=secrets.token_hex(8))
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        if monitoring:
            from .modes import apply_mode
            apply_mode(c, "monitoring")
        rss.store_plan(c,plan,plan["since"],"Restore native timers")
        put(c,"rss_cursor",str(plan["since"]//60*60))


def switch(action, version, expected=None):
    from .recovery import check_identity
    with lock(), ExitStack() as stack:
        with db() as c:
            ensure(store.get(c,"operating_mode")=="scheduling")
            plan=rss.read(c)
            ensure(plan.get("version")==version)
        if action=="restore":
            ensure(plan["mode"] in ("Recovery","Managed"))
            plan["mode"]="Recovery"
            plan.setdefault("pausedAt", now())
            with db() as c:
                c.execute("BEGIN IMMEDIATE")
                users.recheck(c, "scheduling")
                ensure(rss.read(c).get("version")==version)
                put(c,"rss_plan",json.dumps(plan))
            restore(plan,clients(stack,plan,restoring=True))
            return
        ensure(action=="activate" and plan["mode"]=="Dry Run")
        with db() as c:
            ensure(not rss.control_errors(plan, rss.sources(c)))
        fallback=minimum_fallbacks(plan)
        ensure(set(expected)==set(fallback) and all(type(v) is int for v in expected.values()))
        ensure(all(rss_view.interval_reason(expected[k],fallback[k]) is None for k in fallback))
        apis=clients(stack,plan)
        for sid,api in apis.items():
            check_identity(int(sid), api)
            ensure(fetch(api,"config/indexer")["rssSyncInterval"]==expected[sid])
            check_idle(api)
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            users.recheck(c, "scheduling")
            stamp=now()
            ensure(rss.read(c)==plan and rss.audit(c,stamp)["ok"])
            ensure(not rss.control_errors(plan, rss.sources(c)))
            ensure(stamp-plan["since"]>=rss_view.MINIMUM)
            ensure(rss_view.window_reason(c,plan,stamp) is None)
            plan.update(mode="Recovery",fallback=fallback,original=expected)
            put(c,"rss_plan",json.dumps(plan))
        try:
            for sid,api in apis.items():
                check_identity(int(sid), api)
                write_interval(api,expected[sid],fallback[sid])
            with db() as c:
                c.execute("BEGIN IMMEDIATE")
                end = now()
                ensure(0 <= end-stamp < 45 and rss.read(c)==plan)
                services = rss.sources(c)
                ensure(not rss.control_errors(plan, services))
                ensure(all(rss.ready(services.get(int(key)), rule, end)
                           for key, rule in plan["rules"].items()))
                plan.update(mode="Managed",activated=end)
                rss.store_plan(c,plan,plan["activated"],"Activate")
        except Exception:
            restore(plan,apis)
            raise


def dispatch(version,sid,due):
    """The unique decision row must already be committed. Never retry a POST."""
    from .recovery import check_identity
    outcome = "Blocked"
    blocker = command = None
    reason = "Service configuration changed or unavailable"
    claimed = False
    try:
        with lock(), ExitStack() as stack:
            with db() as c:
                plan = rss.read(c)
                ensure(store.get(c,"operating_mode")=="scheduling")
                ensure(plan.get("version")==version and plan.get("mode")=="Managed")
                ensure(c.execute("""UPDATE rss_slots SET outcome='Sending' WHERE
                       service=? AND due=? AND plan=? AND outcome='Pending'""",(sid,due,version)).rowcount==1)
            claimed = True
            with db() as c:
                reason = "Check time zone, unique endpoints and instance identities"
                ensure(not rss.control_errors(plan, rss.sources(c)))
            apis = clients(stack,plan)
            for key,api in apis.items():
                blocker = int(key)
                reason = "Service identity could not be verified"
                check_identity(blocker, api)
                reason = "Backup timer check unavailable"
                interval = fetch(api,"config/indexer")["rssSyncInterval"]
                reason = "Backup timer changed"
                ensure(interval==plan["fallback"][key])
                reason = "RSS task busy, due soon or unavailable"
                check_idle(api,key==str(sid))
            blocker = None
            reason = "Scheduled slot or dispatch window changed"
            ensure(list(rss.slots(plan,due-1,due))==[(sid,due,False)])
            # Record the attempt before the only POST. A crash here leaves a
            # Sending decision, never a new Pending claim.
            with db() as c:
                c.execute("BEGIN IMMEDIATE")
                stamp = now()
                ensure(0<=stamp-due<=rss.GRACE)
                ensure(store.get(c,"operating_mode")=="scheduling" and rss.read(c)==plan)
                services = rss.sources(c)
                reason = "Check time zone, unique endpoints and instance identities"
                ensure(not rss.control_errors(plan, services))
                reason = "Stale or unavailable input at dispatch"
                for key, rule in plan["rules"].items():
                    blocker = int(key)
                    ensure(rss.ready(services.get(blocker), rule, stamp))
                blocker = None
                reason = "Scheduled slot or dispatch window changed"
                c.execute("""INSERT INTO rss_execution(service,due,dispatched,service_revision)
                             VALUES(?,?,?,?) ON CONFLICT(service,due) DO UPDATE SET
                             dispatched=excluded.dispatched,service_revision=excluded.service_revision""",
                          (sid,due,stamp,plan["rules"][str(sid)]["revision"]))
            ensure(0<=now()-due<=rss.GRACE)
            outcome = "Unconfirmed"
            reason = "No reliable command acknowledgement"
            response = apis[str(sid)].post("command",json={"name":"RssSync"})
            response.raise_for_status()
            value = response.json().get("id")
            ensure(type(value) is int and 0 < value < 2**63)
            command = value
            outcome = "Submitted"
            reason = ""
    except Exception:
        if not claimed:
            return
    with db() as c:
        if c.execute("""UPDATE rss_slots SET outcome=? WHERE service=? AND due=? AND plan=?
                        AND outcome IN ('Pending','Sending')""",(outcome,sid,due,version)).rowcount:
            state = {"Submitted":"Accepted","Unconfirmed":"Unconfirmed"}.get(outcome)
            c.execute("""INSERT INTO rss_execution(service,due,command,state,observed,reason,blocker)
                         VALUES(?,?,?,?,?,?,?) ON CONFLICT(service,due) DO UPDATE SET
                         command=excluded.command,state=excluded.state,observed=excluded.observed,
                         reason=excluded.reason,blocker=excluded.blocker""",
                      (sid,due,command,state,now(),reason,blocker))


def reconcile(service):
    """Collect optional command evidence without reissuing a command or holding a DB lock."""
    from .recovery import check_identity
    try:
        stamp = now()
        with db() as c:
            if not rss_health.needs_commands(c,service,stamp):
                return
        with client(service) as api:
            check_identity(service["id"], api)
            commands = fetch(api,"command")
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            rss_health.observe(c,service,commands,now())
    except Exception:
        # Optional evidence never changes collector health or the original outcome.
        return


if __name__=="__main__":
    try:
        if len(sys.argv)==4 and sys.argv[1]=="activate":
            switch("activate",sys.argv[2],json.loads(sys.argv[3]))
        elif len(sys.argv)==3 and sys.argv[1]=="restore":
            switch("restore",sys.argv[2])
        else:
            raise Refused()
    except Exception:
        with db() as conn:
            print("Switch refused or incomplete. Check intervals and mode:",rss.read(conn).get("mode","Off"))
        raise SystemExit(1) from None
    with db() as conn:
        print("RSS mode:",rss.read(conn)["mode"])
