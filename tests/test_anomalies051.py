"""Private, synthetic observations only. No clients or scheduler are started."""
import datetime as dt
import json
import os
import sqlite3
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

from app import anomalies as detect, anomaly_samples as samples, anomaly_routes, collector, rss, rss_health, store
from app.anomaly_samples import Sample, DAY, PERIOD

START = int(dt.datetime(2026, 12, 25, 12, tzinfo=dt.timezone.utc).timestamp())


class Detector(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, TZ="UTC"))
        self.c = c = sqlite3.connect(":memory:")
        self.addCleanup(c.close)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys=ON")
        c.executescript(store.SCHEMA + rss_health.SCHEMA)
        store.migrate_channels(c)
        anomaly_routes.install(c)
        detect.install(c)
        for sid, kind in enumerate(("Sonarr", "Sonarr", "Jellyfin", "qBittorrent", "Prowlarr", "Byparr"), 1):
            c.execute("""INSERT INTO services(id,kind,name,enabled,revision,url,token)
                         VALUES(?,?,?,1,'PRIVATE','PRIVATE','PRIVATE')""", (sid,kind,f"PRIVATE_{sid}"))

    def history(self, key, value, sid=1, *, days=(1,2,3,4), count=24, offset=0, load=None, size=None):
        for i in range(count):
            at = START - days[i%len(days)]*DAY + i//len(days)*PERIOD + offset
            if key in samples.IMPORTS:
                self.c.execute("INSERT INTO import_runs VALUES(?,?,?,?)", (sid,key,at,at+value))
            elif key in ("RssSync", *samples.JELLY):
                self.c.execute("INSERT INTO runs VALUES(?,?,?,?,'Observed')", (sid,key,at,at+value))
            else:
                self.c.execute("INSERT INTO anomaly_windows VALUES(?,?,?,?,?,?,10)",
                               (sid,key,at,value,load,size))

    def observe(self, at, sid=1, error=None, interval=15, missing=None, **kw):
        tasks = []
        for key in ("RssSync", *samples.JELLY):
            recent = samples.recent(self.c, sid, key, at)
            a,b = recent if recent and key != missing else (None,None)
            tasks.append(dict(key=key, interval=interval, start=a, end=b))
        self.c.execute("UPDATE services SET checked=?,snapshot=?,error=? WHERE id=?",
                       (at,json.dumps(dict(tasks=tasks)),error,sid))
        s = self.c.execute("SELECT * FROM services WHERE id=?", (sid,)).fetchone()
        detect.observe(self.c, s, at, collector.incident, **kw)

    def row(self, at, key="RssSync", sid=1):
        self.c.execute("PRAGMA query_only=ON")
        try:
            result = detect.view(self.c, at)
        finally:
            self.c.execute("PRAGMA query_only=OFF")
        self.assertNotIn("PRIVATE", json.dumps(result))
        return next(r for r in result["rows"] if r["service"] == sid and r["metric"] == key)

    def run_rss(self, i, duration):
        end = START + 60*i
        self.c.execute("INSERT INTO runs VALUES(1,'RssSync',?,?,'Observed')", (end-duration,end))
        self.observe(end)
        return self.row(end)

    def check(self, sid, at, latency=20, *, total=None, passed=None, epoch=None, status=1):
        timeout = total-passed if total is not None else None
        self.c.execute("INSERT INTO performance_checks VALUES(?,?,?,?,0,2,?,?,?,?,1)",
                       (sid,at,status,latency,total,passed,timeout,epoch))

    def test_metric_floors_and_zero(self):
        for key,(label,unit,minimum) in detect.METRICS.items():
            with self.subTest(key=key):
                positive = unit in ("s","ms")
                center = 0 if positive else 100 if unit == "%" else 0.2
                self.history(key, center)
                bound = center + (minimum if positive else -minimum)
                inside = center + (bound-center)*.99
                self.assertEqual(detect.compare(self.c,1,key,Sample(START, inside))["status"], "Normal")
                r = detect.compare(self.c,1,key,Sample(START, bound))
                self.assertEqual((r["label"],r["status"]), (label,"Deviation"))
                self.assertAlmostEqual(r["high"] if positive else r["low"], bound)
                opposite = center if positive else center+minimum/10
                self.assertEqual(detect.compare(self.c,1,key,Sample(START, opposite))["status"], "Normal")
        self.history("progress", 0, sid=4)
        self.assertEqual(detect.compare(self.c,4,"progress",Sample(START,0))["status"], "Normal")

    def test_mad_and_relative_tolerance(self):
        self.history("api",500)
        self.c.execute("UPDATE anomaly_windows SET value=1000 WHERE at%600=0")
        r = detect.compare(self.c,1,"api",Sample(START,1800))
        self.assertEqual(r["status"], "Normal")
        self.assertAlmostEqual(r["high"],750+3*1.4826*250)
        self.history("RssSync",120)
        self.assertEqual(detect.compare(self.c,1,"RssSync",Sample(START,148))["high"],150)

    def test_20_samples_three_dates_7_then_30_days(self):
        self.history("RssSync",10,count=19)
        self.history("RssSync",100,sid=2)
        self.history("ManualImport",100)
        self.history("RssSync",10,days=(31,),count=1)
        early = detect.compare(self.c,1,"RssSync",Sample(START,100))
        self.assertEqual((early["status"],early["samples"],early["low"]), ("Insufficient history",19,None))
        self.history("RssSync",10,days=(30,),count=1)
        r = detect.compare(self.c,1,"RssSync",Sample(START,100))
        self.assertEqual((r["status"],r["window"],r["samples"]),("Deviation",30,20))
        self.history("RssSync",10,days=(6,),count=1)
        self.assertEqual(detect.compare(self.c,1,"RssSync",Sample(START,100))["window"],7)
        self.history("api",15,days=(1,2),count=100)
        self.assertEqual(detect.compare(self.c,1,"api",Sample(START,200))["status"],"Insufficient history")

    def test_busy_hour_weekday_workload_and_size(self):
        self.history("api",1200,load=7)
        self.history("api",100,load=7,offset=3600,count=60)
        self.history("api",200,load=1,offset=3*3600,count=60)
        row = detect.compare(self.c,1,"api",Sample(START,1200,load=7))
        self.assertEqual((row["status"],row["samples"]),("Normal",24))
        self.assertIn("Hour 12:00",row["segments"])
        self.assertIn("Workload 4–9",row["segments"])
        self.history("search",3000,days=(7,14,21,28))
        self.history("search",150,days=(8,15,22,29),count=32)
        row = detect.compare(self.c,1,"search",Sample(START,3000))
        self.assertIn("Weekday Fri",row["segments"])
        self.assertEqual((row["window"],row["status"]),(30,"Normal"))
        self.history("progress",.5,size=20*2**30)
        self.history("progress",4,size=2**28,count=64,offset=-3600*2)
        row = detect.compare(self.c,1,"progress",Sample(START,.5,size=30*2**30))
        self.assertEqual((row["status"],row["samples"]),("Normal",24))
        self.assertIn("Size ≥10 GiB", row["segments"])

    def test_upgrade_duplicate_checks_gaps_recovery_restart_and_recurrence(self):
        self.history("RssSync",10)
        for i in range(3):
            self.c.execute("INSERT INTO runs VALUES(1,'RssSync',?,?,'Observed')",
                           (START-200+i*50,START-160+i*50))
        detect.install(self.c)
        self.observe(START)
        self.assertEqual(self.row(START)["deviations"],0)
        self.run_rss(1,40)
        self.run_rss(2,40)
        self.observe(START+130)
        self.assertEqual(self.row(START+130)["deviations"],2)
        self.observe(START+140,error="offline")
        self.assertEqual(self.row(START+140)["status"],"Missing observation")
        self.assertIsNone(self.run_rss(3,40)["incident"])
        self.run_rss(4,40)
        issue = self.run_rss(5,40)
        self.assertTrue(issue["incident"])
        iid = issue["incident"]
        self.assertEqual(len(issue["affected"]),3)
        self.assertEqual(self.run_rss(6,40)["incident"],iid)
        self.run_rss(7,10)
        self.run_rss(8,10)
        self.assertEqual(self.row(START+570)["status"],"Missing observation")
        self.assertEqual(detect.view(self.c,START+570,iid)["rows"][0]["normal"],0)
        self.assertEqual(self.run_rss(10,10)["normal"],1)
        detect.install(self.c)
        self.assertEqual(self.run_rss(11,10)["incident"],iid)
        self.assertIsNone(self.run_rss(12,10)["incident"])
        frozen, = detect.view(self.c,START+730,iid)["rows"]
        self.assertEqual((frozen["observed"],frozen["closed"]),(40,START+720))
        self.assertEqual(len(frozen["affected"]),4)
        self.run_rss(13,40)
        self.run_rss(14,40)
        self.assertNotIn(self.run_rss(15,40)["incident"],(None,iid))
        self.assertEqual(self.c.execute("SELECT count(*) FROM incidents").fetchone()[0],2)
        self.c.execute("DELETE FROM services WHERE id=1")
        self.assertFalse(detect.view(self.c,START+920,iid)["rows"])
        self.assertFalse(self.c.execute("PRAGMA foreign_key_check").fetchall())

    def test_missing_task_repeated_snapshot_and_late_completion(self):
        self.history("RssSync",10)
        self.observe(START)
        self.run_rss(1,40)
        self.run_rss(2,40)
        self.observe(START+130,missing="RssSync")
        self.assertEqual(self.row(START+130)["status"],"Missing observation")
        self.assertEqual(self.run_rss(3,40)["deviations"],1)
        self.run_rss(4,40)
        for t in (250,315,375):
            self.observe(START+t)
            self.assertEqual(self.row(START+t)["deviations"],2)
        self.c.execute("INSERT INTO runs VALUES(1,'RssSync',?,?,'Observed')", (START+245,START+280))
        self.observe(START+390)
        self.assertEqual(self.row(START+390)["status"],"Missing observation")
        self.assertEqual(self.run_rss(7,40)["deviations"],1)
        self.run_rss(8,40)
        iid = self.run_rss(9,40)["incident"]
        self.assertTrue(iid)
        self.run_rss(10,10)
        self.run_rss(11,10)
        self.observe(START+680,missing="RssSync")
        self.assertEqual(self.run_rss(12,10)["incident"],iid)

    def test_running_rss_and_jellyfin_are_not_missing_or_completed_samples(self):
        for sid,key in ((1,"RssSync"),(3,"RefreshLibrary")):
            self.history(key,10,sid=sid)
            self.observe(START,sid)
            for i in range(1,4):
                end = START+i*60
                active = (dict(start=end-45,end=end-60) if sid==1
                          else dict(start=None,end=None,state="Running"))
                task = dict(key=key,interval=15,**active)
                self.c.execute("UPDATE services SET snapshot=? WHERE id=?",
                               (json.dumps(dict(tasks=[task])),sid))
                service = self.c.execute("SELECT * FROM services WHERE id=?",(sid,)).fetchone()
                detect.observe(self.c,service,end-30,collector.incident)
                self.assertEqual(self.row(end-30,key,sid)["deviations"],i-1)
                self.c.execute("INSERT INTO runs VALUES(?,?,?,?,'Observed')",(sid,key,end-45,end))
                self.observe(end,sid)
            self.assertTrue(self.row(end,key,sid)["incident"])

    def test_managed_miss_interrupts_once_and_blackout_does_not(self):
        self.history("RssSync",10)
        rss.store_plan(self.c,dict(mode="Managed",since=START-6*DAY,tz="UTC",windows="",version="v",
            rules={"1":dict(kind="Sonarr",minutes=[0])}),START-6*DAY,"Save")
        self.observe(START)
        self.run_rss(1,40)
        self.run_rss(2,40)
        self.c.execute("INSERT INTO rss_slots VALUES(1,?,?,'v','Missed')",(START+130,START+145))
        self.observe(START+150)
        self.assertEqual(self.row(START+150)["status"],"Missing observation")
        self.assertEqual(self.run_rss(3,40)["deviations"],1)
        self.c.execute("INSERT INTO rss_slots VALUES(1,?,?,'v','Blackout')",(START+200,START+200))
        self.assertEqual(self.run_rss(4,40)["deviations"],2)
        self.assertTrue(self.run_rss(5,40)["incident"])
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM rss_slots").fetchone()[0],2)

    def test_jellyfin_missing_span_interval_and_service_revision(self):
        key = "RefreshLibrary"
        self.history(key,10,sid=3)
        self.observe(START,3)
        for i in range(1,4):
            if i==3:
                self.observe(START+130,3,missing=key)
            at = START+60*i
            self.c.execute("INSERT INTO runs VALUES(3,?,?,?,'Completed')",(key,at-45,at))
            self.observe(at,3)
        self.assertEqual(self.row(at,key,3)["deviations"],1)
        self.observe(at+10,3,interval=None)
        self.assertEqual(self.row(at+10,key,3)["since"],at+10)
        self.c.execute("UPDATE services SET revision='other' WHERE id=3")
        self.observe(at+20,3,interval=None)
        self.assertEqual(self.row(at+20,key,3)["since"],at+10)
        self.assertEqual(self.row(at+20,key,3)["status"],"Insufficient history")

    def test_changed_schedule_only_affected_task(self):
        self.history("RssSync",10)
        self.history("RssSync",8,sid=2)
        self.history("ManualImport",10)
        def plan(at, a, b, windows=""):
            rss.store_plan(self.c, dict(mode="Managed",since=at,tz="UTC",windows=windows,version="PRIVATE",
                rules={str(i):dict(kind="Sonarr",minutes=[m]) for i,m in enumerate((a,b),1)}), at,"Save")
        plan(START-6*DAY,0,30)
        self.observe(START)
        self.observe(START,2)
        self.assertEqual(self.run_rss(1,40)["deviations"],1)
        plan(START+70,0,40)
        self.observe(START+80,2)
        self.assertEqual(self.row(START+80,sid=2)["status"],"Insufficient history")
        self.assertEqual(self.run_rss(2,40)["deviations"],2)
        plan(START+130,0,40,"02:00-02:01")
        result = self.run_rss(3,40)
        self.assertEqual((result["status"],result["samples"]),("Insufficient history",0))
        self.assertIsNone(result["incident"])
        self.assertEqual(self.row(START+180,"ManualImport")["status"],"Normal")
        self.assertEqual(self.c.execute("SELECT count(*) FROM rss_slots").fetchone()[0],0)
        self.observe(START+210,interval=30)
        self.assertEqual(self.row(START+210)["since"],START+210)

    def test_large_import_command_identity_missing_read_and_revision_change(self):
        self.history("ManualImport",10)
        self.observe(START)
        for i in range(1,4):
            at = START + i*60
            token = bytes([i])*32
            self.c.execute("""INSERT INTO journey_commands VALUES(1,'Import',?,?,?,'completed',?)""",
                           (token.hex(),at-45,at,at))
            self.c.execute("INSERT INTO download_progress VALUES(4,?,?,?,0,.5,?,NULL,NULL)",
                           (at-120,token,at-120,20*2**30))
            self.c.execute("INSERT INTO import_runs VALUES(1,'ManualImport',?,?)",(at-45,at))
            self.observe(at)
            r = self.row(at,"ManualImport")
            self.assertIn("Size ≥10 GiB",r["related"])
            self.assertEqual(r["deviations"],1)
            self.assertNotIn(token.hex(),json.dumps(r))
            if i == 1:
                self.observe(at+10,import_gap=True)
            elif i == 2:
                self.c.execute("UPDATE services SET revision='new' WHERE id=1")
                self.observe(at+10)
        self.assertIsNone(r["incident"])

    def test_api_distinct_complete_windows_not_individual_polls(self):
        self.history("api",10)
        self.observe(START-15)
        for i in range(6):
            at = START + i*PERIOD
            for second in range(0,PERIOD,15):
                missing = i==2 and second==60
                self.check(1,at+second,None if missing else 500)
                self.observe(at+second)
            self.observe(at+PERIOD)
            row = self.row(at+PERIOD,"api")
            self.assertEqual(row["deviations"],[1,2,0,1,2,3][i])
            self.assertEqual(bool(row["incident"]), i==5)
        self.assertEqual(len(row["affected"]),3)

    def test_search_unknown_outcomes_latency_and_page_limit(self):
        for i in range(12):
            self.c.execute("""INSERT INTO prowlarr_queries VALUES(5,?,?,1,'Unknown',NULL,'RSS',?,?,'None')""",
                           (i,START+i,None if i>=9 else 1, None if i>=10 else 240))
        for i in range(5):
            self.check(5,START+60*i)
        def search():
            return samples.windows(self.c,5,"Prowlarr",START,START+PERIOD)
        self.assertEqual(search()["searchRSS"].value,240)
        self.assertIsNone(search()["searchSuccessRSS"].value)
        self.c.execute("UPDATE prowlarr_queries SET success=0 WHERE remote=9")
        self.assertEqual(search()["searchSuccessRSS"].value,90)
        self.c.execute("UPDATE prowlarr_queries SET kind='Manual' WHERE remote=1")
        self.c.execute("UPDATE prowlarr_queries SET kind='Unknown' WHERE remote=2")
        for key in samples.QUERY_METRICS:
            self.assertIsNone(search()[key].value)
        self.c.execute("INSERT INTO coverage_minutes VALUES(5,?,?,0,0,?,0)",(START,START,START))
        self.assertNotIn("search",search())

    def test_byparr_counter_reset_low_volume_and_missing(self):
        def rate(total=20):
            self.c.execute("DELETE FROM performance_checks")
            for i in range(5):
                n = total*i//4
                self.check(6,START+60*i,total=n,passed=n*9//10,epoch=1000)
        def measure():
            return samples.windows(self.c,6,"Byparr",START,START+PERIOD)["byparrSuccess"]
        rate(9)
        self.assertIsNone(measure().value)
        rate()
        self.assertEqual(measure().value,90)
        for change in ("created=1200","requests=0","succeeded=NULL","succeeded=5,timeouts=5"):
            rate()
            self.c.execute(f"UPDATE performance_checks SET {change} WHERE at=?",(START+120,))
            self.assertIsNone(measure().value)

    def test_same_download_across_five_minutes_and_retention(self):
        for i in range(5):
            at = START+60*i
            self.check(4,at)
            self.c.execute("INSERT INTO download_progress VALUES(4,?,?,?,0,?,1000,NULL,NULL)",
                           (at,b"PRIVATE",at,.01*i))
        def rate():
            return samples.windows(self.c,4,"qBittorrent",START,START+PERIOD)["progress"]
        self.assertAlmostEqual(rate().value,1)
        self.c.execute("UPDATE download_progress SET progress=.9 WHERE at=?", (START+120,))
        self.assertIsNone(rate().value)
        self.c.execute("DELETE FROM download_progress WHERE at=?", (START+120,))
        self.assertIsNone(rate().value)
        detect.prune(self.c,START+31*DAY+1)
        self.assertFalse(self.c.execute("SELECT * FROM anomaly_windows").fetchall())

    def test_local_dates_and_repeated_hour(self):
        zone = ZoneInfo("Europe/Helsinki")
        times = [int(dt.datetime(2026,10,25,3,30,tzinfo=zone,fold=fold).timestamp()) for fold in (0,1)]
        self.assertEqual(times[1]-times[0],3600)
        self.assertEqual(detect._segments(Sample(times[0],20),zone),detect._segments(Sample(times[1],20),zone))
        with patch.dict(os.environ,TZ=zone.key):
            for i in range(30):
                at = times[0]-PERIOD*i
                self.c.execute("INSERT INTO anomaly_windows VALUES(1,'api',?,10,1,NULL,12)",(at,))
            r = detect.compare(self.c,1,"api",Sample(times[1],500))
            self.assertEqual((r["days"],r["status"]),(1,"Insufficient history"))
