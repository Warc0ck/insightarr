"""Private, synthetic per-instance measurement and retention checks."""
import asyncio
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

import httpx

from app import collector, coverage, performance, sources, statistics, store
from app.performance import HOUR, DAY

START = 1767225600  # 2026-01-01 00:00 UTC


def add(c, kinds):
    for sid, kind in enumerate(kinds, 1):
        c.execute("""INSERT INTO services(id,kind,name,enabled,revision,url,token)
                     VALUES(?,?,?,1,'r','PRIVATE_URL',?)""",
                  (sid, kind, f"Service {sid}", store.crypto().encrypt(b"PRIVATE_KEY")))


def source(c, sid):
    return c.execute("SELECT * FROM services WHERE id=?", (sid,)).fetchone()


def persist(c, sid, at, failure=None, **data):
    with patch.object(collector, "now", return_value=at):
        collector.persist(c, source(c, sid), data, failure)


class MeasurementTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(store, "ROOT", self.root))
        self.enterContext(patch.object(store, "DB", self.root / "test.db"))
        store.init()
        with store.db() as c:
            add(c, ["Sonarr", "Sonarr", "qBittorrent", "Byparr"])

    def report(self, c, start=START, end=START+DAY):
        changes = c.total_changes
        report = performance.performance(c, start, end, "Europe/Helsinki")
        self.assertEqual(changes, c.total_changes)
        self.assertNotIn("PRIVATE", json.dumps(report))
        for row in report["rows"]:
            self.assertLessEqual(len(row["trend"]), 48)
            self.assertEqual(row["samples"], sum(r["samples"] for r in row["trend"]))
            self.assertEqual(row["minutes"], sum(r["minutes"] for r in row["trend"]))
        return report["rows"]

    def test_api_uses_existing_request_and_private_progress_is_bounded(self):
        calls = []
        client = httpx.AsyncClient
        key = "a"*40
        row = dict(hash=key, infohash_v2="b"*64, state="downloading", progress=.25,
                   completed=100, size=400, dlspeed=10, added_on=START-1,
                   name="PRIVATE_NAME", save_path="PRIVATE_PATH")

        def handle(request):
            calls.append(request.url.path)
            if request.url.path.endswith("version"):
                return httpx.Response(200, text="v5.1.0")
            if request.url.path.endswith("transfer/info"):
                return httpx.Response(200, json=dict(dl_info_speed=10, up_info_speed=0))
            return httpx.Response(200, json=[row] if request.url.params["filter"] == "downloading" else [])

        def fake(**kwargs):
            return client(transport=httpx.MockTransport(handle), **kwargs)

        with patch.object(httpx, "AsyncClient", fake), patch.object(sources, "validate_url"), \
                patch.object(sources, "perf_counter_ns", side_effect=[1000000, 24000000]):
            data = asyncio.run(sources.probe("qBittorrent", "https://example.invalid", "PRIVATE_KEY"))
        self.assertEqual((len(calls), data["_latencyMs"]), (4, 23))
        with store.db() as c:
            for age in (0, 5, 60):
                persist(c, 3, START+age, **json.loads(json.dumps(data)))
            rows = c.execute("SELECT * FROM download_progress ORDER BY at").fetchall()
            self.assertEqual(len(rows), 2)
            self.assertEqual((rows[0]["size"], rows[0]["completed"], rows[0]["progress"]), (400, 100, .25))
            snapshot = source(c, 3)["snapshot"]
            self.assertFalse(any(v in snapshot for v in ("_latencyMs", "_size", "PRIVATE")))
            self.assertNotIn(key, repr([tuple(r) for r in rows]))
            r = self.report(c)[2]
            self.assertEqual((r["downloads"], r["latencySamples"], r["medianMs"]), (2, 3, 23))
            c.execute("DELETE FROM services WHERE id=3")
            for table in ("download_progress", "performance_checks", "performance_dirty"):
                self.assertEqual(c.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0)

    def test_missing_partial_failures_and_distinct_instances(self):
        with store.db() as c:
            persist(c, 1, START, _latencyMs=0)
            persist(c, 1, START+10, "Connection timed out")
            persist(c, 1, START+40, "Connection timed out")
            persist(c, 1, START+70, partial=True, _latencyMs=16)
            persist(c, 1, START+600, "Connection timed out")
            persist(c, 1, START+900, _latencyMs=150)
            persist(c, 2, START, partial=True)
            persist(c, 4, START, byparr=dict(requests={"200": 8, "408": 2}, successRate=80, queue=7),
                    _created408=100.25)
            row = c.execute("SELECT workload,requests,succeeded,timeouts,created FROM performance_checks "
                            "WHERE service=4").fetchone()
            self.assertEqual(tuple(row), (7, 10, 8, 2, 100.25))
            stale = dict(source(c, 1), revision="old")
            collector.persist(c, stale, dict(_latencyMs=42))
            a, b, q, _ = self.report(c, START, START+900)
            self.assertEqual((a["samples"], a["successes"], a["partial"], a["failures"]), (5, 1, 1, 3))
            self.assertEqual((a["availability"], a["disconnects"], a["minutes"], a["totalMinutes"]),
                             (25, 1, 3, 15))
            self.assertEqual((a["medianMs"], a["p95Ms"]), (8, 16))
            self.assertIsNone(a["trend"][3]["availability"])
            self.assertIsNone(b["availability"])
            self.assertIsNone(b["medianMs"])
            self.assertEqual(q["samples"], 0)
            self.assertIsNone(q["availability"])
            self.assertEqual(c.execute("SELECT count(*) FROM performance_checks").fetchone()[0], 8)

    def test_rollup_percentiles_late_runs_and_corrected_completion(self):
        with store.db() as c:
            for i in range(1, 20):
                persist(c, 1, START+i, _latencyMs=i)
            persist(c, 1, START+HOUR, _latencyMs=4000)
            c.execute("INSERT INTO runs VALUES(1,'Task',?,?,'Failed')", (START, START+5))
            c.execute("INSERT INTO runs VALUES(1,'Task',?,?,'Observed')", (START+10, START+20))
            expected = self.report(c, START, START+7*DAY)
            self.assertEqual((expected[0]["medianMs"], expected[0]["p95Ms"]), (10.5, 19))
            self.assertEqual((expected[0]["medianSeconds"], expected[0]["taskFailures"]), (7.5, 1))
            performance.maintain(c, START+DAY)
            self.assertEqual(expected, self.report(c, START, START+7*DAY))
            performance.maintain(c, START+32*DAY)
            self.assertEqual(expected, self.report(c, START, START+7*DAY))
            self.assertEqual(self.report(c, START, START+HOUR)[0]["samples"], 19)
            self.assertEqual(self.report(c, START+5, START+HOUR)[0]["samples"], 0)
            # A late correction arriving after detail expiry cannot erase old checks.
            c.execute("UPDATE runs SET result='Completed', end=? WHERE start=?", (START+HOUR+1, START))
            c.execute("INSERT INTO runs VALUES(1,'Late',?,?,'Failed')", (START+40, START+60))
            dirty = self.report(c, START, START+7*DAY)
            performance.maintain(c, START+33*DAY)
            self.assertEqual(dirty, self.report(c, START, START+7*DAY))
            self.assertEqual((dirty[0]["samples"], dirty[0]["medianSeconds"], dirty[0]["taskFailures"]),
                             (20, 20, 1))
            performance.maintain(c, START+100*DAY)
            self.assertEqual((self.report(c)[0]["samples"], self.report(c)[0]["taskRuns"]), (20, 3))
            self.assertEqual(c.execute("SELECT count(*) FROM performance_summary WHERE period=3600").fetchone()[0], 0)
            performance.maintain(c, START+367*DAY)
            self.assertEqual(c.execute("SELECT count(*) FROM performance_summary").fetchone()[0], 0)

    def test_retention_and_foreign_keys(self):
        end = START+100*DAY
        with store.db() as c:
            for age in (31*DAY, 31*DAY+60):
                persist(c, 3, end-age, down=5, up=9, counters=(55, 66),
                        torrents={"a"*40: dict(progress=.4, speed=5, status="downloading")})
            for age in (90*DAY, 90*DAY+60):
                c.execute("INSERT INTO runs VALUES(1,'Task',?,?,'Observed')", (end-age-10, end-age))
                c.execute("INSERT INTO events VALUES(1,?,?,'grabbed',NULL)", (age, end-age))
                c.execute("INSERT INTO incidents(service,code,opened,closed) VALUES(1,'Error',?,?)",
                          (end-age-10, end-age))
            c.execute("INSERT INTO incidents(service,code,opened) VALUES(1,'Error',?)", (START,))
            store.put(c, "backup", str(end))
        with patch.object(collector, "now", return_value=end):
            collector.maintenance()
        with store.db() as c:
            for table in ("samples","transfer_counters","performance_checks","download_progress",
                          "coverage_minutes","runs","events","incidents"):
                expected = 2 if table == "incidents" else 1
                self.assertEqual(c.execute(f"SELECT count(*) FROM {table}").fetchone()[0], expected, table)
            self.assertFalse(c.execute("PRAGMA foreign_key_check").fetchall())

    def test_upgrade_restart_and_clean_restore(self):
        with store.db() as c:
            # Remove only the new tables and triggers to emulate a legacy writer.
            c.executescript("""DROP TRIGGER performance_run; DROP TRIGGER performance_correction;
                DROP TABLE performance_checks; DROP TABLE download_progress;
                DROP TABLE performance_summary; DROP TABLE performance_dirty;
                DELETE FROM settings WHERE k='performance_installed';""")
            c.execute("INSERT INTO runs VALUES(1,'Task',?,?,'Observed')", (START, START+43))
        store.init()
        with store.db() as c:
            self.assertEqual((self.report(c)[0]["taskRuns"], self.report(c)[0]["samples"]), (1, 0))
            persist(c, 1, START+60, _latencyMs=82)
            performance.maintain(c, START+DAY)
            expected = self.report(c)
            original = [tuple(r) for r in c.execute("SELECT * FROM performance_summary ORDER BY period")]
            self.assertEqual(len(original), 2)
        name = store.backup()
        dest = self.root / "restored"
        dest.mkdir()
        shutil.copyfile(self.root / "secret.key", dest / "secret.key")
        shutil.copyfile(self.root / "backups" / name, dest / "clean.db")
        with patch.object(store, "ROOT", dest), patch.object(store, "DB", dest / "clean.db"):
            store.init()
            with store.db() as c:
                self.assertEqual(c.execute("PRAGMA integrity_check").fetchone()[0], "ok")
                self.assertFalse(c.execute("PRAGMA foreign_key_check").fetchall())
                self.assertTrue(all(store.crypto().decrypt(r[0]) == b"PRIVATE_KEY"
                                    for r in c.execute("SELECT token FROM services")))
                self.assertEqual(expected, self.report(c))
                self.assertEqual(original, [tuple(r) for r in c.execute("SELECT * FROM performance_summary ORDER BY period")])

    def test_coverage_excludes_future_polls_in_the_same_minute(self):
        with store.db() as c:
            for sid in (1, 2):
                persist(c, sid, START+5)
                persist(c, sid, START+30)
            # Only the second instance has an in-range sample. The later
            # success also overwrites its minute-level sampled timestamp.
            persist(c, 1, START+55)
            persist(c, 2, START+45)
            persist(c, 2, START+55)
            a, b, *_ = coverage.report(c, START+55, 24/3600, exclusive=True)["rows"]
            self.assertTrue(a["partial"])
            self.assertFalse(b["partial"])
            for age in (56, 59):
                persist(c, 2, START+age, "Connection timed out")
            b = coverage.report(c, START+59, 28/3600, exclusive=True)["rows"][1]
            self.assertTrue(b["partial"])

    def test_relative_windows_and_light_status(self):
        end = START+10*DAY
        with store.db() as c, patch.object(collector, "now", return_value=end):
            for sid in (1, 2):
                c.execute("INSERT INTO runs VALUES(?,'RssSync',?,?,'Observed')", (sid, START-10, START+15))
                c.execute("INSERT INTO events VALUES(1,?,?,'grabbed',NULL)", (sid, START if sid == 1 else end))
                c.execute("INSERT INTO samples VALUES(3,?,2,2,1)", (START if sid == 1 else end,))
                c.execute("INSERT INTO incidents(service,code,opened,closed) VALUES(?,'Alert',?,?)",
                          (sid, START, end if sid == 1 else None))
            with patch.object(collector, "analyze", side_effect=AssertionError), \
                    patch.object(collector.byparr, "summary", side_effect=AssertionError), \
                    patch.object(collector.journey, "annotate", side_effect=AssertionError):
                live = collector.view(c, light=True)
            self.assertFalse(any(live[k] for k in ("runs", "events", "samples", "overlaps", "gaps")))
            self.assertEqual(len(live["incidents"]), 1)
            full = collector.view(c, bounds=(START, end))
            self.assertEqual((len(full["events"]), len(full["samples"])), (1, 1))
            self.assertEqual(full["overlaps"][0]["duration"], 15)
            self.assertEqual(sum(sum(row) for row in full["heat"]), 1)
            self.assertGreaterEqual(len(full["heat"]), 10)
            self.assertEqual(len(full["incidents"]), 2)
            self.assertEqual(full["estimates"], live["estimates"])
            self.assertEqual(statistics.report(c, "events", 240, 1, end, exclusive=True)["rows"][0]["n"], 1)
            self.assertEqual(coverage.report(c, end, 240, exclusive=True)["rows"][0]["counts"]["events"], 1)


