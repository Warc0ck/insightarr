"""Byparr counter evidence on a synthetic clock with a disposable SQLite database."""
import asyncio
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import httpx

from app import byparr, collector, main, review, sources, store


def sample(count, created=None):
    text = 'byparr_browsers_active 2\nbyparr_requests_total{code="200"} 12.0\n'
    if count is not None:
        text += f'byparr_requests_total{{code="408"}} {count}\n'
    if created is not None:
        text += f'byparr_requests_created{{code="408"}} {created}\n'
    return byparr.parse(text)


class Measurements(unittest.TestCase):
    def test_metrics_and_no_arbitrary_labels(self):
        body = """
# TYPE byparr_requests_total counter
byparr_build_info{version="3.1.1-test.2"} 1
byparr_requests_total{code="200"} 7.0
byparr_requests_total{code="408"} 2
byparr_requests_total{code="disconnect"} 1
byparr_requests_total{code="private"} 100
byparr_requests_total{code="408",path="private"} 900
byparr_memory_current_bytes 2.5e+06
byparr_memory_limit_bytes 4.0e+06
byparr_memory_stops_total 4
byparr_browsers_active 0
byparr_browsers_limit 5
byparr_queue_length 4
byparr_queue_limit 12
byparr_queue_wait_seconds_sum 45
byparr_queue_wait_seconds_count 10
byparr_request_duration_seconds_sum 71
byparr_request_duration_seconds_count 10
byparr_request_duration_seconds_bucket{le="+Inf"} 10
"""
        data = byparr.parse(body)
        self.assertEqual(data["version"], "3.1.1-test.2")
        self.assertNotIn("private", json.dumps(data))
        self.assertEqual(data["byparr"], dict(requests={"200":7,"408":2,"disconnect":1},
                         successRate=70, active=0, capacity=5, queue=4, queueLimit=12,
                         memoryBytes=2500000, memoryLimit=4000000, stops=4,
                         waitSeconds=4.5, durationSeconds=7.1))
        self.assertEqual({f["status"] for f in data["capabilities"]["features"]}, {"Supported"})

    def test_unavailable_is_not_zero(self):
        data = byparr.parse("""byparr_queue_length 0
byparr_requests_total{code="200"} 0
byparr_requests_total{code="408"} 0
byparr_memory_stops_total NaN
byparr_memory_limit_bytes +Inf
byparr_request_duration_seconds_count 0
byparr_request_duration_seconds_sum 0""")
        self.assertFalse(data["partial"])
        self.assertIsNone(data["version"])
        self.assertEqual(data["byparr"], dict(queue=0, requests={"200":0,"408":0}))
        self.assertEqual({f["id"] for f in data["capabilities"]["features"] if f["status"]=="Supported"},
                         {"depth", "requests", "timeouts"})
        self.assertNotIn("successRate", sample(None)["byparr"])
        for bad in ("-1", "inf", "1.5", "1e450", "NaN", "1_000", "123456789123456789"):
            self.assertNotIn("408", sample(bad)["byparr"]["requests"])
        with self.assertRaises(sources.Invalid):
            byparr.parse("byparr_queue_length 0\nbyparr_queue_length 5")
        with self.assertRaises(sources.Invalid):
            byparr.parse("<html>private</html>")

    def test_incomplete_status_denominator_does_not_inflate_success(self):
        data = byparr.parse("""byparr_requests_total{code="200"} 90
byparr_requests_total{code="408"} 0
byparr_request_duration_seconds_count 100""")
        self.assertNotIn("successRate", data["byparr"])
        self.assertEqual(data["byparr"]["requests"], {"200":90, "408":0})
        features = {row["id"]:row["status"] for row in data["capabilities"]["features"]}
        self.assertEqual(features["rate"], "Temporarily unavailable")
        self.assertEqual(features["timeouts"], "Supported")

    def test_prefixed_only_get_no_auth_or_redirect(self):
        client = httpx.AsyncClient
        for code, payload in ((200, "byparr_memory_stops_total 0"), (200, "x"*524289),
                              (302, ""), (401, ""), (403, ""), (404, ""), (500, "")):
            requests = []
            def handler(request):
                requests.append(request)
                return httpx.Response(code, content=payload.encode())
            def mock(**kwargs):
                return client(transport=httpx.MockTransport(handler), **kwargs)
            with patch.object(httpx, "AsyncClient", mock), patch.object(sources, "validate_url"):
                fetch = sources.probe("Byparr", "https://example.invalid/prefix", "")
                if code == 200 and len(payload) < 1024:
                    self.assertEqual(asyncio.run(fetch)["byparr"]["stops"], 0)
                else:
                    with self.assertRaises(sources.Invalid):
                        asyncio.run(fetch)
            self.assertEqual(len(requests), 1)
            self.assertEqual(requests[0].method, "GET")
            self.assertEqual(requests[0].url.path, "/prefix/metrics")
            self.assertFalse({"authorization", "x-api-key", "cookie"} & set(requests[0].headers))


