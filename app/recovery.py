"""Credential replacement for a locked recovery plan. Never accept a client URL."""
import hashlib
import json
import secrets
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field
from . import operations, rss, rss_control as ctl, store, users


class Replacement(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action: Literal["test", "save"]
    service: int
    version: str = Field(max_length=32)
    editVersion: str = Field(max_length=64)
    key: str = Field(pattern=r"^[!-~]{1,512}$")


def identity(info, url):
    # These applications expose no immutable installation UUID.
    if not info.get("instanceName") or not info.get("appName"):
        return None
    fields = [url.rstrip("/"), info["appName"].casefold(), info["instanceName"], info.get("urlBase") or ""]
    return hashlib.sha256(json.dumps(fields).encode()).hexdigest()


def check_identity(sid, api):
    with store.db() as c:
        saved = c.execute("""SELECT url,fingerprint FROM services JOIN service_identity ON id=service
                              WHERE id=?""", (sid,)).fetchone()
    ctl.ensure(saved and saved["fingerprint"])
    ctl.ensure(identity(ctl.fetch(api, "system/status"), saved["url"]) == saved["fingerprint"])


def options(c):
    from .collector import edit_version
    plan = rss.read(c)
    rows = []
    if plan.get("mode") == "Recovery":
        for row in c.execute("""SELECT s.*,i.fingerprint FROM services s
                                 LEFT JOIN service_identity i ON s.id=i.service ORDER BY name"""):
            sid = str(row["id"])
            if sid in plan["rules"]:
                rows.append(dict(service=row["id"], kind=row["kind"], name=row["name"],
                                 editVersion=edit_version(row), original=plan["original"][sid],
                                 restored=sid in plan.get("restored",[]), known=bool(row["fingerprint"])))
    return dict(rows=rows, version=plan.get("version"))


def replace(request):
    from .collector import edit_version
    with ctl.lock():
        with store.db() as c:
            ctl.ensure(store.get(c,"operating_mode")=="scheduling")
            plan = rss.read(c)
            sid = str(request.service)
            ctl.ensure(plan.get("mode") == "Recovery" and plan["version"] == request.version)
            rule = plan["rules"][sid]
            s = c.execute("""SELECT s.*,i.fingerprint FROM services s JOIN service_identity i
                            ON i.service=s.id WHERE id=? AND enabled=1""", (request.service,)).fetchone()
            ctl.ensure(s and edit_version(s) == request.editVersion and s["kind"] == rule["kind"]
                       and s["revision"] == rule["revision"])
        # A network outage is not evidence that the credential needs replacement.
        with ctl.client(s) as old:
            ctl.ensure(old.get("system/status").status_code in (401,403))
        token = store.crypto().encrypt(request.key.encode())
        with ctl.client(dict(s,token=token)) as api:
            check_identity(request.service, api)
            interval = ctl.fetch(api,"config/indexer")["rssSyncInterval"]
            ctl.ensure(interval in (plan["original"][sid],plan["fallback"][sid],
                                    plan.get("pending_fallback",plan["fallback"])[sid]))
            ctl.ensure(any(t.get("taskName")=="RssSync" for t in ctl.fetch(api,"system/task")))
        if request.action == "save":
            revision = secrets.token_hex(8)
            with store.db() as c:
                c.execute("BEGIN IMMEDIATE")
                users.recheck(c)
                ctl.ensure(rss.read(c)==plan)
                ctl.ensure(c.execute("""UPDATE services SET revision=?,token=?,checked=NULL
                            WHERE id=? AND url=? AND revision=? AND enabled=1""",
                            (revision,token,request.service,s["url"],s["revision"])).rowcount==1)
                rule["revision"] = revision
                store.put(c,"rss_plan",json.dumps(plan))
                operations.record(c,"key",request.service)
        return dict(interval=interval, saved=request.action=="save")
