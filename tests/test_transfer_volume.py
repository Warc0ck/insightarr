"""Counter deltas are independent of rates and confined to a single client and window."""
import sqlite3
import unittest
from unittest.mock import patch

from app import collector, statistics, store


class CounterTests(unittest.TestCase):
    def setUp(self):
        self.c = sqlite3.connect(":memory:")
        self.addCleanup(self.c.close)
        self.c.row_factory = sqlite3.Row
        self.c.execute("PRAGMA foreign_keys=ON")
        self.c.executescript(store.SCHEMA)
        self.c.executescript(store.SCHEMA)
        for name in ("Client 1", "Client 2"):
            self.c.execute("""INSERT INTO services(kind,name,enabled,revision)
                            VALUES('qBittorrent',?,1,'r')""", (name,))
        self.stamp = 1797950520

    def add(self, age, down, up, sid=1):
        svc = self.c.execute("SELECT * FROM services WHERE id=?", (sid,)).fetchone()
        with patch.object(collector, "now", return_value=self.stamp-age):
            collector.persist(self.c, svc, dict(counters=(down, up), down=777, up=888, active=1))

    def volumes(self, service=None, hours=24):
        report = statistics.report(self.c, "transfers", hours, service, self.stamp)
        return {r['service']: r['volume'] for r in report['rows']}

    def test_only_deltas_inside_period(self):
        self.add(604801, 1, 1)
        self.add(604800, 5, 6)
        self.add(86400, 50, 80)
        self.add(0, 10000000050, 2000000080)
        self.add(-1, 99999999999, 99999999999)
        day = self.volumes()[1]
        self.assertEqual((day['downloaded'], day['uploaded']), (10000000000, 2000000000))
        week = self.volumes(hours=168)[1]
        self.assertEqual((week['downloaded'], week['uploaded']), (10000000045, 2000000074))
        self.assertEqual(week['gaps'], 2)
        self.assertTrue(week['partial'])

    def test_reset_in_one_direction_invalidates_pair(self):
        self.add(30, 800, 60)
        self.add(20, 850, 77)
        self.add(10, 5, 90)
        self.add(0, 8, 92)
        v = self.volumes()[1]
        self.assertEqual((v['downloaded'], v['uploaded'], v['resets']), (53, 19, 1))

    def test_multiple_clients_and_measured_zero(self):
        self.add(10, 2000, 99)
        self.add(10, 8, 1, 2)
        self.add(0, 2000, 99)
        self.add(0, 14, 3, 2)
        both = self.volumes()
        self.assertEqual(both[1]['downloaded'], 0)
        self.assertEqual(both[2]['downloaded'], 6)
        self.assertEqual(self.volumes(2), {2: both[2]})

    def test_legacy_and_invalid_values(self):
        for i, bad in enumerate((None, -1, "1234", 3.5, True, 2**63)):
            self.add(30+i, bad, 20)
        self.assertEqual(self.c.execute("SELECT count(*) FROM samples").fetchone()[0], 6)
        self.assertIsNone(self.volumes()[1]['downloaded'])
        self.add(10, 10**12, 10**12)
        self.assertIsNone(self.volumes()[1]['uploaded'])
        self.assertNotIn("counters", self.c.execute("SELECT snapshot FROM services WHERE id=1").fetchone()[0])

    def test_sample_replacement_and_retention(self):
        self.add(6, 40, 50)
        self.add(6, 55, 60)
        self.add(0, 59, 67)
        self.assertEqual(self.volumes()[1]['downloaded'], 4)
        self.c.execute("DELETE FROM samples WHERE at<?", (self.stamp,))
        self.assertIsNone(self.volumes()[1]['downloaded'])
        self.c.execute("DELETE FROM services WHERE id=1")
        self.assertEqual(self.c.execute("SELECT count(*) FROM transfer_counters").fetchone()[0], 0)

    def test_complete_coverage(self):
        for age in range(86400, -1, -60):
            self.add(age, 100000-age, 100000-age)
        v = self.volumes()[1]
        self.assertFalse(v['partial'])
        self.assertEqual(v['uploaded'], 86400)
