"""One optional OIDC provider. Authorizations and proof of test stay in RAM."""
import asyncio
import hashlib
import hmac
import json
import secrets
import time
from dataclasses import dataclass
from urllib.parse import parse_qs

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import PlainTextResponse, RedirectResponse
from pydantic import Field

from . import store, users
from .oidc_provider import Config, Model, Provider, authorization, decode, discover, exchange, require

router = APIRouter()
COOKIE = "__Host-InsightarrLogin"
STALE = "Settings or services changed. Refresh and review the current configuration."
DENIED = "Account unavailable. Contact an administrator."
SETTING = "oidc_client"
TTL = 300
CAPACITY = 128
SCHEMA = """CREATE TABLE IF NOT EXISTS oidc_links(
 uid INTEGER PRIMARY KEY REFERENCES accounts(id) ON DELETE CASCADE,
 identity TEXT UNIQUE NOT NULL, verified_until INTEGER NOT NULL DEFAULT 0)"""


def install(c):
    c.execute(SCHEMA)
    # A previous login cannot authorize delivery with newly edited grants.
    c.execute("""CREATE TRIGGER IF NOT EXISTS expire_external_delivery
                 AFTER UPDATE OF role,services,permissions,destinations,enabled ON accounts
                 WHEN NEW.password IS NULL
                 BEGIN UPDATE oidc_links SET verified_until=0 WHERE uid=NEW.id; END""")


def verify(c):
    raw = store.get(c, SETTING)
    if raw:
        Config.model_validate_json(store.crypto().decrypt(raw.encode()))


def read(c):
    raw = store.get(c, SETTING)
    if not raw:
        return None
    try:
        return Config.model_validate_json(store.crypto().decrypt(raw.encode()))
    except Exception:
        raise HTTPException(409, "Verify the database and matching encryption key.") from None


def active(c):
    return store.get(c,"operating_mode") in ("monitoring","scheduling") and store.get(c,"oidc_enabled") == "1"


def delivery_allowed(c, uid):
    row = c.execute("""SELECT a.password,l.verified_until FROM accounts a
                       LEFT JOIN oidc_links l ON l.uid=a.id WHERE a.id=? AND a.enabled""",(uid,)).fetchone()
    if not row or row[0]:
        return bool(row)
    from . import main
    now=store.now()
    # Restoring a database or restarting cannot revive provider authorizations.
    return (active(c) and (row[1] or 0)>now and
            any(s["uid"]==uid and s["expires"]>now and s["ref"] in _sessions
                for s in list(main.sessions.values())))


def revision(c):
    rows = list(map(tuple,c.execute("SELECT id,revision,name FROM main.services ORDER BY id")))
    return hashlib.sha256(json.dumps([store.get(c,"oidc_revision"), rows]).encode()).hexdigest()


def identity(issuer, subject):
    return hashlib.sha256(json.dumps([issuer,subject]).encode()).hexdigest()


@dataclass
class Flow:
    config: Config
    provider: Provider
    revision: str
    purpose: str
    owner: str
    cookie: str
    verifier: str
    nonce: str
    expires: int
    status: str = "waiting"
    error: str = ""

    def remaining(self):
        # A duration keeps the browser independent of server clock offsets.
        return max(0, self.expires - time.time())


_flows: dict[str, Flow] = {}
# Never place OIDC identifiers or tokens in the session objects listed in My Account.
_sessions: dict[str, tuple[str,str|None]] = {}
_replays: dict[str,int] = {}
_keys = []
_gate = asyncio.Semaphore(8)


def cleanup():
    from . import main
    now = store.now()
    for key, flow in list(_flows.items()):
        if flow.expires <= now:
            _flows.pop(key, None)
    for key, expiry in list(_replays.items()):
        if expiry <= now:
            _replays.pop(key, None)
    refs = {item["ref"] for item in main.sessions.values()}
    for key in _sessions.keys()-refs:
        _sessions.pop(key, None)


def revoke(c, uid=None, match=None):
    from . import main
    for cookie, session in list(main.sessions.items()):
        ref = session["ref"]
        if ref not in _sessions or (uid is not None and session["uid"] != uid):
            continue
        if not match or match(*_sessions[ref]):
            main.sessions.pop(cookie, None)
            _sessions.pop(ref,None)
            c.execute("UPDATE oidc_links SET verified_until=0 WHERE uid=?", (session["uid"],))


def disable(c):
    revoke(c)
    c.execute("UPDATE oidc_links SET verified_until=0")
    store.put(c, "oidc_enabled", "0")
    store.put(c, "oidc_revision", secrets.token_hex(16))
    _flows.clear()
    _keys.clear()


