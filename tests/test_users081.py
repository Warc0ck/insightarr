"""Cross-account privacy, revocation and deliveries on synthetic disposable databases."""
import asyncio
import json
from pathlib import Path
import secrets
import tempfile
import unittest
from unittest.mock import patch

import httpx
from app import admin, collector, external, main, store, subscriptions, users


class Accounts(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        for obj,key,value in ((store,"ROOT",root),(store,"DB",root/"t.db"),(main,"ROOT",root),
                              (main,"sessions",{}),(main,"attempts",main.deque()),(main,"auth_lock",asyncio.Lock())):
            self.enterContext(patch.object(obj,key,value))
        store.init()
        self.stamp=store.now()
        self.admin=self.browser()
        self.pw=secrets.token_urlsafe(21)
        await self.post(self.admin,"auth",dict(password=self.pw,code=(root/"setup-code").read_text(),mode="scheduling"))
        with store.db() as c:
            for i,(name,kind) in enumerate((("Allowed","Sonarr"),("PRIVATE_OTHER","Sonarr"),
                                           ("Client","qBittorrent"),("Library","Jellyfin"),
                                           ("Search","Prowlarr")),1):
                snap={"total":1,"queue":[]} if i==1 else {"total":92837,"source":"PRIVATE_MARKER"}
                c.execute("""INSERT INTO services(kind,name,enabled,checked,success,snapshot,token,url)
                    VALUES(?,?,1,?,?,?,?,?)""",(kind,name,self.stamp,self.stamp,json.dumps(snap),
                    store.crypto().encrypt(b"PRIVATE_KEY"),"https://PRIVATE_INTERNAL.invalid"))
                c.execute("INSERT INTO events VALUES(?,?,?,?,?)",(i,str(i),self.stamp-10,"grabbed" if i==1 else "PRIVATE_EVENT",""))
                c.execute("INSERT INTO incidents(service,code,opened) VALUES(?,?,?)",
                          (i,"Stalled download" if i==1 else "PRIVATE_INCIDENT",self.stamp))
            c.execute("INSERT INTO samples VALUES(3,?,92837,92837,92837)",(self.stamp-30,))
            c.execute("INSERT INTO service_links VALUES(2,3,'Required',1,'r')")
            c.execute("""INSERT INTO destinations(name,kind,config,alerts,rules) VALUES('Allowed inbox','Webhook',?,0,'{}')""",
                      (store.crypto().encrypt(b'{"kind":"Webhook","target":"PRIVATE_ADDRESS"}'),))
            c.execute("""INSERT INTO destinations(name,kind,config) VALUES('PRIVATE_DEST','Webhook',?)""",
                      (store.crypto().encrypt(b'{"kind":"Webhook"}'),))

    def browser(self):
        client=httpx.AsyncClient(base_url="http://test/api/",headers={"X-Insightarr":"1"},
                                 transport=httpx.ASGITransport(app=main.app))
        self.addAsyncCleanup(client.aclose)
        return client

    async def post(self,client,path,data,status=200):
        response=await client.post(path,json=data)
        self.assertEqual(response.status_code,status,path)
        return response.json()

    async def person(self,role="Viewer",services=(1,3,4,5),permissions=()):
        body=dict(action="save",role=role,username="newuser",services=list(services),
                  permissions=list(permissions),destinations=[1])
        issued=await self.post(self.admin,"users",body)
        client=self.browser()
        await self.post(client,"auth",dict(username="NEWUSER",password=issued["password"]))
        self.assertEqual((await client.get("view")).status_code,403)
        self.assertEqual((await client.get("account")).status_code,403)
        self.new=secrets.token_urlsafe(21)
        changed=await self.post(client,"account/password",dict(current=issued["password"],password=self.new,confirm=self.new))
        self.assertFalse(changed["me"]["temporary"])
        self.assertNotIn(issued["password"],(await self.admin.get("users")).text)
        self.assertNotIn(issued["password"],(await self.admin.get("audit")).text)
        return client

    async def test_mixed_services_and_two_instances(self):
        client=await self.person()
        stamp=self.stamp
        for path in ("view","view?light=true","view?service=1","service-map","review","timeline",
                     "overview/summary","views","ranges","anomalies","coverage","subscriptions",
                     "statistics?metric=events",f"performance?start={stamp-3600}&end={stamp}",
                     f"reports/summary?start={stamp-3600}&end={stamp}"):
            with self.subTest(path=path):
                res=await client.get(path)
                self.assertEqual(res.status_code,200)
                self.assertFalse(any(value in res.text for value in ("PRIVATE_",self.pw,self.new,'"total":92837')),path)
        data=(await client.get("view")).json()
        self.assertEqual([s["id"] for s in data["services"]],[1,3,4,5])
        self.assertEqual([s["service"] for s in data["events"]],[1])
        self.assertEqual(data["samples"],[])
        self.assertEqual(data["destinations"],[])
        for path in ("users","audit","access","system/status","system/events","mode","oidc","rss",
                     "configuration","annotations","reports/schedules","titles/queue?service=1","incidents/1/notes"):
            self.assertEqual((await client.get(path)).status_code,403,path)
        for path in ("view?service=2","view?overlap=2","view?service=999"):
            self.assertEqual((await client.get(path)).status_code,404)
        for path in ("users","service-map","backup","services/save","rss/control","rss/preview","refresh","incidents/1/manage",
                     "report-settings/test","access/create","mode","oidc/enable","demo/scenario"):
            await self.post(client,path,{},403)
        await self.post(client,"privacy",dict(showTitles=True,version=0),403)
        await self.post(client,"preferences",dict(filters={"Queue":{"query":"PRIVATE_TEXT"}}),422)
        self.assertEqual((await client.get("account")).json()["sessions"].__len__(),1)

    async def test_personal_scope_and_shared_ack(self):
        client=await self.person("Operator",permissions=["titles"])
        await self.post(client,"privacy",dict(showTitles=True,version=0))
        await self.post(client,"preferences",dict(filters={"Queue":{"status":"queued"}}))
        await self.post(client,"views",dict(revision=0,views=[dict(page="Queue",name="Own",pinned=True)]))
        before=(await client.get("view")).json()
        await self.post(client,"overview",dict(previous=before["overview"],panels=[]))
        inc=before["incidents"][0]
        self.assertEqual(inc["id"],1)
        await self.post(client,"incidents/1/manage",dict(action="note",revision=inc["revision"],text="PRIVATE_NOTE"),403)
        await self.post(client,"incidents/1/manage",dict(action="acknowledge",revision=inc["revision"]))
        await self.post(client,"incidents/1/dismiss",{})
        await self.post(client,"incidents/2/dismiss",{},404)
        self.assertTrue((await client.get("view")).json()["incidents"][0]["dismissed"])
        for user,flag in ((client,False),(self.admin,True)):
            node=(await user.get("service-map")).json()["nodes"][0]
            self.assertEqual(node["acknowledged"],flag)
        self.assertFalse((await self.admin.get("view")).json()["showTitles"])
        self.assertTrue((await self.admin.get("view")).json()["overview"])
        self.assertFalse((await self.admin.get("views")).json()["views"])
        self.assertEqual((await self.admin.get("preferences")).json()["filters"],{})
        with patch.object(main,"fetch") as fetch:
            self.assertEqual((await client.get("titles/queue?service=2")).status_code,404)
            self.assertEqual((await client.get("titles/torrents?service=3")).status_code,404)
            self.assertFalse(fetch.called)
        self.assertIn("passed",admin.verify())
        store.init()
        self.assertEqual((await client.get("views")).json()["views"][0]["name"],"Own")

    async def test_revocation_and_no_services(self):
        client=await self.person(services=())
        self.assertEqual((await client.get("view")).json()["services"],[])
        self.assertFalse((await client.get("service-map")).json()["links"])
        self.assertEqual((await client.get("review")).json()["total"],0)
        self.assertEqual((await client.get("reports/summary?start=%d&end=%d"%(self.stamp-100,self.stamp))).json()["serviceCount"],0)
        row=(await client.get("me")).json()
        changed=dict(id=row["id"],revision=row["revision"],action="disable")
        self.assertEqual((await self.admin.get("view",headers={"X-Insightarr-Session":row["privacySession"]})).status_code,401)
        await self.post(self.admin,"users",changed)
        await self.post(self.admin,"users",changed,409)
        self.assertEqual((await client.get("view")).status_code,401)
        await self.post(client,"auth",dict(username="newuser",password=self.new),401)
        changed.update(action="enable",revision=row["revision"]+1)
        await self.post(self.admin,"users",changed)
        await self.post(client,"auth",dict(username="newuser",password=self.new))
        changed.update(action="delete",revision=row["revision"]+2)
        await self.post(self.admin,"users",changed)
        self.assertEqual((await client.get("view")).status_code,401)
        self.assertEqual((await self.admin.get("view")).status_code,200)

    async def test_last_admin_and_expiry(self):
        first=dict(id=1,revision=1)
        for action in ("disable","delete","reset","save"):
            await self.post(self.admin,"users",dict(first,action=action,username="admin",role="Viewer"),409)
        user=await self.post(self.admin,"users",dict(action="save",username="second",role="Administrator"))
        await self.post(self.admin,"users",dict(first,action="disable"),409)
        with store.db() as c:
            c.execute("UPDATE accounts SET temporary=1 WHERE username='second'")
        await self.post(self.browser(),"auth",dict(username="second",password=user["password"]),401)
        self.assertEqual((await self.admin.get("users")).status_code,200)

    async def test_recheck_before_delivery(self):
        client=await self.person()
        await self.post(client,"subscriptions",dict(revision=1,id=2,reports=True,alerts=True),403)
        await self.post(client,"subscriptions",dict(revision=1,id=1,reports=True,alerts=True))
        with store.db() as c:
            c.execute("UPDATE subscriptions SET since=?",(self.stamp-5,))
            subscriptions.queue(c,self.stamp)
            items=c.execute("SELECT owner,destination,event,service FROM personal_delivery WHERE service IS NOT NULL").fetchall()
            self.assertEqual([i[3] for i in items],[1])
            allowed=[subscriptions.prepare(c,i,self.stamp) for i in items]
            self.assertEqual(sum(bool(x) for x in allowed),1)
            daily=subscriptions.prepare(c,(2,1,"daily",None),self.stamp)
            self.assertIn("Events: 1",daily[1])
            c.execute("UPDATE accounts SET services='[]' WHERE id=2")
        self.assertIsNone(subscriptions.reserve())
        with store.db() as c:
            self.assertIsNone(subscriptions.prepare(c,(2,1,"daily",None),self.stamp))
            self.assertFalse(c.execute("PRAGMA foreign_key_check").fetchall())

    async def test_only_unique_scoped_evidence_is_visible(self):
        client=await self.person()
        def snapshot(c,sid,data):
            c.execute("UPDATE services SET snapshot=? WHERE id=?",(json.dumps(data),sid))
        with store.db() as c:
            snapshot(c,1,dict(queue=[dict(ref="PUBLIC_REF",item=7)],total=1))
            snapshot(c,2,dict(queue=[dict(ref="PRIVATE_REF",item=2)]))
            snapshot(c,3,dict(total=92837,torrents={
                "PUBLIC_REF":dict(_item=18,speed=41,progress=0.25,title="PRIVATE_TITLE"),
                "PRIVATE_REF":dict(_item=19,speed=92837,progress=0.75)}))
        res=await client.get("view?light=true")
        for marker in ("PUBLIC_REF","PRIVATE","92837","_item"):
            self.assertNotIn(marker,res.text)
        self.assertEqual(res.json()["queue"][0]["transfer"],{"speed":41,"progress":0.25})
        self.assertEqual(len((await client.get("service-map")).json()["links"]),1)
        with store.db() as c:
            snapshot(c,2,dict(queue=[dict(ref="PUBLIC_REF",item=2)]))
        self.assertNotIn("transfer",(await client.get("view?light=true")).json()["queue"][0])
        self.assertFalse((await client.get("service-map")).json()["links"])
        with store.db() as c:
            snapshot(c,2,{})
            c.execute("INSERT INTO services(kind,name,enabled,snapshot) SELECT kind,'PRIVATE_CLIENT',1,snapshot FROM services WHERE id=3")
        self.assertFalse((await client.get("service-map")).json()["links"])

    async def test_named_admin_recovery_and_audit_retention(self):
        client=await self.person("Administrator")
        reset=secrets.token_urlsafe(21)
        with store.db() as c:
            c.execute("UPDATE audit_events SET at=?",(self.stamp-91*86400,))
        await main.local_account("reset-password:newuser",reset)
        self.assertEqual((await client.get("view")).status_code,401)
        self.assertEqual((await self.admin.get("view")).status_code,200)
        await self.post(client,"auth",dict(username="newuser",password=self.new),401)
        await self.post(client,"auth",dict(username="newuser",password=reset))
        with store.db() as c:
            rows=list(map(tuple,c.execute("SELECT at,actor,action,target,result FROM audit_events")))
            self.assertEqual(min(r[0] for r in rows)>=self.stamp,True)
            self.assertIn(("system","Local recovery","2"),[r[1:4] for r in rows])
            for marker in ("newuser",reset,self.new,self.pw):
                self.assertNotIn(marker,str(rows))
        self.assertIn("passed",admin.verify())

    async def test_deletion_removes_personal_rows_and_keeps_history(self):
        client=await self.person()
        await self.post(client,"views",dict(revision=0,views=[dict(page="Queue",name="Own",pinned=True)]))
        await self.post(client,"subscriptions",dict(revision=1,id=1,alerts=True,reports=True))
        await self.post(client,"incidents/1/dismiss",{})
        await client.get("review")
        me=(await client.get("me")).json()
        await self.post(self.admin,"users",dict(action="delete",id=2,revision=me["revision"]))
        with store.db() as c:
            for table in ("personal","dismissals","subscriptions","personal_delivery","review_positions","review_retention"):
                self.assertFalse(c.execute(f"SELECT 1 FROM {table} WHERE owner=2").fetchone(),table)
            self.assertEqual(c.execute("SELECT count(*) FROM incidents").fetchone()[0],5)
            self.assertTrue(c.execute("SELECT 1 FROM audit_events WHERE actor='user:2'").fetchone())
            self.assertFalse(c.execute("PRAGMA foreign_key_check").fetchall())

    async def test_untrusted_path_and_invalid_grants(self):
        await self.post(self.admin,"incidents/PRIVATE_INPUT/dismiss",{},422)
        self.assertNotIn("PRIVATE_INPUT",(await self.admin.get("audit")).text)
        for flag in ("titles","generate","acknowledge"):
            await self.post(self.admin,"users",dict(action="save",username="test",role="Custom",permissions=[flag]),400)

    async def test_hidden_favorite_survives_scope_change(self):
        client=await self.person()
        await self.post(client,"views",dict(revision=0,views=[dict(page="Monitoring",service=1,name="PRIVATE_SHORTCUT")]))
        with store.db() as c:
            c.execute("UPDATE accounts SET services='[]' WHERE id=2")
        before=(await client.get("views")).json()
        self.assertEqual(before["views"],[])
        result=await self.post(client,"views",dict(revision=before["revision"],views=[dict(page="Overview",name="Own")]))
        self.assertNotIn("PRIVATE_SHORTCUT",str(result))
        with store.db() as c:
            c.execute("UPDATE accounts SET services='[1]' WHERE id=2")
        self.assertEqual({v["name"] for v in (await client.get("views")).json()["views"]},{"Own","PRIVATE_SHORTCUT"})

    async def test_private_webhook_payload_recheck_and_single_delivery(self):
        client=await self.person()
        await self.post(client,"subscriptions",dict(revision=1,id=1,alerts=True,reports=False))
        with store.db() as c:
            c.execute("UPDATE subscriptions SET since=?",(self.stamp-10,))
            config=dict(kind="Webhook",target="https://inbox.invalid",secret=secrets.token_urlsafe(16))
            c.execute("UPDATE destinations SET config=? WHERE id=1",(store.crypto().encrypt(json.dumps(config).encode()),))
        seen=[]
        def receiver(request):
            seen.append(json.loads(request.content))
            return httpx.Response(200)
        factory=httpx.AsyncClient
        def isolated(**options):
            return factory(transport=httpx.MockTransport(receiver),**options)
        with patch.object(collector,"validate_url"),patch.object(httpx,"AsyncClient",side_effect=isolated):
            await subscriptions.deliver()
            await subscriptions.deliver()
        self.assertEqual(seen,[{"message":"Insightarr · Alert · Allowed\nStalled download"}])
        with store.db() as c:
            self.assertEqual(c.execute("SELECT state FROM personal_delivery").fetchone()[0],"sent")
            self.assertNotIn(config["secret"],"".join(c.iterdump()))

    async def test_simultaneous_last_admin_protection(self):
        second=await self.person("Administrator")
        rows=(await self.admin.get("users")).json()["users"]
        async def disable(client,uid):
            current=next(row for row in rows if row["id"]==uid)
            return (await client.post("users",json=dict(action="disable",id=uid,revision=current["revision"]))).status_code
        statuses=await asyncio.gather(disable(self.admin,2),disable(second,1))
        self.assertEqual(statuses.count(200),1)
        self.assertTrue(set(statuses)<={200,401,403,409})
        with store.db() as c:
            users.assert_admin(c)
            self.assertEqual(c.execute("SELECT count(*) FROM accounts WHERE enabled=1").fetchone()[0],1)

    async def test_managed_plan_survives_migration_and_account_lifecycle(self):
        from app import rss, rss_control
        with store.db() as c:
            # The pre-account store has the original password and personal settings.
            c.execute("DELETE FROM accounts")
            c.execute("DELETE FROM sqlite_sequence WHERE name='accounts'")
            c.execute("UPDATE services SET revision='test' WHERE id=1")
            rule=dict(service=1,minutes="05,35")
            plan=rss.build(c,rss.Settings(version="",enabled=True,rules=[rule],windows=""),self.stamp)
            plan.update(mode="Managed",activated=self.stamp,original={"1":30},fallback=rss_control.minimum_fallbacks(plan))
            rss.store_plan(c,plan,self.stamp,"Activate")
            before=store.get(c,"rss_plan")
        with patch.object(rss_control,"write_interval",side_effect=AssertionError("Unexpected timer write")):
            store.init()
            main.sessions.clear()
            await self.post(self.admin,"auth",dict(username="admin",password=self.pw))
            client=await self.person()
            me=(await client.get("me")).json()
            await self.post(client,"logout",{})
            await self.post(self.admin,"users",dict(action="delete",id=2,revision=me["revision"]))
            with store.db() as c:
                self.assertEqual(store.get(c,"rss_plan"),before)
                self.assertEqual(rss.read(c)["original"],{"1":30})
                self.assertEqual(rss.read(c)["fallback"],{"1":45})
