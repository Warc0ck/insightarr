"""Browser authorization. Install per-connection TEMP views before existing queries run.

A TEMP view shadows only the named table on this one request's SQLite connection.
All jobs, maintenance, administration and API credentials use their own connections.
Never reuse connections across principals.
"""
from collections import defaultdict
import json
import re
from fastapi import HTTPException
from . import users

PUBLIC = {"/api/auth","/api/setup","/api/auth/oidc","/api/auth/oidc/start",
          "/api/auth/oidc/callback","/api/auth/oidc/logout"}
SELF = {"/api/me","/api/logout","/api/account","/api/account/password","/api/views",
        "/api/preferences","/api/subscriptions","/api/overview","/api/privacy"}
READ = {
    "monitoring": {"trickplay","trickplay/missing","journey"},
    "activity": {"timeline","trickplay","trickplay/missing","journey","review"},
    "statistics": {"statistics","performance","coverage","compare","anomalies"},
    "alerts": {"investigate"},
    "reports": {"reports/summary","reports/compare"},
    "scheduling": {"rss","rss/health","schedule"},
}


def allowed(me,path,method):
    if me["temporary"]:
        return path in ("/api/me","/api/logout","/api/account/password")
    if me["role"]==users.ADMIN:
        return True
    permissions = set(me["permissions"])
    if path in ("/api/overview","/api/overview/summary"):
        return "overview" in permissions
    if path=="/api/service-map":
        return method=="GET" and "map" in permissions
    if path in SELF or path.startswith(("/api/account/sessions/","/api/account/oidc")):
        return True
    if path.startswith("/api/titles/"):
        return {"titles","activity"} <= permissions
    if re.fullmatch(r"/api/incidents/[0-9]+/dismiss",path):
        return "alerts" in permissions
    if re.fullmatch(r"/api/incidents/[0-9]+/journey",path):
        return method == "POST" and "alerts" in permissions and bool({"activity","monitoring"} & permissions)
    if re.fullmatch(r"/api/incidents/[0-9]+/manage",path):
        return {"alerts","acknowledge"} <= permissions
    if path=="/api/investigate":
        return {"alerts","activity"} <= permissions
    if method=="POST":
        grant={"/api/review":"activity","/api/replay":"statistics",
               "/api/rss":"scheduling","/api/rss/preview":"scheduling","/api/rss/control":"scheduling"}.get(path)
        return grant in permissions
    if method!="GET":
        return False
    if path in {"/api/view","/api/ranges"}:
        return True
    return any(path[5:] in READ.get(grant,()) for grant in permissions)


def restricted():
    return users.current() and users.current()["role"]!=users.ADMIN


def scope(c):
    me = users.current()
    if not me:
        return
    uid = int(me["id"])
    if uid!=1:
        c.execute(f"CREATE TEMP VIEW incident_dismissals AS SELECT incident,dismissed FROM main.dismissals WHERE owner={uid}")
    if not restricted():
        return
    install(c,me["services"],set(me["permissions"]))


