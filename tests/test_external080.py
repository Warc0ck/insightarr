"""Public read surface on synthetic instances and a disposable upgraded volume."""
import asyncio
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import httpx
from fastapi import HTTPException

from app import collector, external, main, report_api, rss, store


class External(unittest.TestCase):
    def setUp(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(store, "DB", path / "external.db"))
        self.enterContext(patch.object(store, "ROOT", path))
        self.now = 1800000000
        self.clock = self.enterContext(patch.object(store, "now", return_value=self.now))
        self.enterContext(patch.object(rss, "heartbeat", self.now))
        self.enterContext(patch.object(collector, "heartbeat", self.now))
        store.init()
        with store.db() as c:
            for i, kind in enumerate(("Sonarr", "Sonarr", "Byparr"), 1):
                snap = json.dumps({"_collectionSeconds":0.456, "total": 150*i, "queue": [{"title":"PRIVATE"}], "secret":"PRIVATE"})
                c.execute("""INSERT INTO services(kind,name,url,enabled,snapshot,checked,success)
                          VALUES(?,?,'PRIVATE',1,?,?,?)""", (kind,"PRIVATE"+str(i),snap,self.now,self.now))
                c.execute("INSERT INTO incidents VALUES(?,?,?, ?,NULL)", (i,i,"PRIVATE",self.now))
                c.execute("INSERT INTO events VALUES(?,'PRIVATE',?,'PRIVATE','PRIVATE')", (i,self.now-20))
            c.execute("INSERT INTO incident_dismissals VALUES(1,?)", (self.now,))
            c.execute("""INSERT INTO performance_checks(service,at,status,latency_ms,disconnected,timeouts)
                          VALUES(3,?,1,123,0,9)""", (self.now,))

    def issue(self, scopes=None, **options):
        return external.create(external.Create(name="PRIVATE", revision=external.settings()["revision"],
                               scopes=scopes or external.SCOPES, **options))

    def request(self, path, key=None, expected=200, method="GET"):
        async def send():
            headers = {"Authorization": "Bearer " + key["token"]} if key else {}
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app),
                                         base_url="http://test") as client:
                return await client.request(method, path, headers=headers)
        response = asyncio.run(send())
        self.assertEqual(response.status_code,expected,path)
        self.assertNotIn("PRIVATE",response.text)
        if key:
            self.assertFalse(key["token"] in response.text)
        if expected == 200:
            self.assertEqual(response.headers.get("cache-control"), "no-store")
        return response

    def test_homepage_attention_tracks_shared_state_with_status_only(self):
        homepage = self.issue(external.PROFILES["Homepage"])
        self.request("/api/v1/alerts", homepage, 403)
        self.request("/api/v1/scheduling/status", homepage, 403)
        with store.db() as c:
            c.executemany("INSERT INTO alert_actions(incident,acknowledged,snoozed_until) VALUES(?,?,?)",
                          [(1, None, self.now+60), (2, self.now, None), (3, self.now, None)])
        # Incident 1 is also dismissed for the first account. Snooze only pauses delivery.
        for services, opened, pending in [(None, 3, 1), ([1], 1, 1), ([2], 1, 0), ([1, 2], 2, 1)]:
            key = homepage if services is None else self.issue(["status"], services=services)
            data = self.request("/api/v1/status", key).json()
            self.assertEqual((data["alerts"], data["openIncidents"], data["needsAttention"]),
                             (opened, opened, pending))
            self.assertTrue({"items","acknowledged","dismissed","snoozed","type"}.isdisjoint(data))
            alerts = self.issue(["alerts"], services=services)
            page = self.request("/api/v1/alerts?offset=5", alerts).json()
            self.assertEqual(data["needsAttention"], page["needsAttention"])
        with store.db() as c:
            c.execute("UPDATE alert_actions SET acknowledged=? WHERE incident=1", (self.now,))
        self.assertEqual(self.request("/api/v1/status", homepage).json()["needsAttention"], 0)
        with store.db() as c:
            c.execute("UPDATE incidents SET closed=? WHERE id=1", (self.now,))
            c.execute("INSERT INTO incidents VALUES(4,1,'PRIVATE',?,NULL)", (self.now+1,))
        self.assertEqual(self.request("/api/v1/status", homepage).json()["needsAttention"], 1)

    def test_scoped_profile_and_revocation(self):
        key = self.issue(["status"],services=[1])
        self.request("/api/v1/status",expected=401)
        self.request("/api/v1/status",{"token":"ia_"+"a"*43},401)
        self.request("/api/v1/services",key,403)
        self.request("/api/access",key,401)
        self.request("/api/v1/status",key,405,"POST")
        for _ in range(2):
            data = self.request("/api/v1/status",key).json()
            self.assertEqual((data["services"], data["alerts"], data["openIncidents"]), ("1 / 1",1,1))
            self.assertEqual((data["queue"],data["visibleQueue"],data["freshness"]), (150,1,"Fresh"))
        with store.db() as c:
            self.assertFalse(c.execute("SELECT 1 FROM outbox").fetchone())
            self.assertFalse(c.execute("SELECT 1 FROM rss_slots").fetchone())
            self.assertFalse(c.execute("SELECT 1 FROM report_schedules").fetchone())
            self.assertFalse(key["token"] in "".join(c.iterdump()))
        state = external.settings()
        self.assertEqual(state["keys"][0]["lastUsed"], self.now)
        self.assertFalse(key["token"] in json.dumps(state))
        revoke = external.Revoke(revision=state["revision"],id=key["id"])
        external.revoke(revoke)
        self.request("/api/v1/status",key,401)
        with self.assertRaises(HTTPException) as error:
            external.revoke(revoke)
        self.assertEqual(error.exception.status_code,409)

    def test_expiry_health_and_defaults(self):
        key = self.issue(["health"])
        expires = external.settings()["keys"][0]["expires"]
        self.assertEqual(expires,self.now+365*86400)
        self.request("/api/v1/health",key)
        self.clock.return_value += 91
        self.request("/api/v1/health",key,503)
        self.clock.return_value = expires
        self.request("/api/v1/health",key,401)
        self.issue(expires=None)
        self.assertIsNone(external.settings()["keys"][0]["expires"])

    def test_scope_and_aggregation(self):
        key = self.issue(services=[1,3])
        self.request("/api/v1/services?service=2", key,403)
        self.request("/api/v1/statistics?service=2", key,403)
        self.request("/api/v1/activity?limit=101", key,422)
        self.assertFalse(self.request("/api/v1/activity?limit=1",key).json()["more"])
        self.assertTrue(self.request("/api/v1/activity?limit=1",self.issue()).json()["more"])
        self.assertEqual(self.request("/api/v1/alerts?offset=2",key).json()["items"],[])
        services = self.request("/api/v1/services", key).json()["items"]
        self.assertEqual([s["id"] for s in services],[1,3])
        self.assertEqual(self.request("/api/v1/scheduling/status",key).json()["rss"],"Off")
        end = self.now
        params = f"?service=1&start={end-600}&end={end}"
        for page in ("statistics", "reports/summary"):
            result = self.request("/api/v1/"+page+params,key).json()
            self.assertEqual(result,report_api.summary(end-600,end,service=[1]))
        params += f"&beforeStart={end-1200}&beforeEnd={end-600}"
        result = self.request("/api/v1/reports/compare"+params,key).json()
        self.assertEqual(result,report_api.compare(end-600,end,end-1200,end-600,service=[1]))

    def test_old_volume_and_future_instances(self):
        with store.db() as c:
            c.execute("DROP TABLE read_credentials")
        store.init()
        restricted = self.issue(services=[1])
        unbounded = self.issue()
        store.init()
        with store.db() as c:
            c.execute("DELETE FROM services WHERE id=1")
            c.execute("INSERT INTO services(kind,name,enabled) VALUES('Sonarr','PRIVATE_NEXT',1)")
        self.assertEqual(self.request("/api/v1/services",restricted).json()["items"],[])
        empty = self.request("/api/v1/status",restricted).json()
        self.assertEqual((empty["enabled"],empty["needsAttention"]), (0,0))
        self.request("/api/v1/statistics",restricted,404)
        self.assertEqual(self.request("/api/v1/services",unbounded).json()["total"],3)

    def test_partial_and_stale(self):
        key = self.issue()
        with store.db() as c:
            c.execute("UPDATE services SET error='PRIVATE' WHERE id=1")
            c.execute("UPDATE services SET snapshot=? WHERE id=2", (json.dumps({"total":0,"queue":[]}),))
        data = self.request("/api/v1/status",key).json()
        self.assertEqual((data["freshness"],data["queue"],data["queueDisplay"]), ("Partial",0,"0+"))
        self.clock.return_value += 90
        data = self.request("/api/v1/status",key).json()
        self.assertEqual((data["freshness"],data["queue"],data["queueDisplay"]), ("Stale",None,"Unknown"))

    def test_renamed_service_requires_grant_review(self):
        item = external.Create(name="Example", revision=external.settings()["revision"],
                               scopes=["services","service_names"], services=[1])
        with store.db() as c:
            c.execute("UPDATE services SET name='Renamed' WHERE id=1")
        with self.assertRaises(HTTPException) as conflict:
            external.create(item)
        self.assertEqual(conflict.exception.status_code,409)
        self.assertEqual(external.settings()["keys"],[])
        item.revision=external.settings()["revision"]
        self.assertIn("id",external.create(item))

    def test_visible_timer_must_match_before_reporting_healthy(self):
        key = self.issue(["status"],services=[1])
        with store.db() as c:
            store.put(c, "rss_plan", json.dumps(dict(mode="Managed", activated=self.now-5, since=self.now-5,
                tz=rss.timezone(), rules={"1":dict(minutes=[5],kind="Sonarr",revision="r")}, windows="",
                version="v", fallback={"1":75})))
            c.execute("UPDATE services SET revision='r' WHERE id=1")
            c.execute("INSERT INTO service_identity VALUES(1,'synthetic')")
        with patch("app.report_metrics._schedule",return_value=dict(missed=0,unconfirmed=0)):
            self.assertEqual(self.request("/api/v1/status",key).json()["rss"],"Unknown")
            for interval, expected in ((45,"Degraded"),(75,"Healthy")):
                with store.db() as c:
                    c.execute("UPDATE services SET snapshot=? WHERE id=1",
                              (json.dumps(dict(tasks=[dict(key="RssSync",interval=interval)])),))
                self.assertEqual(self.request("/api/v1/status",key).json()["rss"],expected)

    def test_change_of_zone_degrades_both_rss_endpoints_before_next_slot(self):
        key = self.issue(["status","scheduling"],services=[1])
        with store.db() as c:
            store.put(c, "rss_plan", json.dumps(dict(mode="Managed", activated=self.now-5, since=self.now-5,
                tz="UTC", rules={"1":dict(minutes=[5],kind="Sonarr",revision="r")}, windows="",
                version="v", fallback={"1":75})))
            c.execute("UPDATE services SET revision='r',snapshot=? WHERE id=1",
                      (json.dumps(dict(tasks=[dict(key="RssSync",interval=75)])),))
            c.execute("INSERT INTO service_identity VALUES(1,'synthetic')")
        for tz, expected in (("UTC","Healthy"),("Europe/Helsinki","Degraded")):
            with patch.dict("os.environ",{"TZ":tz}):
                for path in ("/api/v1/status","/api/v1/scheduling/status"):
                    result = self.request(path,key).json()
                    self.assertEqual(result["rss"],expected)
                    if "items" in result:
                        self.assertEqual(result["items"][0]["nextPlanned"] is None, tz != "UTC")
        with store.db() as c:
            c.execute("""UPDATE settings SET v=json_set(v,'$.mode','Dry Run') WHERE k='rss_plan'""")
        with patch.dict("os.environ",{"TZ":"Europe/Helsinki"}):
            self.assertIsNone(self.request("/api/v1/scheduling/status",key).json()["items"][0]["nextSimulated"])

    def test_collection_metric_includes_optional_work_and_survives_storage(self):
        with store.db() as c:
            c.execute("""INSERT INTO services(kind,name,enabled,revision,token)
                         VALUES('Jellyfin','Media',1,'a',?)""",(store.crypto().encrypt(b""),))
            service = c.execute("SELECT * FROM services WHERE id=4").fetchone()
        elapsed = [0.0]

        async def probe(*args, **kwargs):
            elapsed[0] += 0.125
            return dict(tasks=[], _latencyMs=12)

        async def evidence(sid, data):
            self.assertEqual(sid,4)
            elapsed[0] += 0.25

        with patch.object(collector,"probe",probe), patch.object(collector.jellyfin,"optional_log",evidence), \
             patch.object(collector,"now",return_value=self.now), \
             patch.object(collector,"perf_counter",side_effect=lambda:elapsed[0]):
            asyncio.run(collector.collect(service))
        external.metrics_enabled(external.Metrics(revision=external.settings()["revision"],enabled=True))
        txt = self.request("/metrics",self.issue(["metrics"],services=[4])).text
        self.assertNotIn('collector_duration_seconds{service_id="4"}',txt)
        with store.db() as c:
            c.execute("UPDATE services SET enabled=0 WHERE id IN (1,2)")
        txt = self.request("/metrics",self.issue(["metrics"],services=[1,2,4])).text
        self.assertIn('insightarr_collector_duration_seconds{service_id="4"} 0.375\n',txt)
        self.assertIn('insightarr_max_collector_duration_seconds 0.375\n',txt)

    def test_metrics_and_resets(self):
        key = self.issue(["metrics"],services=[1,3])
        self.request("/metrics",expected=401)
        self.request("/metrics",key,404)
        external.metrics_enabled(external.Metrics(revision=external.settings()["revision"],enabled=True))
        self.request("/metrics",self.issue(["status"]),403)
        txt = self.request("/metrics",key).text
        self.assertNotIn('service_id="2"',txt)
        self.assertIn('insightarr_sum_queue_size 150\n',txt)
        self.assertNotIn('byparr_timeouts_total{service_id="3"}',txt)
        self.assertNotIn('collector_duration_seconds{service_id="3"}',txt)
        key = self.issue(["metrics"],services=[1,2,3])
        txt = self.request("/metrics",key).text
        self.assertIn('insightarr_byparr_timeouts_total{service_id="3"} 9\n',txt)
        self.assertIn('insightarr_collector_duration_seconds{service_id="3"} 0.456\n',txt)
        with store.db() as c:
            c.execute("UPDATE performance_checks SET timeouts=0")
        self.assertIn('byparr_timeouts_total{service_id="3"} 0\n',self.request("/metrics",key).text)
        self.clock.return_value += 90
        stale = self.request("/metrics",key).text
        self.assertNotIn('byparr_timeouts_total',stale)
        self.assertNotIn('queue_size',stale)

    def test_scoped_schedule_windows_and_private_annotations(self):
        key = self.issue(services=[1])
        start = self.now - 600
        with store.db() as c:
            store.put(c, "rss_plan", json.dumps(dict(mode="Managed", activated=start, since=start,
                      tz="UTC", rules={"2":dict(minutes=[1, 5, 9])}, windows="", version="v")))
            for i, ids in enumerate(("[1]", "[2]", "[]", "[1,2]")):
                c.execute("""INSERT INTO annotations(revision,start,end,services,title,note)
                          VALUES(1,?,?,?,'PRIVATE_TITLE','PRIVATE_NOTE')""",
                          (start+10*i-10,start+610,ids))
            c.execute("""INSERT INTO notification_windows(created,starts,ends,days,services,once_start,once_end)
                      VALUES(?,'00:00','00:01','[]','[2]',?,?)""", (start,start+60,start+120))
            c.execute("INSERT INTO runs VALUES(2,'RssSync',?,?,'Observed')", (start+60,start+72))
        self.assertEqual(self.request("/api/v1/status",key).json()["rss"],"Off")
        schedule = self.request("/api/v1/scheduling/status",key).json()
        self.assertEqual((schedule["mode"],schedule["services"]),("Off", []))
        params = f"?start={start}&end={self.now}&excludeMaintenance=true"
        for page in ("statistics", "reports/summary", "reports/compare"):
            comparison = f"&beforeStart={start-600}&beforeEnd={start}" if page.endswith("compare") else ""
            result = self.request("/api/v1/"+page+params+comparison,key).json()
            metrics = {m["id"]: m["current"] for m in result["metrics"]}
            self.assertEqual(metrics["annotations.count"],1)
            self.assertIsNone(metrics["scheduling.expected"])
            self.assertIsNone(metrics["rss.starts"])
            self.assertEqual(result["current"]["excludedSeconds"],0)
            self.assertEqual(result["current"]["annotationTimes"],[[start,self.now]])
            self.assertEqual([s["service"] for s in result["current"]["serviceCoverage"]],[1])
            if comparison:
                self.assertEqual(result["baseline"]["annotationTimes"],[[start-10,start]])
        self.request("/api/v1/statistics?start=1&end=2",key,400)