def owner(c, ref, admin=False):
    from . import main
    state = next((v for v in main.sessions.values() if v["ref"] == ref and v["expires"] > store.now()), None)
    require(state, DENIED, 403)
    account = c.execute("SELECT * FROM accounts WHERE id=? AND enabled", (state["uid"],)).fetchone()
    require(account and not account["temporary"] and (not admin or account["role"] == "Administrator"),
            DENIED, 403)
    return account


def authorize_admin(c, request):
    require(store.get(c,"operating_mode") in ("monitoring","scheduling"), "Unavailable in this mode.", 403)
    return owner(c, request.state.session_ref, True)


class Revision(Model):
    revision: str = Field(max_length=64)


class Draft(Revision):
    config: Config


class Proof(Revision):
    state: str = Field(max_length=64)


class Password(Model):
    password: str = Field(min_length=1, max_length=256, repr=False)


def draft(c, request, body, *, connection_only=False):
    authorize_admin(c,request)
    require(body.revision == revision(c), STALE, 409)
    saved = read(c)
    config = body.config
    if not config.secret:
        require(saved and (saved.issuer, saved.client, saved.base) == (config.issuer, config.client, config.base),
                "Re-enter Client Secret for the new issuer, address or client.")
        config.secret = saved.secret
    if connection_only:
        # A saved instance can disappear between setup sessions. Let the
        # administrator reach the access editor and remove stale selections.
        config.validate_connection()
    else:
        config.validate_settings({s[0] for s in c.execute("SELECT id FROM services")})
    return config


@router.get("/api/oidc")
async def settings(request: Request):
    with store.db() as c:
        authorize_admin(c,request)
        saved = read(c)
        return dict(enabled=active(c),revision=revision(c),
                    configRevision=store.get(c,"oidc_revision") or "",
                    config=saved.model_dump(exclude={"secret"}) if saved else None,
                    services=[dict(s) for s in c.execute("SELECT id,name FROM services ORDER BY name")])


@router.post("/api/oidc/test")
async def probe(request: Request, body: Draft):
    with store.db() as c:
        config = draft(c,request,body,connection_only=True)
    async with _gate:
        await discover(config)
    return {"ok":True}


async def begin(config, rev, request, response, purpose):
    cleanup()
    require(len(_flows)<CAPACITY and not _gate.locked(),"Too many sign-in requests. Try again later.",429)
    require(request.headers.get("origin") == config.base,
            "Open Insightarr at the configured HTTPS address before signing in.")
    async with _gate:
        provider = await discover(config)
    ref = request.state.session_ref if purpose != "login" else ""
    state, nonce, cookie, verifier = (secrets.token_urlsafe(32) for _ in range(4))
    flow = Flow(config,provider,rev,purpose,ref,cookie,verifier,nonce,store.now()+TTL)
    _flows[state] = flow
    response.set_cookie(COOKIE, cookie, secure=True, httponly=True, samesite="lax", max_age=TTL)
    return dict(url=authorization(config,provider,state,nonce,verifier,purpose=="link"),
                state=state,expiresIn=flow.remaining())


@router.post("/api/oidc/test-signin")
async def trial(request:Request, response:Response, body:Draft):
    with store.db() as c:
        config = draft(c,request,body)
    return await begin(config,body.revision,request,response,"test")


@router.post("/api/oidc/enable")
async def enable(request:Request, body:Proof):
    cleanup()
    with store.db() as c:
        c.execute("BEGIN IMMEDIATE")
        admin = authorize_admin(c,request)
        flow = _flows.get(body.state)
        require(flow and flow.purpose == "test" and flow.owner == request.state.session_ref
                and flow.status == "verified", "Complete a new test sign-in first.",409)
        require(revision(c) == body.revision == flow.revision,STALE,409)
        previous = read(c)
        if previous and previous.mappings and not flow.config.mappings:
            # Previously mapped grants must be reviewed before they become static.
            c.execute("UPDATE accounts SET enabled=0,revision=revision+1 WHERE password IS NULL")
        disable(c)
        store.put(c,SETTING,store.crypto().encrypt(flow.config.model_dump_json().encode()).decode())
        store.put(c,"oidc_enabled","1")
        users.audit(c,"Enabled external sign-in",actor="user:"+str(admin["id"]))
    return {"ok":True}


