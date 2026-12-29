"""Cross-component journey checks on disposable stores."""
import asyncio
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi import HTTPException, Response
import httpx

from app import collector, journey, main, sources, store


class Integration(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(store, "ROOT", root))
        self.enterContext(patch.object(store, "DB", root / "lab.db"))
        self.enterContext(patch.object(main, "sessions", {}))
        store.init()
        with store.db() as c:
            for n, kind in enumerate(("Sonarr", "Radarr", "Jellyfin"), 1):
                c.execute("""INSERT INTO services(id,kind,name,enabled,revision,url,token)
                            VALUES(?,?,?,1,'a',?,?)""", (n, kind, "Source "+str(n),
                            f"https://host{n}.invalid", store.crypto().encrypt(b"synthetic")))

    def test_alert_keeps_original_journeys_across_partial_recovery_and_queue_reuse(self):
        # Exercise the collector and the historical GET independently of the
        # warning detector. Two rows can recover in different observations.
        def poll(stamp, affected, key):
            queue = [dict(id=i, ref=key*40, progress=.3, status="downloading", warning=False)
                     for i in affected]
            with store.db() as c, patch.object(collector, "now", return_value=stamp), \
                    patch.object(journey, "alerts", return_value={"Stalled download": affected}):
                collector.persist(c, c.execute("SELECT * FROM services WHERE id=1").fetchone(),
                                  dict(queue=queue, total=len(queue)))
                return c.execute("SELECT id FROM incidents WHERE code='Stalled download'").fetchone()[0]

        t = store.now()
        iid = poll(t, [10, 11], "a")
        saved = main.download_journey(1, item=10, incident=iid)
        self.assertEqual(saved["captured"], t)
        self.assertNotIn("a"*40, json.dumps(saved))
        poll(t+10, [11], "a")
        with store.db() as c:
            self.assertEqual(dict(c.execute("SELECT item,active FROM incident_journeys")), {10: 0, 11: 1})
            first = c.execute("SELECT id FROM incident_journeys WHERE item=10").fetchone()[0]
        poll(t+15, [10, 11], "b")
        self.assertEqual(main.download_journey(1, item=10, incident=iid)["captured"], t+15)
        self.assertEqual(main.download_journey(1, item=10, incident=iid, evidence=first), saved)
        poll(t+20, [], "a")
        poll(t+30, [10], "b")
        for item in (10, 11):
            self.assertEqual(main.download_journey(1, item=item, incident=iid)["captured"], t+15)
        for args, code in ((dict(service=2, item=10), 404), (dict(service=1, item=12), 404),
                           (dict(service=1, job=10), 400), (dict(service=1, video=10), 400)):
            with self.assertRaises(HTTPException) as error:
                main.download_journey(**args, incident=iid)
            self.assertEqual(error.exception.status_code, code)
        with store.db() as c:
            c.execute("DELETE FROM incidents WHERE id=?", (iid,))
            self.assertFalse(c.execute("PRAGMA foreign_key_check").fetchall())
        with self.assertRaises(HTTPException):
            main.download_journey(1, item=10, incident=iid)

    def test_separate_qbittorrent_page_limits_and_optional_counters(self):
        from unittest.mock import Mock
        async def check(name, path, parser):
            if name == "speeds":
                return {}
            n = 1 if name == "downloads" else 100
            return parser([dict(hash=f"{i+1:040x}", state="downloading", progress=.2,
                                dlspeed=0, completed=-1, added_on=-1) for i in range(n)])
        data = asyncio.run(sources.transfers(check, Mock()))
        self.assertTrue(data["truncated"])
        self.assertFalse(data["_downloadingTruncated"])
        self.assertTrue(all(r["bytesDone"] is None for r in data["torrents"].values()))

    def test_authenticated_posts_and_expiry_during_live_video_lookup(self):
        async def run():
            headers = {"X-Insightarr": "1"}
            path = "/api/titles/videos?service=3"
            save = "/api/journey/thresholds"
            body = dict(service=1, version=0, **journey.DEFAULTS)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app),
                                         base_url="http://test") as client:
                with store.db() as account_db:
                    account_db.execute("INSERT OR IGNORE INTO accounts(id,username,role) VALUES(1,'fixture','Administrator')")
                main.issue_session(Response())
                client.cookies.set("sid", next(iter(main.sessions)))
                for url, data in ((path, {"items": [1]}), (save, body)):
                    self.assertEqual((await client.post(url, json=data)).status_code, 403)
                for bad in ([], [True], ["1"], [1]*101):
                    result = await client.post(path, headers=headers, json={"items": bad})
                    self.assertEqual(result.status_code, 422)
                for bad in (dict(stall=False), dict(failures=0), dict(libraryDelay=1441),
                            dict(backlog="1"), dict(extra="PRIVATE_FIELD")):
                    result = await client.post(save, headers=headers, json={**body, **bad})
                    self.assertEqual(result.status_code, 422)
                    self.assertNotIn("PRIVATE_", result.text)
                ok = await client.post(save, headers=headers, json=dict(body, stall=1))
                self.assertEqual(ok.json()["version"], 1)
                self.assertEqual((await client.post(save, headers=headers, json=body)).status_code, 409)

                async def revoke(*args, **kwargs):
                    main.sessions.clear()
                    return {1: "PRIVATE_VALUE"}

                with patch.object(main, "fetch", revoke):
                    result = await client.post(path, headers=headers, json={"items": [1]})
                self.assertEqual(result.status_code, 401)
                self.assertNotIn("PRIVATE_", result.text)
        asyncio.run(run())