def measure():
    """Standalone growth and read-cost probe. Never open an installed volume."""
    from statistics import median
    from time import perf_counter

    with tempfile.TemporaryDirectory() as tmp, patch.object(store, "ROOT", Path(tmp)), \
            patch.object(store, "DB", Path(tmp) / "lab.db"):
        store.init()
        with store.db() as c:
            add(c, ["Radarr", "Sonarr", "Whisparr", "qBittorrent", "Jellyfin", "Byparr", "Prowlarr"])

        def sizes():
            with store.db() as c:
                pages = c.execute("PRAGMA page_count").fetchone()[0]
                size = c.execute("PRAGMA page_size").fetchone()[0]
            filename = store._snapshot()
            return dict(database=pages*size, backup=(store.ROOT/"backups"/filename).stat().st_size)

        def query(c):
            timings = []
            for _ in range(7):
                begin = perf_counter()
                result = performance.performance(c, START, START+DAY, "Europe/Helsinki")
                timings.append((perf_counter()-begin)*1000)
            assert sum(r["samples"] for r in result["rows"]) == 51840
            assert sum(r["downloads"] for r in result["rows"]) == 2880
            assert result["resolution"] == ("hour" if c.execute(
                "SELECT 1 FROM performance_summary LIMIT 1").fetchone() else "detail")
            return result["rows"], round(median(timings), 2)

        initial = sizes()
        with store.db() as c:
            for sid in range(1, 8):
                step = 5 if sid == 4 else 15
                c.executemany("INSERT INTO performance_checks VALUES(?,?,1,?,0,?,NULL,NULL,NULL,NULL,0)",
                              ((sid, START+t, 5+(t//step)%100, 2 if sid == 4 else None)
                               for t in range(0, DAY, step)))
                c.executemany("INSERT INTO coverage_minutes VALUES(?,?,?,0,0,0,0)",
                              ((sid, START+t, START+t+60-step) for t in range(0, DAY, 60)))
                if sid < 4:
                    c.executemany("INSERT INTO runs VALUES(?,'RssSync',?,?,'Observed')",
                                  ((sid, START+t, START+t+10) for t in range(0, DAY, 1800)))
            c.executemany("INSERT INTO samples VALUES(4,?,1000000,200000,2)",
                          ((START+t,) for t in range(0, DAY, 5)))
            c.executemany("INSERT INTO transfer_counters VALUES(4,?,?,?)",
                          ((START+t, t*1000000, t*200000) for t in range(0, DAY, 5)))
            c.executemany("INSERT INTO download_progress VALUES(4,?,?,?,?,?,?,?,500000)",
                          ((START+t, bytes([ref])*32, START+t, START, t/DAY, DAY*500000, t*500000)
                           for t in range(0, DAY, 60) for ref in (1, 2)))
            before, raw = query(c)
            performance.maintain(c, START+DAY)
            after, grouped = query(c)
            assert before == after
            assert not c.execute("PRAGMA foreign_key_check").fetchall()
        final = sizes()
        print(json.dumps(dict(polls=51840, progress=2880, minutes=10080, initialBytes=initial,
                              finalBytes=final, rawMedianMs=raw, summaryMedianMs=grouped)))


if __name__ == "__main__":
    measure()
