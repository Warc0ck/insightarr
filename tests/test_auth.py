"""First-run checks on isolated temporary databases."""
import asyncio
import secrets
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException, Response

from app import main, store


class Registration(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        for obj, key, value in (
            (store, "ROOT", root), (main, "ROOT", root), (store, "DB", root / "test.db"),
            (main, "sessions", {}), (main, "attempts", main.deque()),
            (main, "auth_lock", asyncio.Lock()),
        ):
            change = patch.object(obj, key, value)
            change.start()
            self.addCleanup(change.stop)
        store.init()
        self.file = root / "setup-code"
        self.key = self.file.read_text()
        self.pw = secrets.token_urlsafe(24)

    def call(self, **args):
        return asyncio.run(main.login(main.Credentials(mode="scheduling",**args), Response()))

    def test_errors_are_distinct_and_redacted(self):
        other = secrets.token_urlsafe(24)
        with self.assertLogs("uvicorn.error", level="WARNING") as logs:
            for code, password, reason, status in (
                (self.key, "short", "password_short", 400),
                (other[:15], self.pw, "code_format", 400),
                ("!" * 32, self.pw, "code_format", 400),
                (other, self.pw, "code_mismatch", 401),
            ):
                with self.assertRaises(HTTPException) as failure:
                    self.call(code=code, password=password, create=True)
                self.assertEqual(failure.exception.status_code, status)
                self.assertIn(reason, logs.output[-1])
        self.assertTrue(all(x not in " ".join(logs.output) for x in (self.pw, self.key, other)))
        self.assertTrue(main.setup()["setup"])

    def test_code_whitespace_and_existing_account(self):
        spaced = " \n" + self.key[:12] + "\t" + self.key[12:] + "\r\n"
        self.assertTrue(self.call(code=spaced, password=self.pw, create=True)["ok"])
        self.assertFalse(self.file.exists())
        with self.assertRaises(HTTPException) as failure:
            self.call(code=self.key, password=secrets.token_urlsafe(20), create=True)
        self.assertEqual(failure.exception.status_code, 409)
        self.assertTrue(self.call(password=self.pw)["ok"])

    def test_missing_setup_file(self):
        self.file.unlink()
        with self.assertRaises(HTTPException) as failure:
            self.call(code=self.key, password=self.pw)
        self.assertEqual(failure.exception.status_code, 503)
        self.assertTrue(main.setup()["setup"])

    def test_attempt_limit(self):
        main.attempts.extend([main.now()] * 10)
        with self.assertRaises(HTTPException) as failure:
            self.call(code=self.key, password=self.pw, create=True)
        self.assertEqual(failure.exception.status_code, 429)
        self.assertTrue(main.setup()["setup"])

    def test_change_password_and_cookie_rotation(self):
        async def run():
            import httpx
            headers = {"X-Insightarr":"1"}
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app),
                                         headers=headers,base_url="http://test") as client:
                self.assertEqual((await client.get("/api/account")).status_code,401)
                self.assertEqual((await client.post("/api/auth",json=dict(code=self.key,password=self.pw,mode="scheduling"))).status_code,200)
                before = client.cookies.get("sid")
                other = secrets.token_urlsafe(24)
                params = dict(current=self.pw,password=other,confirm=other)
                for key in ("current","confirm"):
                    response = await client.post("/api/account/password",json={**params,key:"different-value"})
                    self.assertIn(response.status_code,(400,403))
                self.assertEqual((await client.post("/api/account/password",json=params)).status_code,200)
                self.assertTrue(client.cookies.get("sid") != before)
                self.assertFalse(before in main.sessions)
                info = await client.get("/api/account")
                self.assertTrue(info.json()["sessions"][0]["current"])
                self.assertFalse(client.cookies.get("sid") in info.text)
                self.assertFalse(other in info.text or self.pw in info.text)
                self.assertEqual((await client.post("/api/auth",json=dict(password=self.pw))).status_code,401)
                self.assertEqual((await client.post("/api/auth",json=dict(password=other))).status_code,200)
        asyncio.run(run())

    def test_revoke_others_and_expiry(self):
        from types import SimpleNamespace
        self.call(password=self.pw,code=self.key)
        sid = next(iter(main.sessions))
        req = SimpleNamespace(cookies={"sid":sid})
        self.call(password=self.pw)
        self.call(password=self.pw)
        asyncio.run(main.terminate("others",req))
        self.assertEqual(len(main.sessions),1)
        self.assertTrue(sid in main.sessions)
        main.sessions[sid]["expires"] = main.now()-1
        with self.assertRaises(HTTPException):
            asyncio.run(main.account(req))
        self.assertFalse(main.sessions)

    def test_local_recovery_preserves_settings_and_history(self):
        from app import admin
        self.call(password=self.pw,code=self.key)
        with store.db() as c:
            c.execute("INSERT INTO services(kind,name,token) VALUES('Jellyfin','local',?)",
                      (store.crypto().encrypt(b"test"),))
            c.execute("INSERT INTO events VALUES(1,'id',1,'action','')")
            store.put(c,"channel","Webhook")
            store.put(c,"dest",store.crypto().encrypt(b'{"kind":"Webhook"}').decode())
        key = (store.ROOT/"secret.key").read_bytes()
        new = secrets.token_urlsafe(24)
        asyncio.run(main.local_account("reset-password",new))
        self.assertFalse(main.sessions)
        self.assertTrue(key == (store.ROOT/"secret.key").read_bytes())
        with store.db() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM events").fetchone()[0],1)
            self.assertEqual(store.get(c,"channel"),"Webhook")
            self.assertTrue(store.crypto().decrypt(c.execute("SELECT token FROM services").fetchone()[0])==b"test")
        self.assertIn("passed",admin.verify())
        self.assertTrue(self.call(password=new)["ok"])

    def test_verify_rejects_bad_credentials(self):
        from app import admin
        from cryptography.fernet import InvalidToken
        with store.db() as c:
            store.put(c, "dest", "unreadable")
        with self.assertRaises(InvalidToken):
            admin.verify()

    def test_local_recovery_cannot_create_account(self):
        with self.assertRaises(ValueError):
            asyncio.run(main.local_account("reset-password",self.pw))
        self.assertTrue(main.setup()["setup"])
