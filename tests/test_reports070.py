"""Report schedules with synthetic observations and isolated delivery doubles."""
import asyncio
import datetime as dt
import json
import os
from pathlib import Path
import smtplib
import tempfile
import unittest
from unittest.mock import patch, AsyncMock

from fastapi import HTTPException
from pydantic import ValidationError

from app import admin, collector, main, notification_rules as clocks, report_api, reports, store


class Schedules(unittest.TestCase):
    def setUp(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ,TZ="Europe/Helsinki"))
        self.enterContext(patch.object(store,"ROOT",path))
        self.enterContext(patch.object(store,"DB",path/"lab.db"))
        self.due = clocks.local_stamp("2026-12-28T08:00")
        self.now = self.due-60
        for mod in (main,store,collector):
            self.enterContext(patch.object(mod,"now",new=lambda:self.now))
        self.enterContext(patch.object(main,"validate_url"))
        store.init()
        self.destination()
        with store.db() as c:
            for i in range(2):
                c.execute("""INSERT INTO services(kind,name,enabled,revision,token) VALUES('Sonarr',?,1,'r',?)""",
                          (f"PRIVATE_{i}",store.crypto().encrypt(b"")))
        self.send = self.enterContext(patch.object(collector,"send",new_callable=AsyncMock))

    def destination(self, **kw):
        params = dict(kind="Webhook",name="Receiver",target="https://fixture.invalid",
                      alerts=False,recoveries=False)
        asyncio.run(main.destination("save",main.Destination(**(params|kw))))

    def item(self, **kw):
        return reports.Schedule(**(dict(name="PRIVATE_NAME",destination=1,destinationRevision=1,
            sections=["health","rss","incidents","annotations","coverage"],period="night",
            comparison="previous",format="Detailed")|kw))

    def queue(self,**kw):
        item = self.item(**kw)
        item.id = report_api.save(item)["id"]
        item.revision = 1
        self.now = self.due
        reports.tick()
        return item

    def send_ready(self):
        asyncio.run(collector.deliver())

    def history(self):
        return report_api.schedules()["history"]

    def test_calendar_slots_dst_overnight_and_missing_hour(self):
        for day,hours in (("2026-03-29",7),("2026-10-25",9)):
            end = clocks.local_stamp(day+"T08:00")
            a,b,x,y = reports.bounds(self.item(),end)
            self.assertEqual((b-a,y-x),(hours*3600,8*3600))
            item = self.item(period="custom",starts="22:00",ends="06:00",time="03:30")
            a,b,x,y = reports.bounds(item,end)
            self.assertEqual((b-a,y-x),(hours*3600,8*3600))
            point = next(reports.slots(item,end,False))
            wall = dt.datetime.fromtimestamp(point,clocks.timezone())
            self.assertEqual((wall.hour,wall.minute,wall.fold),(4,0,0) if hours==7 else (3,30,0))
            self.assertNotEqual(dt.datetime.fromtimestamp(next(reports.slots(item,point)),clocks.timezone()).date(),wall.date())
        self.due = clocks.local_stamp("2026-03-29T08:00")
        self.now = self.due-10
        self.queue(period="custom",starts="03:10",ends="03:50")
        self.assertEqual(self.history()[0]["status"],"Skipped")
        self.now += 86400
        reports.tick()
        self.assertEqual(self.history()[0]["status"],"Queued")

    def test_multiple_schedules_weekly_preview_and_duplicate_guard(self):
        self.queue(period="previousWeek")
        self.now += 60
        data = report_api.schedules()
        self.assertEqual(data["rows"][0]["next"],self.due+7*86400)
        self.now += 86400
        reports.tick()
        self.assertEqual(len(self.history()),1)
        self.assertEqual(self.history()[0]["end"],self.due-8*3600)
        self.now = self.due-1
        self.queue(period="24h")
        for _ in range(3):
            store.init()
            reports.tick()
            self.send_ready()
        self.assertEqual(self.send.await_count,2)
        self.assertEqual([x["status"] for x in self.history()],["Accepted","Accepted"])
        for call in self.send.await_args_list:
            self.assertTrue(call.args[0]["_report_id"])
            self.assertNotIn("PRIVATE",call.args[1])
            self.assertIn("Coverage",call.args[1])
        admin._verify()

    def test_late_start_frozen_cutoff_and_expiry(self):
        report_api.save(self.item(period="24h"))
        self.now = self.due+21600
        reports.tick()
        self.assertEqual(self.history()[0]["end"],self.due)
        self.now += 1
        store.init()
        self.send_ready()
        self.assertEqual(self.history()[0]["status"],"Skipped")
        self.now += 86400*5
        reports.tick()
        self.assertEqual([x["status"] for x in self.history()],["Skipped","Skipped"])
        self.send.assert_not_awaited()

    def test_quiet_release_and_weekly_grace(self):
        self.destination(id=1,revision=1,rules=dict(quietStart="07:00",quietEnd="18:00"))
        report_api.save(self.item(destinationRevision=2))
        report_api.save(self.item(destinationRevision=2,frequency="Weekly",days=[0]))
        self.now = self.due
        reports.tick()
        self.assertEqual([x["status"] for x in self.history()],["Held until"]*2)
        self.now += 10*3600-1
        self.send_ready()
        self.send.assert_not_awaited()
        self.now += 1
        self.send_ready()
        self.now += 9*3600
        self.send_ready()
        self.assertEqual(self.send.await_count,2)

    def test_revoked_scope_in_flight_cannot_retry(self):
        item = self.queue(services=[1,2])
        batch,_ = collector.reserve(collector.ready_deliveries()[0])
        item.services = [2]
        report_api.save(item)
        collector.finish_delivery(batch,False,self.now)
        self.now += 31
        self.send_ready()
        self.send.assert_not_awaited()
        self.assertEqual(self.history()[0]["status"],"Cancelled")

    def test_recycled_outbox_identity(self):
        self.queue()
        batch,_ = collector.reserve(collector.ready_deliveries()[0])
        main.disconnect(1,1)
        self.destination()
        self.queue(destination=2)
        collector.finish_delivery(batch,None,self.now)
        self.send_ready()
        self.assertEqual(self.history()[0]["status"],"Accepted")
        self.send.assert_awaited_once()

    def test_recycled_id_during_stale_scan(self):
        self.queue()
        def recycle(c, row, rule, stamp):
            main.disconnect(1,1)
            self.destination(alerts=True)
            with store.db() as other:
                collector.notify(other,"synthetic")
                self.assertEqual(other.execute("SELECT id FROM outbox").fetchone()[0],row["id"])
            return True
        with patch.object(reports,"stale",side_effect=recycle):
            collector.ready_deliveries()
        self.send_ready()
        self.send.assert_awaited_once()
        self.assertEqual(self.send.await_args.args[1],"synthetic")

    def test_indeterminate_acceptance_and_restart(self):
        self.queue()
        self.send.side_effect = TimeoutError()
        self.send_ready()
        self.assertEqual(self.history()[0]["status"],"Delivery unknown")
        self.assertEqual(main.view()["delivery"][0]["attempts"],1)
        self.now += 86400
        reports.tick()
        collector.reserve(collector.ready_deliveries()[0])
        store.init()
        self.send_ready()
        self.assertEqual([x["status"] for x in self.history()],["Delivery unknown"]*2)
        self.send.assert_awaited_once()

    def test_explicit_rejection_retries_with_same_key(self):
        self.queue()
        self.send.side_effect = [collector.Rejected(),None]
        self.send_ready()
        self.assertEqual(self.history()[0]["status"],"Retry due")
        self.now += 30
        self.send_ready()
        self.assertEqual(self.send.await_count,2)
        self.assertEqual(self.send.await_args_list[0].args,self.send.await_args_list[1].args)
        self.assertEqual(self.history()[0]["status"],"Accepted")

    def test_legacy_preserves_last_day_then_converts(self):
        self.destination(id=1,revision=1,daily=True)
        self.now = self.due
        with patch.object(collector,"backup"):
            collector.maintenance()
            store.init()
            collector.maintenance()
        self.assertEqual(len(self.history()),1)
        self.send_ready()
        item = self.item(id=1,revision=1,destinationRevision=2,period="yesterday")
        report_api.save(item)
        self.assertFalse(main.edit_destination(1)["daily"])
        self.assertFalse(report_api.schedules()["rows"][0]["legacy"])
        self.now += 86400
        reports.tick()
        with patch.object(collector,"backup"):
            collector.maintenance()
        self.send_ready()
        self.assertEqual(self.send.await_count,2)

    def test_invalid_schedule_isolated_from_other_deliveries(self):
        self.queue()
        self.queue()
        with store.db() as c:
            c.execute("UPDATE report_schedules SET title=x'00' WHERE id=1")
        store.init()
        self.assertTrue(report_api.schedules()["rows"][0]["blocked"])
        self.send_ready()
        self.send.assert_awaited_once()
        with self.assertRaises(HTTPException):
            admin._verify()

    def test_read_only_and_destination_revision(self):
        self.destination(id=1,revision=1,rules=dict(services=[1]))
        with self.assertRaises(HTTPException):
            report_api.preview(self.item())
        with self.assertRaises(HTTPException):
            report_api.save(self.item(destinationRevision=2,services=[2]))
        item = self.item(destinationRevision=2)
        with store.db() as c:
            before = list(c.iterdump())
        data = report_api.preview(item)
        self.assertEqual(data["summary"]["serviceCount"],1)
        with self.assertRaises(HTTPException):
            asyncio.run(report_api.test_report(item))
        with store.db() as c:
            self.assertEqual(before,list(c.iterdump()))
        self.send.assert_not_awaited()
        item.confirmed=True
        with self.assertRaises(HTTPException):
            asyncio.run(report_api.test_report(item))
        item.previewToken=data["previewToken"]
        self.now += 120
        asyncio.run(report_api.test_report(item))
        self.send.assert_awaited_once()
        self.assertIn(data["text"],self.send.await_args.args[1])
        self.assertFalse(self.history())
        self.assertFalse(report_api.schedules()["rows"])

    def test_smtp_quit_error_after_acceptance(self):
        with patch.object(smtplib,"SMTP_SSL") as smtp:
            smtp.return_value.__exit__.side_effect = smtplib.SMTPResponseException(500,b"Rejected")
            collector.mail(dict(target="fixture.invalid",user="a@example.invalid",recipient="b@example.invalid",
                                secret="fixture"),"Synthetic")
            smtp.return_value.__enter__.return_value.send_message.assert_called_once()

    def test_invalid_schedules_and_private_history(self):
        for options in (dict(period="custom",starts="01:00",ends="01:00"),dict(days=[7]),dict(time="24:00"),
                        dict(frequency="Weekly",days=[]),dict(sections=["invalid"]),dict(services=[True])):
            with self.assertRaises(ValidationError):
                self.item(**options)
        item = self.queue()
        with store.db() as c:
            self.assertNotIn("PRIVATE_NAME","".join(c.iterdump()))
        item.enabled=False
        report_api.save(item)
        with self.assertRaises(HTTPException):
            report_api.save(item)
        self.assertEqual(self.history()[0]["status"],"Cancelled")


    def test_expired_session_cannot_read(self):
        import httpx

        async def exercise():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app),
                                         base_url="http://test") as client:
                client.cookies.set("sid","fixture")
                for path in ("summary","compare","schedules"):
                    main.sessions["fixture"] = {"expires":self.now, "ref":"sample"}
                    result = await client.get("/api/reports/"+path)
                    self.assertEqual(result.status_code,401)
                    self.assertNotIn("fixture",main.sessions)
        with patch.object(main,"sessions",{}):
            asyncio.run(exercise())

    def test_changed_zone_and_calendar_rollover(self):
        item = self.item(period="yesterday")
        report_api.save(item)
        self.assertEqual(report_api.schedules()["rows"][0]["next"],self.due)
        with patch.dict(os.environ,TZ="UTC"):
            store.init()
            self.assertEqual(report_api.schedules()["rows"][0]["next"],self.due+7200)
            self.now = self.due
            reports.tick()
            self.assertFalse(self.history())
            self.now += 7200
            reports.tick()
            self.send_ready()
            self.assertEqual(self.history()[0]["end"],self.now-8*3600)
            for day in ("2027-01-01","2028-03-01"):
                stamp = clocks.local_stamp(day+"T08:00")
                self.assertEqual(reports.bounds(item,stamp),
                                 (stamp-32*3600,stamp-8*3600,stamp-56*3600,stamp-32*3600))
        self.send.assert_awaited_once()

    def test_receipt_write_contention_does_not_repeat_send(self):
        from contextlib import contextmanager
        import sqlite3

        self.queue()
        finish = collector.finish_delivery

        @contextmanager
        def impatient():
            with store.db() as c:
                c.execute("PRAGMA busy_timeout=1")
                yield c

        def contend(*args):
            if attempt.call_count == 1:
                with store.db() as holder, patch.object(collector,"db",impatient):
                    holder.execute("BEGIN IMMEDIATE")
                    try:
                        finish(*args)
                    except sqlite3.OperationalError as exc:
                        self.assertIn("locked",str(exc))
                        raise
                    self.fail("Expected contention")
            finish(*args)

        with patch.object(collector,"finish_delivery",side_effect=contend) as attempt, \
                self.assertLogs(collector.log,level="ERROR"):
            self.send_ready()
        self.assertEqual(attempt.call_count,2)
        self.send.assert_awaited_once()
        self.assertEqual(self.history()[0]["status"],"Accepted")

    def test_six_independent_routes(self):
        self.destination(id=1,revision=1,alerts=True,recoveries=True)
        self.destination(name="B",target="https://fixture.invalid/B")
        self.destination(name="C",target="https://fixture.invalid/C",alerts=True)
        self.destination(name="D",target="https://fixture.invalid/D")
        self.destination(name="E",target="https://fixture.invalid/E",alerts=True,recoveries=True,rules=dict(quietStart="07:00",quietEnd="09:00"))
        self.destination(name="F",target="https://fixture.invalid/F",enabled=False)
        for did,options in ((2,{}),(3,dict(frequency="Weekly",days=[0])),
                            (4,dict(services=[1])),(4,dict(services=[2])),(5,{}),(6,{})):
            report_api.save(self.item(destination=did,**options))
        self.now = self.due
        reports.tick()
        with store.db() as c:
            collector.notify(c,"Synthetic",service_id=1)
            collector.notify(c,"Synthetic","Recovery",service_id=1)
            routes = [(r["destination"],r["category"],bool(r["held_until"]))
                      for r in c.execute("SELECT destination,category,held_until FROM outbox")]
        self.assertCountEqual(routes,[
            (1,"Alert",False),(1,"Recovery",False),(2,"Report",False),
            (3,"Alert",False),(3,"Report",False),(4,"Report",False),(4,"Report",False),
            (5,"Alert",True),(5,"Recovery",True),(5,"Report",True)])
        for _ in range(3):
            self.send_ready()
        self.assertEqual(self.send.await_count,7)
        self.now += 3600
        for _ in range(3):
            self.send_ready()
        self.assertEqual(self.send.await_count,10)
        self.assertEqual(len(self.history()),5)
