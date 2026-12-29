"""Comparisons, schedule revisions, annotations and configuration privacy."""
from pathlib import Path
import json
import os
import tempfile
import unittest
from unittest.mock import patch

from fastapi import HTTPException
from app import admin, alert_actions, analytics, collector, history, main, notification_rules as rules, rss, store


class History(unittest.TestCase):
    def setUp(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ,TZ="Europe/Helsinki"))
        self.enterContext(patch.object(store,"ROOT",path))
        self.enterContext(patch.object(store,"DB",path/"lab.db"))
        self.base = rules.local_stamp("2026-10-25T00:00")
        self.now = self.base + 12*3600
        for mod in (main, store, collector):
            self.enterContext(patch.object(mod,"now",lambda:self.now))
        store.init()
        with store.db() as c:
            store.put(c, "operating_mode", "scheduling")
        with store.db() as c:
            for i,kind in enumerate(("Sonarr","Sonarr","Byparr","Prowlarr","Jellyfin","qBittorrent"),1):
                c.execute("""INSERT INTO services(kind,name,enabled,token,url,revision)
                    VALUES(?,?,1,?,'https://private.invalid','PRIVATE_REVISION')""",
                    (kind,f"PRIVATE_{i}",store.crypto().encrypt(b"PRIVATE_KEY")))

    def test_calendar_boundaries_dst_week_and_revision(self):
        for day,hours in (("2026-03-29",7),("2026-10-25",9)):
            self.now = rules.local_stamp(day+"T08:00")
            night = main.historical_ranges("night")
            self.assertTrue(night["current"]["dst"])
            self.assertEqual(night["current"]["seconds"],hours*3600)
            self.assertEqual(night["baseline"]["seconds"],8*3600)
            self.assertEqual(main.historical_ranges("today")["baseline"]["endLocal"][-5:],"08:00")
            self.now += 86400
            week = main.historical_ranges("week")
            self.assertEqual(week["current"]["seconds"],(168+hours-8)*3600)
            self.assertEqual(week["baseline"]["end"],week["current"]["start"])
            with self.assertRaises(HTTPException):
                main.historical_ranges("custom",start=day+"T03:30",end=day+"T05:00")
        self.assertEqual(main.historical_ranges("15m")["current"]["seconds"],900)
        self.assertEqual(main.historical_ranges("30d")["current"]["seconds"],30*86400)
        with store.db() as c:
            rss.save(c,rss.Settings(enabled=True,windows="23:50-00:10",version="",
                                    rules=[rss.Rule(service=1,minutes="05,35")]),self.now)
        pair = main.historical_ranges("revision")
        self.assertEqual(pair["current"]["start"],self.now)
        self.assertEqual(pair["baseline"]["seconds"],86400)
        self.assertTrue(main.compare(self.now,self.now+86400,self.now-86400,self.now)["current"]["partial"])
        with self.assertRaises(HTTPException):
            main.historical_ranges("custom",start="2026-10-01T00:00",end="2026-10-01T00:00")

    def test_selected_hour_partial_window_and_clock_changes(self):
        a = self.base
        stamp = a + 5*3600 + 28*60 + 32
        with store.db() as c:
            for t in (a+3*3600, a+4*3600, a+5*3600, stamp-1, stamp):
                c.execute("INSERT INTO runs VALUES(1,'RssSync',?,?,'Observed')", (t-5, t))
            c.execute("INSERT INTO runs VALUES(2,'RssSync',?,?,'Observed')", (stamp-6, stamp-1))
        report = main.statistics_view("tasks", service=1, start=a+15, end=stamp, heatmap=True)
        windows = report["hourWindows"]
        self.assertEqual(windows["2026-10-25T00"], [a+15, a+3600])
        self.assertEqual(windows["2026-10-25T03"], [a+3*3600, a+5*3600])
        self.assertEqual(windows["2026-10-25T04"], [a+5*3600, stamp])
        for key in ("2026-10-25T03", "2026-10-25T04"):
            start, end = windows[key]
            hour = main.statistics_view("tasks", service=1, start=start, end=end)
            self.assertEqual(hour["rows"][0]["n"], 2)
            self.assertEqual(hour["heat"], {key: report["heat"][key]})
        self.now = rules.local_stamp("2026-03-29T06:00")
        spring = main.statistics_view("events", at=self.now, heatmap=True)["hourWindows"]
        self.assertNotIn("2026-03-29T03", spring)
        self.assertEqual(spring["2026-03-29T02"][1], spring["2026-03-29T04"][0])

    def test_overlap_selection_uses_original_starts_before_display_limit(self):
        a = self.base
        with store.db() as c:
            for sid, task, offset in ((1,"RssSync",3580),(2,"RssSync",3590),(5,"Scan",3595)):
                c.execute("INSERT INTO runs VALUES(?,?,?,?,'Observed')", (sid,task,a+offset,a+3610))
            for i in range(101):
                for sid in (1,2):
                    t = a+3700+i*10
                    c.execute("INSERT INTO runs VALUES(?,'RssSync',?,?,'Observed')",(sid,t,t+5))
        args = dict(metric="overlaps", start=a+120, end=a+7200, service=1)
        full = main.statistics_view(**args, heatmap=True)
        self.assertFalse({"services","queue","runs","events"} & full.keys())
        keys = list(full["hourWindows"])
        self.assertEqual(full["heat"][0][:2], [1,101])
        first, second = [main.statistics_view(**args, overlapHour=k) for k in keys]
        self.assertEqual((first["pairCount"],first["mediaCount"]), (1,1))
        self.assertEqual(first["overlaps"][0]["duration"],20)
        self.assertEqual((second["pairCount"],second["mediaCount"]), (101,0))
        self.assertEqual(len(second["overlaps"]),100)
        for key in ("", "2026-10-25T02", "invalid"):
            with self.assertRaises(HTTPException):
                main.statistics_view(**args, overlapHour=key)

    def test_selected_hour_transfer_readings_are_in_range(self):
        a = self.base
        with store.db() as c:
            for i, t in enumerate((a+3599, a+3600, a+3610, a+3620)):
                c.execute("INSERT INTO samples VALUES(6,?,?,2,3)", (t,i))
                c.execute("INSERT INTO transfer_counters VALUES(6,?,?,?)", (t,100*i,200*i))
        hour = main.statistics_view("transfers", service=6, start=a+3600, end=a+3620)
        row = hour["rows"][0]
        self.assertEqual((row["n"],row["down"]), (2,1.5))
        self.assertEqual((row["volume"]["downloaded"],row["volume"]["uploaded"]), (100,200))

    def read(self, service=None, exclude=False, length=600):
        a = self.base
        result = main.compare(a,a+length,a-86400,a-86400+length,exclude,service)
        return result,{m["label"]:m for m in result["metrics"]}

    def minute(self,c,sid,stamp,available=1,failed=0):
        c.execute("INSERT INTO coverage_minutes VALUES(?,?,?,?,0,0,0)",
                  (sid,stamp//60*60,stamp,failed))
        c.execute("INSERT INTO performance_checks(service,at,status,disconnected,task_available) VALUES(?,?,?,0,?)",
                  (sid,stamp,0 if failed else 1,available))

    def test_unknown_zero_and_coverage_clipping(self):
        a = self.base
        with store.db() as c:
            self.minute(c,1,a+55)
            self.minute(c,2,a+10,0,a+10)
        side,m = self.read(1,length=30)
        self.assertEqual((side["current"]["coverage"],side["current"]["samples"]),(0,0))
        self.assertTrue(side["current"]["partial"])
        self.assertIsNone(m["RSS starts"]["current"])
        self.assertIsNone(self.read(2)[1]["RSS starts"]["current"])
        self.assertIsNone(self.read()[1]["RSS overlap"]["current"])
        self.assertEqual(self.read(1)[1]["RSS starts"]["current"],0)
        with store.db() as c:
            c.execute("INSERT INTO performance_checks(service,at,status,disconnected,task_available) VALUES(1,?,1,0,1)",(a+20,))
        self.assertEqual(self.read(1,length=30)[0]["current"]["samples"],1)

    def test_short_exclusion_splits_time_without_double_counting(self):
        a = self.base
        with store.db() as c:
            self.minute(c,1,a+55)
            c.execute("INSERT INTO performance_checks(service,at,status,disconnected,task_available) VALUES(1,?,1,0,1)",(a+5,))
            c.execute("""INSERT INTO notification_windows(created,starts,ends,days,services,once_start,once_end)
                         VALUES(?,'00:00','00:01','[]','[1]',?,?)""",(a,a+10,a+40))
        side = self.read(1,True,60)[0]["current"]
        self.assertEqual((side["samples"],side["excludedSamples"],side["coverage"]),(1,0,100))

    def test_independent_metrics_partial_data_and_resets(self):
        a = self.base
        with store.db() as c:
            for sid in (1,2):
                self.minute(c,sid,a-86400+5)
            for sid,task,x,y in [(1,"RssSync",15,195),(2,"RssSync",75,255),(1,"RssSync",600,615),
                                   (5,"RefreshTrickplayImages",-20,120)]:
                c.execute("INSERT INTO runs VALUES(?,?,?,?,'Observed')",(sid,task,a+x,a+y))
            for i,(n,created) in enumerate([(5,1),(6,1),(0,1),(1,1),(2,2)]):
                c.execute("""INSERT INTO performance_checks(service,at,status,disconnected,timeouts,created)
                             VALUES(3,?,1,0,?,?)""",(a+10*i,n,created))
            for x in (10,30):
                c.execute("INSERT INTO byparr_intervals(service,start,at,amount) VALUES(3,?,?,1)",(a+x-10,a+x))
            for i,success in enumerate((1,0,None)):
                c.execute("INSERT INTO prowlarr_queries VALUES(4,?,?,1,'Unknown',NULL,'RSS',?,8,'Other')",
                          (i,a+i,success))
            for i,n in enumerate((100,200,10,30)):
                c.execute("INSERT INTO samples VALUES(6,?,1,2,3)",(a+i*15,))
                c.execute("INSERT INTO transfer_counters VALUES(6,?,?,?)",(a+i*15,n,n))
        side,m = self.read()
        self.assertEqual(side["current"]["resets"],3)
        self.assertTrue(side["unequalCoverage"])
        self.assertEqual(m["RSS starts"]["delta"],2)
        self.assertIsNone(m["RSS starts"]["percent"])
        self.assertEqual(m["RSS overlap"]["current"],2)
        self.assertEqual(m["Median RSS duration"]["current"],180)
        self.assertEqual(m["Trickplay time"]["current"],2)
        self.assertAlmostEqual(m["Downloaded"]["current"],120/1e9)
        self.assertEqual(m["Byparr timeout rate"]["current"],12)
        self.assertEqual(m["Prowlarr queries"]["current"],3)
        self.assertEqual(m["Prowlarr unknown outcomes"]["current"],1)
        self.assertEqual(m["Prowlarr failure rate (known outcomes)"]["current"],50)
        self.assertIsNone(main.service_performance(a,a+600)["rows"][0]["taskFailures"])

    def test_mirrored_windows_and_counter_boundaries(self):
        a = self.base
        with store.db() as c:
            for x in (a-86400,a):
                for i in range(10):
                    self.minute(c,6,x+60*i,0)
                    c.execute("INSERT INTO samples VALUES(6,?,2,2,1)",(x+60*i,))
                    c.execute("INSERT INTO transfer_counters VALUES(6,?,?,?)",(x+60*i,100*i,100*i))
            c.execute("""INSERT INTO notification_windows(created,starts,ends,days,services,once_start,once_end)
                         VALUES(?,'00:03','00:05','[]','[6]',?,?)""",(a-60,a+180,a+300))
            c.execute("""INSERT INTO notification_windows(created,starts,ends,days,services,removed)
                         VALUES(?,'23:59','00:04','[5]','[6]',?)""",(a-3600,a+200))
        full,measure = self.read(6)
        pair,cut = self.read(6,True)
        for key in ("current","baseline"):
            self.assertEqual(full[key]["excludedSeconds"],0)
            self.assertEqual(pair[key]["excludedSeconds"],300)
            self.assertEqual(pair[key]["excludedSamples"],5)
            self.assertEqual(pair[key]["coverage"],100)
            self.assertAlmostEqual(cut["Downloaded"][key],400/1e9)
        self.assertEqual(self.read(1,True)[0]["current"]["excludedSeconds"],0)
        self.assertEqual(self.read(6)[1],measure)

    def test_configuration_whitelist_previous_and_pruning(self):
        with store.db() as c:
            c.execute("UPDATE services SET name='PRIVATE_RENAME',enabled=0 WHERE id=2")
            store.put(c,"show_titles","1")
            collector.save_panels(c,["rss","speeds"])
            c.execute("""INSERT INTO destinations(name,kind,config,rules) VALUES('PRIVATE_DEST','Webhook',?,?)""",
                      (store.crypto().encrypt(b"PRIVATE_CONFIG"),json.dumps(dict(services=[2],quietStart="23:00",quietEnd="07:00"))))
        self.now += 2
        with store.db() as c:
            c.execute("UPDATE destinations SET alerts=0,daily=1")
            c.execute("DELETE FROM services WHERE id=2")
        report = main.configuration(self.base,self.now)  # exclusive end
        self.assertFalse(any(r["current"] is None for r in report["rows"]))
        self.now += 1
        report = main.configuration(self.base,self.now)
        self.assertNotIn("private",json.dumps(report).lower())
        rows = [r for r in report["rows"] if r["area"]=="Notifications"]
        self.assertTrue(rows[0]["previous"]["alerts"])
        self.assertTrue(rows[0]["current"]["daily"])
        self.assertEqual(rows[0]["current"]["quietStart"],"23:00")
        self.assertTrue(any(r["area"]=="Service" and not r["current"] for r in report["rows"]))
        with store.db() as c:
            history.prune(c,self.now+366*86400)
            self.assertEqual(c.execute("SELECT count(*) FROM config_changes").fetchone()[0],0)

    def test_annotations_encryption_stale_sessions_retention_and_scope(self):
        a = self.base
        marker = dict(title="PRIVATE_TITLE",note="PRIVATE_NOTE",start=a,services=[1])
        ident = main.save_annotation(history.Annotation(**marker))["id"]
        main.save_annotation(history.Annotation(**dict(marker,start=a-300,end=a+5,services=[2])))
        main.save_annotation(history.Annotation(**dict(marker,services=[])))
        self.assertEqual(len(main.list_annotations(a,a+1,1)["rows"]),2)
        self.assertEqual(len(main.list_annotations(a+5,a+10)["rows"]),0)
        with store.db() as c:
            self.assertEqual(history.report(c,a,a+60,[1])["count"],1)
            self.assertEqual(history.report(c,a,a+60,[3])["count"],0)
            self.assertEqual(history.report(c,a,a+60,[])["count"],3)
            for fmt in ("Compact","Standard","Detailed"):
                report = collector.report(c,a+60)(fmt,rules.Rules(services=[2]))
                self.assertNotIn("PRIVATE",report)
                self.assertIn("annotation",report.lower())
            history.prune(c,a+500*86400)
        admin._verify()
        file = store.ROOT/"backups"/store.backup()
        for field in ("title","note"):
            self.assertNotIn(marker[field].encode(),file.read_bytes())
        update = history.Annotation(id=ident,revision=1,**dict(marker,note="Changed"))
        main.save_annotation(update)
        for op in (lambda: main.save_annotation(update),lambda: main.delete_annotation(ident,1)):
            with self.assertRaises(HTTPException) as error:
                op()
            self.assertEqual(error.exception.status_code,409)
        main.delete_annotation(ident,2)
        self.assertEqual(len(main.list_annotations()["rows"]),2)

    def test_window_link_and_annotation_transaction(self):
        with store.db() as c:
            c.execute("INSERT INTO incidents VALUES(1,1,'Queue warning',?,NULL)",(self.now,))
            occurrence = c.execute("SELECT occurrence FROM incident_keys").fetchone()[0]
        request = alert_actions.Window(occurrence=occurrence,services=[1],start="23:00",end="03:00",
            days=[6],annotation={"title":"  "})
        with self.assertRaises(HTTPException):
            main.create_window(1,request)
        self.assertEqual(main.view()["maintenance"],[])
        request.annotation.title = "Maintenance"
        main.create_window(1,request)
        w, = main.view()["maintenance"]
        entry, = main.list_annotations(window=w["id"])["rows"]
        self.assertEqual((entry["start"],entry["end"],entry["id"]),(w["nextStart"],w["nextEnd"],w["annotation"]))
        main.delete_annotation(entry["id"],1)
        self.assertEqual(main.view()["maintenance"][0]["id"],w["id"])
        main.end_window(w["id"])
