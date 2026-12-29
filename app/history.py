"""Private annotations and an allow-listed journal of effective configuration changes."""
import json
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import HTTPException
from pydantic import Field

from . import anomaly_routes, notification_rules as rules

SCHEMA = """
CREATE TABLE IF NOT EXISTS annotations(
 id INTEGER PRIMARY KEY AUTOINCREMENT, revision INTEGER NOT NULL,
 start INTEGER NOT NULL, end INTEGER, services TEXT NOT NULL, title BLOB NOT NULL,
 note BLOB NOT NULL, window INTEGER);
CREATE INDEX IF NOT EXISTS annotation_time ON annotations(start);
CREATE TABLE IF NOT EXISTS config_changes(
 id INTEGER PRIMARY KEY AUTOINCREMENT, at INTEGER NOT NULL, area TEXT NOT NULL,
 subject TEXT NOT NULL, previous TEXT, current TEXT);
CREATE INDEX IF NOT EXISTS config_time ON config_changes(at,id);
CREATE TABLE IF NOT EXISTS config_state(
 area TEXT NOT NULL, subject TEXT NOT NULL, data TEXT NOT NULL,
 PRIMARY KEY(area,subject)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS config_dirty(flag INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS service_renames(
 service INTEGER PRIMARY KEY REFERENCES services ON DELETE CASCADE, changes INTEGER);
CREATE TRIGGER IF NOT EXISTS config_rename AFTER UPDATE OF name ON services
 WHEN NEW.name COLLATE BINARY IS NOT OLD.name
 BEGIN INSERT INTO service_renames VALUES(NEW.id,1)
 ON CONFLICT(service) DO UPDATE SET changes=changes+1; END;
"""
# These triggers also work during a rollback. They never copy a setting or
# require Python functions on the older connection.
for _table, _columns in (
    ("services", "kind,name,enabled"), ("journey_limits", ""), ("notification_windows", ""),
    ("destinations", "enabled,alerts,recoveries,daily,rules,message_format,include_links"), ("settings", ""),
):
    for _op in ("INSERT", "UPDATE", "DELETE"):
        _event = "UPDATE OF " + _columns if _op == "UPDATE" and _columns else _op
        _which = "OLD" if _op == "DELETE" else "NEW"
        _guard = (f"WHEN {_which}.k IN ('show_titles','overview_panels','overview_layout','rss_plan')"
                  if _table == "settings" else "")
        SCHEMA += f"""
CREATE TRIGGER IF NOT EXISTS mark_{_table}_{_op} AFTER {_event} ON {_table} {_guard}
 BEGIN INSERT OR IGNORE INTO config_dirty VALUES(1); END;
"""


def safe_plan(raw):
    from . import rss
    plan = dict(mode=raw.get("mode") if raw.get("mode") in ("Off", "Dry Run", "Managed", "Recovery") else "Off")
    try:
        plan["zone"] = ZoneInfo(raw.get("tz", "UTC")).key
    except (ValueError, TypeError, ZoneInfoNotFoundError):
        pass
    try:
        plan["blackouts"] = [a + "-" + b for a, b in rss.periods(raw.get("windows", ""))]
    except (ValueError, AttributeError):
        pass
    rows = raw.get("rows")
    if rows is None:
        rows = [dict(service=int(key), minutes=r.get("minutes", []))
                for key, r in raw.get("rules", {}).items() if key.isdecimal()]
    plan["minutes"] = {str(r["service"]): [n for n in r["minutes"] if type(n) is int and 0 <= n < 60]
                       for r in rows if type(r.get("service")) is int and isinstance(r.get("minutes"), list)}
    return plan


