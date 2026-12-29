"""Private container management. No network listener and no request logging."""

import asyncio
import json
import os
from contextlib import asynccontextmanager
from pathlib import Path

from .store import backup, crypto, db, get

SOCKET = Path("/tmp/insightarr-admin.sock")


def verify():
    from . import operations
    try:
        result = _verify()
    except Exception:
        operations.outcome("integrity", False)
        raise
    operations.outcome("integrity", True)
    return result


def _verify():
    from . import saved_views
    with db() as c:
        if c.execute("PRAGMA integrity_check").fetchall()[0][0] != "ok":
            raise ValueError("Database check failed")
        if c.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("Database reference check failed")
        if bool(get(c, "password")) != bool(get(c, "salt")):
            raise ValueError("Incomplete account")
        cipher = crypto()
        if c.execute("SELECT 1 FROM sqlite_master WHERE name='accounts'").fetchone():
            from . import users,oidc
            oidc.verify(c)
            if get(c,"password"):
                users.assert_admin(c)
            if c.execute("SELECT 1 FROM accounts WHERE (password IS NULL)!=(salt IS NULL)").fetchone():
                raise ValueError("Incomplete account")
            for row in c.execute("SELECT v FROM personal WHERE k=?",(saved_views.KEY,)):
                saved_views.Stored.model_validate_json(cipher.decrypt(row[0]))
            for row in c.execute("""SELECT v FROM settings WHERE k IN ('view_selectors_093','filter_selectors_093')
                    UNION ALL SELECT v FROM personal WHERE k IN ('view_selectors_093','filter_selectors_093')"""):
                if not isinstance(json.loads(cipher.decrypt(row[0])), dict):
                    raise ValueError("Invalid saved selectors")
        saved_views.read(c)  # Verify that this key also opens the saved shortcuts.
        for row in c.execute("SELECT token, snapshot FROM services"):
            cipher.decrypt(row["token"])
            if not isinstance(json.loads(row["snapshot"]), dict):
                raise ValueError("Invalid snapshot")
        for row in c.execute("SELECT kind,config FROM destinations"):
            if json.loads(cipher.decrypt(row["config"])).get("kind") != row["kind"]:
                raise ValueError("Inconsistent notification settings")
        if any(r[1] == "rules" for r in c.execute("PRAGMA table_info(destinations)")):
            from .notification_rules import saved_rules
            if any(saved_rules(r[0]) is None for r in c.execute("SELECT rules FROM destinations")):
                raise ValueError("Invalid routing rules")
        if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='alert_notes'").fetchone():
            for row in c.execute("SELECT content FROM alert_notes"):
                cipher.decrypt(row[0]).decode()
        if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='annotations'").fetchone():
            for title,note in c.execute("SELECT title,note FROM annotations"):
                cipher.decrypt(title).decode()
                cipher.decrypt(note).decode()
        if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='report_schedules'").fetchone():
            from .reports import decode
            for row in c.execute("SELECT * FROM report_schedules"):
                decode(row)
        if get(c, "dest"):
            dest = json.loads(cipher.decrypt(get(c, "dest")))
            if dest.get("kind") != get(c, "channel"):
                raise ValueError("Inconsistent notification settings")
    return "Database, configuration and saved credential checks passed."


async def dispatch(command, password, account):
    if command == "verify":
        return await asyncio.to_thread(verify)
    if command == "backup":
        return "Backup created: " + await asyncio.to_thread(backup)
    return await account(command, password)


@asynccontextmanager
async def local_admin(account):
    async def handle(reader, writer):
        try:
            raw = await asyncio.wait_for(reader.readline(), timeout=5)
            data = json.loads(raw)
            msg = await dispatch(data["command"], data.get("password"), account)
            reply = {"ok": True, "message": msg}
        except Exception:
            reply = {"ok": False, "message": "Command failed. Check account state and configuration."}
        try:
            writer.write(json.dumps(reply).encode() + b"\n")
            await writer.drain()
        finally:
            writer.close()

    server = await asyncio.start_unix_server(handle, path=str(SOCKET), limit=8192)
    os.chmod(SOCKET, 0o600)
    try:
        async with server:
            yield
    finally:
        SOCKET.unlink(missing_ok=True)
