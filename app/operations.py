"""Small, bounded operational journal. Never accept arbitrary log or exception text."""
import asyncio
import shutil
from . import store

# Shared by the status warning and event projection.
EVIDENCE = """CASE WHEN r.outcome='Submitted' AND (e.state IS NULL OR
             (e.state IN ('Accepted','Running') AND coalesce(e.observed,r.due)<?))
             THEN 'Unconfirmed' ELSE e.state END"""

KINDS = {
    "startup": ("Info", "System", "Insightarr started"),
    "offline": ("Error", "Collector", "Service collection interrupted"),
    "comparison_failed": ("Warning", "Collector", "Anomaly comparison interrupted"),
    "comparison_ok": ("Info", "Collector", "Anomaly comparison resumed"),
    "online": ("Info", "Collector", "Service collection resumed"),
    "collector": ("Error", "Collector", "Collector heartbeat overdue"),
    "collector_ok": ("Info", "Collector", "Collector heartbeat resumed"),
    "scheduler": ("Error", "Scheduler", "Scheduler heartbeat overdue"),
    "scheduler_ok": ("Info", "Scheduler", "Scheduler heartbeat resumed"),
    "schedule": ("Info", "Scheduler", "Schedule changed"),
    "recovery": ("Warning", "Scheduler", "Recovery active · dispatch suspended"),
    "recovery_ok": ("Info", "Scheduler", "Recovery ended"),
    "key": ("Info", "Scheduler", "Replacement credential verified and saved"),
    "retry_due": ("Warning", "Notifications", "Delivery failed · retry pending"),
    "retry": ("Info", "Notifications", "Delivery retry started"),
    "failed": ("Error", "Notifications", "Delivery failed after five attempts"),
    "delivered": ("Info", "Notifications", "Delivery accepted"),
    "superseded": ("Info", "Notifications", "Pending alert superseded by recovery"),
    "cleanup": ("Info", "Maintenance", "Retention cleanup completed"),
    "maintenance_failed": ("Error", "Maintenance", "Maintenance failed"),
    "maintenance_failed_ok": ("Info", "Maintenance", "Maintenance resumed"),
    "backup": ("Info", "Backup", "Snapshot verified"),
    "backup_failed": ("Error", "Backup", "Snapshot failed"),
    "integrity": ("Info", "Maintenance", "Integrity and credential checks passed"),
    "integrity_failed": ("Error", "Maintenance", "Integrity or credential check failed"),
}
ACTIONS = {"Save", "Activate", "Previous schedule", "Apply changes", "Restore previous", "Restore native timers"}
started = store.now()


def record(c, code, service=None, incident=None, *, stamp=None, destination=None, detail=None):
    severity, component, message = KINDS[code]
    if detail in ACTIONS:
        message += " · " + detail
    if destination is not None:
        message += f" · Destination #{int(destination)}"
    row = c.execute("""INSERT INTO main.operations(at,severity,component,service,incident,message)
                       VALUES(?,?,?,?,?,?)""", (stamp or store.now(), severity, component, service, incident, message))
    return f"op-{row.lastrowid}"


def outcome(code, ok):
    with store.db() as c:
        stamp = store.now()
        record(c, code if ok else code+"_failed", stamp=stamp)
        store.put(c, code+"_at", str(stamp))
        store.put(c, code+"_ok", str(int(ok)))


def transition(code, active):
    key = "watch_" + code
    with store.db() as c:
        if bool(store.get(c, key)) != active:
            record(c, code if active else code+"_ok")
            store.put(c, key, "1" if active else "")


async def watchdog():
    from . import collector, rss, logfiles
    while True:
        try:
            stamp = store.now()
            for code, beat in (("collector", collector.heartbeat), ("scheduler", rss.heartbeat)):
                transition(code, stamp - (beat or started) >= 90)
            with store.db() as c:
                recovering = rss.read(c).get("mode") == "Recovery"
            transition("recovery", recovering)
            await asyncio.to_thread(logfiles.flush)
        except Exception:
            # Dashboard reads remain independent of watchdog availability.
            import logging
            logging.getLogger("uvicorn.error").error("Operational checks unavailable")
        await asyncio.sleep(5)


