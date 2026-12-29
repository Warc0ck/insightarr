"""Local and linked identities. Credentials and private session data never leave the server."""
from contextvars import ContextVar
import json
import secrets
import sqlite3
from typing import Literal, Annotated

from fastapi import APIRouter, HTTPException, Request
from pydantic import Field

from . import store, saved_views, notification_rules

router = APIRouter()
identity = ContextVar("account", default=None)
request_session = ContextVar("request_session", default=None)
BASE = {"overview", "monitoring", "map", "activity", "statistics", "alerts", "reports"}
OPERATOR = BASE | {"acknowledge", "generate"}
ALL = OPERATOR | {"scheduling", "titles"}
ADMIN = "Administrator"
DAY = 86400
Username = Annotated[str, Field(pattern=r"^[a-zA-Z0-9._-]{1,48}$")]
Id = notification_rules.ServiceId

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts(
 id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT UNIQUE COLLATE NOCASE NOT NULL,
 display TEXT NOT NULL DEFAULT '', role TEXT NOT NULL, services TEXT, permissions TEXT NOT NULL DEFAULT '[]',
 enabled INTEGER NOT NULL DEFAULT 1, revision INTEGER NOT NULL DEFAULT 1,
 password TEXT, salt TEXT, changed INTEGER DEFAULT 0, temporary INTEGER DEFAULT 0,
 last_login INTEGER, destinations TEXT NOT NULL DEFAULT '[]');
CREATE TABLE IF NOT EXISTS review_positions(
 owner INTEGER REFERENCES accounts ON DELETE CASCADE,
 source INTEGER REFERENCES review_index ON DELETE CASCADE, position INTEGER NOT NULL,
 PRIMARY KEY(owner,source), UNIQUE(owner,position));
CREATE INDEX IF NOT EXISTS review_position_source ON review_positions(source);
CREATE TABLE IF NOT EXISTS review_retention(
 owner INTEGER PRIMARY KEY REFERENCES accounts ON DELETE CASCADE, expired INTEGER NOT NULL);
CREATE TRIGGER IF NOT EXISTS review_position_removed BEFORE DELETE ON review_index
 BEGIN INSERT INTO review_retention(owner,expired)
 SELECT owner,position FROM review_positions WHERE source=OLD.seq
 ON CONFLICT(owner) DO UPDATE SET expired=max(expired,excluded.expired); END;
CREATE TABLE IF NOT EXISTS personal(
 owner INTEGER REFERENCES accounts ON DELETE CASCADE,k TEXT,v TEXT NOT NULL,PRIMARY KEY(owner,k));
CREATE TABLE IF NOT EXISTS dismissals(
 owner INTEGER REFERENCES accounts ON DELETE CASCADE,incident INTEGER REFERENCES incidents ON DELETE CASCADE,
 dismissed INTEGER NOT NULL,PRIMARY KEY(owner,incident));
CREATE TABLE IF NOT EXISTS audit_events(
 id INTEGER PRIMARY KEY,at INTEGER,actor TEXT,action TEXT,target TEXT,result TEXT);
CREATE INDEX IF NOT EXISTS audit_stamp ON audit_events(at);
CREATE TABLE IF NOT EXISTS subscriptions(
 owner INTEGER REFERENCES accounts ON DELETE CASCADE,destination INTEGER REFERENCES destinations ON DELETE CASCADE,
 alerts INTEGER,reports INTEGER, since INTEGER, day TEXT, PRIMARY KEY(owner,destination));
CREATE TABLE IF NOT EXISTS personal_delivery(
 owner INTEGER, destination INTEGER, event TEXT, service INTEGER, created INTEGER, state TEXT,
 PRIMARY KEY(owner,destination,event),
 FOREIGN KEY(owner,destination) REFERENCES subscriptions ON DELETE CASCADE);
