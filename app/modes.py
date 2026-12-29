"""Installation-level limits. All RSS mutations share the control lock."""
import json
import secrets
from contextlib import ExitStack
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict

from . import store, users, rss, rss_control as ctl

router = APIRouter()


def install(c, existing, force_demo):
    current = store.get(c, "operating_mode")
    if force_demo and existing and current not in ("demo", "demo_setup"):
        raise RuntimeError("Demo Mode requires a fresh, separate data volume.")
    if not current:
        configured = existing and (store.get(c, "password") or rss.read(c)
                                   or c.execute("SELECT 1 FROM services").fetchone())
        current = "scheduling" if configured else ("demo_setup" if force_demo else "pending")
        store.put(c, "operating_mode", current)
        store.put(c, "mode_revision", secrets.token_hex(12))
    if current == "monitoring":
        # A downgrade can leave a plan that predates installation-level guards.
        plan = rss.read(c)
        if plan.get("mode") in ("Managed","Recovery"):
            plan.update(mode="Recovery")
            plan.setdefault("pausedAt",store.now())
            store.put(c,"rss_plan",json.dumps(plan))
            apply_mode(c,"scheduling")
        elif plan.get("mode")=="Dry Run":
            plan.update(mode="Off",version=secrets.token_hex(8),since=store.now())
            rss.store_plan(c,plan,plan["since"],"Save")
    if current not in ("scheduling", "monitoring", "pending", "demo_setup", "demo"):
        raise RuntimeError("Unrecognized operating mode. Check the restored database.")


def demo_available(c):
    return (store.get(c,"fresh_setup") == "1"
            and not store.get(c,"password")
            and not c.execute("SELECT 1 FROM services").fetchone()
            and not c.execute("SELECT 1 FROM destinations").fetchone()
            and not (store.ROOT/"logs").exists() and not (store.ROOT/"backups").exists())


def register(c, selected):
    mode = store.get(c, "operating_mode")
    if not selected or (mode == "demo_setup" and selected != "demo"):
        raise HTTPException(400, "Choose an operating mode.")
    if mode not in ("pending", "demo_setup") or store.get(c, "password"):
        raise HTTPException(409, "Setup has changed. Refresh the page.")
    if selected == "demo" and not demo_available(c):
        raise HTTPException(409, "Demo Mode requires a fresh, separate data volume.")
    c.execute("DELETE FROM settings WHERE k='fresh_setup'")
    store.put(c, "operating_mode", selected)
    if selected == "demo":
        from . import demo
        demo.seed(c)


def describe(c):
    plan = rss.read(c)
    names = {str(r[0]):r[1] for r in c.execute("SELECT id,name FROM services")}
    return dict(mode=store.get(c,"operating_mode"), revision=store.get(c,"mode_revision"),
                version=plan.get("version",""), rss=plan.get("mode","Off"),
                timers=[dict(name=names.get(k,"Missing service"), minutes=v,
                             restored=k in plan.get("restored",[]))
                        for k,v in plan.get("original",{}).items()])


@router.get("/api/mode")
def status():
    with store.db() as c:
        c.execute("BEGIN")
        return describe(c)


class Change(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    mode: Literal["monitoring","scheduling"]
    revision: str
    version: str
    rss: str
    confirm: bool


def apply_mode(c, target):
    store.put(c, "operating_mode", target)
    store.put(c, "mode_revision", secrets.token_hex(12))


@router.post("/api/mode")
def change(item: Change):
    try:
        with ctl.lock(), ExitStack() as stack:
            with store.db() as c:
                c.execute("BEGIN IMMEDIATE")
                users.recheck(c)
                state = describe(c)
                if (not item.confirm or state["mode"] not in ("monitoring","scheduling")
                        or state["mode"] == item.mode
                        or any(state[k] != getattr(item,k) for k in ("revision","version","rss"))):
                    raise HTTPException(409, "Review the current operating mode and RSS plan again.")
                if c.execute("SELECT 1 FROM rss_slots WHERE outcome IN ('Pending','Sending')").fetchone():
                    raise HTTPException(409, "Wait for pending RSS commands to settle before changing mode.")
                plan = rss.read(c)
                if state["rss"] not in ("Managed","Recovery"):
                    if plan and plan["mode"] == "Dry Run":
                        plan.update(mode="Off", version=secrets.token_hex(8), since=store.now())
                        rss.store_plan(c,plan,plan["since"],"Save")
                    apply_mode(c,item.mode)
                    return describe(c)
                ctl.ensure(state["mode"]=="scheduling" and item.mode=="monitoring")
                plan.update(mode="Recovery")
                plan.setdefault("pausedAt",store.now())
                store.put(c, "rss_plan", json.dumps(plan))
            # Persist suspension before any remote I/O. Only a verified restore
            # commits Off and monitoring together, including after a retry.
            ctl.restore(plan,ctl.clients(stack,plan,restoring=True),monitoring=True)
            return status()
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(409, "Mode unchanged. Check System → Status and Settings → Scheduling. "
                             "Complete Recovery before switching modes.") from None
