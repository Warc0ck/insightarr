"""Loopback ASGI and a synthetic signing provider. No live accounts or network."""
import asyncio
import json
from pathlib import Path
import secrets
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from cryptography.hazmat.primitives.asymmetric import rsa
import httpx
import jwt
from fastapi import HTTPException

from app import main, oidc, oidc_provider as provider, store


BASE = "https://app.example.test"
ISSUER = "https://login.example.test/application/o/insightarr/"
CLIENT = "synthetic-client"


class OIDC(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.key = rsa.generate_private_key(public_exponent=65537,key_size=2048)
        cls.jwk = dict(jwt.algorithms.RSAAlgorithm.to_jwk(cls.key.public_key(), as_dict=True), kid="test",use="sig")

    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        for obj, key, value in (
            (store,"ROOT",root),(main,"ROOT",root),(store,"DB",root/"test.db"),
            (main,"sessions",{}),(main,"attempts",main.deque()),(main,"auth_lock",asyncio.Lock()),
            (oidc,"_keys",[]),(oidc,"_replays",{}),(oidc,"_flows",{}),(oidc,"_sessions",{}),
            (provider,"fetch",self.fetch),
        ):
            self.enterContext(patch.object(obj,key,value))
        store.init()
        self.pw = secrets.token_urlsafe(24)
        self.client = await self.browser()
        await self.post("auth",dict(password=self.pw,code=(root/"setup-code").read_text(),mode="monitoring"))
        self.local = self.client.cookies["sid"]
        self.secret = secrets.token_urlsafe(24)
        self.config = dict(base=BASE,issuer=ISSUER,client=CLIENT,secret=self.secret,provider="Authentik",
                           creation="Automatic",access=dict(role="Viewer",services=[]))
        self.override = {}
        self.subject = secrets.token_urlsafe()
        self.keys_url = ISSUER+"keys"
        self.fail_nonce = False

    async def browser(self):
        client = httpx.AsyncClient(base_url=BASE,transport=httpx.ASGITransport(app=main.app),
                                   headers={"X-Insightarr":"1","Origin":BASE})
        self.addAsyncCleanup(client.aclose)
        return client

    def sign(self, **claims):
        now=store.now()
        data = dict(iss=ISSUER,aud=CLIENT,iat=now,exp=now+120,sub=self.subject,sid="test-session")
        return jwt.encode({**data,**claims},self.key,algorithm="RS256",headers={"kid":"test"})

    async def fetch(self,url,**options):
        if url==ISSUER+".well-known/openid-configuration":
            return dict(issuer=ISSUER,authorization_endpoint=ISSUER+"authorize",
                        token_endpoint=ISSUER+"token",jwks_uri=self.keys_url,
                        code_challenge_methods_supported=["S256"],response_types_supported=["code"])
        if url==ISSUER+"keys":
            return {"keys":[self.jwk]}
        if url==ISSUER+"token":
            body = options["data"]
            assert options["auth"] == (CLIENT,self.secret)
            assert body["redirect_uri"] == BASE+provider.CALLBACK
            assert provider.b64digest(body["code_verifier"]) == self.auth["code_challenge"][0]
            assert body["code"] == self.code
            claims = dict(nonce="wrong" if self.fail_nonce else self.auth["nonce"][0],preferred_username="admin")
            return dict(id_token=self.sign(**{**claims,**self.override}))
        raise AssertionError("Unexpected provider endpoint")

    async def post(self,path,body,status=200,client=None):
        response = await (client or self.client).post("/api/"+path,json=body)
        self.assertEqual(response.status_code,status,path)
        return response.json()

    async def info(self):
        response = await self.client.get("/api/oidc")
        self.assertNotIn(self.secret,response.text)
        return response.json()

    async def begin(self,client=None,link=False):
        if client is None:
            self.rev = (await self.info())["revision"]
            result = await self.post("oidc/test-signin",dict(revision=self.rev,config=self.config))
        elif link:
            result = await self.post("account/oidc/link",dict(password=self.pw))
        else:
            result = await self.post("auth/oidc/start",{},client=client)
        self.assertTrue(0 < result["expiresIn"] <= oidc.TTL)
        self.assertNotIn(self.secret,result["url"])
        self.auth = parse_qs(urlsplit(result["url"]).query)
        self.assertEqual(self.auth["code_challenge_method"],["S256"])
        self.proof = dict(revision=self.rev,state=result["state"])
        self.code = secrets.token_urlsafe(24)
        self.params = dict(state=result["state"],code=self.code)

    async def callback(self,client=None):
        response = await (client or self.client).get(provider.CALLBACK,params=self.params)
        self.assertNotIn(self.code,response.text)
        self.assertNotIn(self.subject,response.text)
        self.assertNotIn(self.secret,response.text)
        return response.headers.get("location","")

    async def enable(self):
        await self.begin()
        await self.callback()
        result = await self.post("account/oidc/result",self.proof)
        self.assertEqual(result["status"],"verified")
        self.assertTrue(self.client.cookies["sid"] == self.local)
        self.assertFalse((await self.info())["enabled"])
        with store.db() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM accounts").fetchone()[0],1)
        await self.post("oidc/enable",self.proof)
        self.assertTrue((await self.info())["enabled"])

    async def test_real_signatures_cookie_nonce_replay_and_recovery(self):
        await self.enable()
        c = await self.browser()
        await self.begin(c)
        self.assertEqual(await self.callback(await self.browser()),"/#oidc-failed")
        self.fail_nonce=True
        self.assertEqual(await self.callback(c),"/#oidc-failed")
        self.fail_nonce=False
        self.assertEqual(await self.callback(c),"/#oidc-failed")
        self.assertNotIn("sid",c.cookies)
        await self.begin(c)
        self.assertEqual(await self.callback(c),"/")
        self.assertTrue(next(cookie for cookie in c.cookies.jar if cookie.name=="sid").secure)
        self.assertEqual(await self.callback(c),"/#oidc-failed")
        me = (await c.get("/api/me")).json()
        self.assertEqual(me["role"],"Viewer")
        self.assertNotEqual(me["username"],"admin")
        self.assertEqual(me["services"],[])
        self.assertEqual((await c.get("/api/oidc")).status_code,403)
        self.assertNotIn(self.subject,(await c.get("/api/account")).text)
        with store.db() as db:
            oidc.verify(db)
            self.assertNotIn(self.secret,store.get(db,"oidc_client"))
            self.assertTrue(oidc.delivery_allowed(db,me["id"]))
            self.assertNotIn(self.subject,str(list(map(tuple,db.execute("SELECT * FROM audit_events")))))
            oidc.disable(db)
            self.assertFalse(oidc.delivery_allowed(db,me["id"]))
        self.assertEqual((await c.get("/api/me")).status_code,401)
        self.assertEqual((await self.client.get("/api/me")).status_code,200)
        self.assertEqual((await c.get("/api/auth/oidc")).json(),{})

    async def test_backchannel_signed_matching_session_only(self):
        await self.enable()
        c = await self.browser()
        await self.begin(c)
        await self.callback(c)
        async def submit(token):
            return (await c.post("/api/auth/oidc/logout",data={"logout_token":token})).status_code
        self.assertEqual(await submit(self.sign(nonce="wrong")),400)
        event=dict(events={provider.LOGOUT_EVENT:{}})
        self.assertEqual(await submit(self.sign(jti="1",sid="other",**event)),200)
        self.assertEqual((await c.get("/api/me")).status_code,200)
        self.assertEqual(await submit(self.sign(jti="2",nonce="wrong",**event)),400)
        logout = self.sign(jti="3",**event)
        self.assertEqual(await submit(logout),200)
        self.assertEqual(await submit(logout),400)
        self.assertEqual((await c.get("/api/me")).status_code,401)
        self.assertEqual((await self.client.get("/api/me")).status_code,200)

    async def test_approval_and_scope_removal(self):
        self.config.update(creation="Approval",mappings=[
            dict(group="monitor",role="Viewer",services=[]),dict(group="operator",role="Operator",services=[])])
        self.override["groups"]=["monitor"]
        await self.enable()
        c = await self.browser()
        await self.begin(c)
        self.assertEqual(await self.callback(c),"/#oidc-pending")
        self.assertNotIn("sid",c.cookies)
        with store.db() as db:
            uid,rev = db.execute("SELECT id,revision FROM accounts WHERE enabled=0").fetchone()
        await self.post("users",dict(action="enable",id=uid,revision=rev))
        await self.begin(c)
        self.assertEqual(await self.callback(c),"/")
        self.assertEqual((await c.get("/api/me")).json()["role"],"Viewer")
        self.override["groups"]=["monitor","operator"]
        fresh = await self.browser()
        await self.begin(fresh)
        self.assertEqual(await self.callback(fresh),"/#oidc-denied")
        self.assertEqual((await c.get("/api/me")).status_code,401)
        self.override["groups"]=["operator"]
        await self.begin(fresh)
        self.assertEqual(await self.callback(fresh),"/")
        self.assertEqual((await fresh.get("/api/me")).json()["role"],"Operator")
        self.override.clear()
        await self.begin(c)
        self.assertEqual(await self.callback(c),"/#oidc-denied")
        self.assertEqual((await fresh.get("/api/me")).status_code,401)

    async def test_link_requires_both_logins_and_preserves_local(self):
        self.config.update(creation="Linked only")
        await self.enable()
        c = await self.browser()
        await self.begin(c)
        self.assertEqual(await self.callback(c),"/#oidc-failed")
        await self.post("account/oidc/link",dict(password="wrong"),403)
        await self.begin(self.client,True)
        self.assertEqual(self.auth["prompt"],["login"])
        await self.callback()
        self.assertTrue((await self.client.get("/api/account/oidc")).json()["linked"])
        await self.begin(c)
        self.assertEqual(await self.callback(c),"/")
        self.assertEqual((await c.get("/api/me")).json()["id"],1)
        await self.post("account/oidc/unlink",dict(password=self.pw))
        self.assertEqual((await c.get("/api/me")).status_code,401)
        self.assertEqual((await self.client.get("/api/me")).status_code,200)

    async def test_test_signin_and_save_share_one_deadline(self):
        self.assertEqual(oidc.TTL,300)
        await self.begin()
        end=oidc._flows[self.proof["state"]].expires
        with patch("time.time",return_value=end-272.25):
            waiting=await self.post("account/oidc/result",self.proof)
            self.assertEqual(waiting["status"],"waiting")
            self.assertEqual(waiting["expiresIn"],272.25)
        await self.callback()
        with patch("time.time",return_value=end-1):
            verified=await self.post("account/oidc/result",self.proof)
            self.assertEqual(verified["status"],"verified")
            self.assertEqual(verified["expiresIn"],1)
        with patch("time.time",return_value=end):
            await self.post("account/oidc/result",self.proof,409)
            await self.post("oidc/enable",self.proof,409)
        self.assertFalse((await self.info())["enabled"])

    async def test_enabling_requires_fresh_matching_test_and_endpoint_origin(self):
        await self.begin()
        await self.post("oidc/enable",self.proof,409)
        await self.callback()
        with store.db() as c:
            store.put(c,"oidc_revision","changed")
        await self.post("oidc/enable",self.proof,409)
        self.assertFalse((await self.info())["enabled"])
        self.keys_url = "https://unrelated.example.test/keys"
        await self.post("oidc/test",dict(revision=(await self.info())["revision"],config=self.config),400)
        for value in ("http://test","https://name:pw@test","https://test/#fragment","https://host/../test"):
            with self.assertRaises(HTTPException):
                provider.origin(value)

    async def test_untrusted_or_wrong_tokens_are_rejected(self):
        config = provider.Config(**self.config)
        for claims in ({"aud":"other"},{"iss":"wrong"},{"exp":store.now()-60},{"iat":store.now()-1000},
                       {"azp":"other"},{"events":{provider.LOGOUT_EVENT:{}}},{"aud":[CLIENT,"extra"]}):
            with self.assertRaises(HTTPException):
                provider.decode(config,[self.jwk],self.sign(nonce="test",**claims))
        invalid = self.sign(nonce="test").split(".")
        invalid[-1] = "AAAA"
        with self.assertRaises(HTTPException):
            provider.decode(config,[self.jwk],".".join(invalid))

    async def test_form_errors_and_stale_service_selection(self):
        body = dict(revision=(await self.info())["revision"],config=self.config)
        body["config"]["access"]["services"]=[99]
        # A stale saved selection must not lock the wizard before the access editor.
        await self.post("oidc/test",body)
        await self.post("oidc/test-signin",body,409)
        body["config"].update(access=dict(role="Administrator",services=None))
        await self.post("oidc/test-signin",body,400)
        body["config"].update(access={},mappings=[dict(group="owners",role="Administrator",services=None)])
        await self.post("oidc/test-signin",body,400)
        body["config"].update(creation=self.secret)
        failure = await self.post("oidc/test",body,422)
        self.assertNotIn(self.secret,str(failure))
        self.assertFalse((await self.info())["enabled"])

    async def test_delivery_waits_for_login_after_account_changes(self):
        await self.enable()
        client = await self.browser()
        await self.begin(client)
        self.assertEqual(await self.callback(client),"/")
        me = (await client.get("/api/me")).json()
        uid = me["id"]
        with store.db() as c:
            self.assertTrue(oidc.delivery_allowed(c,uid))
        await self.post("users",dict(action="disable",id=uid,revision=me["revision"]))
        await self.post("users",dict(action="enable",id=uid,revision=me["revision"]+1))
        with store.db() as c:
            self.assertFalse(oidc.delivery_allowed(c,uid))
        await self.begin(client)
        self.assertEqual(await self.callback(client),"/")
        with store.db() as c:
            self.assertTrue(oidc.delivery_allowed(c,uid))
            c.execute("UPDATE oidc_links SET verified_until=? WHERE uid=?",(store.now()-1,uid))
            self.assertFalse(oidc.delivery_allowed(c,uid))

    async def test_external_delivery_needs_a_live_session(self):
        await self.enable()
        client=await self.browser()
        await self.begin(client)
        self.assertEqual(await self.callback(client),"/")
        uid=(await client.get("/api/me")).json()["id"]
        with store.db() as c:
            self.assertTrue(oidc.delivery_allowed(c,uid))
        self.assertEqual((await client.post("/api/logout",headers={"X-Insightarr":"1"})).status_code,200)
        with store.db() as c:
            self.assertFalse(oidc.delivery_allowed(c,uid))

    async def test_userinfo_must_match_the_signed_subject(self):
        config=provider.Config(**dict(self.config,provider="OpenID Connect",mappings=[dict(group="operators")]))
        idp=provider.Provider(ISSUER+"authorize",ISSUER+"token",[self.jwk],False,ISSUER+"user")
        expected = secrets.token_urlsafe(24)
        async def fake(url,**kwargs):
            if url==idp.token:
                self.assertTrue(kwargs["data"]["client_secret"]==self.secret)
                return {"id_token":self.sign(nonce="nonce"),"access_token":expected}
            self.assertEqual(url,idp.userinfo)
            req=kwargs["auth"](httpx.Request("GET",url))
            self.assertTrue(req.headers["Authorization"]=="Bearer "+expected)
            return {"sub":subject,"groups":["operators"],"email":"private@example.test"}
        with patch.object(provider,"fetch",fake):
            subject="wrong"
            with self.assertRaises(HTTPException):
                await provider.exchange(config,idp,"code","verifier","nonce")
            subject=self.subject
            claims=await provider.exchange(config,idp,"code","verifier","nonce")
            self.assertEqual(config.grant(claims).group,"operators")
            self.assertNotIn("email",claims)

    async def test_legacy_admin_upgrade_starts_local_and_retains_encrypted_configuration(self):
        # A minimal pre-account database using the original password and salt.
        with store.db() as c:
            legacy=list(map(tuple,c.execute("SELECT k,v FROM settings WHERE k IN ('password','salt','operating_mode')")))
        original_key=(store.ROOT/"secret.key").read_bytes()
        root=store.ROOT/"legacy"
        root.mkdir()
        (root/"secret.key").write_bytes(original_key)
        with patch.object(store,"ROOT",root),patch.object(store,"DB",root/"legacy.db"),patch.object(main,"ROOT",root):
            db=sqlite3.connect(store.DB)
            try:
                db.execute("CREATE TABLE settings(k TEXT PRIMARY KEY, v TEXT NOT NULL)")
                db.executemany("INSERT INTO settings VALUES(?,?)",legacy)
                db.commit()
            finally:
                db.close()
            main.sessions.clear()
            store.init()
            self.assertEqual((await self.client.get("/api/auth/oidc")).json(),{})
            result=await self.post("auth",dict(password=self.pw))
            self.assertEqual(result["me"]["role"],"Administrator")
            self.local=self.client.cookies["sid"]
            await self.enable()
            store.init()
            with store.db() as c:
                self.assertEqual(c.execute("SELECT COUNT(*) FROM accounts").fetchone()[0],1)
                self.assertFalse(c.execute("PRAGMA foreign_key_check").fetchall())
                self.assertTrue(oidc.active(c))
                oidc.verify(c)
                self.assertTrue(oidc.read(c).secret==self.secret)
            self.assertNotIn(self.secret.encode(),store.DB.read_bytes())
