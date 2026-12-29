"""Integration boundaries with a throwaway store and no external deliveries."""
import asyncio
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi import HTTPException

from app import admin, collector, main, messages, notification_rules as rules, store

SIGNAL = "Anomaly: Byparr success"
FIXED = "Byparr timeouts"


class Routes(unittest.TestCase):
    def setUp(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(store, "ROOT", path))
        self.enterContext(patch.object(store, "DB", path / "lab.db"))
        self.stamp = rules.local_stamp("2026-12-25T10:00")
        self.bucket = self.stamp - 300
        for module in (main, collector, store):
            self.enterContext(patch.object(module, "now", new=lambda: self.stamp))
        self.enterContext(patch.object(main, "validate_url"))
        store.init()
        with store.db() as c:
            for name in ("East", "West"):
                c.execute("""INSERT INTO services(kind,name,url,enabled,revision,token)
                             VALUES ('Byparr',?,'https://fixture.invalid',1,'r',?)""",
                          (name, store.crypto().encrypt(b"")))
            self.services = list(c.execute("SELECT * FROM services ORDER BY id"))

    def save(self, name, **options):
        request = main.Destination(name=name, kind="Webhook", target="https://fixture.invalid",
                                   daily=True, message_format="Detailed", **options)
        asyncio.run(main.destination("save", request))

    def event(self, active, code=SIGNAL, sid=1):
        self.stamp += 1
        with store.db() as c:
            affected = [dict(at=self.bucket, value=70)]
            iid = collector.incident(c, self.services[sid-1], code, active, affected=affected)
            if code == SIGNAL and active:
                c.execute("INSERT OR REPLACE INTO anomaly_cases VALUES(?,?)",
                          (iid, json.dumps(dict(affected=affected))))
            return iid

    def timeouts(self, at=None):
        at = at or self.bucket+180
        with store.db() as c:
            c.execute("INSERT INTO byparr_intervals(service,start,at,amount) VALUES(1,?,?,3)", (at-15, at))

    def pending(self):
        with store.db() as c:
            return [tuple(r) for r in c.execute("""SELECT destination,category,incident_id FROM outbox
                     WHERE cancelled IS NULL AND sent IS NULL AND attempts<5 ORDER BY id""")]

    def test_safe_comparison_policy_recorded_once(self):
        store.init()
        with store.db() as c:
            entry, = c.execute("SELECT current FROM config_changes WHERE area='Anomaly detection'").fetchall()
            record = json.loads(entry[0])
            self.assertEqual((record["minimumSamples"], record["minimumDays"]), (20, 3))
            self.assertEqual(record["lookbackDays"], [7, 30])
            self.assertEqual(record["minimumChange"]["RSS Sync"], "5 s")
            self.assertNotIn("fixture", entry[0])

    def test_scopes_and_safe_upgrade(self):
        self.save("Off")
        self.save("Enabled", rules=dict(anomalies=True, services=[1]))
        self.save("Errors", rules=dict(anomalies=True, severity="error"))
        old = self.event(True)
        self.event(True, sid=2)
        for event in ("Alert", "Recovery"):
            for sample in (rules.Preview(event=event, incident=old),
                           rules.Preview(event=event, service=1, anomaly=True, severity="error")):
                self.assertEqual([x["match"] for x in main.match_notifications(sample)["results"]],
                                 [False, True, False])
        self.assertEqual(self.pending(), [(2, "Alert", old)])
        self.event(False)
        with store.db() as c:
            self.assertFalse(c.execute("SELECT 1 FROM visible_incidents").fetchone())
            self.assertEqual(c.execute("SELECT count(*) FROM monitored_incidents").fetchone()[0], 2)
            self.assertNotIn("anomalies", c.execute("SELECT rules FROM destinations WHERE id=2").fetchone()[0])
            # A missing check does not establish a measured zero. Supply one
            # sample and put the clearing event inside the half-open window.
            self.assertIn("New incidents · —", collector.report(c,self.stamp)("Detailed"))
            c.execute("INSERT INTO coverage_minutes VALUES(1,?,?,0,0,0,0)",(self.stamp//60*60,self.stamp))
            self.assertIn("Resolved incidents · 0", collector.report(c,self.stamp)(
                "Detailed",rules.Rules(services=[1],anomalies=True)))
            reports = collector.report(c, self.stamp+1)
            default = reports("Detailed")
            self.assertIn("New incidents · 0", default)
            self.assertIn("Still open · 0", default)
            self.assertIn("Resolved incidents · 0", default)
            scoped = reports("Detailed", rules.Rules(services=[1], anomalies=True))
            self.assertIn("New incidents · 1", scoped)
            self.assertIn("Resolved incidents · 1", scoped)
            self.assertIn("Still open · 0", scoped)
            self.assertIn("Still open · 1", reports("Detailed", rules.Rules(anomalies=True)))
            self.assertEqual(c.execute("SELECT count(*) FROM anomaly_outbox").fetchone()[0], 2)
        store.init()
        admin._verify()
        self.assertTrue(main.edit_destination(2)["rules"]["anomalies"])
        self.assertEqual(self.pending(), [(2, "Alert", old), (2, "Recovery", old)])

    def test_unsubscribe_revokes_held_anomalies_and_reports_only(self):
        self.save("Receiver", rules=dict(anomalies=True, quietStart="00:00", quietEnd="23:59"))
        self.event(True)
        fixed = self.event(True, "Queue warning")
        with store.db() as c:
            collector.notify(c, collector.report(c, self.stamp), "Daily", "2026-12-25")
        self.assertEqual(len(self.pending()), 3)
        self.save("Edited", id=1, revision=1, rules=dict(quietStart="00:00", quietEnd="23:59"))
        self.assertTrue(main.edit_destination(1)["rules"]["anomalies"])
        self.assertEqual(len(self.pending()), 3)
        with self.assertRaises(HTTPException):
            self.save("Stale", id=1, revision=1, rules=dict(anomalies=False))
        self.save("Edited", id=1, revision=2, rules=dict(anomalies=False))
        self.assertEqual(self.pending(), [(1, "Alert", fixed)])
        self.assertFalse(main.edit_destination(1)["rules"]["anomalies"])
        self.stamp += 1
        audit = main.configuration(self.stamp-86400, self.stamp)["rows"]
        changed = next(r for r in audit if r["area"] == "Notifications" and r["previous"])
        self.assertTrue(changed["previous"]["anomalies"])
        self.assertFalse(changed["current"]["anomalies"])
        self.assertNotIn("fixture.invalid", json.dumps(audit))

    def test_legacy_endpoint_edit_cannot_transfer_consent(self):
        self.save("Receiver", rules=dict(anomalies=True))
        self.event(True)
        with store.db() as c:
            c.execute("UPDATE destinations SET config=config, revision=revision+1 WHERE id=1")
        self.assertFalse(main.edit_destination(1)["rules"]["anomalies"])
        self.assertFalse(self.pending())

    def test_duplicate_fixed_first_or_pending(self):
        self.timeouts()
        self.save("Opt in", rules=dict(anomalies=True))
        self.save("Default")
        for first, second in ((FIXED, SIGNAL), (SIGNAL, FIXED)):
            ids = {code:self.event(True, code) for code in (first, second)}
            self.assertEqual([r for r in self.pending() if r[2] in ids.values()],
                             [(1, "Alert", ids[FIXED]), (2, "Alert", ids[FIXED])])
            self.event(False, FIXED)
            self.event(False)
            self.assertFalse(any(r[2] == ids[SIGNAL] for r in self.pending()))
        unrelated = self.event(True, sid=2)
        self.event(True, FIXED)
        self.assertIn((1, "Alert", unrelated), self.pending())

    def test_delivered_anomaly_then_overlapping_fixed(self):
        self.timeouts()
        self.save("Opt in", rules=dict(anomalies=True))
        self.save("Default")
        self.event(True)
        with patch.object(collector, "send") as send:
            asyncio.run(collector.deliver())
            send.assert_awaited_once()
        fixed = self.event(True, FIXED)
        self.assertEqual(self.pending(), [(2, "Alert", fixed)])
        self.event(False, FIXED)
        self.assertEqual(self.pending()[1:], [(1, "Recovery", fixed), (2, "Recovery", fixed)])

        recurrence = self.event(True, FIXED)
        self.assertIn((1, "Alert", recurrence), self.pending())
        self.event(False)

    def test_other_failures_and_later_timeouts_have_distinct_alerts(self):
        self.save("Opt in", rules=dict(anomalies=True))
        self.event(True)
        with patch.object(collector, "send"):
            asyncio.run(collector.deliver())
        self.stamp += 1800
        self.timeouts(self.stamp-15)
        fixed = self.event(True, FIXED)
        self.assertIn((1, "Alert", fixed), self.pending())

    def test_completed_work_does_not_hide_unrelated_overdue_work(self):
        self.save("Opt in", rules=dict(anomalies=True))
        for metric, fixed in (("Manual import", "Delayed import"), ("RSS Sync", "RSS sync overdue")):
            self.event(True, "Anomaly: " + metric)
            with patch.object(collector, "send"):
                asyncio.run(collector.deliver())
            iid = self.event(True, fixed)
            self.assertIn((1, "Alert", iid), self.pending())
            with patch.object(collector, "send"):
                asyncio.run(collector.deliver())

    def test_fixed_queued_while_anomaly_in_flight(self):
        self.timeouts()
        self.save("Opt in", rules=dict(anomalies=True))
        for accepted in (False, True):
            self.event(True)
            batch, _ = collector.reserve(collector.ready_deliveries()[0])
            fixed = self.event(True, FIXED)
            collector.finish_delivery(batch, accepted, self.stamp)
            self.assertEqual(self.pending(), [] if accepted else [(1, "Alert", fixed)])
            self.event(False)
            self.event(False, FIXED)
            with patch.object(collector, "send"):
                for _ in range(2):
                    asyncio.run(collector.deliver())

    def test_daily_route_is_locked_and_scope_is_rechecked(self):
        self.save("Opt in", rules=dict(anomalies=True))
        self.stamp = rules.local_stamp("2026-12-26T08:20")
        def report(c, stamp):
            self.assertTrue(c.in_transaction)
            return "fixture"
        with patch.object(collector, "report", report), patch.object(collector, "backup"):
            collector.maintenance()
        self.assertEqual(self.pending(), [(1, "Daily", None)])
        self.save("Opt in", id=1, revision=1, rules=dict(anomalies=False))
        self.assertFalse(collector.ready_deliveries())

    def test_legacy_baseline_and_changed_endpoint(self):
        self.save("Receiver")
        with store.db() as c:
            c.execute("""UPDATE config_state SET data=json_remove(data,'$.anomalies')
                         WHERE area='Notifications'""")
        store.init()
        with store.db() as c:
            collector.save_panels(c, ["rss"])
        with store.db() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM config_changes WHERE area='Notifications'").fetchone()[0], 1)
        self.save("Receiver", id=1, revision=1, rules=dict(anomalies=True))
        with store.db() as c:
            item = c.execute("""SELECT previous,current FROM config_changes WHERE area='Notifications'
                                ORDER BY id DESC LIMIT 1""").fetchone()
            self.assertFalse(json.loads(item[0])["anomalies"])
            self.assertTrue(json.loads(item[1])["anomalies"])
        body = main.Destination(name="Other", kind="Webhook", id=1, revision=2,
                                target="https://other.invalid", rules={})
        asyncio.run(main.destination("save", body))
        self.assertFalse(main.edit_destination(1)["rules"]["anomalies"])

    def test_detector_failure_does_not_change_live_status_or_send_partial_alert(self):
        self.save("Opt in", rules=dict(anomalies=True))
        def broken(c, service, stamp, incident, **kwargs):
            incident(c, service, SIGNAL, True)
            raise ValueError("PRIVATE_MARKER")
        with store.db() as c:
            with patch.object(collector.anomalies, "observe", broken), self.assertLogs("uvicorn.error") as logs:
                self.assertTrue(collector.persist(c, self.services[0], {}))
            self.assertNotIn("PRIVATE_MARKER", str(logs.output))
            self.assertFalse(c.execute("SELECT 1 FROM incidents").fetchone())
            self.assertFalse(c.execute("SELECT 1 FROM outbox").fetchone())
            self.assertEqual(c.execute("SELECT status FROM performance_checks").fetchone()[0], 1)
            self.assertEqual(store.get(c, "anomaly_error_1"), "1")
            self.assertTrue(collector.persist(c, self.services[0], {}))
            self.assertFalse(store.get(c, "anomaly_error_1"))

    def test_expired_incident_link_and_safe_template(self):
        old = self.event(True)
        with store.db() as c:
            key = c.execute("SELECT occurrence FROM incident_keys WHERE incident=?", (old,)).fetchone()[0]
            c.execute("DELETE FROM incidents WHERE id=?", (old,))
        self.assertEqual(old, self.event(True))
        with self.assertRaises(HTTPException) as ctx:
            main.anomaly_comparisons(old, key)
        self.assertEqual(ctx.exception.status_code, 404)
        for fmt in ("Compact", "Standard", "Detailed"):
            body = messages.incident_text(fmt, name="https://fixture.invalid", code=SIGNAL, severity="warning",
               opened=self.stamp, closed=None, last_seen=self.stamp, count=1, number=1)
            self.assertIn("Compare performance", body)
            self.assertNotIn("fixture.invalid", body)
