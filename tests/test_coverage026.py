"""Range, source and persistence checks with synthetic service data."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app import collector, coverage, sources, store


class CoverageTests(unittest.TestCase):
    stamp = 1_800_000_000

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        for setting, value in (("ROOT", root), ("DB", root / "test.db")):
            context = patch.object(store, setting, value)
            context.start()
            self.addCleanup(context.stop)
        store.init()
        with store.db() as c:
            for kind, name in (("Sonarr", "A"), ("Sonarr", "B"), ("qBittorrent", "C")):
                c.execute("""INSERT INTO services(kind,name,enabled,revision,url,token)
                             VALUES(?,?,1,'a','PRIVATE_URL','PRIVATE_TOKEN')""", (kind, name))

    def observe(self, sid, at, failure=None, **data):
        with store.db() as c, patch.object(collector, "now", return_value=at):
            service = c.execute("SELECT * FROM services WHERE id=?", (sid,)).fetchone()
            collector.persist(c, service, data, failure)

    def report(self, hours=24, at=None):
        with store.db() as c:
            report = coverage.report(c, at or self.stamp, hours)
        self.assertNotIn("PRIVATE", json.dumps(report))
        return report["rows"]

    def test_zero_missing_unsupported_and_stale(self):
        with store.db() as c:
            for minute in range(self.stamp-86400, self.stamp, 60):
                coverage.observe(c, {"id": 1}, {}, minute)
        self.observe(1, self.stamp)
        self.observe(3, self.stamp-90, down=0, up=0, active=0)
        a, b, q = self.report()
        self.assertFalse(a["partial"])
        self.assertEqual((a["minutes"], a["total"], a["counts"]["events"]), (1440, 1440, 0))
        self.assertEqual((b["state"], b["minutes"], b["partial"]), ("Missing samples", 0, True))
        self.assertIsNone(a["counts"]["transfers"])
        self.assertEqual((q["state"], q["active"], q["counts"]["transfers"]), ("Stale", True, 1))
        self.assertEqual(q["counts"]["counters"], 0)
        self.assertIsNone(q["counts"]["events"])
        self.assertTrue(self.report(168)[0]["partial"])

    def test_restart_active_then_recovered_gap(self):
        self.observe(1, self.stamp-40)
        self.observe(1, self.stamp-20, "Connection timed out")
        store.init()
        a, b, _ = self.report()
        self.assertEqual((a["state"], a["activeSince"]), ("Unavailable", self.stamp-40))
        self.assertFalse(b["active"])
        self.observe(1, self.stamp)
        store.init()
        a = self.report()[0]
        self.assertEqual((a["active"], a["recovered"]), (False, 1))
        self.assertEqual(a["lastGap"], {"start": self.stamp-40, "end": self.stamp})
        with store.db() as c:
            c.execute("DELETE FROM services WHERE id=1")
            self.assertEqual(c.execute("SELECT count(*) FROM coverage_minutes").fetchone()[0], 0)

    def test_short_pages_limits_and_repeated_polls(self):
        self.assertEqual(sources.history_boundary({"records": [], "totalRecords": 0}, []), 0)
        for page in ({"records": []}, {"records": [], "totalRecords": 3},
                     {"records": [{}], "totalRecords": 1}):
            self.assertIsNone(sources.history_boundary(page, []))
        page = {"records": [{}]*100, "totalRecords": 300}
        events = [{"at": self.stamp-900+i} for i in reversed(range(100))]
        boundary = sources.history_boundary(page, events)
        self.assertEqual(boundary, self.stamp-900)
        self.observe(1, self.stamp-14, _historyBoundary=boundary, truncated=True)
        self.observe(1, self.stamp-12, _historyBoundary=0)
        self.observe(2, self.stamp-14, _historyBoundary=None)
        a, b, _ = self.report()
        self.assertEqual(a["limits"], ["Truncated history", "Queue or torrent list limit"])
        self.assertEqual(b["limits"], ["Incomplete or unverified history page"])
        self.assertEqual(self.report(at=self.stamp + 86400)[0]["limits"], [])
        self.assertEqual(self.report(168, self.stamp + 86400)[0]["limits"], a["limits"])

    def test_page_overlap_must_match_the_same_instance(self):
        item = dict(at=self.stamp-60, id=1, ref="", action="grabbed")
        self.observe(1, self.stamp-30, events=[item])
        for sid in (1, 2):
            self.observe(sid, self.stamp, events=[item], _historyBoundary=item["at"])
        a, b, _ = self.report()
        self.assertEqual(a["limits"], [])
        self.assertEqual(b["limits"], ["Truncated history"])

    def test_legacy_history_display_limits_and_instance_isolation(self):
        with store.db() as c:
            c.execute("DROP TABLE coverage_minutes")
            c.executemany("INSERT INTO events VALUES(1,?,?, 'grabbed','PRIVATE_REF')",
                          [(f"PRIVATE_{i}", self.stamp-i) for i in range(150)])
            c.execute("INSERT INTO events VALUES(2,'PRIVATE',?,'grabbed','PRIVATE')", (self.stamp-900,))
            c.executemany("INSERT INTO runs VALUES(1,'Task',?,?,'Observed')",
                          ((self.stamp-i-1, self.stamp-i) for i in range(20001)))
        store.init()
        a, b, _ = self.report()
        self.assertEqual(a["counts"]["tasks"], 20001)
        self.assertEqual((a["counts"]["events"], b["counts"]["events"]), (150, 1))
        self.assertEqual(a["limits"], ["Timeline limit (20,000)"])
        self.assertEqual(b["limits"], ["History display limit (150)"])
        self.assertEqual(a["minutes"], 0)  # No backfill inferred from historical tasks.
