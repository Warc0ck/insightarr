"""Read-only feature checks with synthetic upstream responses and a disposable store."""
import asyncio
import datetime as dt
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import httpx
from fastapi import HTTPException

from app import collector, coverage, main, operations, rss, sources, store, videos


def status(service, key):
    return next(row["status"] for row in service["capabilities"]["features"] if row["id"] == key)


def arr(kind="Sonarr", version="4.0.21"):
    return {
        "system/status": dict(appName=kind, instanceName="Example", version=version),
        "system/task": [dict(taskName="RssSync", interval=15)],
        "queue": dict(records=[], totalRecords=0),
        "history": dict(records=[], totalRecords=0),
        "wanted/missing": dict(totalRecords=8),
        "wanted/cutoff": dict(totalRecords=0),
        "health": [],
    }


def qb():
    return {
        "app/version": "v5.3.0",
        "transfer/info": dict(dl_info_speed=1, up_info_speed=0, connection_status="connected"),
        "downloading": [dict(hash="a"*40, infohash_v2="b"*64, state="downloading", progress=.4,
                             dlspeed=222, name="PRIVATE_NAME", save_path="PRIVATE_PATH")],
        "completed": [],
    }


class CapabilityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.calls = []
        self.endpoints = {}
        self.stamp = store.now()

        async def get(url):
            route = url.split(".invalid/")[1].removeprefix("api/v3/").removeprefix("api/v2/")
            if route.startswith("torrents/info?"):
                route = "completed" if "filter=completed" in route else "downloading"
            route = route.split("?")[0]
            self.calls.append(route)
            answer = self.endpoints.get(route, 404)
            if callable(answer):
                answer = answer()
            if isinstance(answer, Exception):
                raise answer
            if type(answer) is int:
                return httpx.Response(answer, text="PRIVATE_BODY")
            if isinstance(answer, str):
                return httpx.Response(200, text=answer)
            return httpx.Response(200, json=answer)

        class ReadOnly:
            def __init__(self, **options):
                timeout = options["timeout"]
                assert timeout == 7 or (timeout.connect == 7 and timeout.read == 20)
                assert not options["trust_env"] and not options["follow_redirects"]
                self.get = get

            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                pass

        for p in (patch.object(store, "ROOT", root), patch.object(store, "DB", root / "test.db"),
                  patch.object(sources, "validate_url"), patch.object(httpx, "AsyncClient", ReadOnly),
                  patch.object(collector, "now", side_effect=lambda: self.stamp)):
            p.start()
            self.addCleanup(p.stop)
        store.init()
        with store.db() as c:
            store.put(c, "operating_mode", "scheduling")

    def save(self, kind, name="example", enabled=True):
        draft = main.Service(kind=kind, name=name, url=f"https://{name}.invalid",
                             enabled=enabled, key="synthetic")
        sid = asyncio.run(main.connect("save", draft))["id"]
        return self.view(sid)

    def view(self, sid=1):
        with store.db() as c:
            return collector.view(c, service=sid)["services"][0]

    def poll(self, sid=1, force=False):
        self.stamp += 1
        with store.db() as c:
            s = c.execute("SELECT * FROM services WHERE id=?", (sid,)).fetchone()
        asyncio.run(collector.collect(s, force))
        return self.view(sid)

    def test_arr_supported_totals_and_optional_matching(self):
        for kind in ("Sonarr", "Radarr", "Whisparr"):
            with self.subTest(kind=kind):
                self.endpoints = arr(kind)
                s = self.save(kind, kind)
                self.assertEqual(status(s, "client"), "Not configured")
                self.assertTrue(s["online"])
                self.assertIsNone(s["error"])
                self.assertEqual(s["stats"]["cutoff"], 0)
                for key in ("status", "tasks", "rss", "queue", "history", "missing", "cutoff", "health"):
                    self.assertEqual(status(s, key), "Supported")
        self.endpoints = qb()
        self.save("qBittorrent", "client")
        self.assertEqual(status(self.view(2), "client"), "Supported")
        self.endpoints["app/version"] = 503
        self.poll(4)
        self.assertEqual(status(self.view(2), "client"), "Temporarily unavailable")

    def test_upgrade_refreshes_counts_immediately_and_isolates_instances(self):
        self.endpoints = arr()
        self.save("Sonarr")
        self.save("Sonarr", "second")
        self.calls.clear()
        last_complete = self.poll()
        self.assertNotIn("health", self.calls)
        self.endpoints["system/status"]["version"] = "4.0.22"
        self.endpoints.update({"wanted/missing": 404, "wanted/cutoff": 403, "health": 503})
        changed = self.poll()
        self.assertTrue(changed["online"])
        self.assertEqual(changed["success"], last_complete["success"])
        self.assertTrue(changed["stats"]["partial"])
        self.assertNotIn("missing", changed["stats"])
        self.assertNotIn("cutoff", changed["stats"])
        self.assertNotIn("health", changed["stats"])
        self.assertNotIn("checksAt", changed["stats"])
        self.assertEqual(changed["stats"]["total"], 0)
        self.assertEqual(changed["capabilities"]["version"], "4.0.22")
        self.assertEqual(status(changed, "missing"), "Unsupported")
        self.assertEqual(status(changed, "cutoff"), "Permission denied")
        self.assertEqual(status(changed, "health"), "Temporarily unavailable")
        self.assertEqual(status(self.view(2), "cutoff"), "Supported")
        self.assertEqual(self.view(2)["capabilities"]["version"], "4.0.21")
        store.init()
        with store.db() as c:
            store.put(c, "operating_mode", "scheduling")
        self.assertEqual(self.view(), changed)
        with store.db() as c:
            report = coverage.report(c, self.stamp)
            self.assertEqual(report["rows"][0]["state"], "Partial")
            self.assertTrue(report["rows"][0]["partial"])
            self.assertNotIn("PRIVATE_", "\n".join(c.iterdump()))

    def test_test_draft_rechecks_without_writes_or_rehearsal_change(self):
        self.endpoints = arr("Radarr")
        saved = self.save("Radarr")
        with store.db() as c:
            rule = rss.Rule(service=1, minutes="15,45")
            rss.save(c, rss.Settings(enabled=True, windows="", rules=[rule], version=""), self.stamp)
        # Commit the setup transaction, including its configuration journal,
        # before comparing the entire database around the read-only probe.
        with store.db() as c:
            before = list(c.iterdump())
        self.endpoints["health"] = 401
        draft = main.Service(id=1, name="Draft", kind=saved["kind"], url=saved["url"])
        self.calls.clear()
        result = asyncio.run(main.connect("test", draft))
        self.assertEqual(set(result), {"version", "capabilities", "partial"})
        self.assertEqual(status(result, "health"), "Permission denied")
        self.assertEqual(self.calls.count("health"), 1)
        self.assertNotIn("PRIVATE_", json.dumps(result))
        self.assertNotIn("synthetic", json.dumps(result))
        self.assertEqual(status(self.view(), "health"), "Supported")
        with store.db() as c:
            self.assertEqual(before, list(c.iterdump()))

    def test_partial_poll_retains_alarms_and_blocks_rss_until_recovery(self):
        self.endpoints = arr()
        ended = dt.datetime.fromtimestamp(self.stamp - 3600, dt.timezone.utc).isoformat()
        self.endpoints["system/task"][0]["lastExecution"] = ended
        self.endpoints["queue"] = dict(totalRecords=1, records=[
            dict(id=1, trackedDownloadStatus="warning", title="PRIVATE_TITLE")])
        self.endpoints["health"] = [dict(source="AllowedHostsCheck", message="PRIVATE_MESSAGE")]
        self.save("Sonarr")
        with store.db() as c:
            original = {r["code"] for r in collector.view(c)["incidents"]}
            self.assertEqual(original, {"Queue warning", "RSS sync overdue", "Health · AllowedHostsCheck"})
            rule = rss.Rule(service=1, minutes="15,45")
            rss.save(c, rss.Settings(enabled=True, windows="", rules=[rule], version=""), self.stamp)
            self.assertTrue(rss.audit(c, self.stamp)["ready"])
        self.endpoints.update({"queue": dict(totalRecords=1), "health": [{"message": "PRIVATE_BODY"}],
                               "system/task": httpx.ReadTimeout("PRIVATE_BODY")})
        partial = self.poll(force=True)
        for feature in ("queue", "health", "tasks", "rss"):
            self.assertEqual(status(partial, feature), "Temporarily unavailable")
        with store.db() as c:
            opened = {r["code"] for r in collector.view(c)["incidents"] if not r["closed"]}
            self.assertTrue(original <= opened)
            self.assertFalse(rss.audit(c, self.stamp)["ready"])
            self.assertEqual(rss.report(c, self.stamp)["rows"][0]["state"], "Unavailable")
        self.endpoints = arr()
        self.endpoints["history"] = 500
        self.poll(force=True)
        with store.db() as c:
            # A timer alone must not qualify an incomplete required check.
            self.assertFalse(rss.audit(c, self.stamp)["ready"])
            incidents = c.execute("SELECT closed FROM incidents WHERE code='Service unavailable'").fetchall()
            self.assertEqual([row["closed"] for row in incidents], [None])
            self.assertEqual(c.execute("SELECT count(*) FROM gaps").fetchone()[0], 0)
            row = rss.report(c, self.stamp)["rows"][0]
            self.assertIsNone(row["verifiedAt"])
            self.assertEqual(row["native"], 15)
        self.endpoints = arr()
        self.poll()
        with store.db() as c:
            result = rss.audit(c, self.stamp)
            self.assertTrue(result["ready"])
            self.assertEqual(result["gaps"], 1)
            self.assertFalse(result["evidence_ok"])
            incidents = c.execute("SELECT closed FROM incidents WHERE code='Service unavailable'").fetchall()
            self.assertEqual([row["closed"] for row in incidents], [self.stamp])
            self.assertNotIn("PRIVATE_", "\n".join(c.iterdump()))

    def test_qbittorrent_aliases_privacy_upgrade_and_partial_transfer(self):
        self.endpoints = qb()
        first = self.save("qBittorrent")
        self.assertEqual(status(first, "counters"), "Unsupported")
        self.assertIsNone(first["error"])
        rows = first["stats"]["transfers"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["source"], "Downloading")
        self.assertEqual(set(rows[0]), {"source", "progress", "status", "speed", "eta", "finished"})
        self.assertNotIn("a"*40, json.dumps(first))
        self.assertNotIn("b"*64, json.dumps(first))
        self.endpoints["transfer/info"].update(dl_info_data=25, up_info_data=12)
        self.endpoints["app/version"] = "v5.3.1"
        self.endpoints["completed"] = [dict(hash="b"*64, state="uploading", progress=1, dlspeed=0)]
        second = self.poll()
        self.assertEqual(second["capabilities"]["version"], "v5.3.1")
        self.assertEqual(status(second, "counters"), "Supported")
        self.assertEqual(len(second["stats"]["transfers"]), 1)
        self.assertEqual(second["stats"]["transfers"][0]["source"], "Completed")
        self.endpoints["downloading"] = 403
        third = self.poll()
        self.assertEqual(status(third, "downloads"), "Permission denied")
        self.assertNotIn("active", third["stats"])
        self.assertEqual(third["stats"]["down"], 1)
        self.assertEqual(third["stats"]["transfers"][0]["source"], "Completed")
        with store.db() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM transfer_counters").fetchone()[0], 2)
            self.assertNotIn("PRIVATE_", "\n".join(c.iterdump()))

    def test_jellyfin_optional_scan_task_and_failed_tasks(self):
        self.endpoints = {"System/Info": {"Version": "10.11.5", "Id": "server-one"}, "ScheduledTasks": [],
                          "Sessions": [{"NowPlayingItem": {"Name": "PRIVATE_TITLE"}},
                                       {"PlayState": {"IsPaused": True}, "NowPlayingItem": {"Name": "PRIVATE_TITLE"}}]}
        first = self.save("Jellyfin")
        self.assertIsNone(first["error"])
        self.assertEqual(first["stats"]["playing"], 1)
        self.assertEqual(status(first, "scans"), "Unsupported")
        self.endpoints["ScheduledTasks"] = [dict(Key="RefreshLibrary", LastExecutionResult=dict(Status="Failed"))]
        self.assertEqual(status(self.poll(), "scans"), "Supported")
        self.endpoints["ScheduledTasks"] = 401
        latest = self.poll()
        self.assertEqual(status(latest, "tasks"), "Permission denied")
        self.assertEqual(status(latest, "scans"), "Permission denied")
        self.assertEqual(status(latest, "playback"), "Supported")
        with store.db() as c:
            self.assertTrue(c.execute("SELECT id FROM incidents WHERE code='Task failed' AND closed IS NULL").fetchone())
            self.assertNotIn("PRIVATE_", "\n".join(c.iterdump()))

    def test_locked_timer_cannot_learn_a_replacement_identity_from_collection(self):
        self.endpoints = arr()
        self.save("Sonarr")
        self.save("Sonarr", "second")
        with store.db() as c:
            plan = rss.build(c, rss.Settings(version="", enabled=True, windows="",
                             rules=[rss.Rule(service=1, minutes="05,35")]), self.stamp)
            for mode in ("Managed", "Recovery", "Off", "Dry Run"):
                store.put(c, "rss_plan", json.dumps(dict(plan, mode=mode)))
                c.execute("DELETE FROM service_identity")
                for sid in (1, 2):
                    with self.subTest(mode=mode, service=sid):
                        service = c.execute("SELECT * FROM services WHERE id=?", (sid,)).fetchone()
                        self.stamp += 1
                        accepted = collector.persist(c, service, dict(_identity="candidate", tasks=[]))
                        pin = collector.known_identity(c, sid, service["kind"])
                        current = c.execute("SELECT * FROM services WHERE id=?", (sid,)).fetchone()
                        if mode in ("Managed", "Recovery") and sid == 1:
                            self.assertFalse(accepted)
                            self.assertIsNone(pin)
                            self.assertEqual(current["error"], "Service identity changed")
                            self.assertEqual(current["success"], service["success"])
                            self.assertEqual(current["snapshot"], service["snapshot"])
                        else:
                            self.assertTrue(accepted)
                            self.assertEqual(pin, "candidate")

    def test_unpinned_legacy_jellyfin_first_poll_and_late_conflicting_commit(self):
        self.save("Jellyfin", enabled=False)
        with store.db() as c:
            c.execute("UPDATE services SET enabled=1 WHERE id=1")
            c.execute("INSERT INTO runs VALUES(1,'RefreshLibrary',?,?,'Completed')",
                      (self.stamp-90, self.stamp-60))
        store.init()
        original = {"Version": "10.11.5", "Id": "PRIVATE_ORIGINAL"}
        self.endpoints = {"System/Info": original, "ScheduledTasks": [], "Sessions": []}
        self.assertEqual(asyncio.run(main.media_titles("playing", 1)), {1: None})
        self.assertFalse(self.calls)
        self.assertIsNone(self.poll()["error"])
        self.assertEqual(videos.pinned_server(1), videos.server(original))
        self.assertEqual(asyncio.run(main.media_titles("playing", 1)), {1: []})
        with store.db() as c:
            service = c.execute("SELECT * FROM services WHERE id=1").fetchone()
            late = dict(_identity=videos.server({"Id": "PRIVATE_OTHER"}), playing=2,
                        _play=[("other", "Playback", 2, None)], tasks=[])
            self.assertFalse(collector.persist(c, service, late))
            self.assertEqual(c.execute("SELECT count(*) FROM runs").fetchone()[0], 1)
            self.assertFalse(c.execute("SELECT * FROM jelly_play").fetchall())
            self.assertFalse(c.execute("SELECT * FROM service_identity").fetchall())
            self.assertFalse(c.execute("PRAGMA foreign_key_check").fetchall())
        self.assertEqual(self.view()["error"], "Service identity changed")
        self.assertEqual(videos.pinned_server(1), videos.server(original))

    def test_jellyfin_inventory_pin_protects_saved_service_live_titles_and_history(self):
        original = {"Version": "10.11.5", "Id": "PRIVATE_ORIGINAL"}
        self.endpoints = {"System/Info": original, "ScheduledTasks": [], "Sessions": []}
        first = self.save("Jellyfin")
        # A pre-upgrade inventory pin is sufficient. There is no separate
        # service_identity row for Jellyfin, including after a restart.
        store.init()
        with store.db() as c:
            self.assertEqual(collector.known_identity(c, 1, "Jellyfin"), videos.server(original))
            self.assertFalse(c.execute("SELECT * FROM service_identity").fetchall())
        self.endpoints["System/Info"] = dict(original, Id="PRIVATE_OTHER")
        self.endpoints["Sessions"] = [{"NowPlayingItem": {"Name": "PRIVATE_TITLE"}}]
        start = dt.datetime.fromtimestamp(self.stamp - 30, dt.timezone.utc)
        self.endpoints["ScheduledTasks"] = [dict(Key="RefreshLibrary", LastExecutionResult=dict(
            StartTimeUtc=start.isoformat(), EndTimeUtc=(start+dt.timedelta(seconds=10)).isoformat(),
            Status="Completed"))]
        self.calls.clear()
        self.assertEqual(asyncio.run(main.media_titles("playing", 1)), {1: None})
        self.assertNotIn("Sessions", self.calls)
        draft = main.Service(id=1, name=first["name"], kind="Jellyfin", url=first["url"],
                             editVersion=first["editVersion"], key="replacement")
        for action in ("test", "save"):
            self.calls.clear()
            with self.assertRaises(HTTPException) as failed:
                asyncio.run(main.connect(action, draft))
            self.assertEqual(failed.exception.status_code, 409)
            self.assertEqual(self.calls, ["System/Info"])
        self.calls.clear()
        changed = self.poll()
        self.assertEqual(self.calls, ["System/Info"])
        self.assertEqual(changed["error"], "Service identity changed")
        self.assertEqual(changed["success"], first["success"])
        self.assertEqual(changed["stats"], {})
        self.assertFalse(changed["online"])
        with store.db() as c:
            service = c.execute("SELECT * FROM services WHERE id=1").fetchone()
        self.calls.clear()
        self.assertEqual(asyncio.run(videos.scan(service)), "Identity changed")
        self.assertEqual(self.calls, ["System/Info"])
        with self.assertRaises(HTTPException) as denied:
            asyncio.run(main.media_titles("playing", 1))
        self.assertEqual(denied.exception.status_code, 404)
        with store.db() as c:
            self.assertFalse(c.execute("SELECT * FROM runs").fetchall())
            self.assertFalse(c.execute("SELECT * FROM jelly_play").fetchall())
            self.assertFalse(c.execute("SELECT * FROM service_identity").fetchall())
            self.assertEqual(collector.known_identity(c, 1, "Jellyfin"), videos.server(original))
            self.assertNotIn("PRIVATE_", "\n".join(c.iterdump()))
        self.endpoints["System/Info"] = original
        recovered = self.poll()
        self.assertIsNone(recovered["error"])
        self.assertEqual(recovered["stats"]["playing"], 1)
        self.assertEqual(asyncio.run(main.media_titles("playing", 1)), {1: ["PRIVATE_TITLE"]})
        with store.db() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM runs").fetchone()[0], 1)
            self.assertNotIn("PRIVATE_", "\n".join(c.iterdump()))

    def test_jellyfin_rejects_missing_inconsistent_and_changing_server(self):
        original = {"Version": "10.11.5", "Id": "source"}
        self.endpoints = {"ScheduledTasks": [], "Sessions": [{"NowPlayingItem": {"Name": "PRIVATE_TITLE"}}]}
        for invalid in (None, "", "0"*32):
            self.endpoints["System/Info"] = dict(original, Id=invalid)
            with self.assertRaises(HTTPException):
                self.save("Jellyfin")
        self.endpoints["System/Info"] = original
        first = self.save("Jellyfin")
        for row in (self.endpoints["Sessions"][0], self.endpoints["Sessions"][0]["NowPlayingItem"]):
            row["ServerId"] = "other"
            self.assertEqual(asyncio.run(main.media_titles("playing", 1)), {1: None})
            self.assertEqual(self.poll()["error"], "Service identity changed")
            row["ServerId"] = "source"
            self.assertIsNone(self.poll()["error"])
        self.endpoints["System/Info"] = iter([original, dict(original, Id="other")]*2).__next__
        self.assertEqual(asyncio.run(main.media_titles("playing", 1)), {1: None})
        self.assertEqual(self.poll()["error"], "Service identity changed")
        with store.db() as c:
            self.assertEqual(collector.known_identity(c, first["id"], "Jellyfin"), videos.server(original))

    def test_system_distinguishes_fresh_partial_from_stale_and_failed(self):
        def warnings(age):
            with store.db() as c:
                return [item["message"] for item in operations.status(c, self.stamp+age)["warnings"]
                        if item["component"] == "Collector" and item["service"] == 1]

        self.endpoints = arr()
        self.save("Sonarr")
        self.assertFalse(warnings(0))
        self.endpoints["system/task"] = 403
        self.poll(force=True)
        for age in (0, 89):
            self.assertEqual(warnings(age), ["example · Partial collection"])
        for age in (-1, 90):
            self.assertEqual(warnings(age), ["example · No fresh observation"])
        self.endpoints = arr()
        self.poll()
        self.assertFalse(warnings(0))
        self.endpoints["system/status"] = 503
        self.poll()
        self.assertEqual(warnings(0), ["example · No fresh observation"])

    def test_timezone_mismatch_hides_managed_forecast_and_preserves_native_due(self):
        self.endpoints = arr()
        due = self.stamp + 120
        self.endpoints["system/task"][0]["nextExecution"] = dt.datetime.fromtimestamp(
            due, dt.timezone.utc).isoformat()
        self.save("Sonarr")
        with store.db() as c:
            plan = rss.build(c, rss.Settings(version="", enabled=True, windows="",
                             rules=[rss.Rule(service=1, minutes="05,35")]), self.stamp)
            plan.update(mode="Managed", original={"1": 15}, fallback={"1": 45})
            store.put(c, "rss_plan", json.dumps(plan))
            task = collector.view(c)["tasks"][0]
            self.assertEqual(task["mode"], "Managed")
            self.assertIsNotNone(task["next"])
            with patch.object(rss, "timezone", return_value="Etc/GMT+1"):
                task = collector.view(c)["tasks"][0]
                self.assertEqual(task["mode"], "Managed")
                self.assertIsNone(task["next"])
                self.assertEqual(task["nativeNext"], due)
                expected = rss.control_errors(plan, rss.sources(c))
                self.assertTrue(expected)
                warnings = operations.status(c, self.stamp)["warnings"]
                self.assertTrue(set(expected) <= {r["message"] for r in warnings if r["component"] == "Scheduler"})
            c.execute("DELETE FROM service_identity")
            expected = rss.control_errors(plan, rss.sources(c))
            self.assertTrue(expected)
            warnings = operations.status(c, self.stamp)["warnings"]
            self.assertTrue(set(expected) <= {r["message"] for r in warnings if r["component"] == "Scheduler"})

    def test_disabled_failed_and_legacy_snapshots(self):
        s = self.save("Sonarr", enabled=False)
        self.assertFalse(self.calls)
        self.assertIsNone(s["capabilities"]["checked"])
        self.assertEqual(status(s, "queue"), "Not configured")
        self.endpoints = arr()
        self.save("Sonarr", "other")
        with store.db() as c:
            c.execute("UPDATE services SET snapshot=? WHERE id=2", (json.dumps(dict(
                version="4.0.20", checksAt=self.stamp, countsAt=self.stamp, missing=1, cutoff=1, health=0)),))
        self.assertIsNone(self.view(2)["capabilities"]["checked"])
        self.assertEqual(status(self.poll(2), "health"), "Supported")
        self.endpoints["system/status"] = 403
        failed = self.poll(2)
        self.assertFalse(failed["online"])
        self.assertEqual(failed["stats"], {})
        self.assertEqual(status(failed, "status"), "Permission denied")
        self.assertEqual(failed["capabilities"]["version"], "4.0.21")
        self.assertNotIn("PRIVATE_", json.dumps(failed))

    def test_public_version_without_authorized_reads_rejects_save(self):
        for code in (403, 404, 503):
            self.endpoints = {"app/version": "v5.3.0", "transfer/info": 401, "downloading": 403, "completed": code}
            with self.assertRaises(HTTPException) as failed:
                self.save("qBittorrent")
            self.assertEqual(failed.exception.status_code, 400)
            self.assertEqual(failed.exception.detail, "Authentication failed")
        with store.db() as c:
            self.assertFalse(collector.view(c)["services"])

    def test_only_version_cannot_replace_working_credentials(self):
        self.endpoints = qb()
        original = self.save("qBittorrent")
        draft = main.Service(id=1, kind=original["kind"], name=original["name"], url=original["url"],
                             editVersion=original["editVersion"], key="replacement")
        self.endpoints = {"app/version": "v5.3.1", "transfer/info": 503, "downloading": 404, "completed": 404}
        result = asyncio.run(main.connect("test", draft))
        self.assertEqual(status(result, "speeds"), "Temporarily unavailable")
        with self.assertRaises(HTTPException) as failed:
            asyncio.run(main.connect("save", draft))
        self.assertEqual(failed.exception.status_code, 400)
        self.assertEqual(self.view(), original)
        with store.db() as c:
            token = c.execute("SELECT token FROM services WHERE id=1").fetchone()[0]
            self.assertTrue(store.crypto().decrypt(token) == b"synthetic")
