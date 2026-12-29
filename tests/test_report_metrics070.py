"""Half-open, read-only report windows using a disposable SQLite database."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi import HTTPException

from app import analytics, notification_rules, report_metrics, rss, statistics, store


class ReportMetrics(unittest.TestCase):
    def setUp(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, TZ="Europe/Helsinki"))
        self.enterContext(patch.object(store, "ROOT", path))
        self.enterContext(patch.object(store, "DB", path/"reports.db"))
        store.init()
        self.a = notification_rules.local_stamp("2026-10-25T00:00")
        self.b = self.a + 600
        with store.db() as c:
            for i, kind in enumerate(("Sonarr", "Sonarr", "Prowlarr", "Byparr", "qBittorrent", "Jellyfin")):
                c.execute("""INSERT INTO services(kind,name,enabled,success,checked,url,revision)
                    VALUES(?,?,1,?,?,'PRIVATE_ADDRESS','PRIVATE_REVISION')""",
                    (kind, f"PRIVATE_{i}", self.b, self.b))

    def read(self, **args):
        with store.db() as c:
            c.execute("PRAGMA query_only=ON")
            c.execute("BEGIN")
            report = report_metrics.calculate(c, self.a, self.b, stamp=self.b, **args)
            self.assertEqual(c.total_changes, 0)
        self.assertNotIn("PRIVATE", json.dumps(report))
        return report, {m["id"]: m for m in report["metrics"]}

    def observe(self, c, sid, stamp, latency=10, task=1):
        c.execute("INSERT INTO coverage_minutes VALUES(?,?,?,0,0,0,0)", (sid, stamp//60*60, stamp))
        c.execute("""INSERT INTO performance_checks(service,at,status,latency_ms,disconnected,task_available)
                     VALUES(?,?,1,?,0,?)""", (sid, stamp, latency, task))

    def test_scoped_compare_and_missing_history(self):
        a, b = self.a, self.b
        with store.db() as c:
            for stamp in (a, a-600):
                for i in range(10):
                    self.observe(c, 1, stamp+60*i+10, latency=(i+1)*10)
            for sid, when in ((1, a), (2, a), (1, b-5), (1, b)):
                c.execute("INSERT INTO runs VALUES(?,'RssSync',?,?,'Observed')", (sid, when, when+5))
            c.execute("INSERT INTO events VALUES(1,'PRIVATE_REF',?,'grabbed','PRIVATE')", (a,))
            c.execute("INSERT INTO events VALUES(1,'2',?,'downloadFolderImported','PRIVATE')", (a+2,))
            c.execute("INSERT INTO import_runs VALUES(1,'PRIVATE_TASK',?,?)", (a, a+120))
            c.execute("INSERT INTO incidents VALUES(1,1,'PRIVATE_ISSUE',?,?)", (a, b))
            original = analytics.compare(c, a, b, a-600, a, service=1)
        result, rows = self.read(services=[1], beforeStart=a-600, beforeEnd=a)
        for previous in original["metrics"]:
            row, = [r for r in rows.values() if r["label"] == previous["label"]]
            self.assertEqual({k: row[k] for k in previous}, previous)
        self.assertEqual(result["current"]["status"], "Complete")
        self.assertEqual(result["current"]["serviceCoverage"][0]["rssStarts"], 2)
        self.assertEqual(result["current"]["serviceCoverage"][0]["availability"], 100)
        self.assertEqual(rows["health.online"]["current"], 1)
        self.assertIsNone(rows["health.online"]["baseline"])
        self.assertEqual(rows["rss.starts"]["current"], 2)
        self.assertEqual(rows["rss.starts"]["delta"], 2)
        self.assertIsNone(rows["rss.starts"]["percent"])
        self.assertEqual(rows["rss.completed"]["current"], 1)
        self.assertIsNone(rows["rss.failed"]["current"])
        self.assertEqual(rows["performance.median"]["current"], 55)
        self.assertEqual(rows["performance.p95"]["current"], 100)
        self.assertEqual(rows["incidents.resolved"]["current"], 0)
        self.assertEqual(rows["downloads.imports"]["current"], 1)
        self.assertEqual(rows["downloads.grabs"]["current"], 1)
        self.assertEqual(rows["downloads.duration"]["current"], 120)
        self.assertEqual(rows["byparr.timeouts"]["status"], "Not applicable")
        self.assertEqual(self.read(services=[1, 2])[1]["rss.starts"]["current"], 3)
        older = self.read(services=[1], beforeStart=a-32*86400, beforeEnd=b-32*86400)[0]
        self.assertEqual(older["baseline"]["status"], "Insufficient history")

    def test_dashboard_alignment_and_no_data(self):
        empty, metrics = self.read()
        self.assertEqual(empty["current"]["status"], "No data")
        for key in ("rss.starts", "prowlarr.queries", "transfers.downloaded", "incidents.opened",
                    "byparr.timeouts", "library.scans", "health.availability", "downloads.grabs"):
            self.assertIsNone(metrics[key]["current"], key)
        a = self.a = self.b-86400
        b = self.b
        with store.db() as c:
            self.observe(c, 3, a+10)
            for at in (a, a+60, b):
                c.execute("INSERT INTO samples VALUES(5,?,1,1,1)", (at,))
                c.execute("INSERT INTO transfer_counters VALUES(5,?,?,?)", (at, at, at))
            for at in (a, b):
                c.execute("INSERT INTO prowlarr_queries VALUES(3,?,?,1,'PRIVATE',NULL,'RSS',0,8,'Other')",
                          (at, at))
                c.execute("INSERT INTO byparr_intervals(service,start,at,amount) VALUES(4,?,?,2)", (at, at))
                c.execute("INSERT INTO runs VALUES(6,'RefreshLibrary',?,?,'Observed')", (at-30, at))
                c.execute("INSERT INTO incidents(service,code,opened,closed) VALUES(1,'PRIVATE',?,?)", (at, at))
            ui = statistics.overview(c, ["search", "incidents", "health", "coverage", "volume", "library"], b)
        report, m = self.read()
        for index, panel, key in (("health.online", "health", "online"), ("byparr.timeouts", "search", "timeouts"),
                                  ("prowlarr.queries", "search", "queries"), ("library.scans", "library", "scans"),
                                  ("incidents.opened", "incidents", "opened"), ("incidents.resolved", "incidents", "closed")):
            self.assertEqual(ui[panel][key], m[index]["current"])
        self.assertEqual(ui["coverage"]["sampled"], report["current"]["samples"])
        self.assertEqual(m["transfers.downloaded"]["current"], ui["volume"]["downloaded"]/1e9)
        self.assertEqual(ui["volume"]["downloaded"], 60)
        self.assertEqual(m["prowlarr.queries"]["current"], 1)
        self.assertEqual(m["library.scans"]["current"], 1)
        self.assertEqual(report["current"]["status"], "Partial")

    def test_restricted_annotations_anomalies_and_exclusions(self):
        a = self.a
        with store.db() as c:
            for sid, scope in enumerate(("[1]", "[2]", "[]"), 1):
                c.execute("""INSERT INTO annotations(revision,start,end,services,title,note)
                          VALUES(1,?,?,?,'PRIVATE_TITLE','PRIVATE_NOTE')""", (a-5, a+300, scope))
            c.execute("""INSERT INTO notification_windows(created,starts,ends,days,services,once_start,once_end)
                      VALUES(?,'00:00','00:01','[]','[1]',?,?)""", (a, a+60, a+120))
            for i in range(10):
                self.observe(c, 1, a+60*i+10)
                self.observe(c, 1, a-600+60*i+10)
            for i, code in enumerate(("Anomaly: PRIVATE", "Anomaly: OTHER", "PRIVATE_FIXED"), 1):
                c.execute("INSERT INTO incidents VALUES(?,1,?,?,NULL)", (i, code, a))
            c.execute("INSERT INTO anomaly_duplicates VALUES(2,3)")
        report, m = self.read(services=[1], excludeMaintenance=True, beforeStart=a-600, beforeEnd=a)
        self.assertNotIn("anomalies.opened", m)
        self.assertEqual(m["incidents.opened"]["current"], 1)
        self.assertEqual(m["incidents.open"]["current"], 1)
        for key in ("current", "baseline"):
            self.assertEqual(report[key]["coverage"], 100)
            self.assertEqual(report[key]["excludedSeconds"], 60)
            self.assertEqual(report[key]["excludedSamples"], 1)
        self.assertEqual(report["current"]["annotationTimes"], [[a, a+60], [a+120, a+300]])
        self.assertEqual(m["annotations.count"]["current"], 1)
        self.assertEqual(self.read()[1]["annotations.count"]["current"], 3)
        _, enabled = self.read(services=[1], includeAnomalies=True)
        self.assertEqual(enabled["incidents.opened"]["current"], 2)
        self.assertEqual(enabled["anomalies.opened"]["current"], 1)
        restricted, rows = self.read(services=[1], sections=["health"])
        self.assertNotIn("annotations.count", rows)
        self.assertNotIn("annotationTimes", restricted["current"])
        self.assertNotIn("rssStarts", restricted["current"]["serviceCoverage"][0])

    def test_managed_evidence_scope_and_dry_run(self):
        a = self.a
        plan = dict(mode="Managed", activated=a-60, since=a-60, tz="Europe/Helsinki",
                    rules={"1": dict(minutes=[0, 3, 5, 10])}, windows="00:03-00:04", version="v")
        with store.db() as c:
            store.put(c, "rss_plan", json.dumps(plan))
            c.execute("INSERT INTO rss_slots VALUES(1,?,?,'v','Submitted')", (a, a))
            c.execute("""INSERT INTO rss_execution(service,due,state,started,ended)
                VALUES(1,?,'Completed',?,?)""", (a, a+1, a+5))
        _, values = self.read(services=[1])
        self.assertEqual(values["scheduling.expected"]["current"], 2)
        self.assertEqual(values["scheduling.missed"]["current"], 1)
        self.assertEqual(values["scheduling.completed"]["current"], 1)
        self.assertIsNone(self.read(services=[2])[1]["scheduling.expected"]["current"])
        with store.db() as c:
            c.execute("INSERT INTO runs VALUES(1,'RssSync',?,?,'Observed')", (a+1, a+5))
            c.execute("INSERT INTO rss_origins VALUES(1,?,'Manual','Failed')", (a+1,))
        self.assertEqual(self.read(services=[1])[1]["rss.failed"]["current"], 1)
        with store.db() as c:
            store.put(c, "rss_plan", json.dumps(dict(plan, mode="Dry Run")))
        self.assertIsNone(self.read(services=[1])[1]["scheduling.expected"]["current"])

    def test_invalid_queries_and_measured_zero(self):
        for args in (dict(services=[1, 99]), dict(sections=["invalid"]), dict(beforeStart=self.a)):
            with self.assertRaises(HTTPException):
                self.read(**args)
        with store.db() as c:
            self.observe(c, 3, self.a+10)
        _, values = self.read(services=[3])
        self.assertEqual(values["prowlarr.queries"]["current"], 0)
        self.assertEqual(values["prowlarr.failures"]["current"], 0)
        self.assertIsNone(values["prowlarr.failureRate"]["current"])