@router.post("/api/oidc/disable")
async def stop(request:Request,body:Revision):
    with store.db() as c:
        c.execute("BEGIN IMMEDIATE")
        admin = authorize_admin(c,request)
        require(body.revision == revision(c),STALE,409)
        disable(c)
        users.audit(c,"Disabled external sign-in",actor="user:"+str(admin["id"]))
    return {"ok":True}


@router.get("/api/auth/oidc")
async def public():
    with store.db() as c:
        if active(c):
            config = read(c)
            if config:
                return dict(provider=config.provider,primary=config.primary)
    return {}


@router.post("/api/auth/oidc/start")
async def login(request:Request,response:Response):
    with store.db() as c:
        require(active(c), DENIED,403)
        config = read(c)
        rev = revision(c)
    return await begin(config,rev,request,response,"login")


@router.get("/api/account/oidc")
async def account(request:Request):
    with store.db() as c:
        user = owner(c,request.state.session_ref)
        linked = bool(c.execute("SELECT 1 FROM oidc_links WHERE uid=?",(user["id"],)).fetchone())
        config = read(c) if active(c) else None
        return dict(linked=linked,local=bool(user["password"]),provider=config.provider if config else None)


@router.post("/api/account/oidc/result")
async def result(request:Request,body:Proof):
    cleanup()
    flow = _flows.get(body.state)
    require(flow and flow.owner and flow.owner==request.state.session_ref,
            "This sign-in attempt expired. Start a new test.",409)
    return dict(status=flow.status, error=flow.error, expiresIn=flow.remaining())


@router.post("/api/account/oidc/{action}")
async def link(action:str,request:Request,response:Response,body:Password):
    from . import main
    require(action in ("link","unlink"), DENIED)
    async with main.auth_lock:
        main.throttle()
        with store.db() as c:
            user = owner(c,request.state.session_ref)
            require(user["password"] and request.state.session_ref not in _sessions,
                    "Sign in with your local password first.",403)
        check = await asyncio.to_thread(store.password_hash,body.password,user["salt"])
        require(hmac.compare_digest(check,user["password"]),"Current password is incorrect.",403)
        with store.db() as c:
            c.execute("BEGIN IMMEDIATE")
            row = owner(c,request.state.session_ref)
            require(row["password"] == user["password"],STALE,409)
            uid = row["id"]
            if action == "unlink":
                c.execute("DELETE FROM oidc_links WHERE uid=?",(uid,))
                revoke(c,uid)
                users.audit(c,"Disconnected external sign-in",actor="user:"+str(row["id"]))
                return {"ok":True}
            require(active(c),DENIED,403)
            require(not c.execute("SELECT 1 FROM oidc_links WHERE uid=?",(uid,)).fetchone(),
                    "Disconnect the existing identity first.",409)
            config, rev = read(c), revision(c)
    return await begin(config,rev,request,response,"link")


def resolve(c, config, claims):
    """Match only by issuer and subject. A linked local account keeps its own grants."""
    key = identity(config.issuer,claims["sub"])
    row = c.execute("SELECT a.* FROM accounts a JOIN oidc_links l ON l.uid=a.id WHERE l.identity=?",
                    (key,)).fetchone()
    if not row:
        require(config.creation != "Linked only",DENIED,403)
    try:
        grant = config.grant(claims)
    except HTTPException:
        if row:
            revoke(c,row["id"])
            c.execute("UPDATE oidc_links SET verified_until=0 WHERE uid=?", (row["id"],))
        return None
    if row and row["password"]:
        require(row["enabled"] and not row["temporary"],DENIED,403)
        return row
    if not row:
        # Never permit a provider-supplied name to claim an existing local login.
        name = claims.get("preferred_username") or claims.get("name")
        display = name[:64].strip() if isinstance(name,str) and name.isprintable() else ""
        username = "sso-" + secrets.token_hex(8)
        approved = config.creation == "Automatic"
        uid = users.create_external(c,username,display or username,grant.role,grant.services,approved)
        c.execute("INSERT INTO oidc_links(uid,identity) VALUES(?,?)",(uid,key))
        users.audit(c,"Created external account" if approved else "Requested account approval",
                    uid,actor="OIDC")
        if not approved:
            return False
    else:
        require(row["enabled"],DENIED,403)
        uid = row["id"]
        if config.mappings:
            services = json.dumps(grant.services) if grant.services is not None else None
            if row["role"]!=grant.role or row["services"]!=services or row["permissions"]!="[]":
                users.invalidate(uid)
                c.execute("DELETE FROM personal_delivery WHERE owner=? AND state='pending'",(uid,))
                c.execute("""UPDATE accounts SET role=?,services=?,permissions='[]',revision=revision+1
                             WHERE id=?""",(grant.role,services,uid))
                users.assert_admin(c)
                users.audit(c,"Applied group mapping",uid,actor="OIDC")
    c.execute("UPDATE oidc_links SET verified_until=? WHERE uid=?", (store.now()+43200,uid))
    return c.execute("SELECT * FROM accounts WHERE id=?",(uid,)).fetchone()


