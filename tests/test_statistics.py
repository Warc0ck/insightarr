import datetime as dt
import json
import os
import sqlite3
import unittest
from unittest.mock import patch

from fastapi import HTTPException
from app import main, statistics, store


class StatisticsTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, TZ="Europe/Helsinki")
        env.start()
        self.addCleanup(env.stop)
        self.c = sqlite3.connect(":memory:")
        self.addCleanup(self.c.close)
        self.c.row_factory = sqlite3.Row
        self.c.executescript(store.SCHEMA)
        for name in ("Radarr", "Sonarr", "Jellyfin", "qBittorrent"):
            self.c.execute("INSERT INTO services(kind,name) VALUES(?,?)", (name, name))
        self.now = int(dt.datetime(2026, 12, 22, 14, tzinfo=dt.timezone.utc).timestamp())

    def report(self, metric, hours=24, service=None):
        return statistics.report(self.c, metric, hours, service, self.now)

    def test_runs_by_end_including_boundary_and_failed(self):
        for sid, age, duration in [(1, 86400, 50), (1, 0, 10), (1, 86401, 100),
                                   (1, -60, 200), (2, 3600, 5), (3, 60, 20)]:
            end = self.now - age
            self.c.execute("INSERT INTO runs VALUES(?,?,?,?,?)",
                           (sid, "Test", end-duration, end, "Failed"))
        full = self.report("tasks")
        self.assertEqual(sum(r["n"] for r in full["heat"].values()), 4)
        self.assertEqual((full["start"], full["end"]), ("2026-12-21T16", "2026-12-22T16"))
        row, = self.report("tasks", service=1)["rows"]
        self.assertEqual((row["n"], row["mean"], row["peak"]), (2, 30, 50))
        self.assertEqual(self.report("tasks", 168, 1)["rows"][0]["n"], 3)
        self.assertFalse(self.report("tasks", service=4)["rows"])

    def test_history_not_limited_to_dashboard_rows_and_no_refs(self):
        for i in range(220):
            self.c.execute("INSERT INTO events VALUES(?,?,?,?,?)",
                           (1, "PRIVATE_ID"+str(i), self.now-i, "grabbed", "PRIVATE_HASH"))
        data = self.report("events")
        self.assertEqual(data["rows"][0]["n"], 220)
        self.assertNotIn("PRIVATE", json.dumps(data))

    def test_sample_weighted_rates_and_zero(self):
        for age, down, up in [(1, 0, 0), (3601, 5, 2), (3610, 10, 4), (604801, 1024, 512)]:
            self.c.execute("INSERT INTO samples VALUES(4,?,?,?,0)", (self.now-age, down, up))
        data = self.report("transfers", 168)
        r, = data["rows"]
        self.assertEqual((r["down"], r["up"], r["peakDown"], r["peakUp"]), (5, 2, 10, 4))
        self.assertEqual(data["heat"]["2026-12-22T15"]["down"], 0)
        self.assertEqual(data["heat"]["2026-12-22T14"]["up"], 3)
        self.assertEqual(len(data["heat"]), 2)

    def test_dismissed_included_recovery_only_for_closed(self):
        for age, duration in [(90000, 85000), (300, 180), (100, None)]:
            opened = self.now-age
            self.c.execute("INSERT INTO incidents(service,code,opened,closed) VALUES(1,'Warning',?,?)",
                           (opened, opened+duration if duration else None))
        self.c.execute("INSERT INTO incident_dismissals VALUES(3,?)", (self.now,))
        r, = self.report("alerts")["rows"]
        self.assertEqual((r["n"], r["resolved"], r["mean"]), (2, 1, 180))
        self.assertEqual(self.report("alerts", 168)["rows"][0]["n"], 3)

    def test_dst_repeated_hour_and_missing_hour(self):
        for month, day in [(10, 25), (3, 29)]:
            self.now = int(dt.datetime(2026, month, day, 2, tzinfo=dt.timezone.utc).timestamp())
            self.c.execute("DELETE FROM events")
            for i in (1, 2):
                self.c.execute("INSERT INTO events VALUES(1,?,?,'grabbed',NULL)", (i, self.now-i*3600))
            heat = self.report("events")["heat"]
            if month == 10:
                self.assertEqual(heat["2026-10-25T03"]["n"], 2)
            else:
                self.assertNotIn("2026-03-29T03", heat)
                self.assertEqual(len(heat), 2)

    def test_invalid_period(self):
        with self.assertRaises(HTTPException):
            main.statistics_view("tasks", 72)

    def test_alert_filter_covers_heatmap_and_breakdown(self):
        for sid, code, age in [(1,"RSS sync overdue",60),(2,"RSS sync overdue",80),
                               (1,"Queue warning",20),(1,"Before window",87000)]:
            self.c.execute("INSERT INTO incidents(service,code,opened) VALUES(?,?,?)",
                           (sid,code,self.now-age))
        data=statistics.report(self.c,"alerts",24,1,self.now,"RSS sync overdue")
        self.assertEqual(data["alertTypes"],["Queue warning","RSS sync overdue"])
        self.assertEqual(sum(r["n"] for r in data["heat"].values()),1)
        self.assertEqual([(r["service"],r["label"]) for r in data["rows"]],[(1,"RSS sync overdue")])
        empty=statistics.report(self.c,"alerts",24,2,self.now,"Queue warning")
        self.assertEqual((empty["rows"],empty["heat"]),([],{}))
        self.assertEqual(empty["alertTypes"],["RSS sync overdue"])
        with self.assertRaises(HTTPException):
            main.statistics_view("events",alert="Queue warning")

    def test_overview_only_uses_selected_metrics(self):
        for age in (100, 25):
            t=self.now-age
            self.c.execute("INSERT INTO samples VALUES(4,?,1,2,1)",(t,))
            self.c.execute("INSERT INTO transfer_counters VALUES(4,?,?,?)",(t,t,2*t))
        for t in (self.now-10,self.now-86401):
            self.c.execute("INSERT INTO events VALUES(1,?,?,'grabbed',NULL)",(str(t),t))
            self.c.execute("INSERT INTO runs VALUES(1,'Task',?,?,'Observed')",(t-10,t))
        self.assertEqual(statistics.overview(self.c,[],self.now),{})
        result=statistics.overview(self.c,["volume","tasks","events"],self.now)
        self.assertEqual(result["volume"],dict(downloaded=75,uploaded=150,partial=True))
        self.assertEqual(result["tasks"],dict(n=1,mean=10,peak=10))
        self.assertEqual(result["events"]["n"],1)
