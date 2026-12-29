"""Navigation reads, shared shortcuts and old-image compatibility on disposable data."""
import asyncio
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi import HTTPException
import httpx
from pydantic import ValidationError

from app import admin, collector, main, notification_rules as clocks, saved_views, store


class Dashboard(unittest.TestCase):
    def setUp(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(store, "ROOT", path))
        self.enterContext(patch.object(store, "DB", path / "lab.db"))
        self.enterContext(patch.dict(os.environ, TZ="Europe/Helsinki"))
        self.enterContext(patch.object(main, "sessions", {}))
        self.now = clocks.local_stamp("2026-10-25T10:00")
        for mod in (main, store, collector):
            self.enterContext(patch.object(mod, "now", lambda: self.now))
        store.init()
        with store.db() as c:
            for i, kind in enumerate(("Sonarr", "Sonarr", "Jellyfin", "qBittorrent", "Prowlarr", "Byparr"), 1):
                c.execute("""INSERT INTO services(kind,name,enabled,token,revision,url,success,checked)
                             VALUES(?,?,1,?,'v','https://fixture.invalid',?,?)""",
                          (kind, f"Source {i}", store.crypto().encrypt(b"synthetic"), self.now, self.now))

    def put(self, revision, *views):
        return main.save_views(saved_views.Collection(revision=revision, views=list(views)))

    def test_shared_order_revision_rename_removal_backup_and_restore(self):
        one = dict(page="Statistics", metric="alerts", service=2, period="night", name="Night alerts",
                   filters=dict(alert="Service unavailable"), pinned=True)
        two = dict(page="Timeline", services=[1, 2], period="fixed", start=self.now-3600, end=self.now,
                   name="Fixed window", pinned=True)
        self.assertEqual(main.read_views(), dict(revision=0, views=[]))
        first = self.put(0, one, two)
        a, b = first["views"]
        with self.assertRaises(HTTPException) as stale:
            self.put(0)
        self.assertEqual(stale.exception.status_code, 409)
        self.assertEqual(self.put(1, a, b), first)
        with store.db() as c:
            c.execute("UPDATE services SET name='Renamed' WHERE id=2")
        self.assertEqual(main.read_views(), first)
        second = self.put(1, b, dict(a, pinned=False, name="Morning"))
        self.assertEqual([v["id"] for v in second["views"]], [b["id"], a["id"]])
        self.assertEqual(second["revision"], 2)
        store.init()
        self.assertEqual(main.read_views(), second)
        backup = store.ROOT / "backups" / store.backup()
        with patch.object(store, "DB", backup):
            admin._verify()
            self.assertEqual(main.read_views(), second)
            with store.db() as c:
                contents = "\n".join(c.iterdump())
                for word in ("Night alerts", "Fixed window", "Morning"):
                    self.assertNotIn(word, contents)
        with store.db() as c:
            c.execute("DELETE FROM services WHERE id=2")
        self.assertEqual(main.read_views(), second)
        with self.assertRaises(HTTPException):
            self.put(2, one)
        self.now += 400*86400
        # The old shortcut remains removable after service deletion and data expiry.
        third = self.put(2, dict(b, name="Archived"))
        self.assertEqual(third["views"][0]["services"], [1, 2])
        self.assertEqual(self.put(3)["views"], [])

    def test_incident_number_reuse_cannot_retarget_card(self):
        with store.db() as c:
            c.execute("INSERT INTO incidents VALUES(1,1,'Queue warning',?,NULL)", (self.now-60,))
        original = main.view()["incidents"][0]["occurrence"]
        target = dict(service=1, incident=1, occurrence=original)
        item, = self.put(0, dict(name="Review", page="Alerts", **target))["views"]
        self.assertEqual(item["occurrence"], original)
        self.assertEqual(main.investigate(**target)["opened"], self.now-60)
        self.assertNotIn("unavailable", item)
        with store.db() as c:
            c.execute("DELETE FROM incidents")
            c.execute("INSERT INTO incidents VALUES(1,1,'Queue warning',?,NULL)", (self.now,))
        for endpoint in (main.investigate, main.view):
            with self.assertRaises(HTTPException) as stale:
                endpoint(**target)
            self.assertEqual(stale.exception.status_code, 404)
        found, = main.read_views()["views"]
        self.assertTrue(found["unavailable"])
        self.assertEqual(found["occurrence"], original)
        new = main.view()["incidents"][0]["occurrence"]
        for changed in (dict(item, occurrence=new), dict(item, id=None), dict(item, id=None, occurrence=None)):
            with self.assertRaises(HTTPException) as stale:
                self.put(1, changed)
            self.assertEqual(stale.exception.status_code, 409)
        # A previous client sends no occurrence for an existing shortcut.
        result = self.put(1, dict(item, pinned=True, unavailable=False, occurrence=None))
        self.assertTrue(result["views"][0]["unavailable"])
        self.assertEqual(result["views"][0]["occurrence"], original)
        self.assertNotIn(new, json.dumps(result))

    def test_exact_alert_lookup_survives_the_list_limit_and_checks_scope(self):
        with store.db() as c:
            c.executemany("INSERT INTO incidents VALUES(?,1,'Queue warning',?,?)",
                          [(n, self.now-400+n, self.now-399+n) for n in range(1, 103)])
            original = c.execute("SELECT occurrence FROM incident_keys WHERE incident=1").fetchone()[0]
        self.assertNotIn(1, {r["id"] for r in main.view()["incidents"]})
        target = dict(incident=1, occurrence=original)
        for light in (False, True):
            item, = main.view(**target, light=light, start=self.now-400, end=self.now)["incidents"]
            self.assertEqual((item["id"], item["occurrence"]), (1, original))
        for scope in (dict(service=2), dict(start=self.now-398, end=self.now), dict(start=self.now-401, end=self.now-399)):
            with self.assertRaises(HTTPException) as unavailable:
                main.view(**target, **scope)
            self.assertEqual(unavailable.exception.status_code, 404)
        for invalid in (dict(incident=1), dict(occurrence=original), dict(incident=2**63, occurrence=original)):
            with self.assertRaises(HTTPException) as omitted:
                main.view(**invalid)
            self.assertEqual(omitted.exception.status_code, 400)
        for invalid in ("", "Z"*32, "1"*31, "1"*33, "1"*32+"\n"):
            for endpoint in (main.view, main.investigate):
                with self.assertRaises(HTTPException) as malformed:
                    endpoint(service=1, incident=1, occurrence=invalid)
                self.assertEqual(malformed.exception.status_code, 400)
            with self.assertRaises(ValidationError):
                self.put(0, dict(name="Case", page="Alerts", incident=1, occurrence=invalid))
        with self.assertRaises(HTTPException) as wrong_kind:
            main.investigate(service=1, task="RssSync", start=self.now-1, occurrence=original)
        self.assertEqual(wrong_kind.exception.status_code, 400)
        case, = self.put(0, dict(name="Case", page="Alerts", **target))["views"]
        with self.assertRaises(HTTPException):
            self.put(1, dict(case, incident=2))
        with self.assertRaises(HTTPException):
            self.put(1, dict(case, incident=None))
        with self.assertRaises(HTTPException):
            self.put(1, dict(case, service=2))

    def test_unreadable_shortcuts_are_not_replaced_or_echoed(self):
        with store.db() as c:
            store.put(c, saved_views.KEY, "damaged-sample")
        for operation in (main.read_views, lambda: self.put(0), admin._verify):
            with self.assertRaises(HTTPException) as problem:
                operation()
            self.assertEqual(problem.exception.status_code, 503)
            self.assertNotIn("damaged-sample", problem.exception.detail)
        with store.db() as c:
            self.assertEqual(store.get(c, saved_views.KEY), "damaged-sample")

    def test_privacy_validation_rejects_untyped_fields_and_invalid_selectors(self):
        clean = dict(page="Queue", service=1, name="Downloads")
        for invalid in (
            dict(name="a"*32), dict(name="api_key"), dict(name="https://fixture.invalid/"),
            dict(title="private"), dict(query="private"), dict(page="Monitoring/1"), dict(service=True),
            dict(filters=dict(client="private")), dict(filters=dict(status="private")),
            dict(filters=dict(alert="private")), dict(filters=dict(sort="Title")), dict(services=[1,1]),
            dict(tab="Queue"), dict(period="fixed", start=self.now, end=self.now+10),
            dict(period="night", end=self.now), dict(id=19), dict(service=7),
        ):
            with self.subTest(field=next(iter(invalid))), self.assertRaises((ValidationError, HTTPException)):
                self.put(0, dict(clean, **invalid))
        with self.assertRaises(HTTPException):
            self.put(0, clean, dict(clean, name=" Downloads "))
        self.assertEqual(main.read_views()["revision"], 0)

    def test_authentication_and_redaction(self):
        async def run():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test") as client:
                self.assertEqual((await client.get("/api/views")).status_code, 401)
                self.assertEqual((await client.post("/api/views", json={})).status_code, 403)
                client.headers["x-insightarr"] = "1"
                self.assertEqual((await client.post("/api/views", json={})).status_code, 401)
                with store.db() as account_db:
                    account_db.execute("INSERT OR IGNORE INTO accounts(id,username,role) VALUES(1,'fixture','Administrator')")
                main.sessions["fixture"] = {"uid":1,"expires": self.now+60, "ref": "sample"}
                client.cookies.set("sid", "fixture")
                payload = dict(revision=0, views=[dict(page="Queue", name="Test", filters=dict(query="private"))])
                bad = await client.post("/api/views", json=payload)
                self.assertEqual(bad.status_code, 422)
                self.assertNotIn("private", bad.text)
                payload["views"][0]["filters"] = dict(status="importPending", sort="Progress", order="descending")
                self.assertEqual((await client.post("/api/views", json=payload)).status_code, 200)
                response = await client.get("/api/views")
                self.assertEqual(response.headers["cache-control"], "no-store")
                self.assertEqual(response.json()["views"][0]["filters"], payload["views"][0]["filters"])
        asyncio.run(run())

    def test_layout_legacy_writer_and_cards_only(self):
        layout = ["health", "rss", "review", "attention", "daily"]
        main.save_overview(main.OverviewLayout(panels=layout, previous=collector.DEFAULT_PANELS))
        with store.db() as c:
            old = json.loads(store.get(c, "overview_layout"))
            self.assertEqual(old["panels"], ["rss", "review", "attention"])
            self.assertEqual(old["legacy"], ["rss", "attention"])
            log = c.execute("SELECT current FROM config_changes WHERE area='Overview' ORDER BY id DESC").fetchone()
            self.assertIsNone(log)  # Personal layout stays out of shared configuration history.
            self.assertEqual(old["ordered"], layout)
        store.init()
        self.assertEqual(main.view(light=True)["overview"], layout)
        with self.assertRaises(HTTPException):
            main.save_overview(main.OverviewLayout(panels=[], previous=old["panels"]))
        with store.db() as c:
            # 0.5.1 can write an explicit cards-only layout during rollback.
            store.put(c, "overview_panels", "[]")
            store.put(c, "overview_layout", json.dumps(dict(legacy=[], panels=[])))
        store.init()
        self.assertEqual(main.view(light=True)["overview"], [])
        self.assertEqual(main.overview_summary(), {})

    def test_overview_optional_aggregates_and_missing_history(self):
        panels = ["health", "search", "library", "incidents", "coverage", "daily"]
        main.save_overview(main.OverviewLayout(panels=panels, previous=collector.DEFAULT_PANELS))
        empty = main.overview_summary()
        self.assertIsNone(empty["daily"]["yesterday"])
        self.assertIsNone(empty["search"]["timeouts"])
        self.assertIsNone(empty["search"]["queries"])
        self.assertIsNone(empty["search"]["failed"])
        self.assertEqual(empty["library"], dict(scans=None, trickplay=None))
        now = self.now
        with store.db() as c:
            c.execute("INSERT INTO coverage_minutes VALUES(5,?,?,0,0,0,0)", (now-60, now-59))
            c.execute("UPDATE services SET snapshot=? WHERE id=3",
                      (json.dumps(dict(tasks=[dict(key="RefreshTrickplayImages")])),))
        observed = main.overview_summary()
        self.assertEqual(observed["search"]["queries"], 0)
        self.assertEqual(observed["search"]["failed"], 0)
        self.assertEqual(observed["library"], dict(scans=None, trickplay=0))
        with store.db() as c:
            c.execute("INSERT INTO incidents VALUES(1,1,'Queue warning',?,?)", (now-55, now-30))
            c.execute("INSERT INTO coverage_minutes VALUES(1,?,?,0,0,0,0)", (now-60, now-58))
            c.execute("INSERT INTO byparr_intervals(service,start,at,amount) VALUES(6,?,?,2)", (now-30, now-20))
            c.execute("INSERT INTO prowlarr_queries VALUES(5,1,?,1,'Sonarr',1,'Search',0,400,'Other')", (now-30,))
            c.execute("INSERT INTO runs VALUES(3,'RefreshLibrary',?,?,'Observed')", (now-43, now-20))
        report = main.overview_summary()
        self.assertEqual(set(report), set(panels))
        self.assertEqual(report["health"]["online"], 6)
        self.assertEqual(report["search"], dict(queries=1, failed=1, intervals=1, timeouts=2))
        self.assertEqual(report["library"], dict(scans=1, trickplay=0))
        self.assertEqual(report["incidents"], dict(opened=1, closed=1))
        self.assertEqual(report["coverage"], dict(sampled=2, expected=6*1440))
        self.assertEqual(report["daily"], dict(today=1, yesterday=None, partial=True))

    def test_fixed_seconds_repeated_hour_and_moving_favorite(self):
        last = main.historical_ranges("night")["current"]
        self.assertEqual(last["seconds"], 9*3600)
        fixed = dict(start=last["start"]+3*3600+7, end=last["start"]+4*3600+7)
        data = main.historical_ranges("fixed", **{k:str(v) for k,v in fixed.items()})
        self.assertTrue(data["current"]["dst"])
        self.assertEqual(data["current"]["startLocal"], data["current"]["endLocal"])
        self.assertEqual(data["baseline"]["end"], fixed["start"])
        self.assertEqual(data["baseline"]["seconds"], 3600)
        older = dict(beforeStart=fixed["start"]-7600, beforeEnd=fixed["start"]-7500)
        self.assertEqual(main.historical_ranges("fixed", **fixed, **older)["baseline"]["seconds"], 100)
        self.put(0, dict(page="Statistics", metric="compare", period="fixed", name="Incident", **fixed, **older),
                 dict(page="Statistics", metric="tasks", period="night", name="Night"))
        self.now += 86400
        a, b = main.read_views()["views"]
        self.assertEqual(a["start"], fixed["start"])
        self.assertEqual(main.historical_ranges(b["period"])["current"]["seconds"], 8*3600)
        for invalid in (dict(start=3, end="x"), dict(start=self.now, end=self.now), dict(**fixed, beforeStart=1)):
            with self.assertRaises(HTTPException):
                main.historical_ranges("fixed", **invalid)

    def test_locked_reads_include_intersections_and_exclude_end_without_mutations(self):
        a,b = self.now-1027, self.now-318
        with store.db() as c:
            for n, at in enumerate((a-5, a, b-1, b), 1):
                c.execute("INSERT INTO events VALUES(1,?,?,'episodeFileImported','')", (str(n), at))
                c.execute("INSERT INTO samples VALUES(4,?,?,0,1)", (at, n))
                c.execute("INSERT INTO prowlarr_queries VALUES(5,?,?,1,'Sonarr',1,'Search',1,400,'Other')", (n,at))
            for n, (left,right) in enumerate(((a-6,a),(a-5,a+1),(a,a),(b-1,b+1),(b,b+5)), 1):
                c.execute("INSERT INTO incidents VALUES(?,1,'Queue warning',?,?)", (n,left,right))
                c.execute("INSERT INTO runs VALUES(3,'RefreshLibrary',?,?,'Observed')", (left,right))
            c.execute("INSERT INTO incidents VALUES(6,2,'Task failed',?,NULL)", (b,))
            c.execute("INSERT INTO byparr_intervals(service,start,at,amount) VALUES(6,?,?,2)", (a,b-1))
            c.execute("INSERT INTO byparr_intervals(service,start,at,amount) VALUES(6,?,?,3)", (b-1,b))
            before = list(c.iterdump())
        data = main.view(start=a, end=b)
        self.assertEqual({i["id"] for i in data["incidents"]}, {2,3,4})
        self.assertEqual({r["start"] for r in data["runs"]}, {a-5,a,b-1})
        self.assertEqual({e["at"] for e in data["events"]}, {a,b-1})
        self.assertEqual({s["down"] for s in data["samples"]}, {2,3})
        self.assertTrue(all(a<=s["at"]<b for s in data["samples"]))
        self.assertEqual(data["services"][4]["prowlarr"]["queries"][0]["success"], 2)
        self.assertEqual(data["services"][5]["byparr"]["observedTimeouts"], 2)
        self.assertEqual(main.view(start=a, end=b, service=2)["events"], [])
        report = main.preview_activity(3, start=a, end=b)
        self.assertEqual({r["start"] for r in report["runs"]}, {a-5,a,b-1})
        self.assertEqual({e["at"] for e in report["imports"]}, {a,b-1})
        timeline = main.activity_timeline(start=a, end=b)
        self.assertEqual({r["start"] for r in timeline["runs"]}, {a-5,a,b-1})
        self.assertEqual(timeline["forecasts"], [])
        self.assertIn("Queue warning", main.view(light=True)["alertCodes"])
        with store.db() as c:
            self.assertEqual(before, list(c.iterdump()))

    def test_confirmed_trigger_and_managed_forecast_stay_separate(self):
        stamp = self.now
        snapshot = dict(tasks=[dict(key="RssSync", next=stamp+2700, interval=45)])
        plan = dict(mode="Managed", tz="Europe/Helsinki", windows="10:00-10:15",
                    rules={"1":dict(minutes=[5,15,35], kind="Sonarr", revision="v")})
        with store.db() as c:
            store.put(c, "rss_plan", json.dumps(plan))
            c.execute("UPDATE services SET snapshot=? WHERE id=1", (json.dumps(snapshot),))
            c.execute("INSERT INTO runs VALUES(1,'RssSync',?,?,'Completed')", (stamp-600,stamp-590))
            c.execute("INSERT INTO runs VALUES(2,'RssSync',?,?,'Observed')", (stamp-599,stamp-580))
            c.execute("INSERT INTO rss_slots VALUES(1,?,?,'v','Submitted')", (stamp-600,stamp-600))
            c.execute("""INSERT INTO rss_execution(service,due,command,state,started,ended)
                         VALUES(1,?,123,'Completed',?,?)""", (stamp-600,stamp-600,stamp-590))
            c.executemany("INSERT INTO gaps VALUES(?,?,?)",
                          [(1,stamp-90,stamp-55),(1,stamp-55,stamp-30),(2,stamp-70,stamp-30)])
        # The fixture write also journals the plan when its transaction
        # commits. Compare the complete state before and after the reads.
        with store.db() as c:
            before = list(c.iterdump())
        result = main.activity_timeline(services="1", windows="09:40-09:52")
        self.assertEqual(result["now"], stamp)
        self.assertEqual(result["gaps"], 1)
        self.assertEqual(result["gapWindows"], [dict(service=1,name="Source 1",start=stamp-90,end=stamp-30)])
        plan, = [r for r in result["runs"] if r.get("source")=="Plan"]
        self.assertEqual(plan["trigger"], "Planned")
        run, = [r for r in result["runs"] if r["service"]==1]
        self.assertIn("acknowledged Managed command #123", run["trigger"])
        forecast, = result["forecasts"]
        self.assertEqual((forecast["start"],forecast["end"],forecast["source"]), (stamp+900,stamp+910,"Managed"))
        self.assertEqual(main.activity_timeline(services="2")["runs"][0]["trigger"], "Trigger unknown.")
        with store.db() as c:
            self.assertEqual(before, list(c.iterdump()))
        self.now += 100
        self.assertEqual(main.activity_timeline(services="1")["forecasts"], [])
