"""Private temporary volumes, artificial time and in-process requests only."""
import asyncio
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi import HTTPException
import httpx
from pydantic import ValidationError

from app import admin, collector, demo, main, modes, report_metrics, rss, store, trickplay


class DemoTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(store, "ROOT", root))
        self.enterContext(patch.object(store, "DB", root / "demo.db"))
        self.enterContext(patch.dict(os.environ, INSIGHTARR_DEMO="false", TZ="UTC"))
        self.enterContext(patch.object(main, "sessions", {}))
        self.enterContext(patch.object(collector, "heartbeat", 0))
        self.enterContext(patch.object(rss, "heartbeat", 0))
        self.time = 1_798_000_000
        for mod in (main, store, collector):
            self.enterContext(patch.object(mod, "now", lambda: self.time))
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("Outbound network")))
        self.enterContext(patch.object(collector, "probe", side_effect=AssertionError("Service read")))
        self.enterContext(patch.object(collector, "send", side_effect=AssertionError("Delivery")))

    def start(self):
        store.init()
        with store.db() as c:
            c.execute("BEGIN IMMEDIATE")
            modes.register(c, "demo")
            store.put(c, "password", "synthetic")
            store.put(c, "salt", "synthetic")

    def snapshot(self):
        with store.db() as c:
            view = collector.view(c)
            self.assertEqual(len(view["services"]), 7)
            self.assertTrue(all(not s["url"] for s in view["services"]))
            self.assertEqual(view["destinations"], [])
            self.assertFalse(view["pending"])
            self.assertFalse(c.execute("SELECT 1 FROM outbox").fetchone())
            self.assertEqual(rss.read(c), {})
            self.assertFalse(c.execute("PRAGMA foreign_key_check").fetchall())
            return view

    def test_force_demo_start_reset_retains_account_and_no_live_configuration(self):
        os.environ["INSIGHTARR_DEMO"] = "true"
        store.init()
        with store.db() as c:
            self.assertEqual(store.get(c, "operating_mode"), "demo_setup")
            with self.assertRaises(HTTPException):
                modes.register(c, "scheduling")
        self.start()
        self.snapshot()
        store.init()
        demo.tick()
        rev = demo.controls()["revision"]
        with self.assertRaises(HTTPException):
            demo.scenario(demo.Scenario(action="reset", revision=rev))
        demo.scenario(demo.Scenario(action="offline"))
        with self.assertRaises(HTTPException):
            demo.scenario(demo.Scenario(action="reset", revision=rev, confirm=True))
        self.assertIn("Service unavailable", self.active())
        demo.scenario(demo.Scenario(action="reset", revision=demo.controls()["revision"], confirm=True))
        self.assertNotIn("Service unavailable", self.active())
        with store.db() as c:
            self.assertEqual(store.get(c, "password"), "synthetic")
            self.assertEqual(store.get(c, "operating_mode"), "demo")
            self.assertTrue(all(not store.crypto().decrypt(token) for token, in c.execute("SELECT token FROM services")))
        admin._verify()

    def active(self):
        return {r["code"] for r in self.snapshot()["incidents"] if not r["closed"]}

    def test_history_reports_queue_live_simulation_and_recovery(self):
        self.start()
        view = self.snapshot()
        self.assertTrue(view["queue"] and view["events"] and view["gaps"])
        progress = {q["service"]: q["progress"] for q in view["queue"]}
        with store.db() as c:
            start = self.time//60*60 - 30*86400
            self.assertEqual(c.execute("SELECT min(minute) FROM coverage_minutes").fetchone()[0], start)
            self.assertEqual(c.execute("SELECT count(*) FROM rss_slots").fetchone()[0], 30*24*3)
            self.assertTrue(all(r["outcome"] in ("Would run", "Blackout") for r in rss.report(c, self.time)["recent"]))
            summary = report_metrics.calculate(c, self.time-86400, self.time)
            values = {row["id"]: row["current"] for row in summary["metrics"]}
            for key in ("rss.starts", "library.scans", "library.trickplay", "downloads.imports", "incidents.opened",
                        "byparr.timeouts", "transfers.downloaded"):
                self.assertGreater(values[key], 0, key)
            self.assertTrue(any(r["task"] == "Trickplay" for r in trickplay.report(c, 5, 24, "", self.time)["runs"]))
        self.time += 10
        demo.tick()
        self.assertEqual(collector.heartbeat, self.time)
        self.assertEqual(rss.heartbeat, self.time)
        self.assertNotEqual(progress, {q["service"]: q["progress"] for q in self.snapshot()["queue"]})
        for action in ("offline", "stalled", "timeout", "conflict", "scan", "trickplay"):
            demo.scenario(demo.Scenario(action=action))
        self.assertTrue({"Byparr timeouts", "Queue warning", "Service unavailable"} <= self.active())
        view = self.snapshot()
        self.assertTrue(any(r["secs"] == 0 for r in view["estimates"]))
        self.assertEqual(len([r for r in view["tasks"] if r.get("state")=="Running"]), 2)
        stalled = next(q["progress"] for q in view["queue"] if q["warning"])
        self.time += 10
        demo.tick()
        self.assertEqual(stalled, next(q["progress"] for q in self.snapshot()["queue"] if q["warning"]))
        demo.scenario(demo.Scenario(action="recover"))
        self.assertFalse({"Queue warning", "Service unavailable"} & self.active())
        self.time += 90
        demo.tick()
        self.assertFalse(any(r.get("state")=="Running" for r in self.snapshot()["tasks"]))
        self.time += 3600
        demo.tick()
        self.snapshot()

    def test_mode_guards_and_mixed_storage_fail_closed(self):
        store.init()
        with store.db() as c:
            modes.register(c, "monitoring")
            c.execute("INSERT INTO services(kind,name,enabled,revision) VALUES('Jellyfin','Reserved',1,'x')")
        with self.assertRaises(RuntimeError), patch.dict(os.environ, INSIGHTARR_DEMO="true"):
            store.init()
        with self.assertRaises(HTTPException):
            demo.controls()
        with self.assertRaises(HTTPException):
            demo.scenario(demo.Scenario(action="reset", confirm=True))
        with store.db() as c:
            store.put(c, "operating_mode", "demo")
            with self.assertRaises(HTTPException):
                demo.seed(c)
            self.assertEqual(c.execute("SELECT name FROM services").fetchone()[0], "Reserved")
        with self.assertRaises(ValidationError):
            demo.Scenario(action="offline", url="https://invalid.invalid")

    def test_authenticated_demo_isolated_routes(self):
        self.start()

        async def exercise():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app),
                                         base_url="http://demo.invalid", headers={"X-Insightarr":"1"}) as client:
                self.assertEqual((await client.get("/api/demo/state")).status_code, 401)
                with store.db() as account_db:
                    account_db.execute("INSERT OR IGNORE INTO accounts(id,username,role) VALUES(1,'fixture','Administrator')")
                main.sessions["demo-only"] = {"uid":1,"expires":self.time+300, "ref":"demo"}
                client.cookies.set("sid", "demo-only")
                self.assertEqual((await client.get("/api/demo/state")).status_code, 200)
                for path in ("services/test", "services/save", "rss", "rss/control", "rss/recovery", "titles/videos",
                             "destination/test", "destination/save", "report-settings/test", "access/create"):
                    self.assertEqual((await client.post("/api/"+path, json={})).status_code, 403, path)
                self.assertEqual((await client.get("/api/titles/queue")).status_code, 403)
                self.assertEqual((await client.post("/api/demo/scenario", json={"action":"offline"})).status_code, 200)
                self.assertEqual((await client.post("/api/demo/scenario", json={"action":"invalid"})).status_code, 422)
        asyncio.run(exercise())
        self.assertIn("Service unavailable", self.active())
