"""Private log storage, safe downloads and diagnostic previews on disposable volumes."""
import asyncio
import base64
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi import HTTPException

from app import logfiles, main, operations, store


class LogFiles(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.now = store.now()
        for module, name, value in ((store, "ROOT", self.root), (store, "DB", self.root/"logs.db"),
                                     (operations, "started", self.now), (logfiles, "unavailable", False)):
            p = patch.object(module, name, value)
            p.start()
            self.addCleanup(p.stop)
        store.init()
        with store.db() as c:
            self.ref = operations.record(c, "startup")
        logfiles.flush()

    def test_require_admin_session_for_every_route(self):
        async def calls():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app),
                                         base_url="http://test") as client:
                for path in ("logs", "logs/download", "diagnostics"):
                    for headers in ({}, {"Authorization": "Bearer synthetic"}):
                        result = await client.get("/api/system/" + path, headers=headers)
                        self.assertEqual(result.status_code, 401)
                result = await client.post("/api/system/logs/settings", headers={"X-Insightarr":"1"}, json={})
                self.assertEqual(result.status_code, 401)
        asyncio.run(calls())

    def test_restart_expiry_rotation_and_event_retention(self):
        before = logfiles.logs()
        self.assertEqual([x["ref"] for x in before["rows"]], [self.ref])
        store.init()
        logfiles.flush()
        self.assertEqual(before["rows"], logfiles.logs()["rows"])
        with store.db() as c:
            ref = operations.record(c, "offline")
        with patch.object(logfiles, "ROTATE", 90):
            logfiles.flush()
        files = logfiles.logs()["files"]
        self.assertEqual(len(files), 2)
        self.assertEqual(logfiles.logs(file=files[1]["name"])["rows"], before["rows"])
        self.assertEqual(logfiles.logs(hours=1, component="Collector", level="Error")["rows"][0]["ref"], ref)
        self.assertFalse(logfiles.logs(level="Debug")["rows"])
        with patch.object(store, "now", return_value=self.now+15*86400):
            logfiles.flush()
            expired = logfiles.logs(ref=self.ref)
            self.assertFalse(expired["files"] or expired["rows"])
            self.assertEqual(expired["event"], "Insightarr started")
            with self.assertRaises(HTTPException) as ctx:
                logfiles.download(files[0]["name"])
            self.assertEqual(ctx.exception.status_code, 404)

    def test_sanitized_rss_evidence_and_untrusted_files(self):
        due = self.now - 10
        with store.db() as c:
            c.execute("INSERT INTO services(kind,name) VALUES('Radarr','PRIVATE')")
            c.execute("INSERT INTO rss_slots VALUES(1,?,?,'PRIVATE','Submitted')", (due, due))
            c.execute("INSERT INTO rss_execution(service,due,state,reason) VALUES(1,?,'Failed','PRIVATE')", (due,))
            operations.record(c, "schedule", detail="PRIVATE")
        logfiles.flush()
        info = logfiles.logs(ref=f"rss-1-{due}")
        self.assertEqual(info["rows"][0]["level"], "Error")
        self.assertIn("Failed", info["rows"][0]["message"])
        name = info["files"][0]["name"]
        folder = self.root / "logs"
        with (folder / name).open("ab") as stream:
            stream.write(f"{self.now}\top-1\tError\tCollector\tPRIVATE\n".encode())
        fake = f"insightarr-{self.now}-999999.log"
        (folder / fake).symlink_to(self.root/"secret.key")
        self.assertNotIn("PRIVATE", json.dumps(logfiles.logs()))
        self.assertNotIn(b"PRIVATE", logfiles.download(name).body)
        self.assertNotIn(fake, json.dumps(logfiles.logs()))
        for path in ("../secret.key", fake, str(self.root / "setup-code"), name+"/.."):
            with self.assertRaises(HTTPException):
                logfiles.download(path)
        folder.rename(self.root/"saved")
        folder.symlink_to(self.root/"saved", target_is_directory=True)
        self.assertTrue(logfiles.logs()["unavailable"])
        with self.assertRaises(HTTPException):
            logfiles.download(name)

    def test_size_cap_disk_pressure_and_debug_timeout(self):
        cfg = logfiles.Settings(days=7, mib=25, revision=0, debugMinutes=15)
        logfiles.update(cfg)
        with self.assertRaises(HTTPException) as ctx:
            logfiles.update(cfg)
        self.assertEqual(ctx.exception.status_code, 409)
        logfiles.flush()
        self.assertEqual(len(logfiles.logs(level="Debug")["rows"]), 2)
        with patch.object(store, "now", return_value=self.now+1000):
            logfiles.flush()
        self.assertEqual(len(logfiles.logs(level="Debug")["rows"]), 2)
        with store.db() as c:
            ref = operations.record(c, "backup_failed")
        with patch.object(logfiles.shutil, "disk_usage") as disk:
            disk.return_value.free = 1
            logfiles.flush()
            self.assertTrue(logfiles.logs()["unavailable"])
        logfiles.flush()
        self.assertEqual(logfiles.logs(ref=ref)["rows"][0]["component"], "Backup")
        with logfiles.directory() as folder:
            files = logfiles.inventory(folder)
            logfiles.prune(folder, files, dict(days=14, mib=25), self.now, incoming=25*logfiles.MIB)
            self.assertFalse(files)

    def test_diagnostics_allowlist_and_exact_preview(self):
        with store.db() as c:
            for version in ("192.0.2.1", "3.2.1-PRIVATE", "3.2.1"):
                snap = {"title":"PRIVATE", "version":version, "capabilities":{"features":[
                    {"id":"PRIVATE", "status":"Supported"}, {"id":"status", "status":"PRIVATE"}]}}
                c.execute("""INSERT INTO services(kind,name,url,enabled,token,snapshot) VALUES(
                    'Sonarr',?,'https://PRIVATE',1,'PRIVATE',?)""", ("PRIVATE"+version, json.dumps(snap)))
            c.execute("UPDATE services SET error='PRIVATE' WHERE id=2")
            c.execute("INSERT INTO outbox(msg) VALUES('PRIVATE')")
        result = logfiles.diagnostics()
        with zipfile.ZipFile(io.BytesIO(base64.b64decode(result["zip"]))) as archive:
            self.assertEqual(sorted(archive.namelist()), ["diagnostics.json","summary.txt"])
            for name, key in (("diagnostics.json", "json"), ("summary.txt", "text")):
                self.assertEqual(archive.read(name).decode(), result[key])
                self.assertNotIn("PRIVATE", result[key])
                self.assertNotIn("192.0.2.1", result[key])
                self.assertIn("3.2.1", result[key])
        self.assertEqual(set(json.loads(logfiles.diagnostics("application")["json"])), {"generatedAt","application"})
        with self.assertRaises(HTTPException):
            logfiles.diagnostics("logs")
