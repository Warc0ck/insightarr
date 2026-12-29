"""Incident reports are read-only projections of retained, synthetic observations."""
import datetime as dt
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi import HTTPException

from app import byparr, collector, diagnostics, incidents, main, store


def rows(report, kind):
    return [r for r in report["timeline"] if r["kind"] == kind]


class IncidentTests(unittest.TestCase):
    def setUp(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(store, "ROOT", path))
        self.enterContext(patch.object(store, "DB", path / "test.db"))
        self.clock = self.base = 1800000000
        for module in (store, collector):
            self.enterContext(patch.object(module, "now", new=lambda: self.clock))
        store.init()
        with store.db() as c:
            c.executemany("""INSERT INTO services(kind,name,enabled,revision) VALUES(?,?,1,'r')""",
                          [("Byparr", "East"), ("Radarr", "Movies"), ("Whisparr", "Archive"),
                           ("Prowlarr", "Index"), ("Byparr", "West"), ("Radarr", "Other")])
            for fmt in ("Compact", "Standard", "Detailed"):
                c.execute("""INSERT INTO destinations(name,kind,config,message_format)
                             VALUES(?,'Webhook','',?)""", (fmt, fmt))
            self.services = {r["id"]: r for r in c.execute("SELECT * FROM services")}

    def poll(self, seconds, count, depth=None, sid=1):
        self.clock = self.base + seconds
        metrics = {}
        if count is not None:
            metrics["requests"] = {"408": count}
        if depth is not None:
            metrics["queue"] = depth
        with store.db() as c:
            service = c.execute("SELECT * FROM services WHERE id=?", (sid,)).fetchone()
            collector.persist(c, service, {"byparr": metrics})
            row = c.execute("SELECT id FROM incidents WHERE service=? AND closed IS NULL", (sid,)).fetchone()
            return row[0] if row else None

    def investigate(self, iid, hours=24):
        return main.investigate(1, hours=hours, incident=iid)

    def test_isolated_warning_and_later_evidence_never_change_alert_identity(self):
        self.poll(0, 3, 0)
        self.poll(0, 0, 99, sid=5)
        self.poll(15, 5, 6)
        iid = self.poll(30, 6, 3)
        self.poll(30, 7, 2)
        self.poll(45, 99, 80, sid=5)
        report = self.investigate(iid)
        self.assertEqual((report["peakQueue"], report["affected"]), (6, [1]))
        increments = rows(report, "HTTP 408")
        self.assertEqual([r["service"] for r in increments], [1, 1, 1])
        self.assertTrue(all(r["confidence"] == "Verified" for r in increments))
        self.assertEqual(["opening threshold" in r["evidence"] for r in increments], [True, True, False])
        self.assertFalse(rows(report, "Health") + rows(report, "Query"))
        with store.db() as c:
            for sid, start, end in ((2, -60, -10), (3, -40, 0), (6, 0, 5)):
                c.execute("INSERT INTO runs VALUES(?,'RssSync',?,?,'Observed')",
                          (sid, self.base+start, self.base+end))
            c.executemany("""INSERT INTO prowlarr_queries VALUES(4,?,?,2,'Radarr',?,'RSS',0,12,'Timeout')""",
                          [(i, self.base-20+i, 2 if i < 4 else None) for i in range(1, 5)])
            c.execute("INSERT INTO service_links VALUES(4,1,'Required',1,'r')")
            collector.incident(c, self.services[6], "Service unavailable", True)
            collector.reconcile_health(c, self.services[2], diagnostics.checks([
                {"source": "IndexerStatusCheck", "message": "PRIVATE_QUERY"},
                {"source": "AllowedHostsCheck"}]), self.clock)
            c.execute("INSERT INTO incident_dismissals VALUES(?,?)", (iid, self.clock))
            before = list(c.iterdump())
        report = self.investigate(iid)
        self.assertEqual([r["origin"] for r in rows(report, "Query")], [2, 2, 2, None])
        self.assertEqual([r["overlap"] for r in rows(report, "RSS")], [30, 30, 0])
        self.assertEqual([r["service"] for r in rows(report, "Health")], [2])
        for kind in ("Query", "RSS", "Health"):
            self.assertTrue(all(r["confidence"] == "Coincidence" for r in rows(report, kind)))
        self.assertNotIn("PRIVATE_", json.dumps(report))
        self.assertEqual(report["affected"], [1])
        with store.db() as c:
            self.assertEqual(before, list(c.iterdump()))
            self.assertEqual(c.execute("SELECT count(*) FROM outbox WHERE incident_id=?", (iid,)).fetchone()[0], 3)
        for t in range(60, 916, 15):
            self.poll(t, 7, 0)
        report = self.investigate(iid)
        self.assertEqual([x["incident"] for x in rows(report, "Recovery")], [iid])
        self.assertEqual(report["duration"], 885)
        next_id = self.poll(930, 10)
        self.assertNotEqual(next_id, iid)
        with store.db() as c:
            routes = c.execute("""SELECT category,message_format,msg FROM outbox
                                  WHERE incident_id=? ORDER BY id""", (iid,)).fetchall()
            self.assertEqual([r["category"] for r in routes], ["Alert"]*3+["Recovery"]*3)
            for item in routes[:3]:
                self.assertIn("Check Byparr", item["msg"])
                self.assertEqual("\n" in item["msg"], item["message_format"] != "Compact")
            self.assertTrue(all("indexer warnings across services · 1" in r["msg"] for r in routes[3:]))
            self.assertEqual([r[0] for r in c.execute("SELECT incident FROM incident_dismissals")], [iid])
            self.assertFalse(c.execute("PRAGMA foreign_key_check").fetchall())

    def test_delayed_health_after_recovery_stops_at_recurrence(self):
        self.poll(0, 0)
        first = self.poll(15, 3)
        for t in range(30, 916, 15):
            self.poll(t, 3)
        with store.db() as c:
            c.execute("INSERT INTO runs VALUES(2,'RssSync',?,?,'Observed')", (self.base, self.base+10))
            delayed = collector.incident(c, self.services[2], diagnostics.PREFIX + "IndexerStatusCheck",
                                         True, observed=self.clock+1)
        second = self.poll(930, 6)
        with store.db() as c:
            collector.incident(c, self.services[2], diagnostics.PREFIX + "IndexerLongTermStatusCheck", True)
        report = self.investigate(first)
        self.assertNotEqual(first, second)
        self.assertEqual([r["incident"] for r in rows(report, "Health")], [delayed])
        self.assertEqual(len(rows(report, "HTTP 408")), 1)
        self.assertEqual(len(rows(self.investigate(second), "HTTP 408")), 1)

    def test_disable_reset_and_reenable_keep_separate_boundaries(self):
        self.poll(0, 100, 8)
        first = self.poll(15, 103, 5)
        with store.db() as c:
            c.execute("UPDATE services SET enabled=0 WHERE id=1")
            byparr.disable(c, 1)
            c.execute("UPDATE incidents SET closed=? WHERE id=?", (self.clock, first))
            c.execute("UPDATE services SET enabled=1 WHERE id=1")
        self.poll(20, 200, 1)
        self.poll(25, 0, 2)
        second = self.poll(30, 3, 1)
        store.init()
        old, new = self.investigate(first), self.investigate(second)
        self.assertEqual((old["peakQueue"], new["peakQueue"]), (8, 2))
        self.assertFalse(rows(old, "Recovery"))
        self.assertEqual([r["end"] for r in rows(new, "HTTP 408")], [self.base+30])
        self.assertEqual([r["end"] for r in rows(old, "HTTP 408")], [self.base+15])
        with store.db() as c:
            c.execute("DELETE FROM services WHERE id=1")
            self.assertFalse(c.execute("SELECT 1 FROM byparr_windows").fetchone())
            self.assertFalse(c.execute("SELECT 1 FROM byparr_queue").fetchone())
            self.assertFalse(c.execute("PRAGMA foreign_key_check").fetchall())

    def test_legacy_observations_do_not_claim_unknown_depth_or_rule_membership(self):
        self.poll(0, 0, 10)
        first = self.poll(15, 3, 11)
        # Reproduce the 0.3.0 definitions on a synthetic store.
        with store.db() as c:
            c.executescript("""DROP TRIGGER close_byparr_window;
                DROP TABLE byparr_windows; DROP TABLE byparr_queue; DROP TABLE service_links;""")
            c.execute("INSERT INTO runs VALUES(3,'https://invalid/?token=PRIVATE',?,?,'Observed')",
                      (self.base, self.base+2))
        store.init()
        with self.assertRaises(HTTPException) as unsafe:
            main.investigate(3, task="https://invalid/?token=PRIVATE", start=self.base)
        self.assertEqual(unsafe.exception.status_code, 400)
        self.assertNotIn("PRIVATE", unsafe.exception.detail)
        report = self.investigate(first)
        self.assertIsNone(report["peakQueue"])
        self.assertEqual(rows(report, "HTTP 408")[0]["confidence"], "Coincidence")
        self.poll(30, None, 0)
        self.assertEqual(self.investigate(first)["peakQueue"], 0)
        with store.db() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM outbox").fetchone()[0], 3)

    def test_task_identity_clock_history_and_evidence(self):
        start = self.base - 180 + .25
        with store.db() as c:
            c.execute("INSERT INTO runs VALUES(2,'RssSync',?,?,'Observed')", (start, start+40))
            c.execute("INSERT INTO runs VALUES(3,'RssSync',?,?,'Observed')", (start, start+10))
            c.execute("INSERT INTO runs VALUES(2,'Refresh',?,?,'Failed')", (start, start+10))
            c.execute("INSERT INTO rss_slots VALUES(2,?,?,'plan','Submitted')", (int(start), int(start)))
            c.execute("""INSERT INTO rss_execution(service,due,dispatched,command,state,started,ended)
                         VALUES(2,?,?,77,'Completed',?,?)""", (int(start), int(start), start, start+40))
            c.execute("INSERT INTO rss_origins VALUES(3,?,'Native fallback','Completed')", (start,))
            store.put(c, "rss_history", json.dumps([
                dict(mode="Dry Run", at=self.base, pausedAt=self.base-60, tz="UTC", windows=""),
                dict(mode="Managed", at=self.base-600, tz="UTC", windows="")]))
        report = main.investigate(2, hours=6, task="RssSync", start=start)
        self.assertEqual((report["hours"], report["duration"], report["mode"], report["blackout"]),
                         (6, 40, "Managed", "Outside"))
        source, = [r for r in report["timeline"] if r["confidence"] == "Source"]
        self.assertEqual((source["service"], source["overlap"]), (2, 10))
        self.assertIn("Managed command #77", source["evidence"])
        other, = [r for r in rows(report, "RSS") if r["service"] == 3]
        self.assertEqual(other["confidence"], "Coincidence")
        self.assertIn("Native fallback", other["evidence"])
        task = main.investigate(2, hours=1, task="Refresh", start=start)
        self.assertEqual(len(task["timeline"]), 1)
        self.assertIn("failure", task["impact"])
        with self.assertRaises(HTTPException) as missing:
            main.investigate(3, hours=1, task="Refresh", start=start)
        self.assertEqual(missing.exception.status_code, 404)
        for kwargs in (dict(), dict(hours=169, incident=1), dict(incident=2**63),
                       dict(incident=1, task="RssSync", start=start),
                       dict(task="Refresh", start=float("nan")), dict(task="https://invalid", start=start)):
            with self.assertRaises(HTTPException) as rejected:
                main.investigate(2, **kwargs)
            self.assertEqual(rejected.exception.status_code, 400)

    def test_blackout_end_pause_and_missing_history(self):
        at = dt.datetime(2026, 12, 24, 23, 55, tzinfo=dt.timezone.utc).timestamp()
        history = [dict(mode="Dry Run", at=at+1200, pausedAt=at+900, tz="UTC", windows="23:55-00:05"),
                   dict(mode="Managed", at=at-60, tz="UTC", windows="23:55-00:05")]
        def check(offset):
            return incidents.schedule_at(history, {}, at+offset)
        self.assertEqual(check(-61), ("Unknown", "Unknown"))
        self.assertEqual(check(0), ("Managed", "Inside"))
        self.assertEqual(check(599), ("Managed", "Inside"))
        self.assertEqual(check(600), ("Managed", "Outside"))
        self.assertEqual(check(900), ("Recovery", "Outside"))
        self.assertEqual(check(1200), ("Dry Run", "Outside"))

    def test_bounded_long_running_alert_retains_anchor(self):
        self.poll(0, 1)
        iid = self.poll(15, 4)
        self.clock += 86400
        with store.db() as c:
            c.executemany("""INSERT INTO prowlarr_queries VALUES(4,?,?,1,'Radarr',2,'RSS',0,1,'Unknown')""",
                          [(i, self.base+i) for i in range(1, incidents.LIMIT+3)])
        report = self.investigate(iid, hours=1)
        self.assertTrue(report["limited"])
        self.assertEqual(report["to"]-report["from"], 3600)
        self.assertEqual(report["duration"], 86400)
        self.assertIn("first 1 h", " ".join(report["checks"]))
        self.assertEqual(len(rows(report, "Query")), incidents.LIMIT)
        self.assertEqual([r["incident"] for r in rows(report, "Alert")], [iid])
