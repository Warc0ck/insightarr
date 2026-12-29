"""Cross-service report, safe filtering and overlap tests with a temporary store."""
import asyncio
import datetime as dt
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException

from app import collector, jellyfin, main, sources, store, trickplay


class TrickplayReport(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(store, "ROOT", root))
        self.enterContext(patch.object(store, "DB", root / "test.db"))
        self.t = 1800000000
        self.enterContext(patch.object(main, "now", return_value=self.t+300))
        self.enterContext(patch.object(collector, "now", return_value=self.t+300))
        self.enterContext(patch.dict("os.environ", {"TZ":"UTC"}))
        store.init()
        with store.db() as c:
            for n, kind in enumerate(("Jellyfin","Sonarr","Radarr","Jellyfin")):
                c.execute("INSERT INTO services(kind,name,enabled,revision) VALUES(?,?,1,'a')",
                          (kind, "Lab "+str(n)))

    def test_intervals_counts_join_boundaries_and_same_second_import(self):
        t = self.t
        path = "/PRIVATE_TITLE/PRIVATE_VIDEO"
        job = jellyfin.measured(json.dumps(dict(version=1, start=t+30.1, end=t+159.1,
            trigger="Library scan", scanStart=t+5, videos=[
                dict(status="processed", path=path, bytes=1230000000, decode="Hardware", encode="Software"),
                dict(status="skipped", bytes=8000000000)])))
        with store.db() as c:
            c.executemany("INSERT INTO runs VALUES(?,?,?,?,'Observed')", [
                (sid,task,t+a,t+b) for sid,task,a,b in [
                    (1,"RefreshLibrary",5,64),(1,"RefreshTrickplayImages",180,210),
                    (2,"RssSync",15,61),(3,"RssSync",21,76),(2,"RssSync",110,126),
                    (2,"Backup",130,166),(3,"Backup",135,155),(2,"ImportListSync",0,200)]])
            c.execute("INSERT INTO import_runs VALUES(2,'DownloadedEpisodesScan',?,?)",(t+35,t+50))
            c.execute("INSERT INTO jelly_play(service,task,start,end) VALUES(1,'PlaybackGap',?,?)",(t+12,t+60))
            c.execute("INSERT INTO gaps VALUES(1,?,?)",(t+12,t+60))
            c.execute("INSERT INTO gaps VALUES(2,?,?)",(t+12,t+60))
            def service(sid):
                return c.execute("SELECT * FROM services WHERE id=?",(sid,)).fetchone()
            collector.persist(c, service(1), {"_jobs":[job], "_play":[]})
            history = [dict(id=i, date=dt.datetime.fromtimestamp(t+at, dt.timezone.utc).isoformat(),
                            eventType=action, data={"importedPath":value}, sourceTitle="PRIVATE_TITLE")
                       for i,(at,action,value) in enumerate([
                           (159.1,"movieFileImported",path), (45,"downloadFolderImported",None),
                           (30.5,"EpisodeFileImported",path), (30.05,"downloadFolderImported",path)])]
            collector.persist(c, service(2), sources.history_rows(dict(records=history, totalRecords=4)))
            before = list(c.iterdump())
        clock = lambda offset: dt.datetime.fromtimestamp(t+offset, dt.timezone.utc).strftime("%H:%M")
        windows = f"{clock(60)}-{clock(120)},{clock(60)}-{clock(120)}"
        result = main.preview_activity(1, 24, windows)
        timeline = main.activity_timeline(1, "", t+250, windows)
        self.assertEqual(result["gaps"], 2)
        self.assertEqual(timeline["gaps"], 2)
        rows = {r["task"]:r for r in result["runs"]}
        self.assertEqual(rows["RefreshTrickplayImages"]["trigger"], "Unknown")
        self.assertIsNone(rows["RefreshTrickplayImages"]["processed"])
        work = rows["Trickplay"]
        self.assertEqual(work["scanEnd"], t+64)
        self.assertEqual(work["overlap"], dict(rss=61.9, imports=15, planned=60, observed=29.1))
        self.assertEqual([r["relation"] for r in work["importMatches"]], ["Exact path","Time only"])
        self.assertEqual([(r["service"], r["remote"]) for r in work["importMatches"]], [(2, "2"), (2, "1")])
        self.assertNotIn("remote", work)
        self.assertEqual(rows["PlaybackGap"]["importMatches"], [])
        self.assertEqual(len(result["imports"]),4)
        ids = [row["id"] for row in timeline["runs"]]
        self.assertEqual(len(ids),len(set(ids)))
        self.assertTrue(all(r["id"] in ids for r in result["runs"]))
        self.assertFalse(main.preview_activity(4)["runs"])
        self.assertFalse(main.activity_timeline(1,"4")["runs"])
        for sensitive in ("PRIVATE_", job["match"], "fingerprint"):
            self.assertNotIn(sensitive, json.dumps([result,timeline]))
        with store.db() as c:
            self.assertEqual(before, list(c.iterdump()))

    def test_duration_union_clips_both_edges(self):
        spans = trickplay.Duration([(5,13),(3,7),(15,17),(5,7),(2,2),(17,18)])
        for a in range(20):
            for b in range(a,20):
                expected = sum(3 <= i < 13 or 15 <= i < 18 for i in range(a,b))
                self.assertEqual(spans.within(a,b),expected)

    def test_validation(self):
        for sid,hours,windows in [(1,3,""),(2,1,""),(1,1,"12:00-12:00"),(1,24,"x"*129),(-1,1,"")]:
            with self.assertRaises(HTTPException):
                main.preview_activity(sid,hours,windows)
        for kwargs in ({"until":float("nan")},{"windows":"25:00-01:00"},{"services":"-3"}):
            with self.assertRaises(HTTPException):
                main.activity_timeline(**kwargs)

    def test_rss_and_import_share_command_check(self):
        async def run():
            async def check(feature, route, parse):
                if feature=="tasks":
                    return [dict(key="RssSync",end=self.t,interval=15)]
                return None
            report = sources.caps.Report("Radarr","7.0.0")
            report.record("tasks")
            def iso(t):
                return dt.datetime.fromtimestamp(t,dt.timezone.utc).isoformat()
            read = AsyncMock(return_value=[
                dict(name="RssSync",status="completed",ended=iso(self.t)),
                dict(name="ManualImport",status="completed",started=iso(self.t-20),ended=iso(self.t)),
                dict(name="DownloadedMoviesScan",status="failed",started=iso(self.t-50),ended=iso(self.t))])
            with patch.object(sources,"now",return_value=self.t):
                data = await sources.arr(check,report,read,{})
            read.assert_awaited_once_with("command")
            self.assertEqual(data["rssSuccess"],self.t)
            self.assertEqual(data["_importRuns"],[("ManualImport",self.t-20,self.t)])
        asyncio.run(run())
