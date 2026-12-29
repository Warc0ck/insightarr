"""Private release regressions with disposable state and in-process receivers."""
import asyncio
import concurrent.futures
import datetime as dt
from contextlib import contextmanager
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import httpx
from fastapi import Response
from app import collector, main, oidc, rss, store, subscriptions, users
import test_release024
import test_users081


class Integrity(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = test_users081.Accounts.asyncSetUp
    browser = test_users081.Accounts.browser
    post = test_users081.Accounts.post
    person = test_users081.Accounts.person

    async def test_recipient_change_and_stale_personal_opt_in(self):
        client = await self.person()
        opt = dict(revision=1,id=1,alerts=True,reports=False)
        await self.post(client,"subscriptions",opt)
        with store.db() as c:
            c.execute("UPDATE subscriptions SET since=?",(self.stamp-10,))
            c.execute("UPDATE destinations SET rules=? WHERE id=1",
                      (json.dumps(dict(quietStart="23:00",quietEnd="07:00")),))
            subscriptions.queue(c,self.stamp)
            self.assertEqual(c.execute("SELECT count(*) FROM personal_delivery WHERE state='pending'").fetchone()[0],1)
        with patch.object(main.alert_actions,"pause",return_value=(True,"Quiet")):
            self.assertIsNone(subscriptions.reserve())
        with patch.object(main,"validate_url"):
            await self.post(self.admin,"destination/save",dict(id=1,revision=1,name="Channel",
                            kind="Webhook",target="https://other.invalid",alerts=False,recoveries=False))
        with patch.object(collector,"send") as send:
            await subscriptions.deliver()
            send.assert_not_called()
        with store.db() as c:
            self.assertEqual(c.execute("SELECT state FROM personal_delivery").fetchone()[0],"cancelled")
        await self.post(client,"subscriptions",opt,409)
        dest, = (await client.get("subscriptions")).json()["destinations"]
        self.assertFalse(dest["alerts"] or dest["reports"])
        await self.post(client,"subscriptions",dict(opt,revision=dest["revision"]))
        with store.db() as c:
            c.execute("UPDATE services SET name='https://private.invalid' WHERE id=1")
            c.execute("UPDATE incidents SET closed=? WHERE service=1",(store.now(),))
            c.execute("INSERT INTO incidents(service,code,opened) VALUES(1,'Stalled download',?)",(store.now()+1,))
        # Recipient changes preserve the 23:00–07:00 quiet window. Deliver
        # only in the next eligible daytime hour, regardless of the CI clock.
        stamp = store.now()+2
        while not 8 <= dt.datetime.fromtimestamp(stamp, subscriptions.rules.timezone()).hour < 22:
            stamp += 3600
        with patch.object(store,"now",return_value=stamp), patch.object(collector,"send") as send:
            await subscriptions.deliver()
            await subscriptions.deliver()
            send.assert_awaited_once()
            config,text=send.await_args.args
            self.assertEqual(config["target"],"https://other.invalid")
            self.assertNotIn("private",text)

    async def test_disabled_holds_and_scope_removal_cancels(self):
        client=await self.person()
        await self.post(client,"subscriptions",dict(id=1,revision=1,alerts=True,reports=False))
        with store.db() as c:
            c.execute("UPDATE subscriptions SET since=?",(self.stamp-10,))
            subscriptions.queue(c,self.stamp)
            c.execute("UPDATE destinations SET enabled=0 WHERE id=1")
        self.assertIsNone(subscriptions.reserve())
        with store.db() as c:
            self.assertEqual(c.execute("SELECT state FROM personal_delivery").fetchone()[0],"pending")
            c.execute("UPDATE destinations SET enabled=1 WHERE id=1")
            item=c.execute("SELECT owner,destination,event,service FROM personal_delivery").fetchone()
            self.assertIsInstance(subscriptions.prepare(c,item,self.stamp),tuple)
            c.execute("UPDATE accounts SET services='[]' WHERE id=2")
        self.assertIsNone(subscriptions.reserve())
        with store.db() as c:
            self.assertEqual(c.execute("SELECT state FROM personal_delivery").fetchone()[0],"cancelled")

    async def test_limited_daily_and_activity_history(self):
        client=await self.person("Custom",permissions=["reports","statistics"])
        await self.post(client,"subscriptions",dict(id=1,revision=1,alerts=False,reports=True))
        with store.db() as c:
            _,text=subscriptions.prepare(c,(2,1,"daily",None),self.stamp)
            self.assertIn("Events: Restricted",text)
            self.assertIn("Grabs: Restricted",text)
        self.assertEqual((await client.get("statistics?metric=events")).status_code,403)
        with store.db() as c:
            c.execute("""UPDATE accounts SET permissions='["activity"]' WHERE id=2""")
        window=f"&start={self.stamp-3600}&end={self.stamp}"
        self.assertEqual((await client.get("view?service=1")).status_code,403)
        self.assertEqual((await client.get("view?service=2"+window)).status_code,404)
        selected=await client.get("view?service=1"+window)
        self.assertEqual(selected.status_code,200)
        self.assertNotIn("PRIVATE_",selected.text)
        self.assertEqual([x["service"] for x in selected.json()["events"]],[1])

    async def test_subscription_revoked_while_waiting_for_write_lock(self):
        client=await self.person()
        loop=asyncio.get_running_loop()
        attempted=asyncio.Event()
        connect=store.db
        @contextmanager
        def observed():
            with connect() as db:
                db.set_trace_callback(lambda q: loop.call_soon_threadsafe(attempted.set)
                                      if q=="BEGIN IMMEDIATE" else None)
                yield db
        with connect() as blocker, patch.object(store,"db",side_effect=observed):
            blocker.execute("BEGIN IMMEDIATE")
            pending=asyncio.create_task(client.post("subscriptions",json=dict(
                id=1,revision=1,alerts=True,reports=True)))
            await asyncio.wait_for(attempted.wait(),5)
            self.assertFalse(pending.done())
            users.invalidate(2)
        self.assertEqual((await pending).status_code,401)
        with connect() as db:
            self.assertFalse(db.execute("SELECT 1 FROM subscriptions WHERE owner=2").fetchone())

    async def test_revoked_during_service_probe(self):
        started,release=asyncio.Event(),asyncio.Event()
        async def delayed(*args):
            started.set()
            await release.wait()
            return {"version":"1"}
        with patch.object(main,"probe",side_effect=delayed):
            attempt=asyncio.create_task(self.admin.post("services/save",json=dict(
                kind="Sonarr",name="Later",url="https://new.invalid",key="dummy")))
            await asyncio.wait_for(started.wait(),5)
            main.sessions.clear()
            release.set()
            self.assertEqual((await attempt).status_code,401)
        with store.db() as c:
            self.assertFalse(c.execute("SELECT 1 FROM services WHERE name='Later'").fetchone())

    async def test_destination_authority_after_validation(self):
        def revoke(*args):
            main.sessions.clear()
        with patch.object(main,"validate_url",side_effect=revoke):
            await self.post(self.admin,"destination/save",dict(name="Later",kind="Webhook",
                            target="https://new.invalid"),401)
        with store.db() as c:
            self.assertFalse(c.execute("SELECT 1 FROM destinations WHERE name='Later'").fetchone())

    async def test_duplicate_endpoints_and_oidc_revision(self):
        form=dict(kind="Sonarr",name="New",key="dummy",enabled=False)
        await self.post(self.admin,"services/save",dict(form,url="https://PRIVATE_internal.invalid:443/"),409)
        await self.post(self.admin,"services/save",dict(form,url="https://new.invalid/App"))
        await self.post(self.admin,"services/save",dict(form,name="Dot",url="https://NEW.invalid/App/."),409)
        await self.post(self.admin,"services/save",dict(form,name="Other",url="https://new.invalid/app"))
        previous=(await self.admin.get("oidc")).json()
        with store.db() as c:
            c.execute("UPDATE services SET name='Renamed' WHERE id=1")
            self.assertNotEqual(oidc.revision(c),previous["revision"])
        self.assertEqual(previous["configRevision"],(await self.admin.get("oidc")).json()["configRevision"])


class ManagedAuthority(unittest.IsolatedAsyncioTestCase):
    setUp = test_release024.Managed.setUp
    set_timer = test_release024.Managed.set_timer

    async def test_revocation_after_idle_check_does_not_change_plan_or_timers(self):
        with store.db() as c:
            uid=users.create_external(c,"owner","Owner","Administrator",None,True)
            before=rss.read(c)
        with patch.object(main,"sessions",{}):
            main.issue_session(Response(),uid)
            def revoke(*args):
                main.sessions.clear()
                return {}
            self.idle.side_effect=revoke
            async with httpx.AsyncClient(base_url="https://app.example.test/api/",
                    headers={"X-Insightarr":"1"},cookies={"sid":next(iter(main.sessions))},
                    transport=httpx.ASGITransport(app=main.app)) as client:
                response=await client.post("rss/control",json=self.req.model_dump())
                self.assertEqual(response.status_code,401)
        self.idle.assert_called()
        self.write.assert_not_called()
        with store.db() as c:
            self.assertEqual(rss.read(c),before)


class Snapshots(unittest.TestCase):
    def test_interruption_collision_and_legacy_retention(self):
        root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(store,"ROOT",root))
        self.enterContext(patch.object(store,"DB",root/"test.db"))
        store.init()
        folder=root/"backups"
        folder.mkdir(exist_ok=True)
        for i in range(7):
            (folder/f"snapshot-{1000000000+i}.db").touch()
        with patch.object(store.os,"link",side_effect=OSError):
            with self.assertRaises(OSError):
                store._snapshot()
        self.assertEqual(len(list(folder.glob("snapshot-*.db"))),7)
        with patch.object(store.time,"time_ns",return_value=1900000000000000000):
            with concurrent.futures.ThreadPoolExecutor(4) as pool:
                names=list(pool.map(lambda _:store._snapshot(),range(4)))
        self.assertEqual(len(set(names)),4)
        self.assertEqual(len(list(folder.glob("snapshot-*.db"))),7)
        self.assertTrue((folder/"snapshot-1000000004.db").exists())
        for name in names:
            db=sqlite3.connect(folder/name)
            self.addCleanup(db.close)
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0],"ok")
            self.assertIsNone(db.execute("PRAGMA foreign_key_check").fetchone())
            self.assertEqual((folder/name).stat().st_mode & 0o777,0o600)