def snapshot(c):
    from . import journey, rss
    state = {("Scheduling", "RSS"): safe_plan(rss.read(c))}
    for sid, kind, enabled, changes in c.execute("""SELECT id,kind,enabled,coalesce(changes,0)
            FROM services LEFT JOIN service_renames ON service=id"""):
        label = f"Service #{sid}"
        known = (*journey.MANAGERS, "Byparr", "Prowlarr", "qBittorrent", "Jellyfin")
        state["Service", label] = dict(kind=kind if kind in known else "Other", enabled=bool(enabled), renames=changes)
        if kind in journey.MANAGERS:
            limits = journey.limits(c, sid)
            state["Alert thresholds", label] = {k: limits[k] for k in journey.DEFAULTS if type(limits[k]) is int}
    for d in c.execute("SELECT id,enabled,alerts,recoveries,daily,rules,message_format,include_links FROM destinations"):
        rule = rules.saved_rules(d["rules"], anomalies=anomaly_routes.subscribed(c, d["id"]))
        safe = {k: bool(d[k]) for k in ("enabled", "alerts", "recoveries", "daily", "include_links")}
        if d["message_format"] in ("Compact", "Standard", "Detailed"):
            safe["format"] = d["message_format"]
        if rule:
            safe.update(rule.model_dump())
        else:
            safe["valid"] = False
        state["Notifications", f'Destination #{d["id"]}'] = safe
    from .reports import decode
    for row in c.execute("SELECT * FROM report_schedules"):
        try:
            item = decode(row)
            safe = dict(item.options(), destination=item.destination, legacy=item.legacy)
        except Exception:
            safe = {"valid": False}
        state["Reports", f'Report #{row["id"]}'] = safe
    for w in c.execute("SELECT * FROM notification_windows WHERE removed IS NULL"):
        value = {k: [n for n in json.loads(w[k]) if type(n) is int] for k in ("services", "days")}
        for key in ("starts", "ends"):
            if re.fullmatch(r"(?:[0-9]{4}-[0-9]{2}-[0-9]{2}T)?[0-9]{2}:[0-9]{2}", w[key]):
                value[key] = w[key]
        state["Maintenance", f'Window #{w["id"]}'] = value
    return {key: json.dumps(v, sort_keys=True, separators=(",", ":")) for key, v in state.items()}


def install(c):
    # Personal preferences no longer belong in the shared change journal.
    c.execute("DELETE FROM config_state WHERE area IN ('Overview','Privacy')")
    from . import anomalies, rss, store
    # The built-in rules first become effective on installation. Record a
    # single allow-listed entry outside the snapshots interpreted by 0.5.0.
    if not store.get(c, "anomaly_policy_051"):
        policy = dict(minimumSamples=anomalies.MINIMUM, minimumDays=anomalies.DAYS,
                      lookbackDays=[7, 30], consecutiveObservations=anomalies.STREAK,
                      intervalSeconds=anomalies.PERIOD, minimumRequests=anomalies.samples.REQUESTS,
                      scaledMadMultiplier=3, durationAndLatencyPercent=25,
                      minimumChange={name: f"{limit} {'pp' if unit == '%' else unit}"
                                     for name, unit, limit in anomalies.METRICS.values()})
        c.execute("""INSERT INTO config_changes(at,area,subject,current)
                     VALUES(?,'Anomaly detection','Comparison rules',?)""",
                  (store.now(), json.dumps(policy, sort_keys=True)))
        store.put(c, "anomaly_policy_051", "1")
    # Add the default to the baseline, without inventing a change on the
    # next unrelated save. Historical records retain their original fields.
    for subject, encoded in c.execute("SELECT subject,data FROM config_state WHERE area='Notifications'").fetchall():
        value = json.loads(encoded)
        if "anomalies" not in value and "valid" not in value:
            ident = re.fullmatch(r"Destination #([0-9]{1,18})", subject)
            value["anomalies"] = bool(ident and anomaly_routes.subscribed(c, int(ident[1])))
            c.execute("UPDATE config_state SET data=? WHERE area='Notifications' AND subject=?",
                      (json.dumps(value, sort_keys=True, separators=(",", ":")), subject))
    if not c.execute("SELECT 1 FROM config_state LIMIT 1").fetchone():
        # Establish the upgrade baseline without inventing timestamps. Only
        # retained RSS revisions already have evidence of a change.
        previous = None
        for item in reversed(rss.history(c)):
            current = json.dumps(safe_plan(item), sort_keys=True)
            if item["at"] >= store.now() - 365*86400:
                c.execute("""INSERT INTO config_changes(at,area,subject,previous,current)
                             VALUES(?,'Scheduling','RSS',?,?)""", (item["at"], previous, current))
            previous = current
        c.executemany("INSERT INTO config_state VALUES(?,?,?)", ((*k,v) for k,v in snapshot(c).items()))
        c.execute("DELETE FROM config_dirty")
    else:
        capture(c)


