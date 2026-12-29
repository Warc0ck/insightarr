"""API v1 metadata only, synthetic HTTP, no live services or credentials."""
import asyncio
import datetime as dt
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi import HTTPException
import httpx

from app import collector, coverage, main, prowlarr, rss, sources, store


def iso(stamp):
    return dt.datetime.fromtimestamp(stamp, dt.timezone.utc).isoformat()


class SearchMonitoring(unittest.TestCase):
    def setUp(self):
        temp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(store, "ROOT", temp))
        self.enterContext(patch.object(store, "DB", temp / "lab.db"))
        self.enterContext(patch.object(sources, "validate_url"))
        self.stamp = 1800000000
        for module in (store, collector, main, prowlarr):
            self.enterContext(patch.object(module, "now", side_effect=lambda: self.stamp))
        store.init()
        self.calls = []
        self.endpoints = {
            "system/status": dict(appName="Prowlarr", version="2.3.0", instanceName="Example"),
            "indexer": [dict(id=1, name="Atlas", enable=True, fields=[dict(value="PRIVATE_KEY")]),
                        dict(id=2, name="North", enable=True), dict(id=3, name="South", enable=False)],
            "indexerstatus": [dict(indexerId=2, disabledTill=iso(self.stamp + 90))],
            "history/1": dict(page=1, records=[], totalRecords=0),
        }
        client = httpx.AsyncClient

        def handler(req):
            self.assertEqual(req.method, "GET")
            self.assertTrue(req.url.path.startswith("/prefix/api/v1/"))
            self.assertTrue(req.headers.get("X-Api-Key") == "PRIVATE_TEST")
            route = req.url.path.removeprefix("/prefix/api/v1/")
            if route == "history":
                self.assertEqual(req.url.params["sortKey"], "date")
                self.assertEqual(req.url.params["sortDirection"], "descending")
                self.assertEqual(req.url.params["pageSize"], "100")
                route += "/" + req.url.params["page"]
            self.calls.append(route)
            payload = self.endpoints[route]
            if isinstance(payload, Exception):
                raise payload
            if type(payload) is int:
                return httpx.Response(payload, text="PRIVATE_BODY")
            return httpx.Response(200, json=payload)

        def mock(**kwargs):
            self.assertFalse(kwargs["follow_redirects"] or kwargs["trust_env"])
            return client(transport=httpx.MockTransport(handler), **kwargs)

        self.enterContext(patch.object(httpx, "AsyncClient", mock))

    def event(self, i, event="indexerQuery", ok=True, **fields):
        return dict(id=i, date=iso(self.stamp - 20 + i), eventType=event, indexerId=1,
                    successful=ok, data=dict(query="PRIVATE_TITLE", url="PRIVATE_URL",
                                             message="PRIVATE_ERROR", **fields))

    def draft(self, name="East"):
        return main.Service(kind="Prowlarr", name=name, url=f"https://{name}.invalid/prefix",
                            key="PRIVATE_TEST")

    def save(self, name="East"):
        return asyncio.run(main.connect("save", self.draft(name)))["id"]

    def view(self, sid=1, hours=24):
        return main.view(service=sid, hours=hours)["services"][0]

    def poll(self, sid=1):
        self.stamp += 15
        with store.db() as c:
            service = c.execute("SELECT * FROM services WHERE id=?", (sid,)).fetchone()
        asyncio.run(collector.collect(service))
        return self.view(sid)

    def test_paginated_replays_restarts_two_instances_and_privacy(self):
        items = [self.event(5, "indexerRss", Source="Sonarr", ElapsedTime="254"),
                 self.event(4, ok=False, statusCode="408", source="Radarr", searchType="manual"),
                 self.event(3, ok=False, source="PRIVATE_AGENT", elapsedTime="12", queryType="movie"),
                 self.event(2, "releaseGrabbed"), self.event(1, "indexerAuth")]
        older = self.event(6, ok=None, source="Prowlarr", elapsedTime="0", cached="1")
        older["date"] = iso(self.stamp - 90500)
        self.endpoints.update({
            "history/1": dict(page=1, totalRecords=6, records=items[:3]),
            "history/2": dict(page=2, totalRecords=6, records=items[2:] + [older]),
        })
        self.save()
        self.assertIn("history/2", self.calls)
        self.endpoints["indexer"][0]["name"] = "West Atlas"
        self.save("West")
        store.init()
        self.poll(2)
        east = self.view()
        self.assertEqual([x["state"] for x in east["stats"]["prowlarr"]["indexers"]],
                         ["Available", "Blocked", "Disabled"])
        self.assertFalse(east["stats"]["prowlarr"]["historyLimited"])
        rows = east["prowlarr"]["queries"]
        self.assertEqual(len(rows), 3)
        self.assertTrue(all(r["indexer"] == "Atlas" for r in rows))
        self.assertTrue(all(r["indexer"] == "West Atlas" for r in self.view(2)["prowlarr"]["queries"]))
        self.assertCountEqual([(r["source"], r["type"], r["averageMs"], r["category"]) for r in rows],
                              [("Sonarr · Unknown instance", "RSS", 254, "None"),
                               ("Radarr · Unknown instance", "Manual", None, "Timeout"),
                               ("Unknown", "Unknown", 12, "Unknown")])
        self.assertEqual(sum(r["success"] for r in rows), 1)
        self.assertEqual(sum(r["failed"] for r in rows), 2)
        weekly = self.view(hours=168)["prowlarr"]["queries"]
        self.assertEqual(len(weekly), 4)
        self.assertIsNone(next(r["averageMs"] for r in weekly if r["unknown"]))
        with store.db() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM prowlarr_queries").fetchone()[0], 8)
            self.assertEqual(c.execute("SELECT count(*) FROM events").fetchone()[0], 0)
            self.assertNotIn("PRIVATE_", "\n".join(c.iterdump()))
            self.assertEqual(rss.sources(c), {})
            self.assertIsNone(coverage.report(c, self.stamp)["rows"][0]["counts"]["tasks"])
        self.assertNotIn("PRIVATE_", json.dumps(main.view()))
        self.assertNotIn("_historyHead", east["stats"])
        self.calls.clear()
        for page in ("history", "queue", "playing"):
            self.assertEqual(asyncio.run(main.media_titles(page)), {})
        self.assertFalse(self.calls)

    def test_match_only_identified_instances_and_keep_local_id(self):
        with store.db() as c:
            for sid, host in enumerate(["first", "second", "second"], start=2):
                c.execute("""INSERT INTO services(id,name,kind,url,token,enabled,revision)
                             VALUES(?,?,'Sonarr',?,?,0,'example')""",
                          (sid, f"Sonarr {sid}", f"http://{host}.invalid:{8000+sid}", store.crypto().encrypt(b"")))
        rows = [self.event(4, source="Sonarr", host="first.invalid"),
                self.event(3, source="Sonarr", host="second.invalid"),
                self.event(2, source="Sonarr 4", host="second.invalid"),
                self.event(1, source="Sonarr 4", host="first.invalid")]
        self.endpoints["history/1"] = dict(page=1, records=rows, totalRecords=4)
        sid = self.save()
        with store.db() as c:
            c.execute("UPDATE services SET name='Renamed' WHERE id=2")
        queries = self.poll(sid)["prowlarr"]["queries"]
        self.assertEqual({q["source"]: q["success"] for q in queries},
                         {"Renamed": 1, "Sonarr · Unknown instance": 2, "Sonarr 4": 1})

    def test_missing_status_partial_history_and_recovery(self):
        self.save()
        initial = self.stamp
        self.endpoints["indexerstatus"] = 403
        self.endpoints["history/1"] = dict(records=[self.event(4)], totalRecords=2, page=1)
        self.endpoints["history/2"] = httpx.ReadTimeout("PRIVATE_FAILURE")
        partial = self.poll()
        self.assertEqual(partial["error"], "Partial collection")
        self.assertEqual(partial["success"], initial)
        panel = partial["stats"]["prowlarr"]
        self.assertEqual([i["state"] for i in panel["indexers"]], ["Unknown", "Unknown", "Disabled"])
        self.assertTrue(panel["historyLimited"])
        self.assertEqual(len(partial["prowlarr"]["queries"]), 1)
        self.endpoints["indexerstatus"] = []
        self.endpoints["history/2"] = dict(records=[self.event(2)], totalRecords=2, page=2)
        recovered = self.poll()
        self.assertIsNone(recovered["error"])
        self.assertEqual(recovered["success"], self.stamp)
        self.assertEqual(sum(q["success"] for q in recovered["prowlarr"]["queries"]), 2)
        self.endpoints["system/status"] = 503
        offline = self.poll()
        self.assertEqual(offline["stats"], {})
        self.assertEqual(offline["prowlarr"], recovered["prowlarr"])
        with store.db() as c:
            self.assertNotIn("PRIVATE_", "\n".join(c.iterdump()))

    def test_saved_encrypted_key_read_only_test_and_identity_guard(self):
        self.save()
        draft = self.draft()
        draft.id, draft.key = 1, ""
        with store.db() as c:
            token = c.execute("SELECT token FROM services").fetchone()[0]
            self.assertTrue(token != b"PRIVATE_TEST" and store.crypto().decrypt(token) == b"PRIVATE_TEST")
            before = list(c.iterdump())
        reply = asyncio.run(main.connect("test", draft))
        self.assertEqual(set(reply), {"version", "capabilities", "partial"})
        self.assertNotIn("PRIVATE_", json.dumps(reply))
        self.endpoints["system/status"]["instanceName"] = "Changed"
        with self.assertRaises(HTTPException):
            asyncio.run(main.connect("test", draft))
        with store.db() as c:
            self.assertEqual(list(c.iterdump()), before)
        self.assertEqual(self.poll()["error"], "Service identity changed")

    def test_pagination_bound_bad_data_unavailable_and_expiry(self):
        for n in range(1, 6):
            self.endpoints[f"history/{n}"] = dict(page=n, totalRecords=5000, records=[self.event(6-n)])
        self.save()
        self.assertEqual(self.calls.count("history/5"), 1)
        self.assertTrue(self.view()["stats"]["prowlarr"]["historyLimited"])
        self.endpoints["indexerstatus"] = [dict(indexerId=1, disabledTill="invalid")]
        self.endpoints["history/1"] = dict(totalRecords=3, records=[dict(eventType="indexerQuery")])
        self.endpoints["indexer"][0]["name"] = "https://example.invalid/?key=PRIVATE_KEY"
        self.endpoints["indexer"][1]["name"] = "PRIVATE_TEST"
        panel = self.poll()["stats"]["prowlarr"]
        self.assertEqual(panel["indexers"][0]["name"], "Indexer #1")
        self.assertEqual(panel["indexers"][1]["name"], "Indexer #2")
        self.assertEqual(panel["indexers"][0]["state"], "Unknown")
        self.assertEqual(self.view()["error"], "Partial collection")
        self.stamp += 91 * 86400
        collector.maintenance()
        self.assertEqual(self.view()["prowlarr"]["queries"], [])

    def test_wrong_kind_unauthorized_and_missing_key_rejected(self):
        draft = self.draft()
        draft.key = ""
        with self.assertRaises(HTTPException):
            asyncio.run(main.connect("save", draft))
        self.assertFalse(self.calls)
        self.endpoints["system/status"]["appName"] = "Sonarr"
        with self.assertRaises(HTTPException):
            self.save()
        self.assertEqual(self.calls, ["system/status"])
        self.endpoints["system/status"]["appName"] = "Prowlarr"
        self.endpoints.update({"indexer": 401, "indexerstatus": 403, "history/1": 401})
        with self.assertRaises(HTTPException) as error:
            self.save()
        self.assertEqual(error.exception.detail, "Authentication failed")
        self.assertFalse(main.view()["services"])

    def test_missing_fields_nullable_status_and_bounded_responses(self):
        self.endpoints["indexerstatus"].append(dict(indexerId=1, disabledTill=None))
        rows = [self.event(3), self.event(2)]
        rows[0]["data"] = None
        rows[1].pop("data")
        self.endpoints["history/1"] = dict(page=1, records=rows, totalRecords=2)
        self.save()
        service = self.view()
        self.assertEqual([x["state"] for x in service["stats"]["prowlarr"]["indexers"]],
                         ["Unknown", "Blocked", "Disabled"])
        q, = service["prowlarr"]["queries"]
        self.assertEqual((q["source"], q["type"], q["success"], q["averageMs"]),
                         ("Unknown", "Unknown", 2, None))
        for date in (None, "2026-12-24", iso(self.stamp + 3600)):
            rows[0]["date"] = date
            self.assertEqual(self.poll()["error"], "Partial collection")
        with patch.object(prowlarr, "MAX_BYTES", 8):
            self.assertEqual(self.poll()["error"], "Prowlarr response too large")

    def test_disabled_url_checked_without_dns_and_bad_legacy_row_ignored(self):
        draft = self.draft()
        draft.enabled = False
        with patch.object(sources.socket, "getaddrinfo") as dns:
            for url in ("https://user:PRIVATE@example.invalid", "https://example.invalid/?apikey=PRIVATE",
                        "https://[invalid", "https://example.invalid:99999", "file:///example"):
                draft.url = url
                with self.assertRaises(HTTPException) as error:
                    asyncio.run(main.connect("save", draft))
                self.assertEqual(error.exception.status_code, 400)
                self.assertNotIn("PRIVATE", error.exception.detail)
            self.assertEqual(main.view()["services"], [])
            draft.url = "https://disabled.invalid/base"
            asyncio.run(main.connect("save", draft))
            dns.assert_not_called()
            self.assertFalse(self.calls)
        with store.db() as c:
            c.execute("""INSERT INTO services(kind,name,enabled,url)
                         VALUES('Radarr','Legacy',0,'https://[invalid')""")
        self.assertTrue(self.view(self.save("West"))["online"])

    def test_optional_poll_does_not_delay_or_duplicate_other_polls(self):
        async def run():
            calls = []
            blocker, done = asyncio.Event(), asyncio.Event()

            async def collect(s, force):
                calls.append(s["kind"])
                if s["kind"] == "Prowlarr":
                    await blocker.wait()
                elif calls.count("Sonarr") == 2:
                    done.set()
                else:
                    collector.wake.set()

            with store.db() as c:
                c.executemany("INSERT INTO services(kind,name,enabled) VALUES(?,?,1)",
                              [(kind, kind) for kind in ("Prowlarr", "Sonarr")])
            with (patch.object(collector, "collect", collect), patch.object(collector, "maintenance"),
                  patch.object(collector, "heartbeat", 0), patch.object(collector, "wake", asyncio.Event())):
                task = asyncio.create_task(collector.loop())
                try:
                    await asyncio.wait_for(done.wait(), timeout=3)
                finally:
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
            self.assertEqual(calls.count("Prowlarr"), 1)
            self.assertEqual(calls.count("Sonarr"), 2)
        asyncio.run(run())