def install(c,selection,grants,*,external=False):
    access = "1" if selection is None else "id IN (" + ",".join(str(int(x)) for x in selection)+")"
    # Treat a client/library shared with any ungranted manager as mixed.
    # Raw inventory and totals cannot be safely attributed to a manager.
    mixed = f"""EXISTS(SELECT 1 FROM main.services WHERE kind IN ('Radarr','Sonarr','Whisparr')
                     AND NOT ({access}))"""
    c.execute(f"""CREATE TEMP VIEW permitted AS SELECT id FROM main.services WHERE {access}""")
    c.execute(f"""CREATE TEMP VIEW mixed_instances AS SELECT id FROM main.services
                  WHERE kind IN ('Jellyfin','Prowlarr','qBittorrent','Byparr') AND {mixed}""")
    c.execute("""CREATE TEMP VIEW services AS SELECT id,kind,name,url,token,enabled,revision,
                 CASE WHEN id IN mixed_instances THEN '{}' ELSE snapshot END AS snapshot,
                 checked,success,error FROM main.services WHERE id IN permitted""")
    filters = {}
    for table, in c.execute("""SELECT m.name FROM main.sqlite_master m
        WHERE m.type IN ('table','view') AND EXISTS(
          SELECT 1 FROM pragma_table_info(m.name,'main') p WHERE p.name='service')"""):
        if not re.fullmatch("[a-z_]+",table):
            raise RuntimeError("Unexpected service table")
        if table!="personal_delivery":
            filters[table] = "service IN permitted AND service NOT IN mixed_instances"
    for table in ("service_identity","coverage_minutes","service_renames"):
        filters[table]="service IN permitted"
    filters["service_links"]="source IN permitted AND target IN permitted"
    filters["prowlarr_queries"]+=" AND (origin IS NULL OR origin IN permitted)"
    filters["journey_inventory_checks"]+=" AND manager IN permitted"
    for table in ("notification_windows","annotations","config_changes","alert_notes",
                  "incident_journeys","operations","outbox","report_schedules"):
        filters[table]="0"
    for table in ("incidents","monitored_incidents","visible_incidents"):
        if "alerts" not in grants:
            filters[table]="0"
        else:
            filters[table]+=""" AND (code NOT IN ('Late library update','Unmatched client')
                OR NOT EXISTS(SELECT 1 FROM main.services WHERE id NOT IN permitted))"""
    if not grants.intersection({"activity","monitoring"}):
        for table in ("events","review_index","journey_events","journey_clients","journey_queue"):
            filters[table]="0"
    filters["rss_execution"]+=" AND (blocker IS NULL OR blocker IN permitted)"
    if "alerts" not in grants:
        filters["review_index"]+=" AND kind NOT IN ('opened','recovered')"
    if external:
        # External reports have a separate, strict aggregate-only annotation filter.
        filters.pop("annotations")
        filters.pop("notification_windows")
    elif grants.intersection({"statistics", "reports"}):
        # A browser can exclude maintenance from a comparison without reading
        # the administrator's window list or any out-of-scope service IDs.
        filters.pop("notification_windows")
        c.execute("""CREATE TEMP VIEW notification_windows AS
            SELECT w.id,w.created,w.removed,w.starts,w.ends,w.days,w.once_start,w.once_end,
                   (SELECT json_group_array(value) FROM json_each(w.services)
                    WHERE value IN permitted) AS services
            FROM main.notification_windows w
            WHERE EXISTS(SELECT 1 FROM json_each(w.services) WHERE value IN permitted)""")
    for table,condition in filters.items():
        columns="rowid AS rowid,*" if table in ("runs","events","gaps","performance_checks","import_runs") else "*"
        c.execute(f'CREATE TEMP VIEW "{table}" AS SELECT {columns} FROM main."{table}" WHERE {condition}')


def mixed_service_ids(c):
    """Both scoped read credentials and browser connections install this view."""
    if not c.execute("SELECT 1 FROM sqlite_temp_master WHERE name='mixed_instances'").fetchone():
        return set()
    return {row[0] for row in c.execute("SELECT id FROM mixed_instances")}


def restricted_report_metrics(c, selected):
    """Empty scoped views are not evidence of zero events or incidents."""
    hidden = set()
    if restricted():
        grants = set(users.current()["permissions"])
        hidden.add("annotations")
        if "alerts" not in grants:
            hidden.update(("incidents", "anomalies"))
        if not grants.intersection({"activity", "monitoring"}):
            hidden.add("downloads")
    # A shared client can still report connectivity, but not activity totals.
    by_kind = {"Jellyfin": "library", "qBittorrent": "transfers",
               "Prowlarr": "search", "Byparr": "search"}
    shared = mixed_service_ids(c).intersection(selected)
    if shared and len(shared) == len(selected):
        # With no independently visible source, even the incident and gap
        # counts would otherwise be inferred from empty security views.
        hidden.update(("incidents", "anomalies", "performance", "health.gaps",
                       "health.availability", "health.failures"))
    for sid in shared:
        hidden.add(by_kind[selected[sid]])
    return hidden