def capture(c):
    from . import store
    if not c.execute("SELECT 1 FROM config_dirty").fetchone():
        return
    old = {(a,s): v for a,s,v in c.execute("SELECT * FROM config_state")}
    new, stamp = snapshot(c), store.now()
    for key in sorted(old.keys() | new.keys()):
        if new.get(key) == old.get(key):
            continue
        c.execute("INSERT INTO config_changes(at,area,subject,previous,current) VALUES(?,?,?,?,?)",
                  (stamp, *key, old.get(key), new.get(key)))
        if key in new:
            c.execute("INSERT OR REPLACE INTO config_state VALUES(?,?,?)", (*key, new[key]))
        else:
            c.execute("DELETE FROM config_state WHERE area=? AND subject=?", key)
    c.execute("DELETE FROM config_dirty")


def prune(c, stamp):
    c.execute("DELETE FROM config_changes WHERE at<?", (stamp - 365*86400,))


def changes(c, start, end):
    rows = []
    for r in c.execute("SELECT * FROM config_changes WHERE at>=? AND at<? ORDER BY at DESC,id DESC", (start,end)):
        item = dict(r, schedule=r["area"] == "Scheduling")
        for key in ("previous","current"):
            item[key] = json.loads(r[key]) if r[key] else None
        rows.append(item)
    return dict(rows=rows)


class Text(rules.Input):
    title: str = Field(min_length=1, max_length=120)
    note: str = Field(default="", max_length=1000)


class Annotation(Text):
    id: rules.ServiceId | None = None
    revision: rules.ServiceId | None = None
    start: int | str
    end: int | str | None = None
    services: list[rules.ServiceId] = Field(default_factory=list, max_length=1000)


def save(c, body, window=None):
    from .store import crypto
    start, end = [rules.local_stamp(t) if isinstance(t, str) else t for t in (body.start, body.end)]
    if not body.title.strip() or not 0 < start < 253402214400 or (end is not None and not start < end < 253402214400):
        raise HTTPException(400, "Enter a title and a valid time or interval.")
    if (body.id is None) != (body.revision is None) or len(set(body.services)) != len(body.services):
        raise HTTPException(400, "Check the revision and selected services.")
    existing = []
    if body.id:
        row = c.execute("SELECT services FROM annotations WHERE id=? AND revision=?", (body.id,body.revision)).fetchone()
        if not row:
            raise HTTPException(409, "Annotation changed or removed. Reload before saving.")
        existing = json.loads(row[0])
    rules.check_services(c, [s for s in body.services if s not in existing])
    cipher = crypto()
    values = (start, end, json.dumps(sorted(body.services)), cipher.encrypt(body.title.strip().encode()),
              cipher.encrypt(body.note.strip().encode()))
    if body.id:
        c.execute("""UPDATE annotations SET revision=revision+1,start=?,end=?,services=?,title=?,note=?
                     WHERE id=? AND revision=?""", (*values,body.id,body.revision))
        ident = body.id
    else:
        ident = c.execute("""INSERT INTO annotations(revision,start,end,services,title,note,window)
                             VALUES(1,?,?,?,?,?,?)""", (*values,window)).lastrowid
    return dict(ok=True, id=ident)


def remove(c, ident, revision):
    if not c.execute("DELETE FROM annotations WHERE id=? AND revision=?", (ident,revision)).rowcount:
        raise HTTPException(409, "Annotation changed or removed. Reload before deleting.")
    return dict(ok=True)


def annotations(c, start=None, end=None, service=None, window=None):
    from .store import crypto
    cipher = crypto()
    result = []
    for r in c.execute("""SELECT * FROM annotations WHERE (? IS NULL OR window=?) AND (? IS NULL OR
        (start<? AND (start>=? OR end>?))) ORDER BY start DESC,id DESC""", (window,window,start,end,start,start)):
        services = json.loads(r["services"])
        if service and services and service not in services:
            continue
        result.append(dict(r, services=services, title=cipher.decrypt(r["title"]).decode(),
                           note=cipher.decrypt(r["note"]).decode()))
    return dict(rows=result)


def report(c, start, end, services):
    """External renderers get a count and at most five clipped time spans. No private fields."""
    total, times = 0, []
    for a,b,scope in c.execute("""SELECT start,end,services FROM annotations
            WHERE start<? AND (start>=? OR end>?) ORDER BY start DESC,id DESC""", (end,start,start)):
        if services and not set(services).intersection(json.loads(scope)):
            continue
        total += 1
        if len(times) < 5:
            times.append((max(a,start), min(b,end) if b else None))
    return dict(count=total, times=times)
