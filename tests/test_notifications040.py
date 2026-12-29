"""Routing and operator regressions. Temporary stores, synthetic names and local fakes only."""
import asyncio
import datetime as dt
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException
from pydantic import ValidationError

from app import admin, collector, main, notification_rules as routing, store


class NotificationTests(unittest.TestCase):
    def setUp(self):
        path = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(store, "ROOT", Path(path)))
        self.enterContext(patch.object(store, "DB", Path(path) / "test.db"))
        self.enterContext(patch.dict(os.environ, TZ="Europe/Helsinki"))
        self.stamp = routing.local_stamp("2026-12-24T20:00")
        for module in (store, main, collector):
            self.enterContext(patch.object(module, "now", new=lambda: self.stamp))
        self.send = self.enterContext(patch.object(collector, "send", new_callable=AsyncMock))
        store.init()
        with store.db() as c:
            for name in ("North", "South"):
                c.execute("""INSERT INTO services(kind,name,url,enabled,token,revision,success)
                             VALUES('Sonarr',?,?,1,?,'one',?)""",
                          (name, "https://" + name + ".invalid", store.crypto().encrypt(b"fake"), self.stamp))
            self.services = list(c.execute("SELECT * FROM services ORDER BY id"))

    def save(self, name="Test", **fields):
        secret = fields.pop("secret", "123:fictional")
        request = main.Destination(name=name, kind="Telegram", target="-123", secret=secret, **fields)
        asyncio.run(main.destination("save", request))

    def event(self, active, sid=1, code="Queue warning", level="warning"):
        with store.db() as c:
            return collector.incident(c, self.services[sid-1], code, active, severity=level)

    def deliveries(self):
        with store.db() as c:
            return list(c.execute("SELECT * FROM outbox ORDER BY id"))

    def send_ready(self):
        for _ in range(20):
            if not collector.ready_deliveries():
                break
            asyncio.run(collector.deliver())
        else:
            self.fail("Queue failed to drain")

    def test_preview_shared_scope_draft_and_no_side_effects(self):
        self.save("First", rules=dict(services=[1], severity="error"))
        self.save("Second", rules=dict(services=[2]))
        self.save("Paused", enabled=False)
        self.save("Reports", alerts=False, recoveries=False, daily=True)
        request = routing.Preview(event="Alert", service=1, severity="error",
            draft=dict(enabled=True, alerts=True, recoveries=False, daily=False,
                       rules=dict(services=[1], quietStart="21:00", quietEnd="06:00")))
        with store.db() as c:
            before = list(c.iterdump())
        data = main.match_notifications(request)
        self.assertEqual([x["match"] for x in data["results"]], [True, True, False, False, False])
        self.assertNotIn("fictional", json.dumps(data))
        request.at = "2026-12-25T02:25"
        result = main.match_notifications(request)["results"][0]
        self.assertEqual(result["until"], routing.local_stamp("2026-12-25T06:00"))
        with store.db() as c:
            self.assertEqual(list(c.iterdump()), before)
        self.send.assert_not_awaited()
        self.event(True, level="error")
        self.event(True, level="error")
        self.event(True, sid=2, level="notice")
        self.event(False)
        self.event(False, sid=2)
        self.assertEqual([(r["destination"],r["category"]) for r in self.deliveries()],
                         [(1,"Alert"),(2,"Alert"),(1,"Recovery"),(2,"Recovery")])

    def test_validation_dst_and_overnight_boundaries(self):
        for invalid in [dict(services=[True]), dict(services=[1, 1]), dict(services=[0]),
                        dict(severity="fatal"), dict(quietStart="04:00"), dict(quietEnd="09:00"),
                        dict(quietStart="08:00", quietEnd="08:00"), dict(secret="test")]:
            with self.assertRaises(ValidationError):
                routing.Rules(**invalid)
        for wall in ("2026-03-29T03:30", "2026-10-25T03:15", "2026-12-22", "2026-12-22T13:15Z"):
            with self.assertRaises(HTTPException):
                routing.local_stamp(wall)
        rules = routing.Rules(quietStart="22:00", quietEnd="07:00")
        for day, expected in (("2026-03-28", 8), ("2026-10-24", 10), ("2026-12-24", 9)):
            start = routing.local_stamp(day + "T22:00")
            stop = start + expected * 3600
            self.assertIsNone(routing.quiet_until(rules, start - 1))
            self.assertEqual(routing.quiet_until(rules, start), stop)
            self.assertEqual(routing.quiet_until(rules, stop - 1), stop)
            self.assertIsNone(routing.quiet_until(rules, stop))
        rules = routing.Rules(quietStart="03:10", quietEnd="03:50")
        for fold in (0, 1):
            stamp = int(dt.datetime(2026, 10, 25, 3, 25, tzinfo=routing.timezone(), fold=fold).timestamp())
            self.assertEqual(routing.quiet_until(rules, stamp), stamp + (85 if fold == 0 else 25)*60)

    def test_old_client_and_removed_service_cannot_widen_scope(self):
        self.save(rules=dict(services=[1]), message_format="Compact")
        self.save("New name", id=1, revision=1, secret="")
        self.assertEqual(main.edit_destination(1)["rules"]["services"], [1])
        with self.assertRaises(HTTPException):
            self.save(id=1, revision=1, rules=dict(services=[2]))
        with store.db() as c:
            c.execute("DELETE FROM services WHERE id=1")
        self.event(True, sid=2)
        self.assertEqual(self.deliveries(), [])
        with self.assertRaises(HTTPException):
            self.save("New name", id=1, revision=2, rules=dict(services=[1]))
        self.assertEqual(main.edit_destination(1)["revision"], 2)

    def test_threshold_crossing_and_recovery_after_a_downgrade(self):
        self.save("All")
        self.save("Errors", rules=dict(severity="error"))
        self.save("Recovery only", alerts=False, rules=dict(severity="error"))
        iid = self.event(True, level="warning")
        self.assertEqual(len(self.deliveries()), 1)
        for level in ("error", "error", "warning", "error", "notice"):
            self.assertEqual(self.event(True, level=level), iid)
        store.init()
        sample = routing.Preview(event="Recovery", incident=iid)
        self.assertTrue(all(x["match"] for x in main.match_notifications(sample)["results"]))
        self.event(False)
        self.assertEqual([(r["destination"],r["category"]) for r in self.deliveries()],
                         [(1,"Alert"),(2,"Alert"),(1,"Recovery"),(2,"Recovery"),(3,"Recovery")])
        self.assertNotEqual(self.event(True, level="error"), iid)
        self.event(True, level="notice")
        self.event(False)
        self.assertEqual(len(self.deliveries()), 10)

    def test_scoped_recovery_excludes_other_indexers(self):
        from app import byparr, diagnostics
        self.save("All")
        self.save("Selected", rules=dict(services=[1]))
        self.event(True, code=diagnostics.PREFIX + "IndexerStatusCheck", sid=2)
        self.event(True, code=byparr.WARNING)
        self.event(False, code=byparr.WARNING)
        all_services, restricted = self.deliveries()[-2:]
        self.assertIn("across services", all_services["msg"])
        self.assertNotIn("across services", restricted["msg"])

    def test_bad_rules_quarantine_only_the_broken_route(self):
        self.save("First")
        self.save("Second")
        self.event(True)
        with store.db() as c:
            c.execute("UPDATE destinations SET rules='PRIVATE_BAD_ROW' WHERE id=1")
        self.event(True, sid=2)
        view = main.view()
        self.assertTrue(view["destinations"][0]["rulesInvalid"])
        self.assertIsNone(view["destinations"][0]["rules"])
        self.assertNotIn("PRIVATE_BAD_ROW", json.dumps(view))
        self.assertEqual(len(view["incidents"]), 2)
        self.send_ready()
        self.assertEqual(self.send.await_count, 2)
        self.assertEqual([r["destination"] for r in self.deliveries() if r["sent"]], [2, 2])
        preview = main.match_notifications(routing.Preview(event="Alert", service=1))
        self.assertEqual([r["match"] for r in preview["results"]], [False, True])
        with self.assertRaises(ValueError):
            admin._verify()
        main.toggle_destination(1, 1)
        with self.assertRaises(HTTPException):
            main.toggle_destination(1, 2)

    def test_old_writer_cannot_broaden_scoped_subscription(self):
        self.save("All")
        self.save("Restricted", rules=dict(services=[1]))
        with store.db() as c:
            for dest in (1, 2):
                c.execute("""INSERT INTO outbox(msg,due,destination,category,message_format,service_id)
                             VALUES('legacy',?,?,'Alert','Standard',2)""", (self.stamp,dest))
        self.event(True, sid=1)
        self.assertEqual([r["destination"] for r in self.deliveries()], [1,1,2])

    def test_reused_id_rejects_dismissal_from_previous_occurrence(self):
        from types import SimpleNamespace
        first = self.event(True)
        occurrence = main.view()["incidents"][0]["occurrence"]
        with store.db() as c:
            c.execute("DELETE FROM incidents")
        self.assertEqual(self.event(True), first)
        with self.assertRaises(HTTPException):
            main.visibility(first, SimpleNamespace(method="POST"), occurrence)
        self.assertIsNone(main.view()["incidents"][0]["dismissed"])

    def test_reused_id_cannot_supersede_other_services_retry(self):
        self.save()
        original = self.event(True)
        self.send.side_effect = TimeoutError()
        self.send_ready()
        with store.db() as c:
            c.execute("DELETE FROM services WHERE id=1")
        self.assertEqual(self.event(True, sid=2), original)
        store.init()
        self.event(False, sid=2)
        old, new, recovery = self.deliveries()
        self.assertNotEqual(old["occurrence"], new["occurrence"])
        self.assertEqual(new["occurrence"], recovery["occurrence"])
        self.assertIsNone(old["cancelled"])
        self.assertEqual(old["attempts"], 1)
        self.stamp += 30
        self.send.side_effect = None
        self.send_ready()
        self.assertTrue(all(r["sent"] for r in self.deliveries()))

    def change(self, iid, action, **args):
        from app.alert_actions import Change
        issue = next(r for r in main.view()["incidents"] if r["id"] == iid)
        return main.manage_incident(iid, Change(action=action, revision=issue["revision"], **args))

    def test_snooze_cannot_block_a_recurrence_or_reorder_its_recovery(self):
        self.save("First")
        self.save("Second")
        first = self.event(True)
        self.send_ready()
        self.change(first, "snooze", duration="4h")
        self.event(False)
        self.stamp += 300
        second = self.event(True)
        self.send_ready()
        self.assertEqual(self.send.await_count, 4)
        self.event(False)
        self.send_ready()
        self.stamp += 14100
        store.init()
        self.send_ready()
        for did in (1, 2):
            rows = sorted((r for r in self.deliveries() if r["sent"] and r["destination"] == did),
                          key=lambda r: (r["sent"], r["id"]))
            self.assertEqual([(r["incident_id"], r["category"]) for r in rows],
                             [(first,"Alert"),(second,"Alert"),(second,"Recovery"),(first,"Recovery")])

    def test_recovery_batch_retry_cannot_overtake_a_new_alert(self):
        self.save(rules=dict(groupRecoveries=True))
        self.event(True)
        self.send_ready()
        self.event(False)
        self.stamp += 60
        self.event(True)
        self.send_ready()
        self.assertEqual(self.send.await_count, 2)
        self.event(False)
        self.stamp += 240
        self.send.side_effect = TimeoutError()
        self.send_ready()
        self.assertEqual(self.send.await_count, 3)
        failed = self.send.await_args.args[1]
        self.assertIn("2 recoveries", failed)
        store.init()
        self.stamp += 29
        self.send_ready()
        self.assertEqual(self.send.await_count, 3)
        self.send.side_effect = None
        self.stamp += 1
        self.send_ready()
        self.assertEqual(self.send.await_count, 4)
        self.assertTrue(self.send.await_args.args[1] == failed)
        self.assertTrue(all(r["sent"] for r in self.deliveries()))

    def test_restart_with_interleaved_unsent_alert_and_recovery(self):
        self.save(rules=dict(groupRecoveries=True))
        self.event(True)
        self.send_ready()
        self.event(False)
        self.stamp += 60
        second = self.event(True)
        self.event(False)
        self.stamp += 300
        store.init()
        self.send_ready()
        rows = [r for r in self.deliveries() if r["incident_id"] == second]
        self.assertTrue(all(r["sent"] for r in rows))
        self.assertNotIn("🟢", self.send.await_args_list[-2].args[1])
        self.assertIn("🟢", self.send.await_args_list[-1].args[1])

    def test_overlapping_quiet_and_maintenance_on_recovery_only(self):
        from app.alert_actions import Window
        self.save(alerts=False, rules=dict(services=[1], quietStart="22:00", quietEnd="07:00"))
        iid = self.event(True, sid=2)
        occurrence = main.view()["incidents"][0]["occurrence"]
        main.create_window(iid, Window(occurrence=occurrence, days=[4], services=[1],
                                      start="06:00", end="08:00"))
        self.stamp = routing.local_stamp("2026-12-25T05:30")
        self.event(True)
        self.stamp += 7200
        self.event(False)
        self.stamp += 1800
        self.send_ready()
        self.send.assert_not_awaited()
        self.assertTrue(any(r["closed"] for r in main.view()["incidents"]))

    def test_deferred_severity_and_snooze_on_already_accepted_alert(self):
        self.save("First", rules=dict(quietStart="19:00", quietEnd="20:05"))
        self.save("Second", rules=dict(quietStart="19:00", quietEnd="20:05",severity="error"))
        iid = self.event(True)
        self.stamp += 60
        self.event(True,level="error")
        self.stamp += 240
        self.send_ready()
        self.assertEqual(self.send.await_count, 2)
        self.assertTrue(all("Error" in row.args[1] for row in self.send.await_args_list))
        self.change(iid, "snooze", duration="1h")
        self.change(iid, "snooze", duration="15m")
        self.event(True,level="notice")
        self.stamp += 900
        self.send_ready()
        self.assertEqual(self.send.await_count, 4)
        self.assertTrue(all("Notice" in row.args[1] for row in self.send.await_args_list[2:]))

    def test_acknowledgement_crosses_snooze_and_closure(self):
        self.save()
        iid = self.event(True)
        async def accept(*args):
            self.change(iid, "snooze", duration="15m")
            self.event(False)
        self.send.side_effect = accept
        self.send_ready()
        self.assertEqual(self.send.await_count, 1)
        self.send.side_effect = None
        self.stamp += 900
        self.send_ready()
        self.assertEqual(self.send.await_count, 2)
        self.assertTrue(all(r["sent"] for r in self.deliveries()))

    def test_long_custom_snooze_outlives_incident_retention(self):
        self.save()
        iid = self.event(True)
        self.send_ready()
        end = "2027-05-01T10:00"
        self.change(iid, "snooze", duration="custom", until=end)
        self.event(False)
        self.stamp += 91 * 86400
        with patch.object(collector, "backup"):
            collector.maintenance()
        self.assertFalse(main.view()["incidents"])
        self.send_ready()
        self.assertEqual(self.send.await_count, 1)
        self.stamp = routing.local_stamp(end)
        self.assertTrue(collector.ready_deliveries())
        with patch.object(collector, "backup"):
            collector.maintenance()
        self.send_ready()
        self.assertEqual(self.send.await_count, 2)

    def test_administrative_close_is_not_a_confirmed_recovery(self):
        from app import statistics
        self.event(True)
        with store.db() as c:
            c.execute("UPDATE services SET enabled=0 WHERE id=1")
            c.execute("UPDATE incidents SET closed=? WHERE service=1", (self.stamp,))
            self.assertIn("Resolved incidents · 0",collector.report(c, self.stamp+1)("Detailed"))
            result = statistics.report(c, "alerts", 24, 1, self.stamp)["rows"][0]
            self.assertEqual(result["open"], 0)
            self.assertEqual(result["resolved"], 0)
            self.assertIsNone(result["mean"])

    def test_block_service_scope_or_gotify_reroute_with_pending_messages(self):
        self.save()
        with patch.object(main, "validate_url"):
            config = dict(kind="Gotify", name="Mobile", target="https://fixture.invalid/message")
            asyncio.run(main.destination("save", main.Destination(**config, secret="fake")))
            self.event(True)
            with self.assertRaises(HTTPException):
                self.save(id=1, revision=1, rules=dict(services=[2]))
            with self.assertRaises(HTTPException):
                asyncio.run(main.destination("save", main.Destination(**config, id=2, revision=1, secret="other")))
        self.send_ready()
        self.assertEqual(self.send.await_count, 2)

    def test_locked_acceptance_retries_only_the_status_write(self):
        import sqlite3
        self.save()
        self.event(True)
        persist = collector.finish_delivery
        writes = []
        def lock_once(batch, accepted, stamp):
            writes.append(accepted)
            if len(writes) == 1:
                raise sqlite3.OperationalError("locked")
            persist(batch, accepted, stamp)
        with patch.object(collector, "finish_delivery", side_effect=lock_once), \
                patch.object(asyncio, "sleep", new_callable=AsyncMock), self.assertLogs("uvicorn.error"):
            self.send_ready()
        self.assertEqual(writes, [True, True])
        self.assertTrue(self.deliveries()[0]["sent"])
        self.send.assert_awaited_once()

    def test_removed_window_with_and_without_a_gap(self):
        from app.alert_actions import Window
        self.save(alerts=False, rules=dict(quietStart="22:00", quietEnd="07:00"))
        for day, expected in ((24, 0), (25, 1)):
            self.stamp = routing.local_stamp(f"2026-12-{day}T20:00")
            source = self.event(True, sid=2)
            occurrence = next(r["occurrence"] for r in main.view()["incidents"] if r["id"] == source)
            main.create_window(source, Window(occurrence=occurrence, days=[3,4], services=[1],
                                              start="21:00", end="23:00"))
            self.stamp += 5400
            self.event(True)
            self.stamp += 3600 if day == 24 else 600
            main.end_window(main.view()["maintenance"][0]["id"])
            self.stamp = routing.local_stamp(f"2026-12-{day}T23:00")
            self.event(False)
            self.stamp += 8*3600
            self.send_ready()
            self.assertEqual(self.send.await_count, expected)