def complete(c, flow, claims):
    require(revision(c) == flow.revision,STALE,409)
    if flow.purpose == "test":
        owner(c,flow.owner,True)
        flow.config.grant(claims)
        return "verified"
    require(active(c),DENIED,403)
    if flow.purpose == "link":
        row = owner(c,flow.owner)
        require(row["password"] and flow.owner not in _sessions,DENIED,403)
        flow.config.grant(claims)
        key = identity(flow.config.issuer,claims["sub"])
        require(c.execute("INSERT OR IGNORE INTO oidc_links(uid,identity) VALUES(?,?)",
                          (row["id"],key)).rowcount,"Account or identity is already linked.",409)
        users.audit(c,"Connected external sign-in",actor="user:"+str(row["id"]))
        return "verified"
    user = resolve(c,flow.config,claims)
    if not user:
        return "pending" if user is False else "denied"
    c.execute("UPDATE accounts SET last_login=? WHERE id=?",(store.now(),user["id"]))
    users.audit(c,"External sign-in",actor="user:"+str(user["id"]))
    return user["id"]


def finish_page(ok):
    message = ("Verification complete. Close this tab and return to Insightarr." if ok else
               "Verification failed. Return to the original Insightarr tab for details.")
    return PlainTextResponse(message)


@router.get("/api/auth/oidc/callback")
async def callback(request:Request):
    from . import main
    cleanup()
    data = request.query_params
    flow = _flows.get(data.get("state"))
    if not (flow and len(data.getlist("state"))==1 and flow.status=="waiting"
            and request.cookies.get(COOKIE)==flow.cookie):
        return RedirectResponse("/#oidc-failed",303)
    flow.status = "checking"
    try:
        require("error" not in data and len(data.getlist("code"))==1 and 0<len(data["code"])<=4096,
                "Authorization was cancelled or rejected. Check access and Redirect URI.")
        require(len(data.getlist("iss"))<=1 and data.get("iss",flow.config.issuer)==flow.config.issuer)
        async with _gate:
            claims = await exchange(flow.config,flow.provider,data["code"],flow.verifier,flow.nonce)
        async with main.auth_lock:
            require(flow.expires>store.now() and _flows.get(data.get("state")) is flow,STALE)
            response = RedirectResponse("/",303)
            with store.db() as c:
                c.execute("BEGIN IMMEDIATE")
                outcome = complete(c,flow,claims)
            if outcome == "verified":
                flow.status = "verified"
                return finish_page(True)
            if outcome in ("pending","denied"):
                return RedirectResponse("/#oidc-"+outcome,303)
            state = main.issue_session(response,outcome,secure=True)
            _sessions[state["ref"]] = (claims["sub"],claims.get("sid"))
            _keys[:] = flow.provider.keys
            response.delete_cookie(COOKIE,secure=True,httponly=True,samesite="lax")
            return response
    except Exception as exc:
        flow.status = "failed"
        flow.error = exc.detail if isinstance(exc,HTTPException) else "Verification failed."
        if flow.purpose != "login":
            return finish_page(False)
        return RedirectResponse("/#oidc-failed",303)
    finally:
        if flow.purpose == "login":
            _flows.pop(data.get("state"),None)


@router.post("/api/auth/oidc/logout")
async def backchannel(request:Request):
    """Validate a signed Logout Token offline against keys used at sign-in."""
    cleanup()
    require(request.headers.get("content-type","").split(";")[0].strip()=="application/x-www-form-urlencoded")
    data = bytearray()
    async for chunk in request.stream():
        data.extend(chunk)
        require(len(data)<=70000)
    params = parse_qs(data.decode("ascii","replace"))
    require(len(params.get("logout_token",[]))==1)
    with store.db() as c:
        c.execute("BEGIN IMMEDIATE")
        require(active(c) and _keys)
        claims = decode(read(c),_keys,params["logout_token"][0],logout=True)
        require(claims["jti"] not in _replays)
        _replays[claims["jti"]] = store.now()+605
        revoke(c,match=lambda sub,sid: ("sub" not in claims or sub==claims["sub"])
               and ("sid" not in claims or sid==claims["sid"]))
        users.audit(c,"Back-channel logout",actor="OIDC")
    return Response(status_code=200)
