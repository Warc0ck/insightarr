"""Private, synthetic per-video evidence and Jellyfin inventory regressions."""
import asyncio
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from app import collector, jellyfin, main, sources, store, videos

MOVIES, SHOWS, EMPTY = "a"*32, "b"*32, "c"*32
EAST, WEST = "d"*32, "e"*32


def media(index, kind="Movie", host=EAST):
    token = f"{index:032x}"
    return dict(Id=token, ServerId=host, Type=kind, Name="PRIVATE_NAME",
                SeriesName="PRIVATE_SERIES", ProductionYear=2020, Path=f"/PRIVATE_PATH/{index}",
                IndexNumber=index, ParentIndexNumber=2,
                MediaSources=[dict(Size=123456,
                    MediaStreams=[dict(Type="Video", Width=3840, Height=2160, VideoRange="HDR")])],
                Trickplay={token: {"320":{"Width":320}, "640":{"Width":640}}})


class Inventory(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(store, "ROOT", root))
        self.enterContext(patch.object(store, "DB", root / "synthetic.db"))
        self.enterContext(patch.object(videos, "_aliases", {}))
        self.stamp = 1800000000
        for mod in (collector, main, store):
            self.enterContext(patch.object(mod, "now", side_effect=lambda: self.stamp))
        store.init()
        with store.db() as c:
            for n in (1, 2):
                c.execute("""INSERT INTO services(id,kind,name,revision,enabled,url,token)
                    VALUES(?,'Jellyfin',?,'r1',1,?,?)""",
                    (n, f"Lab {n}", f"https://lab{n}.invalid", store.crypto().encrypt(b"test-only")))
        self.host = EAST
        self.folders = {MOVIES: [media(i) for i in range(1,5)],
                        SHOWS: [media(5, "Episode")], EMPTY: []}
        self.folders[MOVIES][-1]["Trickplay"] = {}
        self.requests = []

    def service(self, sid=1):
        with store.db() as c:
            return c.execute("SELECT * FROM services WHERE id=?", (sid,)).fetchone()

    async def read(self, path):
        url = urlsplit(path)
        q = parse_qs(url.query)
        self.requests.append((url.path, q))
        if url.path == "System/Info":
            return {"Id":self.host}
        if url.path == "Library/MediaFolders":
            return dict(TotalRecordCount=len(self.folders),
                        Items=[dict(Id=n, Name="PRIVATE_FOLDER", ServerId=self.host,
                                    CollectionType="tvshows" if n == SHOWS else "movies") for n in self.folders])
        self.assertEqual(url.path, "Items")
        self.assertEqual(q["EnableImages"], ["false"])
        self.assertEqual(q["EnableUserData"], ["false"])
        if "Ids" in q:
            tokens = q["Ids"][0].split(",")
            items = [r for group in self.folders.values() for r in group if r["Id"] in tokens]
            return dict(Items=items, TotalRecordCount=len(items))
        self.assertIn("Trickplay", q["Fields"][0])
        items = self.folders[q["ParentId"][0]]
        start, limit = int(q["StartIndex"][0]), int(q["Limit"][0])
        return dict(Items=items[start:start+limit], TotalRecordCount=len(items), StartIndex=start)

    def sync(self, sid=1, read=None):
        data = asyncio.run(videos.inventory(read or self.read, {"Id": self.host}, sid))
        service = self.service(sid)
        with store.db() as c:
            videos.save_inventory(c, service, data, self.stamp)
        return self.report(sid)

    def report(self, sid=1):
        return main.preview_activity(sid)["videos"]

    def log(self, *records, sid=1, failure=None):
        data = dict(_videoServer=videos.server({"Id":self.host}), _play=[],
                    _videoJobs=[videos.measurement(dict(version=2, **r)) for r in records])
        service = self.service(sid)
        with store.db() as c:
            collector.persist(c, service, data, failure)
        self.assertNotIn("_videoJobs", data)
        self.assertNotIn("_videoServer", data)

    def test_inventory_dedup_empty_missing_percent_and_two_servers(self):
        data = self.sync()
        self.assertEqual(data["history"], [])
        self.assertEqual(data["status"], "Complete")
        movie, episode, empty, total = data["coverage"]
        self.assertEqual((movie["total"], movie["available"], movie["missing"], movie["percent"]),
                         (4,3,1,75))
        self.assertEqual(total["total"], 4)
        self.assertEqual(episode["percent"], 100)
        self.assertIsNone(empty["percent"])
        page = main.video_list(1, movie["library"], "Movie")
        self.assertEqual(page["total"], 1)
        self.assertEqual(page["items"][0]["preview"], "Missing")
        self.assertEqual(len(main.video_list(1, movie["library"], "Movie", 0, True)["items"]), 4)
        self.assertEqual(self.report(2)["coverage"], [])
        self.host = WEST
        self.folders = {MOVIES: [media(1, host=WEST)]}
        other = self.sync(2)
        self.assertEqual(other["coverage"][0]["total"], 1)
        self.assertEqual(self.report()["coverage"], data["coverage"])
        with self.assertRaises(main.HTTPException):
            main.video_list(2, movie["library"], "Movie")

    def test_collection_grouping_is_disabled_for_each_page_and_live_selection(self):
        async def grouped(path):
            url = urlsplit(path)
            if url.path == "Items" and parse_qs(url.query).get("CollapseBoxSetItems") != ["false"]:
                return dict(Items=[dict(Id="9"*32, Type="BoxSet", IsFolder=True)],
                            TotalRecordCount=1, StartIndex=0)
            return await self.read(path)

        self.folders = {MOVIES: self.folders[MOVIES]}
        with patch.object(videos, "PAGE", 2):
            data = self.sync(read=grouped)
        self.assertEqual(data["status"], "Complete")
        movie, = data["coverage"]
        self.assertEqual((movie["total"], movie["available"], movie["missing"], movie["percent"]), (4,3,1,75))
        items = [row["item"] for row in main.video_list(1, movie["library"], "Movie", 0, True)["items"]]
        self.assertEqual(set(asyncio.run(videos.titles(grouped, 1, items, "synthetic"))), set(items))
        self.folders[MOVIES].append(dict(Id="9"*32, Type="BoxSet", IsFolder=True))
        result = self.sync()
        self.assertEqual(result["status"], "Partial")
        self.assertIsNone(result["coverage"][0]["percent"])

    def test_virtual_counts_are_separate_and_unique_across_libraries(self):
        def placeholder(n, kind="Movie"):
            return dict(Id=f"{n:032x}", ServerId=EAST, Type=kind, LocationType="Virtual",
                        Name="PRIVATE_PLACEHOLDER", MediaSources=[{}], Trickplay={})

        # A page of placeholders must advance the cursor to the real videos.
        first = placeholder(10)
        second = placeholder(11)
        del second["Trickplay"], second["LocationType"]
        second["IsVirtualItem"] = True
        self.folders[MOVIES][:0] = [first, second]
        self.folders[SHOWS].append(placeholder(12, "Episode"))
        self.folders[EMPTY] = [first, placeholder(13)]
        with patch.object(videos, "PAGE", 2):
            report = self.sync()
        self.assertEqual(report["status"], "Complete")
        movie, episode, virtual_only, total = report["coverage"]
        keys = ("total", "available", "missing", "unknown", "skippedVirtual", "percent")
        self.assertEqual(tuple(movie[k] for k in keys), (4, 3, 1, 0, 2, 75))
        self.assertEqual(tuple(episode[k] for k in keys), (1, 1, 0, 0, 1, 100))
        self.assertEqual(tuple(virtual_only[k] for k in keys), (0, 0, 0, 0, 2, None))
        self.assertEqual(total["library"], "All libraries")
        self.assertEqual(tuple(total[k] for k in keys), (4, 3, 1, 0, 3, 75))
        for group in report["coverage"]:
            for all_items, key in ((False, "missing"), (True, "total")):
                page = main.video_list(1, group["library"], group["kind"], 0, all_items)
                self.assertEqual((page["total"], len(page["items"])), (group[key], group[key]))
        self.assertNotIn("PRIVATE_", json.dumps(report))
        self.folders[EMPTY] = []
        self.folders[MOVIES] = [media(1)]
        self.folders[SHOWS] = [media(5, "Episode")]
        self.stamp += 1
        self.assertTrue(all(g["skippedVirtual"] == 0 for g in self.sync()["coverage"]))

    def test_virtual_item_cannot_supply_a_live_title_even_before_the_next_scan(self):
        self.folders = {SHOWS: [media(1, "Episode"), media(2, "Episode")]}
        library = self.sync()["coverage"][0]["library"]
        rows = main.video_list(1, library, "Episode", 0, True)["items"]
        ids = {row["episode"]: row["item"] for row in rows}

        def names():
            return asyncio.run(videos.titles(self.read, 1, list(ids.values()), "synthetic"))

        self.assertEqual(set(names()), set(ids.values()))
        self.folders[SHOWS][0] = dict(Id=media(1)["Id"], ServerId=EAST, Type="Episode",
                                      LocationType="Virtual", Name="PRIVATE_PLACEHOLDER")
        self.assertEqual(names(), {ids[2]: "PRIVATE_SERIES · PRIVATE_NAME"})
        self.stamp += 1
        group, = self.sync()["coverage"]
        self.assertEqual((group["skippedVirtual"], group["total"], group["percent"]), (1, 1, 100))
        self.requests.clear()
        self.assertEqual(names(), {ids[2]: "PRIVATE_SERIES · PRIVATE_NAME"})
        self.assertEqual([q["Ids"] for _, q in self.requests if "Ids" in q], [[media(2)["Id"]]])
        self.requests.clear()
        self.assertFalse(asyncio.run(videos.titles(self.read, 1, [ids[1]], "synthetic")))
        self.assertFalse(self.requests)

    def test_unknown_partial_denied_and_stale(self):
        del self.folders[MOVIES][0]["Trickplay"]
        self.folders[MOVIES][1]["Trickplay"] = None
        self.folders[MOVIES][2]["Trickplay"] = {MOVIES:{}}
        self.folders[MOVIES][3]["Trickplay"] = {"junk":"PRIVATE_SHAPE"}
        movie = self.sync()["coverage"][0]
        self.assertEqual((movie["unknown"], movie["missing"], movie["partial"]), (3,1,True))
        self.assertIsNone(movie["percent"])
        async def truncated(path):
            result = await self.read(path)
            if MOVIES in path:
                result["Items"] = [media(1)]
            return result
        data = self.sync(read=truncated)
        self.assertEqual(data["status"], "Partial")
        self.assertIsNone(data["coverage"][0]["percent"])
        with patch.object(sources, "fetch", side_effect=sources.Invalid("Authentication failed")):
            asyncio.run(videos.scan(self.service()))
        denied = self.report()
        self.assertEqual(denied["status"], "Permission denied")
        self.assertTrue(all(g["percent"] is None for g in denied["coverage"]))
        self.sync()
        self.stamp += videos.FRESH+1
        self.assertEqual(self.report()["status"], "Stale")
        self.assertTrue(all(g["percent"] is None for g in self.report()["coverage"]))

    def test_distinct_jobs_overlaps_availability_stale_progress_recovery(self):
        t = self.stamp
        self.sync()
        with store.db() as c:
            c.execute("INSERT INTO runs VALUES(1,'RefreshLibrary',?,?,'Completed')", (t-100, t-40))
            c.execute("INSERT INTO import_runs VALUES(2,'ManualImport',?,?)", (t-60, t-59))
        movie = dict(jobId="one", status="Completed", itemId=media(1)["Id"], start=t-70, end=t-5,
                     decode="Hardware", encode="Software", available=t-80)
        episode = dict(jobId="two", status="Failed", itemId=media(5)["Id"], start=t-25, end=t)
        regen = dict(jobId="regen", status="Processing", itemId=media(2)["Id"], start=t-10, observed=t, progress=41)
        other = dict(jobId="other", status="Processing", itemId=media(5)["Id"], start=t-1, observed=t)
        skip = dict(jobId="skip", status="Skipped", itemId=media(3)["Id"], observed=t)
        for _ in range(2):
            self.log(movie,episode,regen,other,skip)
        report = self.report()
        self.assertEqual(len(report["history"]), 5)
        group = report["coverage"][0]
        self.assertEqual((group["percent"], group["missing"], group["processing"]), (75,1,1))
        rows = {r["start"]: r for r in report["history"]}
        finished = rows[t-70]
        self.assertEqual((finished["decode"], finished["encode"], finished["duration"]),
                         ("Hardware","Software",65))
        self.assertEqual((finished["width"],finished["height"],finished["bytes"],finished["hdr"]),
                         (3840,2160,123456,"HDR"))
        overlaps = {r["task"]: r["seconds"] for r in finished["overlaps"]}
        self.assertEqual((overlaps["RefreshLibrary"],overlaps["ManualImport"]), (30,1))
        found = main.video_list(1, group["library"], "Movie", 0, True)["items"]
        self.assertEqual(next(r["available"] for r in found if r["item"] == finished["item"]), t-80)
        self.assertEqual((rows[t-25]["season"],rows[t-25]["episode"],rows[t-25]["result"]), (2,5,"Failed"))
        self.assertEqual(rows[t-10]["progress"], 41)
        self.assertIsNone(rows[t-1]["progress"])
        self.assertIsNone(rows[None]["duration"])
        self.stamp += 5
        self.log(failure="Offline")
        active = lambda: [r for r in self.report()["history"] if r["result"] == "Processing"]
        self.assertTrue(all(r["stale"] for r in active()))
        self.stamp += 5
        self.log(redo := dict(regen, observed=self.stamp, progress=61))
        self.assertEqual([(r["progress"], r["stale"]) for r in active()], [(61,False),(None,True)])
        self.stamp += 10
        self.log(dict(redo, end=self.stamp, observed=self.stamp, status="Completed"), regen)
        self.assertEqual(len(active()), 1)
        self.assertEqual(len(self.report()["history"]), 5)
        self.stamp += 100
        self.assertTrue(active()[0]["stale"])

    def test_live_labels_only_for_matching_instance_request_and_item(self):
        self.sync()
        t = self.stamp
        self.log(*[dict(jobId=str(n), itemId=media(n)["Id"], status="Completed", start=t-10, end=t)
                    for n in (1,2,5)])
        ids = [row["item"] for row in self.report()["history"]]
        self.assertNotIn(None, ids)
        def request(sid=1):
            return asyncio.run(videos.titles(self.read, sid, ids[:2], "synthetic"))
        self.assertEqual(request(), {ids[0]:"PRIVATE_SERIES · PRIVATE_NAME",ids[1]:"PRIVATE_NAME"})
        latest = [q["Ids"][0] for _,q in self.requests if "Ids" in q]
        self.assertEqual(set(latest[0].split(",")), {media(2)["Id"],media(5)["Id"]})
        self.assertFalse(request(2))
        self.folders[SHOWS].append(media(5, "Episode"))
        self.assertEqual(request(), {ids[1]:"PRIVATE_NAME"})
        self.host = WEST
        self.assertFalse(request())
        self.sync()
        self.assertEqual(self.service()["error"], "Service identity changed")
        self.assertNotIn(1, videos._aliases)
        self.assertEqual(self.report()["status"], "Identity changed")
        self.assertTrue(all(row["item"] is None for row in self.report()["history"]))
        with store.db() as c:
            raw = "\n".join(c.iterdump())
            dashboard = json.dumps([collector.view(c),self.report()])
            for private in ("PRIVATE_", EAST, WEST, MOVIES, media(5)["Id"]):
                self.assertNotIn(private, raw)
                self.assertNotIn(private, dashboard)
            for column in ("ref","match"):
                secret = c.execute("SELECT "+column+" FROM jelly_items LIMIT 1").fetchone()[0]
                self.assertNotIn(secret, dashboard)

    def test_inventory_pages_are_bounded_and_restart_requires_live_validation(self):
        self.folders = {MOVIES: [media(i) for i in range(1,3203)]}
        with patch.object(jellyfin, "join_key", wraps=jellyfin.join_key) as reads:
            report = self.sync()
            self.assertEqual(reads.call_count, 1)
        self.assertEqual(len([q for path,q in self.requests if path=="Items"]), 4)
        movie, = report["coverage"]
        self.assertEqual((movie["total"], movie["percent"]), (3202,100))
        self.assertNotIn("items", report)
        last = main.video_list(1,movie["library"],"Movie",3200,True)
        self.assertEqual(len(last["items"]),2)
        self.assertEqual(last["total"],3202)
        def labels():
            return asyncio.run(videos.titles(self.read,1,[last["items"][0]["item"]],"synthetic"))
        self.assertTrue(labels())
        store.init()
        videos._aliases.clear()
        self.assertFalse(labels())
        self.sync()
        self.assertTrue(labels())
        self.assertEqual(last,main.video_list(1,movie["library"],"Movie",3200,True))
        with patch.object(videos, "PAGES", 1):
            partial = self.sync()
        self.assertEqual(partial["status"],"Partial")
        self.assertIsNone(partial["coverage"][0]["percent"])
        self.assertFalse(labels())

    def test_server_clamps_pages_and_item_limit_is_independent(self):
        self.folders = {MOVIES: [media(i) for i in range(1, 23)]}

        async def clamped(path):
            result = await self.read(path)
            if MOVIES in path:
                result["Items"] = result["Items"][:5]
            return result

        movie, = self.sync(read=clamped)["coverage"]
        self.assertEqual((movie["total"], movie["percent"]), (22, 100))
        self.assertEqual([int(q["StartIndex"][0]) for path, q in self.requests if path=="Items"],
                         [0, 5, 10, 15, 20])
        with patch.object(videos, "ITEMS", 12):
            data = self.sync(read=clamped)
            self.assertEqual(data["status"], "Partial")
            self.assertEqual(data["coverage"][0]["total"], 12)
            self.assertIsNone(data["coverage"][0]["percent"])

    def test_bad_pages_consume_budget_and_repeated_pages_cannot_loop(self):
        async def bad_index(path):
            result = await self.read(path)
            if MOVIES in path:
                result["StartIndex"] = 1
            return result
        with patch.object(videos, "ITEMS", 4):
            self.assertEqual(self.sync(read=bad_index)["status"], "Partial")
        self.assertEqual(len([q for path, q in self.requests if path=="Items"]), 1)

        self.requests.clear()
        self.folders = {MOVIES: [media(i) for i in range(1, 21)]}
        async def repeat(path):
            result = await self.read(path)
            if MOVIES in path:
                result["Items"] = self.folders[MOVIES][:2]
            return result
        result = self.sync(read=repeat)
        self.assertEqual(result["status"], "Partial")
        self.assertIsNone(result["coverage"][0]["percent"])
        self.assertEqual(len([q for path, q in self.requests if path=="Items"]), 2)

    def test_duplicate_identity_reused_job_and_unverified_joins(self):
        movie = media(1)
        self.folders[MOVIES].append(dict(movie, Path="/PRIVATE_OTHER"))
        self.assertEqual(self.sync()["status"], "Partial")
        t = self.stamp
        first = dict(jobId="one", status="Completed", itemId=movie["Id"], start=t-30, end=t-20)
        self.log(first,
                 dict(first, jobId="other", itemId=None, path=media(2)["Path"]),
                 dict(first, jobId="wrong-type", itemId=media(2)["Id"], kind="Episode"),
                 dict(first, jobId="wrong-path", itemId=media(2)["Id"], path=movie["Path"]),
                 dict(first, jobId="reuse", itemId=media(2)["Id"]),
                 dict(first, jobId="reuse", itemId=media(3)["Id"]))
        rows = self.report()["history"]
        self.assertEqual(len(rows),5)
        self.assertTrue(all(r["item"] is None for r in rows))
        self.folders[MOVIES].pop()
        self.sync()
        self.log(first, dict(first, jobId="reuse", itemId=media(2)["Id"]))
        self.assertEqual(sum(r["item"] is not None for r in self.report()["history"]),1)
        self.host = WEST
        self.folders = {MOVIES:[media(1,host=WEST)]}
        self.sync(2)
        self.log(first, sid=2)
        self.assertNotEqual(self.report()["history"][-1]["item"], self.report(2)["history"][0]["item"])
        with store.db() as c:
            refs = c.execute("SELECT DISTINCT ref FROM jelly_video_jobs WHERE ref IS NOT NULL").fetchall()
            self.assertGreaterEqual(len(refs),3)
            c.execute("DELETE FROM services WHERE id=2")
            self.assertFalse(c.execute("SELECT * FROM jelly_items WHERE service=2").fetchall())
            self.assertFalse(c.execute("SELECT * FROM jelly_video_jobs WHERE service=2").fetchall())
            videos.prune(c, self.stamp + jellyfin.RETENTION + 1)
            self.assertFalse(c.execute("SELECT * FROM jelly_video_jobs").fetchall())
            self.assertFalse(c.execute("PRAGMA foreign_key_check").fetchall())

    def test_native_manager_events_and_untrusted_fields(self):
        def line(clock, message):
            return (f"[2026-03-01 11:01:{clock:02d}.450 +02:00] [INF] [18] "
                    f"Jellyfin.Server.Implementations.Trickplay.TrickplayManager: {message}")
        item = media(1)
        start = f'Creating trickplay files at 320 width, for "{item["Path"]}" [ID: {item["Id"]}]'
        finish = f'Finished creation of trickplay files for "{item["Path"]}"'
        lines = [line(0,start),line(1,finish),line(2,start),
                 line(4,f'Error creating trickplay images for "{item["Path"]}"'),
                 line(5,f'Found existing trickplay files for {item["Id"]}.'),line(6,start)]
        events = []
        self.assertEqual(len(list(jellyfin.native(lines,events))),2)
        self.assertEqual([r["result"] for r in events],
                         ["Processing","Completed","Processing","Failed","Skipped","Processing"])
        self.assertNotIn(item["Id"], json.dumps(events))
        self.assertNotIn("PRIVATE_", json.dumps(events))
        sample = dict(version=2, jobId="PRIVATE_JOB", kind="PRIVATE_KIND", status="Processing",
                      start=1, observed=2, progress=float("nan"), decode="PRIVATE_MODE",
                      taskProgress=87, title="PRIVATE_TITLE", path="PRIVATE_RELATIVE")
        cleaned = videos.measurement(sample)
        self.assertNotIn("PRIVATE_", json.dumps(cleaned))
        self.assertIsNone(cleaned["progress"])
        for bad in [dict(observed=True),dict(start=3),dict(start=float("nan")),dict(end=2),
                    dict(status="PRIVATE_STATUS"),dict(available=3),dict(jobId="")]:
            with self.assertRaises(ValueError):
                videos.measurement({**sample,**bad})

    def test_late_inventory_and_rollback_preserve_history(self):
        old = self.service()
        batch = asyncio.run(videos.inventory(self.read, {"Id":self.host},1))
        with store.db() as c:
            c.execute("UPDATE services SET revision='r2' WHERE id=1")
            videos.save_inventory(c,old,batch,self.stamp)
            self.assertEqual(c.execute("SELECT count(*) FROM jelly_items").fetchone()[0],0)
            for table in ("jelly_members","jelly_items","jelly_video_jobs","jelly_libraries","jelly_inventory"):
                c.execute(f"DROP TABLE {table}")
            c.execute("INSERT INTO jelly_jobs(service,start,end,source,fingerprint,result,trigger,decode,encode) "
                      "VALUES(1,?,?, 'Feed','synthetic','Completed','Scheduled','Unknown','Unknown')",
                      (self.stamp-10,self.stamp))
        store.init()
        self.assertEqual(self.report()["history"],[])
        self.sync()
        store.init()
        self.assertEqual(self.report()["history"],[])
        with store.db() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM jelly_jobs").fetchone()[0],1)
            self.assertEqual(c.execute("PRAGMA integrity_check").fetchone()[0], "ok")

    def test_scan_boundaries_and_retired_item_do_not_relabel_history(self):
        began = self.stamp
        async def slow_page(path):
            result = await self.read(path)
            self.stamp += 3
            return result
        data = self.sync(read=slow_page)
        self.assertEqual(data["checked"], began)
        group = data["coverage"][0]
        def movie():
            return main.video_list(1,group["library"],"Movie",0,True)["items"]
        initial = movie()[0]
        self.assertEqual(initial["available"], began+6)
        evidence = dict(jobId="pathless", itemId=media(1)["Id"], start=began-20, end=began-5,
                        available=began-25, status="Completed")
        self.log(evidence)
        job, = self.report()["history"]
        self.assertEqual((job["item"], job["bytes"], job["width"]), (initial["item"],123456,3840))
        self.assertEqual(movie()[0]["available"], began-25)
        self.stamp += 10
        original = self.folders[MOVIES].pop(0)
        removed, = self.sync()["history"]
        self.assertIsNone(removed["item"])
        self.assertEqual((removed["bytes"],removed["width"]), (123456,3840))
        self.stamp += 10
        replacement = dict(original, Path="/PRIVATE_REPLACEMENT",
                           MediaSources=[dict(Size=654321, MediaStreams=[dict(Type="Video",Width=720,Height=480)])])
        self.folders[MOVIES].append(replacement)
        after, = self.sync()["history"]
        self.assertIsNone(after["item"])
        self.assertEqual((after["bytes"],after["width"]), (123456,3840))
        updated = next(r for r in movie() if r["bytes"] == 654321)
        self.assertNotEqual(updated["item"], initial["item"])
        self.assertEqual(updated["available"], self.stamp)
        self.assertFalse(asyncio.run(videos.titles(self.read,1,[initial["item"]],"synthetic")))
        self.log(evidence, dict(evidence, jobId="late"))
        self.assertTrue(all(r["item"] is None for r in self.report()["history"]))
        with store.db() as c:
            previous = c.execute("SELECT * FROM jelly_video_jobs WHERE id=?", (job["id"],)).fetchone()
            self.assertTrue(previous["conflict"])
            self.assertEqual(previous["match"], jellyfin.path_key(original["Path"]))
            self.assertNotIn("PRIVATE_", "\n".join(c.iterdump()))
        self.stamp += 10
        self.log(dict(evidence,jobId="verified",available=self.stamp-10,start=self.stamp-5,end=self.stamp))
        self.assertEqual(self.report()["history"][0]["item"], updated["item"])
