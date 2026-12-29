"""Offline checks. Each database lives in its own temporary directory."""

import asyncio
import datetime as dt
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch, AsyncMock
from contextlib import closing
from app import collector as cc, sources, store


class Core(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        for mock in (
            patch.object(store, "ROOT", root),
            patch.object(store, "DB", root / "db.sqlite"),
            patch.dict(os.environ, TZ="Europe/Helsinki"),
        ):
            mock.start()
            self.addCleanup(mock.stop)
        store.init()
        with store.db() as c:
            c.execute(
                "INSERT INTO services(kind,name,enabled,revision) VALUES('Sonarr','Series',1,'a')"
            )
            self.s = c.execute("SELECT * FROM services").fetchone()

    def test_health_cycles(self):
        from app.diagnostics import checks
        def issue(source, severity="warning"):
            return dict(source=source, type=severity, message="PRIVATE_MESSAGE")

        host = issue("AllowedHostsCheck")
        idx = issue("IndexerLongTermStatusCheck", "error")
        with store.db() as c:
            c.execute("INSERT INTO destinations(name,kind,config,daily) VALUES('Test','Webhook','configured',1)")
            def step(ts, rows):
                cc.persist(c, self.s, dict(checksAt=ts, healthChecks=checks(rows)))
                return cc.view(c)["incidents"]
            opened = step(100, [host,idx])
            self.assertEqual(len(opened), 2)
            self.assertEqual(opened[0]["severity"], "error")
            iid = opened[0]["id"]
            c.execute("INSERT INTO incident_dismissals VALUES(?,105)", (iid,))
            cc.persist(c,self.s,dict(health=2,checksAt=100))
            self.assertEqual({i["last_seen"] for i in cc.view(c)["incidents"]}, {100})
            again = step(200, [dict(idx, message="changed", type="notice"), host])
            self.assertEqual(again[1]["dismissed"], 105)
            self.assertEqual(again[1]["severity"], "notice")
            self.assertEqual(again[1]["opened"], 100)
            self.assertEqual(again[1]["last_seen"], 200)
            self.assertEqual(cc.view(c)["pending"], 2)
            resolved = step(300, [host])
            self.assertEqual(resolved[1]["closed"], 300)
            self.assertEqual(resolved[1]["last_seen"], 200)
            latest = step(400, [host,idx])
            self.assertEqual(len(latest), 3)
            self.assertNotEqual(latest[0]["id"], iid)
            self.assertIsNone(latest[0]["dismissed"])
            self.assertEqual(cc.view(c)["pending"], 4)
            self.assertNotIn("PRIVATE_MESSAGE", "\n".join(c.iterdump()))

    def test_health_split(self):
        from app.diagnostics import checks, GROUP
        with store.db() as c:
            c.execute("INSERT INTO destinations(name,kind,config,daily) VALUES('Test','Webhook','configured',1)")
            old = cc.incident(c,self.s,GROUP,True,observed=10)
            c.execute("INSERT INTO incident_dismissals VALUES(?,11)", (old,))
            items = checks([dict(source="AllowedHostsCheck"),dict(source="DiskSpaceCheck")])
            cc.reconcile_health(c,self.s,items,20)
            cc.reconcile_health(c,self.s,items,25)
            rows = cc.view(c)["incidents"]
            self.assertEqual(len(rows),3)
            self.assertTrue(all(i["dismissed"] == 11 for i in rows))
            self.assertEqual(rows[-1]["split"],1)
            self.assertEqual(rows[-1]["closed"],20)
            self.assertEqual(cc.view(c)["pending"],1)
            cc.reconcile_health(c,self.s,{},30)
            cc.reconcile_health(c,self.s,items,40)
            self.assertTrue(all(not i["dismissed"] for i in cc.view(c)["incidents"][:2]))

    def test_health_absent_and_invalid(self):
        from app.diagnostics import checks
        with store.db() as c:
            cc.reconcile_health(c,self.s,checks([dict(source="AllowedHostsCheck")]),100)
            cc.persist(c,self.s,{},"Connection timed out")
            for bad in (None, {}, [{"message":"bad"}], [{"source":""}]):
                with self.assertRaises(ValueError):
                    checks(bad)
            cc.persist(c,self.s,dict(health=1,checksAt=100))
            current = [r for r in cc.view(c)["incidents"] if not r["closed"]]
            self.assertEqual(len(current),1)
            self.assertEqual(current[0]["last_seen"],100)

    def test_health_unknown_and_duplicates(self):
        from app.diagnostics import checks
        issue = dict(source="PRIVATE_SOURCE", message="PRIVATE_MESSAGE", wikiUrl="PRIVATE_URL")
        rows = checks([dict(issue,type="error"),dict(issue,type="notice"),dict(source="Other")])
        self.assertEqual(len(rows),2)
        self.assertNotIn("PRIVATE", json.dumps(rows))
        self.assertEqual(next(iter(rows.values()))["severity"],"error")
        self.assertEqual(rows,checks([dict(source="Other"),dict(issue,type="error")]))

    def test_bad_urls(self):
        for url in (
            "file:///etc",
            "http://user:pw@host",
            "http://host/?x=1",
            "http://127.0.0.1",
            "http://[::1]",
            "http://169.254.1.1",
            "http://[::ffff:127.0.0.1]",
        ):
            with self.assertRaises(sources.Invalid):
                sources.validate_url(url)

    def test_times(self):
        self.assertIsNone(sources.epoch("0001-01-01T00:00:00Z"))
        self.assertEqual(
            sources.epoch("2026-01-01T02:00:00+02:00"),
            sources.epoch("2026-01-01T00:00:00Z"),
        )
        self.assertEqual(sources.ref("A" * 40), "a" * 40)
        self.assertEqual(sources.ref("private"), "")

    def test_overlaps(self):
        def run(s, a, b):
            return dict(
                start=a, end=b, service=s, name=str(s), task="RssSync", kind="Radarr"
            )

        runs = [run(1, 1, 6), run(2, 6, 9), run(1, 1, 4), run(3, 5, 7)]
        self.assertEqual([x["duration"] for x in cc.analyze(runs)[0]], [1, 1])
        self.assertEqual(cc.media_overlaps(runs), [])
        runs[3].update(kind="Jellyfin", task="RefreshLibrary")
        self.assertEqual(len(cc.media_overlaps(runs)), 2)
        self.assertEqual(cc.analyze(runs)[0], [])

    def test_ambiguous_match(self):
        with store.db() as c:
            cc.persist(c, self.s, dict(queue=[dict(ref="a" * 40, warning=False)]))
            for name in ("one", "two"):
                c.execute(
                    "INSERT INTO services(kind,name,enabled,success,snapshot) VALUES('qBittorrent',?,1,?,?)",
                    (
                        name,
                        store.now(),
                        json.dumps(dict(torrents={"a" * 40: dict(speed=1)})),
                    ),
                )
            self.assertNotIn("client", cc.view(c)["queue"][0])

    def test_stale_poll(self):
        with store.db() as c:
            c.execute("UPDATE services SET revision='b'")
            cc.persist(c, self.s, dict(version="old"))
            self.assertFalse(cc.view(c)["services"][0]["online"])

    def test_dedup_and_gap(self):
        with store.db() as c:
            c.execute("INSERT INTO destinations(name,kind,config,daily) VALUES('Test','Webhook','configured',1)")
            for _ in range(2):
                cc.persist(
                    c,
                    self.s,
                    dict(
                        events=[dict(id=11, at=store.now(), action="grabbed", ref="")]
                    ),
                )
            for _ in range(2):
                cc.persist(c, self.s, {}, "Service down")
            v = cc.view(c)
            self.assertEqual(
                (len(v["events"]), len(v["incidents"]), v["pending"]), (1, 1, 1)
            )
            self.assertFalse(v["services"][0]["online"])
            cc.persist(c, c.execute("SELECT * FROM services").fetchone(), {})
            v = cc.view(c)
            self.assertEqual((len(v["gaps"]), v["pending"]), (1, 2))
            self.assertTrue(v["incidents"][0]["closed"])

    def test_backup(self):
        with store.db() as c:
            c.execute(
                "UPDATE services SET token=?", (store.crypto().encrypt(b"dummy"),)
            )
        with closing(sqlite3.connect(store.ROOT / "backups" / store.backup())) as b:
            token = b.execute("SELECT token FROM services").fetchone()[0]
            self.assertNotEqual(token, b"dummy")
            self.assertEqual(store.crypto().decrypt(token), b"dummy")

    def test_missing_key(self):
        (store.ROOT / "secret.key").unlink()
        with self.assertRaises(RuntimeError):
            store.init()

    def test_maintenance(self):
        ts = int(dt.datetime(2026, 12, 22, 6, 10, tzinfo=dt.timezone.utc).timestamp())
        with store.db() as c:
            c.execute("INSERT INTO destinations(name,kind,config,daily) VALUES('Test','Webhook','configured',1)")

            c.execute("INSERT INTO samples VALUES(1,1,1,1,1)")
        with patch.object(cc, "now", return_value=ts):
            cc.maintenance()
            cc.maintenance()
        with store.db() as c:
            self.assertEqual(cc.view(c)["pending"], 1)
            self.assertEqual(c.execute("SELECT count(*) FROM samples").fetchone()[0], 0)

    def test_retry(self):
        with store.db() as c:
            c.execute("INSERT INTO destinations(name,kind,config) VALUES('Test','Webhook',?)", (store.crypto().encrypt(b"{}"),))
            cc.notify(c, "test")
        with patch.object(cc, "send", new=AsyncMock(side_effect=RuntimeError)):
            asyncio.run(cc.deliver())
        with store.db() as c:
            self.assertEqual(cc.view(c)["delivery"][0]["attempts"], 1)
            c.execute("UPDATE outbox SET due=0")
        with patch.object(cc, "send", new=AsyncMock()):
            asyncio.run(cc.deliver())
        with store.db() as c:
            self.assertEqual(cc.view(c)["pending"], 0)

    def test_telegram_rejection(self):
        with patch.object(cc.httpx.AsyncClient, "post", new_callable=AsyncMock) as post:
            post.return_value = cc.httpx.Response(200, json={"ok": False})
            with self.assertRaises(ValueError):
                asyncio.run(
                    cc.send(
                        dict(kind="Telegram", target="123", secret="fixture"), "test"
                    )
                )
            self.assertEqual(post.await_args.kwargs["json"]["chat_id"], "123")

    def test_dismissal_belongs_to_single_occurrence(self):
        from app.main import visibility
        from fastapi import HTTPException
        from types import SimpleNamespace
        dismiss = SimpleNamespace(method="POST")
        restore = SimpleNamespace(method="DELETE")
        with store.db() as c:
            cc.incident(c,self.s,"Service health warning",True)
            first=cc.view(c)["incidents"][0]["id"]
        visibility(first,dismiss)
        visibility(first,dismiss)
        with store.db() as c:
            cc.incident(c,self.s,"Service health warning",True)
            cc.incident(c,self.s,"Queue warning",True)
            rows=cc.view(c)["incidents"]
            self.assertEqual(len(rows),2)
            self.assertEqual(rows[1]["id"],first)
            self.assertIsNotNone(rows[1]["dismissed"])
            self.assertIsNone(rows[1]["closed"])
            self.assertIsNone(rows[0]["dismissed"])
        visibility(first,restore)
        with store.db() as c:
            self.assertTrue(all(not row["dismissed"] for row in cc.view(c)["incidents"]))
        visibility(first,dismiss)
        with store.db() as c:
            cc.incident(c,self.s,"Service health warning",False)
            cc.incident(c,self.s,"Service health warning",True)
            rows=[r for r in cc.view(c)["incidents"] if r["code"]=="Service health warning"]
            self.assertEqual(len(rows),2)
            self.assertNotEqual(rows[0]["id"],first)
            self.assertIsNone(rows[0]["dismissed"])
            self.assertIsNone(rows[0]["closed"])
            self.assertIsNotNone(rows[1]["closed"])
            self.assertIsNotNone(rows[1]["dismissed"])
        with self.assertRaises(HTTPException) as e:
            visibility(first,dismiss)
        self.assertEqual(e.exception.status_code,409)
        with store.db() as c:
            c.execute("DELETE FROM incidents WHERE id=?",(first,))
            self.assertEqual(c.execute("SELECT COUNT(*) FROM incident_dismissals").fetchone()[0],0)
        with self.assertRaises(HTTPException) as e:
            visibility(first,dismiss)
        self.assertEqual(e.exception.status_code,404)

    def test_dismissal_endpoint_requires_auth(self):
        import httpx
        from app.main import app
        async def run():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                         base_url="http://test") as client:
                for method in ("POST","DELETE"):
                    url="/api/incidents/1/dismiss"
                    self.assertEqual((await client.request(method,url)).status_code,403)
                    self.assertEqual((await client.request(method,url,headers={"X-Insightarr":"1"})).status_code,401)
        asyncio.run(run())
