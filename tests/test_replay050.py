"""Schedule Replay with synthetic, query-only SQLite evidence."""
import datetime as dt
import json
import sqlite3
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

from pydantic import ValidationError

from app import replay, rss, rss_control, store


def epoch(value, zone="UTC"):
    return int(dt.datetime.fromisoformat(value).replace(tzinfo=ZoneInfo(zone)).timestamp())


START = epoch("2026-02-01T00:00")


class Replay050(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(store.SCHEMA)
        self.db.executemany("""INSERT INTO services(id,name,kind,enabled,url,token,revision)
            VALUES(?,?,?,1,'PRIVATE-URL','PRIVATE-KEY','PRIVATE-REVISION')""",
            [(1, "East", "Radarr"), (2, "West", "Radarr"), (3, "Cinema", "Jellyfin")])

    def plan(self, at, one=(0,), two=(), windows="", zone="UTC", mode="Managed", paused=None):
        plan = dict(tz=zone, mode=mode, windows=windows, since=at, version="PRIVATE-VERSION",
                    rules={str(sid): dict(minutes=list(minutes), kind="Radarr")
                           for sid, minutes in enumerate((one, two), 1) if minutes})
        if paused:
            plan.update(pausedAt=paused)
        rss.store_plan(self.db, plan, at, "Save")

    def run_task(self, sid, start, duration, task="RssSync"):
        self.db.execute("INSERT INTO runs VALUES(?,?,?,?,'Observed')", (sid, task, start, start+duration))

    def simulate(self, start=START, end=START+3600, zone="UTC", one="00", two=None,
                 mode="Typical", windows="", backups=""):
        proposal = replay.Proposal(mode=mode, windows=windows, backups=backups,
            rules=[dict(service=i, minutes=m) for i, m in enumerate((one, two), 1) if m is not None])
        before = self.db.total_changes
        self.db.execute("PRAGMA query_only=ON")
        try:
            with patch.object(rss_control, "client", side_effect=AssertionError), \
                    patch.object(rss_control, "dispatch", side_effect=AssertionError), \
                    patch.object(rss, "tick", side_effect=AssertionError), \
                    patch.object(rss, "save", side_effect=AssertionError):
                result = replay.replay(self.db, start, end, zone, proposal)
        finally:
            self.db.execute("PRAGMA query_only=OFF")
            self.assertEqual(self.db.total_changes, before)
        self.assertNotIn("PRIVATE-", json.dumps(result))
        return result

    def test_continuous_intersections_and_independent_measured_starts(self):
        self.plan(START-10, two=(5,))
        self.run_task(1, START+60, 600)
        self.run_task(1, START+2700, 600)
        self.run_task(2, START+540, 420)
        self.run_task(2, START+2640, 420)
        self.run_task(3, START+570, 120, "RefreshTrickplayImages")
        self.db.execute("""INSERT INTO jelly_jobs(service,start,end,source,fingerprint,result,
            trigger,decode,encode,match) VALUES(3,?,?,'Feed','PRIVATE-ID','Completed',
            'Scheduled','Unknown','Unknown','PRIVATE-JOIN')""", (START+630, START+810))
        result = self.simulate(two="15", backups="00:05-00:12, 00:08-00:13")
        for key, counts in [("actual", (4, 2, 8, 8, 4)), ("recorded", (2, 1, 5, 7, 2.5)),
                            ("proposed", (2, 0, 0, 5, 0.5))]:
            row = result[key]
            self.assertEqual((row["starts"], row["overlaps"], row["overlapMinutes"],
                              row["backupMinutes"], row["trickplayMinutes"]), counts)
            self.assertEqual(row["backupConflicts"], 1)
            self.assertEqual(row["trickplayOverlaps"], 1)
        self.assertEqual([s["count"] for s in result["samples"]], [2, 2, 1, 1])

    def test_same_sample_set_per_task_and_instance(self):
        self.plan(START-1, two=(5,))
        for offset, duration in enumerate((60, 120, 420, 600)):
            self.run_task(1, START+900*offset, duration)
        self.run_task(2, START+100, 300)
        self.run_task(1, START+10, 3590, "Other")
        self.run_task(1, START+3600, 1200)  # excluded right boundary
        self.run_task(1, START-1, 1400)  # no carry-in
        for mode, seconds, overlap in (("Typical", 270, 0), ("Conservative", 600, 5)):
            result = self.simulate(mode=mode, two="05")
            self.assertEqual([s["seconds"] for s in result["samples"][:2]], [seconds, 300])
            self.assertEqual(result["recorded"], result["proposed"])
            self.assertEqual(result["recorded"]["overlapMinutes"], overlap)
            self.assertEqual(result["actual"]["starts"], 5)
        for i in range(16):
            self.run_task(1, START+30+i, 180)
        self.assertEqual(self.simulate(mode="Conservative")["samples"][0]["seconds"], 420)

    def test_empty_history_and_lost_ack_do_not_create_measured_runs(self):
        result = self.simulate()
        self.assertIsNone(result["actual"]["starts"])
        self.assertIsNone(result["recorded"]["starts"])
        self.assertEqual(result["proposed"]["starts"], 1)
        self.assertEqual(result["proposed"]["modeled"], 0)
        self.assertIsNone(result["proposed"]["overlaps"])
        self.assertIn("No recorded schedule", [r["reason"] for r in result["uncertain"]])
        self.plan(START-1, mode="Dry Run")
        self.db.execute("INSERT INTO rss_slots VALUES(1,?,?,'PRIVATE-VERSION','Unconfirmed')", (START, START))
        self.db.execute("INSERT INTO rss_confirmations VALUES(1,?,?)", (START, START+60))
        self.db.execute("UPDATE services SET error='Stale', success=?", (START-3600,))
        store.put(self.db, "rss_cursor", str(START))
        result = self.simulate()
        self.assertEqual(result["recorded"]["starts"], 1)
        self.assertIsNone(result["actual"]["starts"])
        self.assertIsNone(result["recorded"]["backupConflicts"])
        self.assertIsNone(result["recorded"]["trickplayOverlaps"])
        self.assertEqual(result["revisions"][0]["mode"], "Dry Run")
        self.assertEqual(store.get(self.db, "rss_cursor"), str(START))
        self.assertEqual(self.db.execute("SELECT outcome FROM rss_slots").fetchall()[0][0], "Unconfirmed")

    def test_partial_coverage_reports_clean_minutes_gaps_and_bounded_output(self):
        self.db.executemany("INSERT INTO coverage_minutes VALUES(1,?,?,?,0,0,0)",
            [(START+60*i, START+60*i+20, START+90 if i == 1 else 0) for i in [0, 1, 3, 4]])
        self.db.execute("INSERT INTO gaps VALUES(1,?,?)", (START+70, START+190))
        result = self.simulate(end=START+290)
        self.assertEqual((result["samples"][0]["minutes"], result["samples"][0]["total"]), (2, 4))
        self.assertIn(dict(start=START+60, end=START+180, service=1, reason="Missing or failed checks"),
                      result["uncertain"])
        self.assertIn(dict(start=START+70, end=START+190, service=1, reason="Recorded interruption"),
                      result["uncertain"])
        self.db.executemany("INSERT INTO coverage_minutes VALUES(1,?,?,0,0,0,0)",
            [(START+60*i, START+60*i+10) for i in range(6, 246, 2)])
        result = self.simulate(end=START+246*60)
        self.assertEqual(len(result["uncertain"]), 100)
        self.assertGreater(result["more"], 20)
        self.assertEqual(self.simulate(end=START+20)["samples"][0]["total"], 0)

    def test_revision_edges_rehearsal_pause_and_unfinished_recovery(self):
        self.plan(START-1, one=(0, 30))
        self.plan(START+1800, one=(30, 45))  # cursor excludes the change minute
        self.plan(START+3900, one=(0, 30), mode="Dry Run", paused=START+3000)
        result = self.simulate(end=START+7200, one="00,30")
        self.assertEqual([s["mode"] for s in result["revisions"]],
                         ["Managed", "Managed", "Recovery", "Dry Run"])
        self.assertEqual(result["recorded"]["starts"], 3)
        self.assertEqual(result["proposed"]["starts"], 4)
        plan = rss.read(self.db)
        plan.update(mode="Recovery", pausedAt=START+4000)
        store.put(self.db, "rss_plan", json.dumps(plan))
        result = self.simulate(end=START+7200)
        self.assertEqual(result["recorded"]["starts"], 2)
        self.assertEqual(result["revisions"][-1]["mode"], "Recovery")

    def test_recovery_before_first_write_preserves_rehearsal_start(self):
        self.plan(START-1,mode="Dry Run")
        plan = dict(rss.read(self.db),mode="Recovery")
        store.put(self.db,"rss_plan",json.dumps(plan))
        unknown = self.simulate()
        self.assertTrue(any("Recovery start unknown" in r["reason"] for r in unknown["uncertain"]))
        self.db.execute("""INSERT INTO config_changes(at,area,subject,current)
                          VALUES(?,'Scheduling','RSS',?)""",(START+600,json.dumps({"mode":"Recovery"})))
        result = self.simulate()
        self.assertEqual([row["mode"] for row in result["revisions"]], ["Dry Run","Recovery"])
        self.assertEqual(result["recorded"]["starts"],1)

    def test_midnight_and_half_open_blackouts(self):
        start = START-3600
        self.plan(start-1, one=(15, 45), windows="23:45-00:15")
        self.run_task(1, START+120, 60)
        result = self.simulate(start=start, one="15,45", backups="23:15-00:15")
        self.assertEqual(result["recorded"]["starts"], 3)
        self.assertEqual(result["proposed"]["starts"], 4)
        self.assertEqual(result["recorded"]["backupConflicts"], 1)
        self.assertEqual(result["proposed"]["backupConflicts"], 2)

    def test_skipped_and_repeated_local_minutes_for_both_scenarios_and_backups(self):
        zone = "Europe/Helsinki"
        for day, expected, repeated in (("2026-03-29", 2, 0), ("2026-10-25", 4, 2)):
            start = epoch(day+"T02:00", zone)
            end = epoch(day+"T05:00", zone)
            self.plan(start-1, one=(5,), zone=zone)
            self.run_task(1, start+20, 600)
            result = self.simulate(start=start, end=end, zone=ZoneInfo(zone), one="05",
                                   windows="03:05-03:15", backups="03:05-03:15")
            self.assertEqual(result["recorded"]["starts"], expected)
            self.assertEqual(result["recorded"]["backupConflicts"], repeated)
            self.assertEqual(result["recorded"]["backupMinutes"], 10*repeated)
            self.assertEqual(result["proposed"]["starts"], 2)
            self.assertEqual(result["proposed"]["backupConflicts"], 0)

    def test_removed_instance_has_no_borrowed_durations(self):
        self.plan(START-5, two=(15,))
        self.db.execute("DELETE FROM services WHERE id=2")
        self.run_task(1, START+1, 300)
        result = self.simulate()
        self.assertEqual(result["recorded"]["starts"], 2)
        self.assertEqual(result["recorded"]["modeled"], 1)
        self.assertIsNone(result["recorded"]["overlaps"])
        self.assertEqual(result["samples"][1]["name"], "Removed service #2")
        self.assertIsNone(result["samples"][1]["seconds"])

    def test_schedule_and_request_validation(self):
        for inputs in (dict(one="60"), dict(one="00,55"), dict(two="04"),
                       dict(windows="00:00-23:59"), dict(backups="00:00-00:00"),
                       dict(end=START), dict(end=START+31*86400+1)):
            with self.subTest(inputs=inputs), self.assertRaises(replay.Invalid):
                self.simulate(**inputs)
        with self.assertRaises(ValidationError):
            replay.Proposal(rules=[dict(service=1, minutes="05")], mode="Typical", apply=True)
        with self.assertRaises(ValidationError):
            self.simulate(mode="Managed")