class Window(unittest.TestCase):
    def setUp(self):
        d = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(store, "ROOT", Path(d)))
        self.enterContext(patch.object(store, "DB", Path(d) / "lab.db"))
        self.clock = 1800000000
        for module in (store, collector):
            self.enterContext(patch.object(module, "now", side_effect=lambda: self.clock))
        store.init()
        with store.db() as c:
            for sid in (1, 2):
                c.execute("""INSERT INTO services(id,kind,name,url,token,enabled,revision)
                          VALUES(?,'Byparr',?,?,?,1,'r')""",
                          (sid, "Test "+str(sid), "https://example.invalid/"+str(sid),
                           store.crypto().encrypt(b"")))
            c.execute("""INSERT INTO destinations(name,kind,config) VALUES('Local','Webhook','')""")

    def poll(self, seconds, count, sid=1, created=None, fail=False):
        self.clock = 1800000000 + seconds
        with store.db() as c:
            service = c.execute("SELECT * FROM services WHERE id=?", (sid,)).fetchone()
            data = {} if fail else sample(count, created)
            collector.persist(c, service, data, "HTTP 503 from service" if fail else None)
            view = next(s for s in collector.view(c)["services"] if s["id"] == sid)
            self.assertNotIn("_created408", view["stats"])
            return view["stats"].get("byparr", {})

    def alerts(self):
        with store.db() as c:
            return [tuple(row) for row in c.execute("""SELECT service,closed IS NULL
                FROM incidents WHERE code=? ORDER BY id""", (byparr.WARNING,))]

    def test_threshold_persistence_recurrence_and_checkpoint(self):
        self.assertEqual(self.poll(0, 91)["timeouts"], 0)
        self.poll(0, 2, sid=2)
        self.assertEqual(self.poll(15, 93)["timeouts"], 2)
        self.poll(15, 4, sid=2)
        self.assertEqual(self.alerts(), [])
        store.init()
        self.assertEqual(self.poll(30, 94)["timeouts"], 3)
        self.poll(30, 94)
        self.assertEqual(self.alerts(), [(1, 1)])
        with store.db() as c:
            c.execute("INSERT INTO incident_dismissals VALUES(1,?)", (self.clock,))
            through = review.latest(c, self.clock)
            result = review.report(c, None, through)
            self.assertEqual(result["counts"]["timeouts"], 5)
            self.assertEqual(result["total"], 4)
            self.assertEqual(result["counts"]["opened"], 1)
            self.assertEqual(byparr.summary(c, 1, self.clock-30, self.clock),
                             dict(observedTimeouts=3, intervals=2))
        for t in range(45, 901, 15):
            state = self.poll(t, 94)
        self.assertTrue(state["complete"])
        self.assertEqual(self.alerts(), [(1, 1)])
        self.assertEqual(self.poll(915, 94)["timeouts"], 1)
        self.assertEqual(self.alerts(), [(1, 0)])
        self.poll(930, 97)
        self.assertEqual(self.alerts(), [(1, 0), (1, 1)])
        with store.db() as c:
            self.assertEqual([r[0] for r in c.execute("SELECT category FROM outbox ORDER BY id")],
                             ["Alert", "Recovery", "Alert"])
            self.assertEqual(review.report(c, through, review.latest(c, self.clock))["counts"]["timeouts"], 3)
            self.assertEqual(c.execute("SELECT incident FROM incident_dismissals").fetchone()[0], 1)
            byparr.prune(c, self.clock + 1)
            self.assertTrue(review.report(c, None, review.latest(c,self.clock))["truncated"])
            self.assertEqual(c.execute("SELECT count(*) FROM review_index WHERE kind='timeouts'").fetchone()[0], 0)

    def test_straddling_interval_cannot_prove_threshold_or_recovery(self):
        self.poll(0, 10)
        self.poll(20, 12)
        for t in range(40, 901, 20):
            self.poll(t, 12)
        self.assertFalse(self.poll(905, 13)["complete"])
        self.assertEqual(self.alerts(), [])
        self.poll(920, 15)
        self.assertEqual(self.alerts(), [(1, 1)])
        for t in range(940, 1801, 20):
            self.poll(t, 15)
        self.assertFalse(self.poll(1802, 15)["complete"])
        self.assertEqual(self.alerts(), [(1, 1)])
        self.poll(1805, 15)
        self.assertEqual(self.alerts(), [(1, 0)])

    def test_failed_scrape_missing_series_long_gap_and_restart(self):
        self.poll(0, 23)
        self.poll(15, 27, fail=True)
        self.poll(30, 60)
        self.assertNotIn("timeouts", self.poll(45, None))
        self.poll(60, 67)
        self.poll(151, 77)
        self.poll(166, 3)
        self.poll(181, 30, created=12.02)
        self.poll(196, 60, created=50.02)
        self.assertEqual(self.alerts(), [])
        self.poll(211, 63, created=50.02)
        self.poll(226, None)
        self.poll(241, 0)
        store.init()
        self.poll(1100, 5)
        for t in range(1160, 1941, 60):
            self.assertFalse(self.poll(t, 5)["complete"])
        self.assertEqual(self.alerts(), [(1, 1)])
        self.assertTrue(self.poll(2000, 5)["complete"])
        self.assertEqual(self.alerts(), [(1, 0)])

    def test_reenable_preserves_history_without_duplicate_warning(self):
        self.poll(0, 5)
        self.poll(15, 8)
        def edit(enabled):
            with store.db() as c:
                row = c.execute("SELECT * FROM services WHERE id=1").fetchone()
            form = main.Service(id=1, name=row["name"], url=row["url"], kind="Byparr",
                                editVersion=collector.edit_version(row), enabled=enabled)
            with patch.object(main, "probe", return_value=sample(35)):
                asyncio.run(main.connect("save", form))
        edit(False)
        edit(True)
        self.assertEqual(self.poll(30, 37)["timeouts"], 2)
        self.assertEqual(self.alerts(), [(1, 0)])
        self.poll(45, 38)
        self.assertEqual(self.alerts(), [(1, 0), (1, 1)])
        with store.db() as c:
            self.assertEqual(byparr.summary(c, 1, self.clock-45, self.clock)["observedTimeouts"], 6)
            self.assertEqual([r[0] for r in c.execute("SELECT category FROM outbox")], ["Alert","Alert"])
            self.assertEqual(review.report(c, None, review.latest(c,self.clock))["counts"]["recovered"], 0)

    def test_simultaneous_new_connections_do_not_duplicate_warnings(self):
        async def delayed(*_):
            await asyncio.sleep(0)
            return sample(1)

        async def submit():
            with patch.object(main, "probe", delayed):
                return await asyncio.gather(*(main.connect("save", main.Service(kind="Byparr",
                    name=name, url="https://example.invalid/same")) for name in ("East", "West")),
                    return_exceptions=True)

        results = asyncio.run(submit())
        self.assertEqual(sum(isinstance(r, dict) for r in results), 1)
        self.assertEqual([r.status_code for r in results if isinstance(r, main.HTTPException)], [409])
        with store.db() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM services WHERE url LIKE '%/same'").fetchone()[0], 1)

    def test_revision_and_delete_cascade(self):
        self.poll(0, 0)
        with store.db() as c:
            stale = c.execute("SELECT * FROM services WHERE id=1").fetchone()
            c.execute("UPDATE services SET revision='next' WHERE id=1")
            collector.persist(c, stale, sample(5))
            self.assertEqual(c.execute("SELECT counter FROM byparr_baseline").fetchone()[0], 0)
        self.poll(15, 3)
        with store.db() as c:
            c.execute("DELETE FROM services WHERE id=1")
            for table in ("byparr_baseline", "byparr_intervals", "incidents", "review_index"):
                self.assertEqual(c.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0)
            self.assertFalse(c.execute("PRAGMA foreign_key_check").fetchall())
