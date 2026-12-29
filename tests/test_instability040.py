"""Synthetic collection checks on a private clock and temporary database."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import collector, incidents, instability, store


class UnstableConnection(unittest.TestCase):
    base = 1_800_000_000

    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(store, "ROOT", root))
        self.enterContext(patch.object(store, "DB", root / "checks.db"))
        self.stamp = self.base
        for module in (collector, store):
            self.enterContext(patch.object(module, "now", new=lambda: self.stamp))
        store.init()
        with store.db() as c:
            for name in ("North", "South"):
                c.execute("""INSERT INTO services(kind,name,enabled,revision,success,checked)
                             VALUES('Sonarr',?,1,'one',?,?)""", (name, self.base-15, self.base-15))
            for fmt, alerts in (("Compact", 1), ("Detailed", 0)):
                c.execute("""INSERT INTO destinations(name,kind,config,message_format,alerts)
                             VALUES(?,'Webhook',?,?,?)""",
                          (fmt, store.crypto().encrypt(b'{}'), fmt, alerts))

    def poll(self, seconds, *, down=False, sid=1, partial=False):
        self.stamp = self.base + seconds
        with store.db() as c:
            service = c.execute("SELECT * FROM services WHERE id=?", (sid,)).fetchone()
            collector.persist(c, service, {"partial": True} if partial else {},
                              "Connection timed out" if down else None)

    def group(self, sid=1):
        with store.db() as c:
            row = c.execute("""SELECT id FROM visible_incidents WHERE service=? AND code=?
                               AND closed IS NULL""", (sid, instability.WARNING)).fetchone()
            return row[0] if row else None

    def start_group(self):
        self.poll(0, down=True)
        self.poll(15, down=True)
        self.assertIsNone(self.group())
        self.poll(30)
        self.poll(45, down=True)
        iid = self.group()
        self.assertIsNotNone(iid)
        return iid

    def test_group_order_channels_restart_and_new_occurrence(self):
        iid = self.start_group()
        with store.db() as c:
            rows = collector.view(c)["incidents"]
            self.assertEqual([r["code"] for r in rows], [instability.WARNING, instability.OUTAGE])
            self.assertEqual(rows[0]["severity"], "error")
            state = rows[0]["instability"]
            self.assertEqual((state["count"], state["downtime"], state["state"]), (2, 30, "Disconnected"))
            self.assertEqual((state["start"], state["end"]), (self.base, self.base+45))
            self.assertEqual(state["transitions"][-1], {"opened": self.base+45, "closed": None})
            c.execute("INSERT INTO incident_dismissals VALUES(?,?)", (iid, self.stamp))
        self.poll(60)
        self.poll(90, down=True)
        store.init()
        self.poll(90, down=True)
        self.poll(120)
        for second in range(180, 720, 60):
            self.poll(second)
        store.init()
        self.poll(719)
        self.assertEqual(self.group(), iid)
        with store.db() as c:
            state = instability.summary(c, iid, self.stamp)
            self.assertEqual((state["state"], state["stableSince"]), ("Stabilizing", self.base+120))
        self.poll(720)
        self.assertIsNone(self.group())
        with store.db() as c:
            state = instability.summary(c, iid, self.stamp)
            self.assertEqual((state["count"], state["downtime"], state["state"]), (3, 75, "Recovered"))
            self.assertEqual([t["closed"]-self.base for t in state["transitions"]], [30, 60, 120])
            self.assertEqual([r[0] for r in c.execute("SELECT until FROM gaps ORDER BY until")],
                             [self.base+s for s in (30, 60, 120)])
            events = list(c.execute("""SELECT at,incident FROM operations
                                       WHERE component='Collector' ORDER BY id"""))
            self.assertEqual([r["at"]-self.base for r in events], [0, 30, 45, 60, 90, 120])
            self.assertEqual([r[1] for r in events[::2]], [r[1] for r in events[1::2]])
            deliveries = list(c.execute("""SELECT destination,category,msg FROM outbox
                                           WHERE incident_id=? ORDER BY id""", (iid,)))
            self.assertEqual([(r[0], r[1]) for r in deliveries],
                             [(1, "Alert"), (1, "Recovery"), (2, "Recovery")])
            self.assertIn("2 interruptions", deliveries[0]["msg"])
            self.assertNotIn("\n", deliveries[0]["msg"])
            self.assertTrue(all("3 interruptions" in r["msg"] for r in deliveries[1:]))
        # Older transitions lie inside the lookback but belong to a closed group.
        self.poll(735, down=True)
        self.assertIsNone(self.group())
        self.poll(750)
        self.poll(765, down=True)
        next_id = self.group()
        self.assertNotEqual(next_id, iid)
        with store.db() as c:
            self.assertEqual(instability.summary(c, next_id, self.stamp)["count"], 2)
            self.assertEqual([r[0] for r in c.execute("SELECT incident FROM incident_dismissals")], [iid])

    def test_boundary_and_same_kind_instances(self):
        self.poll(0, down=True)
        self.poll(15)
        self.poll(20, down=True, sid=2)
        self.poll(45, sid=2)
        self.assertIsNone(self.group(2))
        self.poll(900, down=True)
        self.assertIsNone(self.group())
        self.poll(919, down=True, sid=2)
        second = self.group(2)
        self.assertIsNotNone(second)
        self.poll(930)
        self.poll(945, partial=True)
        first = self.group()
        self.assertIsNotNone(first)
        self.assertNotEqual(first, second)
        with store.db() as c:
            self.assertEqual(instability.summary(c, first, self.stamp)["start"], self.base+900)
            self.assertEqual(instability.summary(c, second, self.stamp)["start"], self.base+20)

    def test_investigation_uses_exact_membership_and_individual_ids_without_writes(self):
        iid = self.start_group()
        self.poll(45, down=True, sid=2)
        self.poll(60)
        self.poll(60, sid=2)
        self.poll(75, down=True, sid=2)
        self.poll(75, down=True)
        with store.db() as c:
            current = incidents.investigate(c, 1, incident=iid)
            self.assertEqual(current["title"], instability.WARNING)
            self.assertIn("3 interruptions", current["impact"])
            self.assertFalse(any(r["kind"] == "Recovery" for r in current["timeline"]))
            self.assertIsNone(current["timeline"][-1]["end"])
        for second in range(90, 691, 60):
            self.poll(second)
        self.poll(705, down=True)
        with store.db() as c:
            before = list(c.iterdump())
            report = incidents.investigate(c, 1, incident=iid)
            self.assertEqual(report["affected"], [1])
            self.assertTrue(all(r["service"] == 1 for r in report["timeline"]))
            self.assertEqual([r["incident"] for r in report["timeline"] if r["kind"] == "Alert"], [iid])
            self.assertEqual([r["at"] for r in report["timeline"] if r["kind"] == "Recovery"],
                             [self.base+690])
            parts = [r for r in report["timeline"] if r["kind"] == "Interruption"]
            self.assertEqual([(r["at"]-self.base, r["end"]-self.base) for r in parts],
                             [(0, 30), (45, 60), (75, 90)])
            self.assertEqual(len({r["incident"] for r in parts}), 3)
            for entry in parts:
                self.assertEqual(entry["confidence"], "Verified")
                child = incidents.investigate(c, 1, incident=entry["incident"])
                self.assertEqual((child["opened"], child["closed"]), (entry["at"], entry["end"]))
                self.assertIn(f"Unstable connection #{iid}", " ".join(child["checks"]))
                with self.assertRaises(LookupError):
                    incidents.investigate(c, 2, incident=entry["incident"])
            self.assertEqual(before, list(c.iterdump()))

    def test_missing_polls_do_not_establish_downtime_or_recovery(self):
        iid = self.start_group()
        with store.db() as c:
            self.assertEqual(instability.summary(c, iid, self.stamp+90)["state"], "Stale")
        self.poll(145, down=True)
        self.poll(175)
        self.poll(235)
        store.init()
        self.poll(835)
        self.assertEqual(self.group(), iid)
        with store.db() as c:
            state = instability.summary(c, iid, self.stamp)
            self.assertEqual((state["downtime"], state["unknown"]), (60, 100))
            self.assertEqual(state["stableSince"], self.stamp)
        for second in range(895, 1436, 60):
            self.poll(second)
        self.assertIsNone(self.group())

    def test_partial_checks_reset_stability_and_bound_only_the_display(self):
        iid = self.start_group()
        with store.db() as c:
            for index in range(99):
                for partial in (False, True):
                    self.stamp += 15
                    service = c.execute("SELECT * FROM services WHERE id=1").fetchone()
                    collector.persist(c, service, {"partial": partial})
            state = instability.summary(c, iid, self.stamp)
            self.assertEqual((state["count"], len(state["transitions"])), (101, 100))
            self.assertTrue(state["truncated"])
            self.assertEqual(state["start"], self.base)
            self.assertIsNone(state["stableSince"])
            self.assertEqual(state["state"], "Disconnected")
            self.assertEqual(c.execute("SELECT count(*) FROM incidents WHERE code=?",
                                       (instability.OUTAGE,)).fetchone()[0], 101)
            self.assertEqual(c.execute("SELECT count(*) FROM outbox WHERE incident_id=?",
                                       (iid,)).fetchone()[0], 1)
            report = incidents.investigate(c, 1, hours=1, incident=iid)
            self.assertTrue(report["limited"])
            self.assertTrue(all(r["at"] <= report["to"] and (r["end"] or 0) <= report["to"]
                                for r in report["timeline"]))

    def test_disable_is_not_recovery_and_does_not_seed_next_group(self):
        iid = self.start_group()
        self.poll(45, down=True, sid=2)
        with store.db() as c:
            c.execute("UPDATE services SET enabled=0")
            c.execute("UPDATE incidents SET closed=? WHERE closed IS NULL", (self.stamp+5,))
            c.execute("UPDATE services SET checked=NULL,error=NULL,enabled=1")
            state = instability.summary(c, iid, self.stamp+10)
            self.assertEqual(state["state"], "Disabled")
            self.assertIsNone(state["transitions"][-1]["closed"])
            timeline = incidents.investigate(c, 1, incident=iid)["timeline"]
            self.assertFalse(any(r["kind"] == "Recovery" for r in timeline))
            last = [r for r in timeline if r["kind"] == "Interruption"][-1]
            self.assertIsNone(last["end"])
            self.assertIn("disabled", last["evidence"])
            self.assertFalse(c.execute("SELECT 1 FROM outbox WHERE incident_id=? AND category='Recovery'",
                                       (iid,)).fetchone())
        self.poll(60, down=True)
        self.poll(60, down=True, sid=2)
        self.assertIsNone(self.group())
        self.assertIsNone(self.group(2))
        with store.db() as c:
            c.execute("DELETE FROM services")
            for table in ("connection_breaks", "connection_windows"):
                self.assertFalse(c.execute(f"SELECT 1 FROM {table}").fetchone())
            self.assertFalse(c.execute("PRAGMA foreign_key_check").fetchall())

    def test_initial_upgrade_and_older_writer_during_group(self):
        with store.db() as c:
            c.execute("DROP TRIGGER connection_interrupted")
        self.poll(0, down=True)
        self.poll(15, down=True)
        store.init()
        self.poll(30)
        self.poll(45, down=True)
        iid = self.group()
        with store.db() as c:
            self.assertEqual(instability.summary(c, iid, self.stamp)["unknown"], 15)
            # Reproduce the earlier writer's service check and ordinary outage.
            service = c.execute("SELECT * FROM services WHERE id=1").fetchone()
            for offset, error in ((60, None), (90, "Connection timed out")):
                self.stamp = self.base+offset
                c.execute("UPDATE services SET checked=?,error=? WHERE id=1", (self.stamp, error))
                collector.incident(c, service, instability.OUTAGE, bool(error), severity="error")
        store.init()
        self.poll(120)
        self.assertEqual(self.group(), iid)
        with store.db() as c:
            self.assertEqual(instability.summary(c, iid, self.stamp)["count"], 3)
            self.assertEqual(c.execute("SELECT count(*) FROM visible_incidents").fetchone()[0], 2)
            self.assertEqual(c.execute("SELECT count(*) FROM incidents").fetchone()[0], 4)
            c.execute("DELETE FROM incidents WHERE closed<?", (self.base+45,))
            state = instability.summary(c, iid, self.stamp)
            self.assertEqual((state["start"], state["count"], state["downtime"]), (self.base, 3, 60))
            self.assertTrue(state["truncated"])
            self.assertFalse(c.execute("PRAGMA foreign_key_check").fetchall())