def status(c, stamp):
    from . import capabilities, collector, rss, VERSION
    plan = rss.read(c)
    mode = plan.get("mode", "Off")
    warnings = []

    def warn(component, message, service=None, ref=None):
        warnings.append(dict(component=component, message=message, service=service, ref=ref))

    for item in c.execute("SELECT id,name,checked,success,error FROM services WHERE enabled=1"):
        partial = item["error"] == capabilities.PARTIAL
        observed = item["checked"] if partial else item["success"]
        if (item["error"] and not partial) or observed is None or not 0 <= stamp - observed < 90:
            warn("Collector", item["name"] + " · No fresh observation", item["id"])
        elif partial:
            warn("Collector", item["name"] + " · Partial collection", item["id"])
    for item in c.execute("""SELECT id,name FROM services JOIN settings ON k='anomaly_error_'||id
                             WHERE v='1' AND enabled=1"""):
        warn("Collector", item["name"] + " · Anomaly comparison interrupted", item["id"])
    for component, beat in (("Collector",collector.heartbeat),("Scheduler",rss.heartbeat)):
        if stamp - (beat or started) >= 90:
            warn(component, component+" heartbeat overdue")
    if mode == "Recovery":
        warn("Scheduler", "Recovery active · dispatch suspended")
    if mode != "Off" and plan.get("rules"):
        for issue in rss.control_errors(plan, rss.sources(c)):
            warn("Scheduler", issue)
    pending, failed, retries = c.execute("""SELECT count(*) FILTER(WHERE attempts<5),
        count(*) FILTER(WHERE attempts>=5),count(*) FILTER(WHERE attempts BETWEEN 1 AND 4)
        FROM outbox WHERE sent IS NULL AND cancelled IS NULL""").fetchone()
    if failed or retries:
        warn("Notifications", f"{failed} failed · {retries} awaiting retry")
    if store.get(c,"integrity_ok") == "0":
        warn("Maintenance","Integrity check failed")
    if store.get(c,"backup_ok") == "0":
        warn("Backup","Last backup failed")
    if store.get(c,"watch_maintenance_failed"):
        warn("Maintenance","Maintenance failed")
    from .rss_health import UNCERTAIN_AFTER
    decision = c.execute(f"""SELECT r.service,r.due FROM rss_slots r LEFT JOIN rss_execution e USING(service,due)
               WHERE r.due>=? AND (r.outcome IN ('Blocked','Unavailable','Missed','Unconfirmed')
               OR ({EVIDENCE}) IN ('Failed','Unconfirmed'))
               ORDER BY r.due DESC LIMIT 1""",(stamp-86400,stamp-UNCERTAIN_AFTER)).fetchone()
    if decision:
        warn("Scheduler","Review the latest interrupted or uncertain decision",decision[0],
             f"rss-{decision[0]}-{decision[1]}")
    def when(key):
        return int(store.get(c,key,"0")) or None
    return dict(version=VERSION,uptime=max(0,stamp-started),
                dbBytes=c.execute("PRAGMA page_count").fetchone()[0]*c.execute("PRAGMA page_size").fetchone()[0],
                freeBytes=shutil.disk_usage(store.ROOT).free, integrityAt=when("integrity_at"),
                integrityOk=store.get(c,"integrity_ok")=="1" if when("integrity_at") else None,
                maintenanceAt=when("cleanup"), backupAt=when("backup_at") or when("backup"),
                backupOk=store.get(c,"backup_ok")=="1" if when("backup_at") else None,
                collectorAge=stamp-collector.heartbeat if collector.heartbeat else None,
                schedulerAge=stamp-rss.heartbeat if rss.heartbeat else None,
                mode=mode,pending=pending,failed=failed,warnings=warnings)


def events(c, stamp, hours=24, service=None, component=None, severity=None,
           ref=None, sort="at", desc=True, offset=0):
    # Project decisions directly. The stable key survives updates and restarts.
    from .rss_health import UNCERTAIN_AFTER
    source = f"""WITH decisions AS (
       SELECT r.*,e.reason,e.blocker,{EVIDENCE} AS evidence
       FROM rss_slots r LEFT JOIN rss_execution e USING(service,due) WHERE r.seen>=?
    ), journal AS (
       SELECT at,severity,component,service,'op-'||id AS ref,message,incident,
            NULL AS due,NULL AS decision,NULL AS reason, id AS seq FROM operations WHERE at>=?
       UNION ALL
       SELECT r.seen, CASE WHEN evidence='Failed' THEN 'Error' WHEN evidence='Unconfirmed' THEN 'Warning'
          WHEN r.outcome IN ('Blackout','Submitted','Would run') THEN 'Info' ELSE 'Warning' END,
          'Scheduler',r.service,'rss-'||r.service||'-'||r.due,
          'RSS decision · '||r.outcome||coalesce(' · '||evidence,''),NULL,r.due,r.outcome,
          coalesce(r.reason,'')||coalesce(' · Blocking instance #'||r.blocker,''),0
       FROM decisions r
    ), filtered AS (
       SELECT j.*,s.name FROM journal j LEFT JOIN services s ON s.id=j.service WHERE 1=1"""
    since = stamp-hours*3600
    params = [stamp-UNCERTAIN_AFTER,since,since]
    for key, value in (("service",service),("component",component),("severity",severity),("ref",ref)):
        if value is not None:
            source += f" AND j.{key}=?"
            params.append(value)
    source += ") "
    order = {"at":"at","severity":"CASE severity WHEN 'Error' THEN 3 WHEN 'Warning' THEN 2 ELSE 1 END",
             "component":"component","name":"name COLLATE NOCASE"}[sort]
    direction = "DESC" if desc else "ASC"
    total = c.execute(source+"SELECT count(*) FROM filtered",params).fetchone()[0]
    rows = c.execute(source+f"""SELECT at,severity,component,service,name,ref,message,incident,due,decision,reason
                   FROM filtered ORDER BY {order} {direction},at {direction},seq {direction},ref {direction}
                   LIMIT 100 OFFSET ?""",params+[offset])
    return dict(rows=[dict(r) for r in rows],total=total,components=sorted({v[1] for v in KINDS.values()}),
                services=[dict(r) for r in c.execute("SELECT id,name FROM services ORDER BY name")])
