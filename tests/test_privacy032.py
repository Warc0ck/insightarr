"""Shared display preferences and transient labels on isolated, synthetic stores."""
import asyncio
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi import HTTPException, Response
import httpx

from app import collector, main, recovery, sources, store, videos


class Privacy(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(store, "ROOT", root))
        self.enterContext(patch.object(store, "DB", root / "lab.db"))
        self.enterContext(patch.object(main, "sessions", {}))
        self.enterContext(patch.object(sources, "validate_url"))
        store.init()

    def add(self, sid, kind="Sonarr", enabled=True, snapshot=None):
        with store.db() as c:
            c.execute("""INSERT INTO services(id,name,kind,url,token,enabled,revision,snapshot,checked,success)
                         VALUES(?,?,?,?,?,?,?,?,?,?)""",
                      (sid, f"Source {sid}", kind, f"https://source{sid}.invalid",
                       store.crypto().encrypt(b"synthetic"), enabled, str(sid), json.dumps(snapshot or {}),
                       store.now(), store.now()))
            if kind == "Jellyfin":
                c.execute("INSERT INTO jelly_inventory(service,server,status) VALUES(?,?,'Pending')",
                          (sid, videos.server({"Id": "example-media"})))

    def mock(self, handler):
        client = httpx.AsyncClient
        self.enterContext(patch.object(httpx, "AsyncClient",
                                      lambda **options: client(transport=httpx.MockTransport(handler), **options)))

    def test_existing_database_defaults_restart_and_stale_device(self):
        self.add(1)
        with store.db() as c:
            collector.save_panels(c, ["queue"])
            c.execute("INSERT INTO events VALUES(1,'7',?,'grabbed','')", (store.now(),))
            self.assertFalse(store.get(c, "show_titles"))
        store.init()
        original = main.view()
        self.assertIs(original["showTitles"], False)
        self.assertEqual(original["privacyVersion"], 0)
        before = main.Privacy(showTitles=True, version=0)
        self.assertEqual(main.save_privacy(before), {"showTitles": True, "privacyVersion": 1})
        store.init()
        selected = main.view(service=1)
        self.assertIs(selected["showTitles"], True)
        self.assertEqual(selected["privacyVersion"], 1)
        self.assertEqual(selected["events"], original["events"])
        self.assertEqual(selected["overview"], ["queue"])
        latest = main.save_privacy(main.Privacy(showTitles=False, version=1))
        self.assertEqual(latest, {"showTitles": False, "privacyVersion": 2})
        self.assertEqual(main.save_privacy(main.Privacy(showTitles=False, version=2)), latest)
        with self.assertRaises(HTTPException) as stale:
            main.save_privacy(before)
        self.assertEqual(stale.exception.status_code, 409)
        self.assertIs(main.view()["showTitles"], False)

    def test_http_sessions_and_strict_settings(self):
        async def run():
            headers = {"X-Insightarr": "1"}
            body = {"showTitles": True, "version": 0}
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app),
                                         base_url="http://test") as client:
                self.assertEqual((await client.post("/api/privacy", headers=headers, json=body)).status_code, 401)
                self.assertEqual((await client.get("/api/titles/torrents?service=1")).status_code, 401)
                with store.db() as account_db:
                    account_db.execute("INSERT OR IGNORE INTO accounts(id,username,role) VALUES(1,'fixture','Administrator')")
                main.issue_session(Response())
                first = next(iter(main.sessions))
                client.cookies.set("sid", first)
                self.assertEqual((await client.post("/api/privacy", json=body)).status_code, 403)
                for bad in ({"showTitles": 1}, {"showTitles": "true"}, {"version": False},
                            {"version": -1}, {"extra": "PRIVATE_VALUE"}):
                    response = await client.post("/api/privacy", headers=headers, json={**body, **bad})
                    self.assertEqual(response.status_code, 422)
                    self.assertNotIn("PRIVATE_", response.text)
                result = await client.post("/api/privacy", headers=headers, json=body)
                self.assertEqual(result.status_code, 200)
                self.assertEqual(result.json(), {"showTitles": True, "privacyVersion": 1})
                current = (await client.get("/api/view")).json()
                self.assertEqual(current["privacySession"], main.sessions[first]["ref"])
                self.assertNotIn(first, json.dumps(current))
                with store.db() as account_db:
                    account_db.execute("INSERT OR IGNORE INTO accounts(id,username,role) VALUES(1,'fixture','Administrator')")
                main.issue_session(Response())
                second = next(s for s in main.sessions if s != first)
                client.cookies.set("sid", second)
                shared = (await client.get("/api/view")).json()
                self.assertNotEqual(shared["privacySession"], current["privacySession"])
                self.assertIs(shared["showTitles"], True)
                self.assertEqual((await client.post("/api/privacy", headers=headers, json=body)).status_code, 409)
        asyncio.run(run())

    def test_scoped_live_lookups_and_identity_replacement(self):
        self.add(1)
        self.add(2)
        self.add(3, "Jellyfin")
        self.add(4, enabled=False)
        info = {"appName": "Sonarr", "instanceName": "Example"}
        with store.db() as c:
            c.execute("INSERT INTO service_identity VALUES(1,?)", (recovery.identity(info, "https://source1.invalid"),))
        calls = []

        def handler(req):
            calls.append(req.url.host)
            if req.url.path.endswith("/system/status"):
                return httpx.Response(200, json=info)
            if req.url.path == "/System/Info":
                return httpx.Response(200, json={"Id": "example-media"})
            if req.url.path == "/Sessions":
                return httpx.Response(200, json=[{"NowPlayingItem": {"Name": "PRIVATE_PLAYING"}},
                                                 {"NowPlayingItem": {"Name": "PRIVATE_PAUSED"},
                                                  "PlayState": {"IsPaused": True}}])
            return httpx.Response(200, json={"records": [
                {"id": 7, "title": "PRIVATE_QUEUE", "sourceTitle": "PRIVATE_" + req.url.host}]})

        self.mock(handler)
        for page, service in (("torrents", None), ("queue", 0), ("queue", 2**63), ("queue", 4),
                              ("playing", 2), ("history", 3), ("unknown", 1), ("torrents", 1)):
            with self.assertRaises(HTTPException):
                asyncio.run(main.media_titles(page, service))
        self.assertFalse(calls)
        self.assertEqual(asyncio.run(main.media_titles("queue", 1)), {1: {"7": "PRIVATE_QUEUE"}})
        self.assertEqual(set(calls), {"source1.invalid"})
        self.assertEqual(asyncio.run(main.media_titles("playing", 3)), {3: ["PRIVATE_PLAYING"]})
        self.assertEqual(asyncio.run(main.media_titles("history")),
                         {1: {"7": "PRIVATE_source1.invalid"}, 2: {"7": "PRIVATE_source2.invalid"}})
        info["instanceName"] = "Replacement"
        calls.clear()
        self.assertEqual(asyncio.run(main.media_titles("queue", 1)), {1: None})
        self.assertEqual(len(calls), 1)
        self.assertNotIn("PRIVATE_", json.dumps(main.view()))

    def test_ambiguous_live_records_remain_anonymous(self):
        self.add(1)

        def handler(req):
            if req.url.path.endswith("/system/status"):
                return httpx.Response(200, json={"appName": "Sonarr"})
            return httpx.Response(200, json={"records": [
                {"id": ref, "title": label, "sourceTitle": label}
                for ref, label in [(1, "A"), (2, "B"), (1, "C"), (1, "A"), (2, "B"), (3, None), (3, "D")]
            ]})

        self.mock(handler)
        for page in ("history", "queue"):
            self.assertEqual(asyncio.run(main.media_titles(page, 1)), {1: {"2": "B"}})

    def test_late_result_after_disable(self):
        self.add(1)

        async def late(*args, **kwargs):
            with store.db() as c:
                c.execute("UPDATE services SET enabled=0 WHERE id=1")
            return {"7": "PRIVATE_LATE"}

        with patch.object(main, "fetch", late):
            self.assertEqual(asyncio.run(main.media_titles("queue", 1)), {})

    def test_only_event_rows_carry_history_references(self):
        for sid, kind in enumerate(("Sonarr", "Sonarr", "Whisparr", "Jellyfin", "Radarr"), 1):
            self.add(sid, kind)
        stamp = store.now() - 60
        # Two instances issued the same ID at the same time. Neither timestamp
        # nor a matching path identifies the video processed by Jellyfin.
        valid = [(1, "7"), (2, "7"), (3, "0"), (5, str(2**63 - 1))]
        invalid = [(4, "7"), (1, "PRIVATE_LABEL"), (1, "-1"), (1, "07"),
                   (1, "7.0"), (1, "７"), (1, str(2**63))]
        with store.db() as c:
            c.executemany("INSERT INTO events VALUES(?,?,?,'downloadFolderImported','PRIVATE_REF')",
                          [(sid, remote, stamp) for sid, remote in valid + invalid])
            c.execute("INSERT INTO events VALUES(1,'8',?,'grabbed','PRIVATE_REF')", (stamp,))
            c.execute("INSERT INTO runs VALUES(1,'RssSync',?,?,'Observed')", (stamp-3, stamp+5))
            c.execute("INSERT INTO import_runs VALUES(1,'ManualImport',?,?)", (stamp-3, stamp+5))
            c.execute("""INSERT INTO jelly_jobs(service,start,end,source,fingerprint,result,trigger,decode,encode)
                         VALUES(4,?,?,'Log','PRIVATE_JOB','Completed','Scheduled','Unknown','Unknown')""",
                      (stamp-3, stamp+5))

        def references(rows):
            return sorted((r["service"], r["remote"]) for r in rows if "remote" in r)

        review = main.review_activity()["rows"]
        timeline = main.activity_timeline()["runs"]
        selected = main.activity_timeline(services="2")["runs"]
        report = main.preview_activity(4)
        self.assertEqual(references(review), sorted(valid + [(1, "8")]))
        self.assertEqual(references(timeline), valid)
        self.assertEqual(references(selected), [(2, "7")])
        self.assertEqual(references(report["imports"]), valid)
        self.assertEqual(references(report["runs"]), [])
        self.assertEqual(references(report["runs"][0]["importMatches"]), valid)
        self.assertTrue(all("remote" not in r or r["kind"] == "events" for r in review))
        self.assertTrue(all("remote" not in r or r["source"] == "History" for r in timeline))
        output = json.dumps([review, timeline, report])
        for internal in ("PRIVATE_", "service_kind", "fingerprint", '"match"'):
            self.assertNotIn(internal, output)

    def test_sign_out_while_waiting_for_names(self):
        self.add(1)

        async def run():
            started, release = asyncio.Event(), asyncio.Event()

            async def delayed(*args, **kwargs):
                started.set()
                await release.wait()
                return {"7": "PRIVATE_LATE"}

            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app),
                                         base_url="http://test") as client:
                with store.db() as account_db:
                    account_db.execute("INSERT OR IGNORE INTO accounts(id,username,role) VALUES(1,'fixture','Administrator')")
                main.issue_session(Response())
                client.cookies.set("sid", next(iter(main.sessions)))
                with patch.object(main, "fetch", delayed):
                    pending = asyncio.create_task(client.get("/api/titles/queue?service=1"))
                    try:
                        await asyncio.wait_for(started.wait(), 2)
                        logout = await client.post("/api/logout", headers={"X-Insightarr": "1"})
                        self.assertEqual(logout.status_code, 200)
                    finally:
                        release.set()
                    result = await pending
                    self.assertEqual(result.status_code, 401)
                    self.assertNotIn("PRIVATE_", result.text)
                    self.assertEqual(result.headers["cache-control"], "no-store")
        asyncio.run(run())

    def test_unsafe_name_fields_are_omitted_at_each_source(self):
        invalid = [None, 42, {"path": "PRIVATE_PATH"}, ["PRIVATE_VALUE"], "Name\nHeader",
                   "/private/folder/file", r"C:\folder\file", "folder/file", "https://example.invalid",
                   "Echo SYNTHETIC", "Api-Key: example", "Bearer value", "magnet:?xt=private",
                   "a"*40, "B"*64, "Private " + "c"*32]
        labels = ["Example · Häme (2026)", *invalid]
        hashes = [f"{i+1:040x}" for i in range(len(labels))]
        self.add(1)
        self.add(2, "Jellyfin")
        self.add(3, "qBittorrent", snapshot={"torrents": {h: {"_item": i} for i, h in enumerate(hashes)}})

        def handler(req):
            if req.url.path.endswith("/system/status"):
                return httpx.Response(200, json={"appName": "Sonarr"})
            if req.url.path == "/System/Info":
                return httpx.Response(200, json={"Id": "example-media"})
            if req.url.path == "/Sessions":
                return httpx.Response(200, json=[{"NowPlayingItem": {"Name": name}} for name in labels])
            if req.url.path.endswith("/torrents/info"):
                rows = [{"hash": h, "name": label} for h, label in zip(hashes, labels)]
                return httpx.Response(200, json=rows if req.url.params["filter"] == "downloading" else [])
            rows = [{"id": i, "title": label, "sourceTitle": label} for i, label in enumerate(labels)]
            return httpx.Response(200, json={"records": rows})

        self.mock(handler)
        for page in ("queue", "history"):
            self.assertEqual(asyncio.run(main.media_titles(page)), {1: {"0": labels[0]}})
        self.assertEqual(asyncio.run(main.media_titles("playing")), {2: [labels[0]]})
        token = main.view(service=3)["services"][0]["stats"]["transfers"][0]["titleRef"]
        self.assertEqual(asyncio.run(main.media_titles("torrents", 3)), {3: {token: labels[0]}})

    def test_torrent_aliases_reordering_ambiguity_and_privacy(self):
        v1, v2, other = "a"*40, "b"*64, "c"*40
        snapshot = {"torrents": {v1: {"_item": 0}, v2: {"_item": 0}, other: {"_item": 2}}}
        self.add(1, "qBittorrent", snapshot=snapshot)
        self.add(2, "qBittorrent", snapshot=snapshot)

        def refs(sid):
            return [r["titleRef"] for r in main.view(service=sid)["services"][0]["stats"]["transfers"]]

        one, two = refs(1)
        self.assertFalse({one, two}.intersection(refs(2)))
        self.assertNotIn("titleRef", json.dumps(main.view()))
        self.assertNotIn("titleRef", json.dumps(main.view(service=1)["queue"]))
        active = [{"hash": other, "name": "PRIVATE_SECOND"}, {"hash": "d"*40, "name": "PRIVATE_UNOBSERVED"}]
        complete = [{"infohash_v2": v2, "name": "PRIVATE_FIRST"}]
        hosts = set()

        def handler(req):
            hosts.add(req.url.host)
            return httpx.Response(200, json=active if req.url.params["filter"] == "downloading" else complete)

        self.mock(handler)
        labels = asyncio.run(main.media_titles("torrents", 1))
        self.assertEqual(hosts, {"source1.invalid"})
        self.assertEqual(labels, {1: {one: "PRIVATE_FIRST", two: "PRIVATE_SECOND"}})
        for raw in (v1, v2, other):
            self.assertNotIn(raw, json.dumps([labels, main.view(service=1)]))
        active.append({"hash": v1, "name": "PRIVATE_CONFLICT"})
        self.assertEqual(asyncio.run(main.media_titles("torrents", 1)), {1: {two: "PRIVATE_SECOND"}})
        active[-1]["infohash_v2"] = other
        self.assertEqual(asyncio.run(main.media_titles("torrents", 1)), {1: {}})
        active.pop()
        complete[0]["name"] = v1.upper()
        self.assertEqual(asyncio.run(main.media_titles("torrents", 1)), {1: {two: "PRIVATE_SECOND"}})
        self.assertNotIn("PRIVATE_", json.dumps(main.view(service=1)))
        snapshot_file = store.ROOT / "backups" / store.backup()
        for data in (store.DB.read_bytes(), snapshot_file.read_bytes()):
            for marker in (one, two, "PRIVATE_"):
                self.assertFalse(marker.encode() in data)
