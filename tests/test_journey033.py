"""Private, synthetic download and import observations on isolated stores."""
import asyncio
import datetime as dt
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from app import collector, imports, jellyfin, journey, prowlarr, sources, store

A = "a"*40
B = "b"*40


def iso(stamp):
    return dt.datetime.fromtimestamp(stamp, dt.timezone.utc).isoformat()


class Journey(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(store, "ROOT", root))
        self.enterContext(patch.object(store, "DB", root / "lab.db"))
        self.t = 1800000000
        self.stamp = self.t
        self.enterContext(patch.object(collector, "now", lambda: self.stamp))
        self.enterContext(patch.object(prowlarr, "now", lambda: self.stamp))
        store.init()
        self.c = self.enterContext(store.db())
        for n, kind in enumerate(("Sonarr", "Radarr", "qBittorrent", "Jellyfin", "Prowlarr"), 1):
            self.add(n, kind)

    def add(self, n, kind):
        self.c.execute("""INSERT INTO services(id,kind,name,enabled,revision,url)
                        VALUES(?,?,?,1,'a',?)""", (n, kind, "Source "+str(n), f"https://host{n}.invalid"))

    def service(self, sid):
        return self.c.execute("SELECT * FROM services WHERE id=?", (sid,)).fetchone()

    def poll(self, sid, data, failure=None):
        collector.persist(self.c, self.service(sid), data, failure)

    def manager(self, sid=1, ref=A, state="downloading", progress=.3, count=1, **extra):
        rows = [dict(id=i, ref=ref if i == 1 else f"{i:040x}", status=state,
                     warning=False, progress=progress) for i in range(1, count+1)]
        self.poll(sid, dict(queue=rows, total=count, **extra))

    def client(self, state="downloading", ref=A, progress=.3, speed=0, size=100, sid=3, **other):
        rows = {} if not ref else {ref: dict(progress=progress, status=state, speed=speed,
                                             bytesDone=size, _item=1, **other)}
        self.poll(sid, dict(torrents=rows))

    def warnings(self, sid=1):
        return {k: v for k, v in journey.alerts(self.c, self.service(sid), self.stamp).items() if v}

    def adjust(self, sid=1, **changes):
        return journey.save(self.c, dict(journey.limits(self.c, sid), **changes))

    def incidents(self, code, sid=1):
        return [r[0] for r in self.c.execute(
            "SELECT closed FROM incidents WHERE service=? AND code=? ORDER BY id", (sid, code))]

    def test_scoped_thresholds_optimistic_writes_restart_and_cascade(self):
        initial = journey.limits(self.c, 1)
        self.assertEqual(initial, dict(service=1, version=0, stall=60, unmatched=30,
                         failures=5, backlog=5, importDelay=60, libraryDelay=60))
        result = self.adjust(stall=1)
        self.assertEqual(result["version"], 1)
        self.assertEqual(self.adjust(stall=1), result)
        self.assertEqual(journey.limits(self.c, 2)["stall"], 60)
        self.assertEqual(self.service(1)["revision"], "a")
        with self.assertRaises(ValueError):
            journey.save(self.c, initial)
        for value in (True, 0, 1441):
            with self.assertRaises(ValueError):
                self.adjust(backlog=value)
        with self.assertRaises(LookupError):
            self.adjust(4, stall=3)
        self.c.commit()
        store.init()
        self.assertEqual(journey.limits(self.c, 1), result)
        self.c.execute("DELETE FROM services WHERE id=1")
        self.assertEqual(journey.limits(self.c, 1), initial)
        self.assertFalse(self.c.execute("PRAGMA foreign_key_check").fetchall())

    def test_stalled_download_requires_continuous_complete_client_evidence(self):
        self.adjust(stall=1)
        for sec in range(0, 61, 10):
            self.stamp = self.t+sec
            self.client(state="stalledDL")
            self.manager()
            self.assertEqual(self.warnings(), {"Stalled download": [1]} if sec == 60 else {})
        row = journey.detail(self.c, 1, 1, self.stamp)
        self.assertEqual(row["elapsed"], 60)
        self.assertIn("zero speed", row["evidence"])
        self.assertNotIn(A, json.dumps(row))
        self.stamp += 5
        self.poll(3, {}, "Synthetic outage")
        self.manager()
        self.assertNotIn("Stalled download", journey.alerts(self.c, self.service(1), self.stamp))
        self.assertEqual(self.c.execute("""SELECT count(*) FROM incidents WHERE code='Stalled download'
                                       AND closed IS NULL""").fetchone()[0], 1)
        self.stamp += 70
        self.client(speed=500)
        self.manager()
        self.assertFalse(self.warnings())
        self.assertEqual(journey.detail(self.c, 1, 1, self.stamp)["lastProgress"], self.stamp)
        self.assertIsNotNone(self.c.execute("SELECT closed FROM incidents WHERE code='Stalled download'").fetchone()[0])

    def test_progress_pause_recheck_seeding_and_skipped_samples(self):
        self.adjust(stall=1, importDelay=1)
        for state in ("downloading", "pausedDL", "stoppedDL", "checkingDL", "queuedDL", "uploading"):
            self.stamp += 80
            for n in range(8):
                self.client(state=state, size=100+n if state=="downloading" else 100)
                self.manager()
                self.assertFalse(self.warnings())
                self.stamp += 10
        self.stamp += 120
        self.client()
        self.manager()
        self.assertFalse(self.warnings())

    def test_open_stall_survives_gaps_and_an_ambiguous_match_until_measured_progress(self):
        self.adjust(stall=1)
        for sec in range(0, 61, 10):
            self.stamp = self.t+sec
            self.client(state="stalledDL")
            self.manager()
        self.assertEqual(self.incidents("Stalled download"), [None])
        self.stamp += 10
        self.poll(3, {}, "Synthetic outage")
        self.manager()
        self.stamp += 120
        self.client(state="stalledDL")
        self.manager()
        self.assertEqual(self.incidents("Stalled download"), [None])
        self.assertEqual(self.warnings(), {"Stalled download":[1]})
        self.add(6, "qBittorrent")
        self.stamp += 10
        self.client(state="stalledDL")
        self.client(sid=6)
        self.manager()
        self.assertFalse(self.warnings())
        self.assertEqual(self.incidents("Stalled download"), [None])
        self.stamp += 120
        self.client(state="stalledDL", size=101)
        self.client(sid=6, ref=B)
        self.manager()
        self.assertEqual(self.incidents("Stalled download"), [self.stamp])
        self.assertFalse(self.warnings())

    def test_unmatched_and_pending_survive_a_gap_without_recovery_or_realert(self):
        self.adjust(unmatched=1)
        self.adjust(sid=2, importDelay=1)
        for sec in range(0, 61, 10):
            self.stamp = self.t+sec
            self.client(ref=B)
            self.manager()
            self.manager(2, state="importpending")
        self.stamp += 10
        self.poll(3, {}, "Synthetic outage")
        self.poll(2, {}, "Synthetic outage")
        self.manager()
        self.stamp += 120
        self.client(ref=B)
        self.manager()
        self.manager(2, state="importpending")
        self.assertEqual(self.warnings(), {"Unmatched client":[1]})
        self.assertEqual(self.warnings(2), {"Delayed import":[1]})
        self.stamp += 10
        self.manager(ref="")
        self.manager(2, ref="", state="importpending")
        self.assertEqual(self.incidents("Unmatched client"), [None])
        self.assertEqual(self.incidents("Delayed import", 2), [None])
        self.stamp += 10
        self.client()
        self.manager()
        self.manager(2, state="importing")
        self.assertEqual(self.incidents("Unmatched client"), [self.stamp])
        self.assertEqual(self.incidents("Delayed import", 2), [self.stamp])

    def test_import_during_outage_and_new_attempt_reusing_the_queue_row(self):
        self.adjust(importDelay=1)
        self.manager(state="importpending", events=[dict(id=1, ref=A, at=self.t-5, action="grabbed")])
        self.stamp += 15
        self.poll(1, {}, "Synthetic outage")
        self.stamp += 90
        self.manager(state="importpending", events=[dict(id=2, ref=A, at=self.t+40, action="episodeFileImported")])
        for n in range(5):
            self.stamp += 15
            self.manager(state="importpending")
            self.assertEqual(journey.detail(self.c, 1, 1, self.stamp)["stage"], "Imported")
            self.assertFalse(self.warnings())
        for identifier in (3, 4):
            self.stamp += 15
            self.manager(state="importpending", events=[dict(id=identifier, ref=A,
                          at=self.stamp-5, action="grabbed")])
            self.assertFalse(self.warnings())
            for n in range(4):
                self.stamp += 15
                self.manager(state="importpending")
            self.assertEqual(self.warnings(), {"Delayed import":[1]})
        self.stamp += 15
        self.manager(ref=B, state="importpending")
        self.assertFalse(self.warnings())
        self.assertEqual(len(self.incidents("Delayed import")), 2)
        self.assertNotIn(None, self.incidents("Delayed import"))

    def test_completed_page_limit_does_not_hide_exact_active_matches(self):
        self.add(6, "qBittorrent")
        self.adjust(stall=1, unmatched=1)
        self.adjust(2, stall=1, unmatched=1)
        for key in ("0"*40, "0"*64):
            self.assertIsNone(journey.download_key(key))
        complete = {f"{i:040x}": dict(status="uploading", progress=1, speed=0, _item=i)
                    for i in range(20,120)}
        for sec in range(0, 61, 10):
            self.stamp = self.t+sec
            self.client(state="stalledDL")
            self.poll(6, dict(torrents={**complete, B:dict(status="stalledDL", progress=.4,
                              speed=0, _item=1)}, truncated=True, _downloadingTruncated=False))
            self.manager(count=2)
            self.manager(2, ref=B)
        for sid in (1, 2):
            self.assertEqual(self.warnings(sid), {"Stalled download":[1]})
        self.assertNotIn("_downloadingTruncated", self.service(6)["snapshot"])
        self.assertIn("Absence cannot be confirmed", journey.detail(self.c, 1, 2, self.stamp)["evidence"])

    def test_unmatched_missing_and_ambiguous_clients(self):
        self.adjust(unmatched=1, stall=1)
        for _ in range(7):
            self.client(ref=B)
            self.manager()
            self.stamp += 10
        self.assertEqual(self.warnings(), {"Unmatched client": [1]})
        self.add(6, "qBittorrent")
        for _ in range(7):
            self.client()
            self.client(sid=6)
            self.manager()
            self.assertFalse(self.warnings())
            self.assertEqual(journey.detail(self.c, 1, 1, self.stamp)["stage"], "Ambiguous")
            self.stamp += 10
        self.manager(ref="")
        self.assertFalse(self.warnings())
        self.c.execute("UPDATE services SET enabled=0 WHERE kind='qBittorrent'")
        for _ in range(7):
            self.manager()
            self.assertFalse(self.warnings())
            self.stamp += 10

    def test_large_copy_wait_and_import_completion(self):
        self.adjust(importDelay=1)
        for n in range(7):
            self.stamp = self.t+n*15
            self.manager(state="importing")
            self.assertFalse(self.warnings())
        for n in range(5):
            self.stamp += 15
            self.manager(state="importPending")
            self.assertEqual(self.warnings(), {"Delayed import":[1]} if n==4 else {})
        self.stamp += 15
        self.manager(state="importPending", events=[
            dict(id=19, ref=A, action="downloadFolderImported", at=self.stamp-1)])
        self.assertFalse(self.warnings())

    def test_active_command_prevents_pending_warning(self):
        self.adjust(importDelay=1)
        for n in range(6):
            self.stamp = self.t+n*15
            command = dict(name="DownloadedEpisodesScan", status="started",
                           started=iso(self.t), body=dict(downloadId=A))
            self.manager(state="importPending", _journeyCommands=list(imports.command_link(command, self.stamp)))
            self.assertFalse(self.warnings())
            self.assertEqual(journey.detail(self.c, 1, 1, self.stamp)["stage"], "Importing")

    def test_growth_requires_consecutive_increases_and_a_reduction_to_resolve(self):
        for size in (1, 2, 3, 4, 5, 5, 6, 7, 8, 9):
            self.stamp += 15
            self.manager(count=size)
            self.assertFalse(self.warnings())
        for size in (10, 10, 10):
            self.stamp += 15
            self.manager(count=size)
            self.assertEqual(self.warnings(), {"Growing queue":[1]})
        self.stamp += 15
        self.manager(count=9, truncated=True)
        self.assertNotIn("Growing queue", journey.alerts(self.c, self.service(1), self.stamp))
        self.stamp += 15
        self.manager(count=10)
        self.assertEqual(self.warnings(), {"Growing queue":[1]})
        self.stamp += 15
        self.manager(count=8)
        self.assertFalse(self.warnings())

    def test_repeated_failures_do_not_count_replays_or_initial_history(self):
        events = [dict(id=i, at=self.t-i, ref=A, action="downloadFailed") for i in range(5)]
        self.manager(events=events)
        self.assertFalse(self.warnings())
        for i in range(1, 6):
            self.stamp += 10
            events.append(dict(id=10+i, at=self.stamp-1, ref=A, action="downloadFailed"))
            self.manager(events=events)
            self.manager(events=events)
            self.assertEqual(self.warnings(), {"Repeated failures":[1]} if i==5 else {})
        self.stamp += 10
        self.manager(events=[dict(id=20, at=self.stamp, ref=A, action="episodeFileImported")])
        self.assertFalse(self.warnings())

    def inventory(self, sid=4, status="Complete"):
        self.c.execute("""INSERT OR REPLACE INTO jelly_inventory(service,revision,checked,status)
                          VALUES(?,'a',?,?)""", (sid, self.stamp, status))

    def item(self, sid=4, ref="item", path="link", available=None):
        return self.c.execute("""INSERT INTO jelly_items(service,ref,match,kind,available,present,preview,checked)
                              VALUES(?,?,?,'Movie',?,1,'Available',?)""",
                              (sid, ref, path, available or self.stamp, self.stamp)).lastrowid

    def job(self, sid=4, ref="item", match="link", uid="sample", start=70, end=155):
        return self.c.execute("""INSERT INTO jelly_video_jobs(service,uid,ref,match,kind,source,start,end,observed,
                              result,decode,encode) VALUES(?,?,?,?,'Movie','Feed',?,?,?,'Completed','Unknown','Unknown')""",
                              (sid, uid, ref, match, self.t+start, self.t+end, self.t+end)).lastrowid

    def test_late_library_only_for_a_new_import_after_verified_inventory(self):
        self.adjust(libraryDelay=1)
        self.c.execute("INSERT INTO service_links VALUES(1,4,'Required',1,'a')")
        self.manager(count=0, events=[dict(id=1, ref=A, at=self.t-1000, action="episodeFileImported", match="old")])
        self.stamp += 15
        self.manager(count=0, events=[dict(id=2, ref=B, at=self.t+12, action="episodeFileImported", match="link")])
        for status in ("Denied", "Partial", "Complete"):
            self.stamp += 15
            self.inventory(status=status)
            self.manager(count=0)
            self.assertFalse(self.warnings())
        self.stamp += 15
        self.inventory()
        self.manager(count=0)
        warnings = self.warnings()
        self.assertEqual(set(warnings), {"Late library update"})
        number, = warnings["Late library update"]
        self.assertLess(number, 0)
        self.assertEqual(journey.detail(self.c, 1, number, self.stamp)["stage"], "Waiting for library")
        self.stamp += 15
        self.item()
        self.manager(count=0)
        self.assertFalse(self.warnings())
        self.assertTrue(journey.detail(self.c, 1, number, self.stamp)["availabilityTime"] is None)

    def test_virtual_episode_without_a_path_does_not_block_a_late_library_check(self):
        from app import videos
        self.adjust(libraryDelay=1)
        self.c.execute("INSERT INTO service_links VALUES(1,4,'Required',1,'a')")
        self.manager(count=0)
        self.stamp += 10
        self.manager(count=0, events=[dict(id=1, ref=A, at=self.stamp, action="episodeFileImported", match="link")])
        self.stamp += 80

        async def read(route):
            if route.startswith("Library/"):
                return dict(Items=[dict(Id="a"*32, CollectionType="tvshows")], TotalRecordCount=1)
            return dict(Items=[dict(Id="b"*32, Type="Episode", LocationType="Virtual", Trickplay={})],
                        TotalRecordCount=1)

        with patch.object(store, "now", return_value=self.stamp):
            batch = asyncio.run(videos.inventory(read, {"Id": "c"*32}, 4))
        videos.save_inventory(self.c, self.service(4), batch, self.stamp)
        self.assertEqual(self.c.execute("SELECT count(*) FROM jelly_items").fetchone()[0], 0)
        self.manager(count=0)
        self.assertEqual(set(self.warnings()), {"Late library update"})

    def test_arrival_during_outage_survives_removal_and_move(self):
        self.adjust(libraryDelay=1)
        self.c.execute("INSERT INTO service_links VALUES(1,4,'Required',1,'a')")
        self.manager(count=0)
        self.stamp += 15
        self.manager(count=0, events=[dict(id=1, ref=A, at=self.t+12, action="episodeFileImported", match="link"),
                                      dict(id=2, ref=B, at=self.t+13, action="episodeFileImported", match="other")])
        self.stamp += 15
        self.poll(1, {}, "Synthetic outage")
        self.inventory()
        first = self.item()
        second = self.item(ref="second", path="other")
        journey.inventory(self.c, 4, self.stamp)
        self.assertEqual(self.c.execute("SELECT count(*) FROM journey_arrivals").fetchone()[0], 2)
        self.stamp += 120
        self.c.execute("UPDATE jelly_items SET present=0 WHERE id=?", (first,))
        self.c.execute("UPDATE jelly_items SET match='moved' WHERE id=?", (second,))
        self.inventory()
        journey.inventory(self.c, 4, self.stamp)
        self.manager(count=0)
        self.assertFalse(self.warnings())
        self.assertFalse(self.incidents("Late library update"))
        for event, in self.c.execute("SELECT event FROM journey_arrivals"):
            stages = journey.detail(self.c, 1, -event, self.stamp)["stages"]
            self.assertEqual(next(r["start"] for r in stages if r["stage"]=="Library available"),self.t+30)

    def test_replacement_at_same_path_cannot_inherit_the_first_video_import(self):
        self.stamp += 60
        self.inventory()
        original = self.item(available=self.t+55)
        self.manager(state="imported", events=[dict(id=1, ref=A, at=self.t+2, action="grabbed"),
                     dict(id=2, ref=A, at=self.t+12, action="episodeFileImported", match="link")])
        self.assertEqual(journey.video(self.c, 4, self.stamp, item=original)["availabilityTime"], 53)
        self.stamp += 180
        self.c.execute("DELETE FROM jelly_items WHERE id=?", (original,))
        self.inventory()
        replacement = self.item(ref="replacement")
        job = self.job(ref="replacement", start=160, end=230)
        journey.inventory(self.c, 4, self.stamp)
        report = journey.detail(self.c, 1, 1, self.stamp)
        self.assertEqual(report["availabilityTime"], 53)
        self.assertIsNone(report["generationTime"])
        for query in (dict(item=replacement), dict(job=job)):
            result = journey.video(self.c, 4, self.stamp, **query)
            self.assertIsNone(result["availabilityTime"])
            self.assertEqual(result["generationTime"], 70)
            self.assertEqual(next(r["state"] for r in result["stages"] if r["stage"]=="Import"), "Unknown")

    def test_excluded_target_and_incomplete_path_coverage_cannot_confirm_absence(self):
        self.add(6, "Jellyfin")
        self.c.execute("INSERT INTO service_links VALUES(1,4,'Required',1,'a')")
        self.c.execute("INSERT INTO service_links VALUES(1,6,'Excluded',1,'b')")
        self.adjust(libraryDelay=1)
        self.manager(count=0)
        self.stamp += 15
        self.manager(count=0, events=[dict(id=1, ref=A, at=self.t+2, action="grabbed"),
                                      dict(id=2, ref=A, at=self.t+12, action="episodeFileImported", match="link")])
        self.stamp += 100
        self.inventory(6)
        foreign = self.item(sid=6)
        self.inventory()
        unresolved = self.item(path=None)
        self.manager(count=0)
        self.assertFalse(self.warnings())
        self.assertIsNone(journey.video(self.c, 6, self.stamp, item=foreign)["availabilityTime"])
        self.c.execute("UPDATE jelly_items SET match='unrelated' WHERE id=?", (unresolved,))
        self.stamp += 15
        self.inventory()
        self.manager(count=0)
        number, = self.warnings()["Late library update"]
        report = journey.detail(self.c, 1, number, self.stamp)
        self.assertIsNone(report["availabilityTime"])
        self.stamp += 15
        self.inventory()
        self.item(ref="real")
        self.manager(count=0)
        self.assertFalse(self.warnings())
        self.assertEqual(journey.detail(self.c, 1, number, self.stamp)["availabilityTime"], self.stamp-self.t-2)

    def test_job_identifier_conflicts_and_replaced_video(self):
        self.stamp += 300
        self.inventory()
        item = self.item()
        wrong = self.job(match="previous")
        retired = self.job(uid="retired")
        self.c.execute("UPDATE jelly_video_jobs SET conflict=1 WHERE id=?", (retired,))
        previous = self.job(uid="previous")
        self.c.execute("UPDATE jelly_items SET valid_from=? WHERE id=?", (self.t+200, item))
        for job in (wrong, retired, previous):
            report = journey.video(self.c, 4, self.stamp, job=job)
            self.assertEqual(report["stage"], "Unknown")
            self.assertIsNone(report["availabilityTime"])
        self.assertIsNone(journey.video(self.c, 4, self.stamp, item=item)["generationTime"])

    def test_search_to_video_concurrency_and_source_boundaries(self):
        self.stamp += 300
        self.client(state="uploading", progress=1, added=self.t+6, finished=self.t+31)
        commands = [dict(name="MoviesSearch", status="completed", started=iso(self.t),
                         ended=iso(self.t+4), body={"movieIds":[123]}),
                    dict(name="DownloadedMoviesScan", status="completed", started=iso(self.t+33),
                         ended=iso(self.t+45), body=dict(downloadId=A, path="PRIVATE_PATH"))]
        data = sources.history_rows(dict(totalRecords=2, records=[
            dict(id=8, date=iso(self.t+44), eventType="downloadFolderImported", movieId=123,
                 downloadId=A, data=dict(importedPath="/PRIVATE_PATH/test.mkv")),
            dict(id=7, date=iso(self.t+4), eventType="grabbed", movieId=123, downloadId=A)]))
        asyncio.run(imports.collect(AsyncMock(return_value=commands), data, {}, self.stamp))
        self.manager(sid=2, state="imported", **data)
        page = dict(totalRecords=1, page=1, records=[dict(date=iso(self.t+2), id=91, indexerId=3,
                    eventType="indexerQuery", successful=True, data=dict(source="Radarr",host="host2.invalid",
                    elapsedTime="700",downloadId=A,query="PRIVATE_QUERY"))])
        async def mock_check(_, route, parse):
            return parse(page)
        self.c.commit()
        self.poll(5, asyncio.run(prowlarr.history(mock_check, {})))
        match = jellyfin.path_key("/PRIVATE_PATH/test.mkv")
        self.inventory()
        item = self.item(path=match, available=self.t+55)
        job = self.job(match=match)
        self.c.execute("INSERT INTO runs VALUES(4,'RefreshLibrary',?,?,'Observed')", (self.t+30, self.t+90))
        self.c.execute("INSERT INTO gaps VALUES(2,?,?)", (self.t+11, self.t+19))
        for report in (journey.video(self.c, 4, self.stamp, item=item),
                       journey.video(self.c, 4, self.stamp, job=job),
                       journey.detail(self.c, 2, 1, self.stamp)):
            self.assertEqual((report["availabilityTime"],report["generationTime"],report["totalTime"]),
                             (55,85,155))
            spans = {r["stage"]: r["elapsed"] for r in report["stages"]}
            self.assertEqual((spans["Search"],spans["Indexer query"],spans["Download"]), (4,.7,25))
            self.assertEqual((spans["Waiting for import"],spans["Import"],spans["Library scan"]), (2,12,60))
            self.assertEqual(spans["Collection gap"], 8)
            for private in (match, A, "PRIVATE_"):
                self.assertNotIn(private, json.dumps(report))
        self.assertNotIn("PRIVATE_", "\n".join(self.c.iterdump()))
        self.add(6, "Jellyfin")
        self.inventory(6)
        second = self.item(6, available=self.t+99)
        self.assertIsNone(journey.video(self.c, 6, self.stamp, item=second)["generationTime"])
        with self.assertRaises(LookupError):
            journey.video(self.c, 6, self.stamp, job=job)
        missing = self.job(ref=None, match=match, uid="anonymous")
        result = journey.video(self.c, 4, self.stamp, job=missing)
        self.assertIsNone(result["availabilityTime"])
        self.assertIsNone(result["totalTime"])
        self.assertEqual(result["generationTime"],85)

    def test_two_imports_one_path_or_reused_path_not_identified_by_time(self):
        self.stamp += 300
        self.inventory()
        item = self.item(available=self.t+55)
        self.job()
        for sid, at in ((1,60), (2,45)):
            self.manager(sid=sid, events=[
                dict(id=1, at=self.t+4, ref=A, action="grabbed"),
                dict(id=2, at=self.t+at, ref=A, action="downloadFolderImported", match="link")])
            result = journey.video(self.c, 4, self.stamp, item=item)
            self.assertIsNone(result["availabilityTime"])
            self.assertEqual(result["generationTime"],85)

    def test_partial_history_and_query_coincidence_cannot_identify_download(self):
        self.stamp += 300
        self.manager(events=[dict(id=1, at=self.t+4, ref=A, action="grabbed")])
        self.c.execute("""INSERT INTO prowlarr_queries(service,remote,at,indexer,source,origin,kind,success,category)
                          VALUES(5,4,?,1,'Sonarr',1,'Manual',1,'None')""", (self.t+3,))
        report = journey.detail(self.c, 1, 1, self.stamp)
        self.assertEqual(next(r["state"] for r in report["stages"] if r["stage"]=="Indexer query"),"Uncertain")
        self.assertIsNone(report["totalTime"])
        with self.assertRaises(LookupError):
            journey.detail(self.c, 2, 1, self.stamp)
        journey.prune(self.c, self.stamp + journey.RETENTION + 1)
        self.assertFalse(self.c.execute("SELECT * FROM journey_queue").fetchall())