"""


def install(c):
    if store.get(c,"password") and not c.execute("SELECT 1 FROM accounts").fetchone():
        c.execute("""INSERT INTO accounts(username,role,password,salt,changed,last_login)
                     VALUES('admin',?,?,?,?,NULL)""", (ADMIN,store.get(c,"password"),store.get(c,"salt"),
                                                        int(store.get(c,"password_changed","0"))))
        audit(c,"Migrated administrator",1,"system")
    c.execute("PRAGMA user_version=6")


def mirror(c):
    # 0.8.0 only understands the original administrator. Keep setup locked
    # even if that identity has been removed. Never revive a demoted password.
    row = c.execute("""SELECT password,salt,changed FROM accounts WHERE id=1 AND enabled=1
                       AND role='Administrator' AND temporary=0 AND password IS NOT NULL""").fetchone()
    values = tuple(row) if row else (secrets.token_hex(64),secrets.token_hex(16),store.now())
    for key,value in zip(("password","salt","password_changed"),values):
        store.put(c,key,str(value))


def assert_admin(c):
    if not c.execute("""SELECT 1 FROM accounts WHERE enabled=1 AND role='Administrator'
                         AND password IS NOT NULL AND temporary=0""").fetchone():
        raise HTTPException(409,"Keep at least one active local administrator with a permanent password.")


def current():
    return identity.get()


def recheck_session(c, *, password_change=False):
    """Validate the original HTTP session and scope after waiting for I/O or a lock."""
    ref = request_session.get()
    if ref is None:  # Background workers and the local maintenance CLI have no HTTP session.
        return
    from . import main
    me = current()
    if not any(s["ref"] == ref and s["uid"] == me["id"] and s["expires"] > store.now()
               for s in list(main.sessions.values())):
        raise HTTPException(401, "Please sign in again.")
    live = load(c, me["id"])
    if live != me or (live["temporary"] and not password_change):
        raise HTTPException(403, "Account changed. Review access before retrying.")
    return live


def recheck(c, permission=None):
    live = recheck_session(c)
    if live and live["role"] != ADMIN and permission not in live["permissions"]:
        raise HTTPException(403, "Account changed. Review access before retrying.")


def audit(c,action,target="",actor=None,result="Success"):
    who = actor or ("user:"+str(current()["id"]) if current() else "system")
    stamp = store.now()
    c.execute("DELETE FROM audit_events WHERE at<?",(stamp-90*DAY,))
    c.execute("INSERT INTO audit_events(at,actor,action,target,result) VALUES(?,?,?,?,?)",
              (stamp,who,action,str(target),result))


def create_external(c,username,display,role,services,enabled):
    return c.execute("""INSERT INTO accounts(username,display,role,services,enabled) VALUES(?,?,?,?,?)""",
                     (username,display,role,None if services is None else json.dumps(services),int(enabled))).lastrowid


def invalidate(uid, ref=None):
    from . import main
    for sid,state in list(main.sessions.items()):
        if state.get("uid")==uid and (ref is None or ref==state["ref"]):
            main.sessions.pop(sid,None)


def sessions(uid,sid=None):
    from . import main
    main.prune_sessions()
    return [dict(ref=s["ref"],started=s["started"],last=s["last"],expires=s["expires"],current=k==sid)
            for k,s in list(main.sessions.items()) if s.get("uid")==uid]


def public(row):
    role = row["role"]
    extra = set(json.loads(row["permissions"]))
    permissions = {ADMIN:ALL, "Operator":OPERATOR | (extra & {"titles","scheduling"}),
                   "Viewer":BASE | (extra & {"titles"}), "Custom":extra & ALL}[role]
    scope = None if row["services"] is None or role==ADMIN else json.loads(row["services"])
    return dict(id=row["id"],username=row["username"],display=row["display"],role=role,
                services=scope,permissions=sorted(permissions),local=bool(row["password"]),
                enabled=bool(row["enabled"]),temporary=bool(row["temporary"]),revision=row["revision"])


def load(c,uid):
    row = c.execute("SELECT * FROM accounts WHERE id=? AND enabled=1",(uid,)).fetchone()
    if row is None:
        raise HTTPException(401,"Sign in required")
    return public(row)


@router.get("/api/me")
def me(req:Request):
    return dict(current(),privacySession=req.state.session_ref)


@router.get("/api/users")
def listing():
    with store.db() as c:
        c.execute("BEGIN")
        people = [dict(public(row),sessions=sessions(row["id"]),lastLogin=row["last_login"],
                       destinations=json.loads(row["destinations"])) for row in c.execute("SELECT * FROM accounts ORDER BY username")]
        return dict(users=people,services=[dict(r) for r in c.execute("SELECT id,name FROM services ORDER BY name")],
                    destinations=[dict(r) for r in c.execute("SELECT id,name FROM destinations ORDER BY name")])


class Edit(notification_rules.Input):
    action: Literal["save","delete","reset","revoke","disable","enable"]
    id: Id | None = None
    revision: int | None = None
    ref: str | None = Field(default=None,max_length=64)
    username: Username | None = None
    display: str = Field(default="",max_length=80)
    role: Literal["Administrator","Operator","Viewer","Custom"]="Viewer"
    services: list[Id] | None = Field(default_factory=list,max_length=256)
    permissions: list[str] = Field(default_factory=list,max_length=len(ALL))
    destinations: list[Id] = Field(default_factory=list,max_length=256)


def check_selection(c,item):
    if not item.username or set(item.permissions)-ALL:
        raise HTTPException(400,"Check the name and permissions.")
    if item.role=="Custom":
        for permission,required in (("titles","activity"),("generate","reports"),("acknowledge","alerts")):
            if permission in item.permissions and required not in item.permissions:
                raise HTTPException(400,"Check the permission prerequisites.")
    for ids,query in ((item.services,"SELECT id FROM services"),(item.destinations,"SELECT id FROM destinations")):
        if ids and set(ids)-{r[0] for r in c.execute(query)}:
            raise HTTPException(409,"An instance or destination changed. Reload the form.")


@router.post("/api/users")
async def edit(item:Edit,req:Request):
    import asyncio
    from . import main
    async with main.auth_lock:
        uid = item.id
        result = {"ok":True}
        if item.action=="reset" or not uid and item.action=="save":
            result["password"] = secrets.token_urlsafe(21)
            salt = secrets.token_hex(16)
            digest = await asyncio.to_thread(store.password_hash,result["password"],salt)
        with store.db() as c:
            c.execute("BEGIN IMMEDIATE")
            main.current_sid(req)
            if load(c,current()["id"])["role"]!=ADMIN:
                raise HTTPException(403,"Administrator access required.")
            row = c.execute("SELECT * FROM accounts WHERE id=?",(uid,)).fetchone()
            if uid or item.action!="save":
                if not row or row["revision"]!=item.revision:
                    raise HTTPException(409,"Account changed. Reopen the form.")
            if item.action=="save":
                check_selection(c,item)
                if c.execute("SELECT 1 FROM accounts WHERE username=? AND id!=?",(item.username,uid or 0)).fetchone():
                    raise HTTPException(409,"Username already in use.")
                if not uid:
                    uid = create_external(c,item.username,item.display,item.role,item.services,True)
                c.execute("""UPDATE accounts SET username=?,display=?,role=?,services=?,permissions=?,
                             destinations=?,revision=revision+1 WHERE id=?""",
                          (item.username,item.display.strip(),item.role,
                           None if item.role==ADMIN or item.services is None else json.dumps(item.services),
                           json.dumps(item.permissions),json.dumps(item.destinations),uid))
                c.execute("DELETE FROM subscriptions WHERE owner=? AND destination NOT IN (SELECT value FROM json_each(?))",
                          (uid,json.dumps(item.destinations)))
                grants=set(public(c.execute("SELECT * FROM accounts WHERE id=?",(uid,)).fetchone())["permissions"])
                c.execute("""UPDATE subscriptions SET alerts=alerts AND ?,reports=reports AND ?
                             WHERE owner=?""",("alerts" in grants,"reports" in grants,uid))
                if row and (row["role"]==ADMIN)!=(item.role==ADMIN):
                    if uid==1:
                        c.execute("DELETE FROM settings WHERE k='review_shared'")
                    c.execute("DELETE FROM personal WHERE k='review_shared' AND owner=?",(uid,))
            elif item.action=="delete":
                c.execute("DELETE FROM accounts WHERE id=?",(uid,))
                if uid==1:
                    c.execute("DELETE FROM main.incident_dismissals")
                    c.executemany("DELETE FROM settings WHERE k=?",[(k,) for k in store.PERSONAL])
            elif item.action in ("enable","disable"):
                c.execute("UPDATE accounts SET enabled=?,revision=revision+1 WHERE id=?",(item.action=="enable",uid))
            elif item.action=="reset" and not row["password"]:
                raise HTTPException(409,"Use the external provider to reset this password.")
            if "password" in result:
                c.execute("""UPDATE accounts SET password=?,salt=?,changed=?,temporary=?,revision=revision+1
                             WHERE id=?""",(digest,salt,store.now(),store.now()+DAY,uid))
            assert_admin(c)
            if uid==1:
                mirror(c)
            if item.action!="revoke":
                c.execute("DELETE FROM personal_delivery WHERE owner=? AND state='pending'",(uid,))
            audit(c,("Create" if not item.id else item.action.capitalize())+" user",uid)
        if item.action!="save" or uid!=current()["id"] or row and row["role"]!=item.role:
            invalidate(uid,item.ref if item.action=="revoke" else None)
        return result


@router.get("/api/audit")
def events():
    with store.db() as c:
        return {"events":[dict(row) for row in c.execute("""SELECT at,actor,action,target,result
                       FROM audit_events WHERE at>=? ORDER BY at DESC,id DESC LIMIT 1000""",(store.now()-90*DAY,))]}


class Preferences(notification_rules.Input):
    filters: dict[Literal["Queue","Alerts","overlaps","tasks","transfers","events","alerts","compare",
                          "performance","Timeline"],saved_views.Filters]


def preferences(c):
    data = json.loads(store.get(c,"filters",'{"filters":{}}'))
    selectors = {k: {"filters": v} for k, v in data["filters"].items()}
    try:
        saved_views.read_selectors(c, "filter_selectors_093", selectors)
    except (saved_views.InvalidToken, OSError, TypeError, ValueError, KeyError, AttributeError):
        raise HTTPException(503, "Cannot read filter preferences. Verify the database and matching key.") from None
    return data


@router.get("/api/preferences")
def get_preferences():
    with store.db() as c:
        return preferences(c)


@router.post("/api/preferences")
def save_preferences(item:Preferences):
    if any(f.alert and f.alert not in saved_views.ALERTS for f in item.filters.values()):
        raise HTTPException(400,"Choose a supported filter.")
    with store.db() as c:
        c.execute("BEGIN IMMEDIATE")
        recheck_session(c)
        selectors = {k: {"filters": v} for k, v in item.model_dump(exclude_none=True)["filters"].items()}
        saved_views.write_selectors(c, "filter_selectors_093", selectors)
        store.put(c, "filters", json.dumps({"filters": {k: v["filters"] for k, v in selectors.items()}}))
    return item.model_dump(exclude_none=True)
