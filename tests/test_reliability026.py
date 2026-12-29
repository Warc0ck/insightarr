"""Operational acceptance using temporary SQLite databases and fake transports."""
import asyncio
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, MagicMock, AsyncMock

from fastapi import HTTPException
from app import admin, collector, main, operations, recovery, rss, rss_control, store


class Reliability(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        for key,value in (("ROOT",Path(temp.name)),("DB",Path(temp.name)/"test.db")):
            self.enterContext(patch.object(store,key,value))
        store.init()
        with store.db() as c:
            store.put(c, "operating_mode", "scheduling")
        self.t=store.now()
        self.info=dict(appName="Radarr",instanceName="North")
        self.url="http://fixture.invalid"
        with store.db() as c:
            c.execute("""INSERT INTO services(kind,name,url,token,revision,enabled,success)
                         VALUES('Radarr','North',?,?,'a',1,?)""",
                      (self.url,store.crypto().encrypt(b"old"),self.t))
            self.s=c.execute("SELECT * FROM services").fetchone()
            for name in ("slow","fast"):
                c.execute("INSERT INTO destinations(kind,name,config) VALUES('Webhook',?,?)",
                          (name,store.crypto().encrypt(json.dumps(dict(kind="Webhook",target=name)).encode())))

    def toggle(self,active):
        with store.db() as c:
            return collector.incident(c,self.s,"Service unavailable",active,reason="PRIVATE_RESPONSE")

    def test_short_outage_recurrence_and_downgrade(self):
        first=self.toggle(True)
        async def route(cfg,msg):
            if cfg["target"]=="slow":
                raise TimeoutError("PRIVATE_MESSAGE")
        with patch.object(collector,"send",side_effect=route):
            asyncio.run(collector.deliver())
        self.toggle(False)
        store.init()
        second=self.toggle(True)
        self.assertNotEqual(first,second)
        with store.db() as c:
            old=c.execute("""SELECT min(id) FROM outbox WHERE sent IS NULL AND due<=? AND attempts<5
                             GROUP BY destination""",(self.t+300,)).fetchall()
            self.assertEqual([r[0] for r in old],[3,4])
            cancelled=collector.view(c)["delivery"][-1]
            self.assertTrue(cancelled["cancelled"])
            self.assertEqual(cancelled["attempts"],1)
        for expected,incident in (("Recovery",first),("Alert",second)):
            rows=collector.ready_deliveries()
            self.assertEqual([(r["category"],r["incident_id"]) for r in rows],[(expected,incident)]*2)
            with patch.object(collector,"send",new_callable=AsyncMock):
                asyncio.run(collector.deliver())
        with store.db() as c:
            self.assertEqual(main.system_status()["pending"],0)
            history=operations.events(c,self.t+60,component="Notifications",desc=False)
            self.assertIn("superseded",history["rows"][1]["message"])
            self.assertNotIn("PRIVATE",json.dumps(history))

    def test_retry_order_and_restart(self):
        self.toggle(True)
        with patch.object(collector,"send",side_effect=TimeoutError()):
            asyncio.run(collector.deliver())
        with store.db() as c:
            collector.notify(c,"PRIVATE_BODY","Daily")
        store.init()
        self.assertEqual(collector.ready_deliveries(),[])
        with store.db() as c:
            c.execute("UPDATE outbox SET due=0")
        with patch.object(collector,"send",new_callable=AsyncMock):
            asyncio.run(collector.deliver())
        self.assertTrue(all(row["category"]=="Daily" for row in collector.ready_deliveries()))
        history=main.system_events(component="Notifications",desc=False)
        self.assertEqual(len(history["rows"]),6)
        self.assertNotIn("PRIVATE",json.dumps(history))

    def test_slow_channel_does_not_hold_collector_clock_or_other_channel(self):
        self.toggle(True)
        async def scenario():
            slow=asyncio.Event()
            committed=asyncio.Event()
            deliver=collector.deliver_one
            async def route(cfg,msg):
                if cfg["target"]=="slow":
                    slow.set()
                    await asyncio.Event().wait()

            async def delivered(row):
                # The transport returns before the background SQLite commit.
                # Only the fast worker can finish while the slow receiver waits.
                await deliver(row)
                committed.set()

            with patch.object(collector,"send",side_effect=route) as sender,patch.object(collector,"maintenance"), \
                 patch.object(collector,"deliver_one",side_effect=delivered), \
                 patch.object(collector,"collect",new_callable=AsyncMock),patch.object(rss,"tick"), \
                 patch.object(collector,"heartbeat",0),patch.object(rss,"heartbeat",0):
                jobs=[asyncio.create_task(fn()) for fn in (collector.delivery_loop,collector.loop,rss.loop)]
                try:
                    async with asyncio.timeout(4):
                        await slow.wait()
                        await committed.wait()
                        while not min(collector.heartbeat,rss.heartbeat):
                            await asyncio.sleep(.01)
                    self.assertEqual(main.system_status()["pending"],1)
                    self.assertEqual(sender.await_count,2)
                    with store.db() as c:
                        rows=c.execute("""SELECT d.name,o.sent IS NOT NULL,o.sending FROM outbox o
                                          JOIN destinations d ON o.destination=d.id ORDER BY d.name""")
                        self.assertEqual([tuple(r) for r in rows],[("fast",1,0),("slow",0,1)])
                finally:
                    for job in jobs:
                        job.cancel()
                    await asyncio.gather(*jobs,return_exceptions=True)
        asyncio.run(scenario())

    def test_identity_change_and_missing_name_are_rejected(self):
        with store.db() as c:
            c.execute("INSERT INTO service_identity VALUES(1,?)",(recovery.identity(self.info,self.url),))
        for info in (dict(self.info,instanceName="South"),dict(appName="Radarr")):
            data=dict(_identity=recovery.identity(info,self.url),version="1")
            with patch.object(collector,"probe",return_value=data.copy()),patch.object(rss_control,"reconcile") as match:
                asyncio.run(collector.collect(self.s))
                match.assert_not_called()
            with patch.object(main,"probe",return_value=data.copy()):
                for action in ("test","save"):
                    with self.assertRaises(HTTPException):
                        asyncio.run(main.connect(action,main.Service(id=1,name="North",kind="Radarr",
                            editVersion=collector.edit_version(self.s),url=self.url,key="different")))
        with store.db() as c:
            self.assertEqual(c.execute("SELECT token FROM services").fetchone()[0],self.s["token"])
            self.assertEqual(c.execute("SELECT count(*) FROM operations WHERE component='Collector'").fetchone()[0],1)

    def test_key_rotation_checks_saved_instance_and_stale_session(self):
        with store.db() as c:
            c.execute("INSERT INTO service_identity VALUES(1,?)",(recovery.identity(self.info,self.url),))
            plan=dict(mode="Recovery",version="v",rules={"1":dict(kind="Radarr",revision="a")},
                      original={"1":30},fallback={"1":45})
            store.put(c,"rss_plan",json.dumps(plan))
        request=recovery.Replacement(service=1,action="save",version="v",key="PRIVATE_KEY",
                                     editVersion=collector.edit_version(self.s))
        with patch.object(rss_control,"client") as client,patch.object(rss_control,"fetch") as fetch:
            old=client.return_value.__enter__.return_value
            old.get.return_value.status_code=401
            fetch.return_value=dict(self.info,instanceName="South")
            with self.assertRaises(HTTPException):
                main.replace_key(request)
            fetch.side_effect=[self.info,dict(rssSyncInterval=45),[dict(taskName="RssSync")]]*2
            self.assertFalse(main.replace_key(request.model_copy(update={"action":"test"}))["saved"])
            with store.db() as c:
                self.assertEqual(rss.read(c),plan)
            self.assertTrue(main.replace_key(request)["saved"])
            with self.assertRaises(HTTPException):
                main.replace_key(request)
            old.put.assert_not_called()
            old.post.assert_not_called()
        store.init()
        with store.db() as c:
            self.assertEqual(rss.read(c)["mode"],"Recovery")
            self.assertNotIn("PRIVATE_KEY",str(list(c.iterdump())))

    def test_watchdog_retention_stable_decision_and_privacy(self):
        for value in (True,True,False,False):
            operations.transition("collector",value)
        with store.db() as c:
            operations.record(c,"startup",stamp=self.t-91*86400)
            c.execute("INSERT INTO rss_slots VALUES(1,?,?, 'v','Submitted')",(self.t-420,self.t-420))
            c.execute("INSERT INTO rss_execution(service,due,state) VALUES(1,?,'Running')",(self.t-420,))
        ref=next(x["ref"] for x in main.system_status()["warnings"] if x["ref"])
        row=main.system_events(ref=ref)["rows"][0]
        self.assertIn("Unconfirmed",row["message"])
        self.assertEqual(row["severity"],"Warning")
        with store.db() as c:
            c.execute("UPDATE rss_execution SET state='Failed'")
        store.init()
        self.assertEqual(main.system_events(ref=ref,severity="Error")["total"],1)
        self.assertEqual(main.system_events(component="Collector")["total"],2)
        self.assertIsNone(main.system_status()["integrityAt"])
        admin.verify()
        collector.maintenance()
        self.assertTrue(main.system_status()["integrityOk"])
        with store.db() as c:
            self.assertFalse(c.execute("SELECT 1 FROM operations WHERE at<?",(self.t-90*86400,)).fetchone())
        with patch.object(store,"_snapshot",side_effect=OSError("PRIVATE_PATH")):
            with self.assertRaises(OSError):
                store.backup()
        self.assertEqual(main.system_events(component="Backup",severity="Error")["total"],1)
        self.assertNotIn("PRIVATE",json.dumps(main.system_events()))

    def test_stopped_collector_recovery_and_same_database_restart(self):
        async def watch_once():
            with patch.object(asyncio, "sleep", side_effect=asyncio.CancelledError):
                with self.assertRaises(asyncio.CancelledError):
                    await operations.watchdog()

        with patch.object(collector,"heartbeat",self.t-100),patch.object(rss,"heartbeat",self.t):
            asyncio.run(watch_once())
            stopped=main.system_status()
            self.assertTrue(any("heartbeat overdue" in w["message"] for w in stopped["warnings"]))
            self.assertEqual(main.health().status_code,503)
            store.init()
            asyncio.run(watch_once())
            self.assertEqual(main.system_events(component="Collector")["total"],1)
            collector.heartbeat=self.t
            asyncio.run(watch_once())
            self.assertEqual(main.health().status_code,200)
            self.assertFalse(main.system_status()["warnings"])
            events=main.system_events(component="Collector",desc=False)
            self.assertEqual([r["severity"] for r in events["rows"]],["Error","Info"])

    def test_blocked_slot_event_survives_peer_recovery(self):
        due=self.t//60*60
        minute=due//60%60
        with store.db() as c:
            c.execute("""INSERT INTO services(kind,name,revision,enabled,error)
                         VALUES('Radarr','South','b',1,'Unavailable')""")
            c.execute("UPDATE services SET success=?,snapshot=? WHERE id=1",
                      (due,json.dumps({"tasks":[{"key":"RssSync","interval":75}]})))
            rules={"1":dict(kind="Radarr",revision="a",minutes=[minute]),
                   "2":dict(kind="Radarr",revision="b",minutes=[(minute+30)%60])}
            plan=dict(mode="Managed",since=due-100,activated=due-100,version="qa",tz=rss.timezone(),
                      rules=rules,windows="",fallback={"1":75,"2":75},original={"1":30,"2":30})
            rss.store_plan(c,plan,due-100,"Activate")
            store.put(c,"rss_cursor",str(due-60))
        with patch.object(rss_control,"dispatch") as dispatch:
            rss.tick(due)
            dispatch.assert_not_called()
        warning=next(w for w in main.system_status()["warnings"] if w["ref"])
        self.assertEqual(warning["service"],1)
        with store.db() as c:
            c.execute("UPDATE services SET success=?,error=NULL WHERE id=2",(self.t,))
        store.init()
        row=main.system_events(service=1,component="Scheduler",ref=warning["ref"])["rows"][0]
        self.assertEqual(row["decision"],"Unavailable")
        self.assertIn("Blocking instance #2",row["reason"])
        self.assertEqual(main.system_events(service=2,ref=warning["ref"])["total"],0)