def check_schedule(c):
    if not restricted():
        return
    from . import rss
    plan = rss.read(c)
    ids = set(map(int,plan.get("rules",{}))) | set(map(int,plan.get("previous") or {}))
    if ids - {r[0] for r in c.execute("SELECT id FROM services")} or plan.get("mode")=="Recovery":
        raise HTTPException(403,"Schedule unavailable for this account.")


def clean(data,me,c,service=None):
    if me["role"]==users.ADMIN:
        return
    grants=set(me["permissions"])
    data.update(backup="",destinations=[],delivery=[],pending=0,maintenance=[])
    if "overview" not in grants:
        data["overview"]=[]
    if not grants:
        data["services"]=[]
    if service is not None and "monitoring" in grants:
        grants.add("activity")
    if "titles" not in grants:
        data["showTitles"]=False
    if "activity" not in grants:
        data.update(queue=[],tasks=[],journeyWarnings=[],journeyThresholds=[],estimates=[],events=[])
    if "statistics" not in grants:
        data.update(samples=[],overlaps=[],estimates=[],media=[],mediaCount=0,pairCount=0,heat=[],limited=False)
    if "activity" not in grants:
        data.update(runs=[],gaps=[])
    mixed={r[0] for r in c.execute("SELECT id FROM mixed_instances")}
    for s in data["services"]:
        s.pop("editVersion",None)
        s["url"]=""
        if not s.get("scheduled"):
            s["scheduleMode"]="Off"
        if "activity" not in grants or s["id"] in mixed:
            s["stats"]={}
            s.pop("prowlarr",None)
            s.pop("byparr",None)
            s["capabilities"]={"features":[]}
        if s["id"] in mixed:
            s["limited"]=True
    if "alerts" not in grants:
        data["journeyWarnings"]=[]
        for item in data["queue"]:
            item.pop("journey",None)
    for incident in data["incidents"]:
        incident.pop("noteCount",None)
        incident["journeyItems"]=[]

def matched_transfers(c):
    """For a shared client expose only evidence tied to a visible queue row.

    Check all clients and all aliases before projecting a single transfer.
    No raw reference, item ordinal, total, title or other inventory leaves here.
    """
    if not restricted():
        return None
    if not {"activity","monitoring"}.intersection(users.current()["permissions"]):
        return {}
    if not c.execute("""SELECT 1 FROM main.services WHERE kind='qBittorrent'
                        AND (id NOT IN permitted OR id IN mixed_instances)""").fetchone():
        return None
    owners,clients,aliases=defaultdict(set),defaultdict(set),defaultdict(set)
    items={}
    visible={r[0] for r in c.execute("SELECT id FROM permitted")}
    for sid,kind,raw in c.execute("""SELECT id,kind,snapshot FROM main.services
            WHERE enabled AND kind IN ('Radarr','Sonarr','Whisparr','qBittorrent')"""):
        snap=json.loads(raw)
        if kind!='qBittorrent':
            for item in snap.get("queue",[]):
                if ref:=item.get("ref"):
                    owners[ref].add(sid)
        else:
            for ref,item in snap.get("torrents",{}).items():
                group=(sid,item.get("_item",ref))
                clients[ref].add(group)
                aliases[group].add(ref)
                if sid in visible:
                    items[sid,ref]=item
    matches=defaultdict(dict)
    for (sid,ref),item in items.items():
        group=(sid,item.get("_item",ref))
        if (owners[ref] and all(owners[key]<=visible and len(clients[key])==1
                                 for key in aliases[group])):
            matches[sid][ref]={k:item[k] for k in ("progress","status","speed","eta","finished","source") if k in item}
    return matches
