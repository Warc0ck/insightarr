"""Installation boundaries and recovery with isolated databases and synthetic clients."""
import asyncio
import json
from contextlib import ExitStack, nullcontext
from pathlib import Path
import secrets
import tempfile
import unittest
from unittest.mock import patch

import httpx
from fastapi import HTTPException, Response

from app import admin, collector, main, modes, recovery, rss, rss_control as ctl, store


class Modes(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for obj, key, value in ((store,"ROOT",root),(main,"ROOT",root),(store,"DB",root/"test.db"),
                                (main,"sessions",{}),(main,"attempts",main.deque()),
                                (main,"auth_lock",asyncio.Lock())):
            self.enterContext(patch.object(obj,key,value))
        store.init()
        self.creds = dict(password=secrets.token_urlsafe(20),code=(root/"setup-code").read_text())

    def setup_mode(self, mode):
        asyncio.run(main.login(main.Credentials(**self.creds,mode=mode),Response()))

    def request(self, mode):
        return modes.Change(**{**{k:v for k,v in modes.status().items() if k!="timers"},
                               "mode":mode,"confirm":True})

    def test_existing_managed_and_recovery_persist(self):
        for state in ("Off","Dry Run","Managed","Recovery"):
            with store.db() as c:
                c.execute("DELETE FROM settings WHERE k='operating_mode'")
                store.put(c,"rss_plan",json.dumps(dict(mode=state,version="old")))
            store.init()
            self.assertEqual(modes.status()["mode"],"scheduling")
            self.assertEqual(modes.status()["rss"],state)

    def test_choice_required_and_dry_run_to_monitoring(self):
        with self.assertRaises(HTTPException):
            self.setup_mode(None)
        self.setup_mode("scheduling")
        stale = self.request("monitoring")
        with store.db() as c:
            store.put(c,"rss_plan",json.dumps(dict(mode="Dry Run",version="first",tz="UTC",
                       rules={"1":{"minutes":[10],"kind":"Sonarr"}},windows="")))
        with self.assertRaises(HTTPException):
            modes.change(stale)
        modes.change(self.request("monitoring"))
        store.init()
        self.assertEqual(modes.status()["rss"],"Off")
        with store.db() as c:
            self.assertEqual(rss.read(c)["rules"]["1"]["minutes"],[10])
        modes.change(self.request("scheduling"))
        self.assertEqual(modes.status()["rss"],"Off")

    def test_monitoring_only_blocks_even_direct_calls(self):
        self.setup_mode("monitoring")
        with patch.object(ctl,"clients",side_effect=AssertionError):
            with self.assertRaises(ctl.Refused):
                ctl.switch("activate","any")
            with self.assertRaises(ctl.Refused):
                ctl.switch("restore","any")
            with store.db() as c, self.assertRaises(ValueError):
                rss.save(c,rss.Settings(enabled=False,windows="",version="",rules=[]),store.now())
            rss.tick(store.now())
            ctl.dispatch("irrelevant",1,store.now())
        self.assertEqual(modes.status()["mode"],"monitoring")
        self.assertTrue(admin.verify())

    def test_unresolved_name_only_allows_partial_restoration(self):
        self.setup_mode("scheduling")
        rules = {}
        with store.db() as c:
            for i, kind in enumerate(("Radarr", "Sonarr"), 1):
                c.execute("INSERT INTO services(kind,name,enabled,revision) VALUES(?,?,1,'v')", (kind,kind))
                rules[str(i)] = dict(kind=kind,revision="v",minutes=[15*i])
        plan = dict(mode="Managed",version="v",tz="UTC",rules=rules,windows="",
                    original={"1":30,"2":15},fallback={"1":75,"2":75})
        ctl.record(plan)

        def open_client(row):
            if row["id"] == 1:
                raise ctl.Invalid("Unresolved")
            return nullcontext("2")

        with patch.object(recovery,"check_identity"), patch.object(ctl,"client",side_effect=open_client), ExitStack() as stack, \
             patch.object(ctl,"write_interval") as write, \
             patch.object(ctl,"fetch",return_value=dict(rssSyncInterval=15)):
            with self.assertRaises(ctl.Invalid):
                ctl.clients(stack,plan)
            with self.assertRaises(HTTPException):
                modes.change(self.request("monitoring"))
            write.assert_called_once_with("2",75,15)
            self.assertEqual(modes.status()["rss"],"Recovery")
            with store.db() as c:
                self.assertEqual(rss.read(c)["restored"],["2"])

    def test_interrupted_restore_stays_suspended_until_verified(self):
        self.setup_mode("scheduling")
        rules={"1":dict(kind="Radarr",minutes=[15]),"2":dict(kind="Sonarr",minutes=[35])}
        ctl.record(dict(mode="Managed",version="active",tz="UTC",rules=rules,windows="",
                        original={"1":30,"2":15},fallback={"1":75,"2":75}))
        timers={"1":75,"2":75}
        def write(sid, before, after):
            if sid=="2" and timers["2"]==75:
                raise TimeoutError
            timers[sid]=after
        with patch.object(ctl,"clients",return_value={i:i for i in timers}), \
             patch.object(recovery,"check_identity"),patch.object(ctl,"write_interval",side_effect=write), \
             patch.object(ctl,"fetch",side_effect=lambda sid,_:dict(rssSyncInterval=timers[sid])):
            stale = self.request("monitoring")
            with self.assertRaises(HTTPException):
                modes.change(stale)
            store.init()
            self.assertEqual((modes.status()["mode"],modes.status()["rss"]),("scheduling","Recovery"))
            with self.assertRaises(HTTPException):
                modes.change(stale)
            timers["2"]=15
            modes.change(self.request("monitoring"))
            self.assertEqual((modes.status()["mode"],modes.status()["rss"]),("monitoring","Off"))
            self.assertEqual(timers,{"1":30,"2":15})

    def test_monitoring_prunes_decisions_strictly_older_than_ninety_days(self):
        self.setup_mode("monitoring")
        stamp = 1800000000
        cutoff = stamp - 90*86400
        with store.db() as c:
            c.execute("INSERT INTO services(kind,name) VALUES('Radarr','Sample')")
            c.executemany("INSERT INTO rss_slots VALUES(1,?,?,'old','Unconfirmed')",
                          [(cutoff+t,cutoff+t) for t in (-60,0,60)])
        with patch.object(collector,"now",return_value=stamp):
            collector.maintenance()
        with store.db() as c:
            self.assertEqual([r[0] for r in c.execute("SELECT due FROM rss_slots ORDER BY due")],
                             [cutoff,cutoff+60])

    def test_incomplete_dispatch_and_legacy_rollback(self):
        self.setup_mode("monitoring")
        with store.db() as c:
            store.put(c,"rss_plan",json.dumps(dict(mode="Managed",version="old",rules={},windows="",tz="UTC")))
            c.execute("INSERT INTO services(kind,name) VALUES('Sonarr','Test')")
            store.put(c,"rss_cursor",str(store.now()-120))
            c.execute("INSERT INTO rss_slots VALUES(1,1,1,'old','Sending')")
        store.init()
        self.assertEqual((modes.status()["mode"],modes.status()["rss"]),("scheduling","Recovery"))
        with self.assertRaises(HTTPException):
            modes.change(self.request("monitoring"))
        rss.tick(store.now())
        with store.db() as c:
            self.assertEqual(c.execute("SELECT outcome FROM rss_slots").fetchone()[0],"Unconfirmed")

    def test_old_volume_missing_database_forbids_demo(self):
        store.DB.unlink()
        with patch.dict("os.environ",{"INSIGHTARR_DEMO":"true"}), self.assertRaises(RuntimeError):
            store.init()
        self.assertFalse(store.DB.exists())
        store.init()
        self.assertFalse(main.setup()["allowDemo"])
        with self.assertRaises(HTTPException):
            self.setup_mode("demo")

    def test_installation_mode_is_not_changed_by_login(self):
        self.setup_mode("monitoring")
        asyncio.run(main.login(main.Credentials(password=self.creds["password"],mode="scheduling"),Response()))
        self.assertEqual(modes.status()["mode"],"monitoring")

    def test_demo_cannot_replace_live_volume(self):
        self.setup_mode("monitoring")
        with patch.dict("os.environ",{"INSIGHTARR_DEMO":"true"}), self.assertRaises(RuntimeError):
            store.init()
        self.assertEqual(modes.status()["mode"],"monitoring")

    def test_demo_blocks_outbound_paths_and_normal_setup(self):
        async def run():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app),
                headers={"X-Insightarr":"1"},base_url="http://test") as client:
                self.assertEqual((await client.post("/api/auth",json=dict(**self.creds,mode="demo"))).status_code,200)
                for action in ("services/test","services/save","destination/test","report-settings/test",
                               "access/create","rss","rss/control","rss/preview","rss/recovery","titles/videos"):
                    self.assertEqual((await client.post("/api/"+action,json={})).status_code,403)
                self.assertEqual((await client.get("/api/titles/queue")).status_code,403)
                self.assertEqual((await client.get("/api/view")).json()["operatingMode"],"demo")
                self.assertEqual((await client.post("/api/mode",json=self.request("scheduling").model_dump())).status_code,409)
        with patch("socket.getaddrinfo",side_effect=AssertionError):
            asyncio.run(run())
