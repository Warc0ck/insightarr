"""Session authentication is enforced by main.access for every route here."""
import asyncio
import json
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query

from . import collector, messages, notification_rules, report_metrics, reports, store, users

router = APIRouter()
Services = Annotated[list[notification_rules.ServiceId] | None, Query(max_length=256)]
Sections = Annotated[list[str] | None, Query(max_length=12)]


def read(start,end,service,section,exclude,anomalies,a=None,b=None):
    from . import access, users
    if access.restricted() and "generate" not in users.current()["permissions"] and (service or a or b):
        raise HTTPException(403,"Report generation is unavailable.")
    with store.db() as c:
        c.execute("PRAGMA query_only=ON")
        c.execute("BEGIN")
        return report_metrics.calculate(c,start,end,a,b,services=service,sections=section,
                                        excludeMaintenance=exclude,includeAnomalies=anomalies)


@router.get("/api/reports/summary")
def summary(start:int,end:int,service:Services=None,section:Sections=None,
            excludeMaintenance:bool=False,includeAnomalies:bool=False):
    return read(start,end,service,section,excludeMaintenance,includeAnomalies)


@router.get("/api/reports/compare")
def compare(start:int,end:int,beforeStart:int,beforeEnd:int,service:Services=None,section:Sections=None,
            excludeMaintenance:bool=False,includeAnomalies:bool=False):
    return read(start,end,service,section,excludeMaintenance,includeAnomalies,beforeStart,beforeEnd)


@router.get("/api/reports/schedules")
def schedules():
    with store.db() as c:
        c.execute("PRAGMA query_only=ON")
        c.execute("BEGIN")
        return reports.listing(c,store.now())


@router.post("/api/report-settings/save")
def save(item: reports.Schedule):
    with store.db() as c:
        return {"id": reports.save(c,item,store.now())}


@router.post("/api/report-settings/remove")
def remove(item: reports.Remove):
    with store.db() as c:
        reports.remove(c,item,store.now())
    return {"ok":True}


@router.post("/api/report-settings/preview")
def preview(item: reports.Schedule):
    return reports.prepare(item)[0]


@router.post("/api/report-settings/test")
async def test_report(item: reports.Schedule):
    preview,_ = await asyncio.to_thread(reports.prepare,item,True)
    with store.db() as c:
        c.execute("BEGIN")
        users.recheck(c)
        reports.original(c,item)
        dest,_ = reports.check_scope(c,item)
        if not dest or not dest["enabled"]:
            raise HTTPException(409,"Destination changed. Reopen this report.")
    try:
        config = json.loads(store.crypto().decrypt(dest["config"]))
        config["include_links"] = bool(dest["include_links"])
        config["_buttons"] = messages.links(config)
        await collector.send(config,"Test report · Stored observations\n"+preview["text"])
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(400,"Test delivery could not be confirmed. Check the recipient.") from None
    return {"ok": True}
