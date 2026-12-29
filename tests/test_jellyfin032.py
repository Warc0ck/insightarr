"""Private, synthetic Jellyfin and *arr observations with a disposable key and DB."""
import asyncio
import datetime as dt
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app import collector, jellyfin, review, sources, store


VIDEO = "/synthetic/PRIVATE_FILE.mkv"
GUID = "00000000-1111-2222-3333-444444444444"


class JellyfinEvidence(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(store, "ROOT", self.root))
        self.enterContext(patch.object(store, "DB", self.root / "isolated.db"))
        self.stamp = store.now()
        self.enterContext(patch.object(collector, "now", side_effect=lambda: self.stamp))
        store.init()
        with store.db() as c:
            for name in ("Jellyfin", "Radarr", "Other"):
                c.execute("""INSERT INTO services(name,kind,enabled,revision) VALUES(?,?,1,'a')""",
                          (name, name if name != "Other" else "Jellyfin"))

    def sample(self, advance, sessions, extra=None, fail=None):
        self.stamp += advance
        data = jellyfin.playback(sessions) if sessions is not None else {}
        data.update(extra or {})
        with store.db() as c:
            service = c.execute("SELECT * FROM services WHERE id=1").fetchone()
            collector.persist(c, service, data, fail)

    def history(self, sid=1):
        with store.db() as c:
            rows, limited = jellyfin.intervals(c, sid, self.stamp-86400, self.stamp)
            self.assertFalse(limited)
            return sorted(rows, key=lambda row: row["start"])

    def test_controlled_sessions_pause_change_transcode_resume_and_gaps(self):
        active = dict(Id="PRIVATE_PLAYER", NowPlayingItem=dict(Id=GUID, Name="PRIVATE_TITLE", Path=VIDEO),
                      PlayState=dict(IsPaused=False), TranscodingInfo=dict(IsVideoDirect=False))
        paused = dict(active, PlayState=dict(IsPaused=True))
        direct = dict(active, TranscodingInfo=None)
        self.sample(0, [active])
        self.sample(15, [active])
        self.sample(15, [paused])
        self.sample(15, [paused])
        self.sample(15, [direct])
        self.sample(15, None, fail="Connection timed out")
        self.assertEqual([r["end"] for r in self.history() if r["task"] == "PlaybackGap"], [self.stamp])
        self.sample(30, [direct])
        self.sample(15, [direct])
        self.sample(45, [direct])
        self.sample(15, [dict(direct, Id="PRIVATE_OTHER")])
        self.sample(15, [])
        rows = self.history()
        def spans(key):
            return [r["end"]-r["start"] for r in rows if r["task"] == key]
        self.assertEqual(spans("Transcode"), [15])
        self.assertEqual(spans("Paused"), [15])
        self.assertEqual(spans("Playback"), [15, 0, 15, 0, 0])
        self.assertEqual(spans("PlaybackGap"), [45, 45])
        self.assertTrue(all(not r["exact"] for r in rows))
        self.assertEqual(len(set(r["id"] for r in rows)), len(rows))
        self.assertEqual(self.history(3), [])
        with store.db() as c:
            self.assertNotIn("PRIVATE_", "\n".join(c.iterdump()))
            self.assertNotIn(GUID, "\n".join(c.iterdump()))
            self.assertTrue(jellyfin.intervals(c, 1, self.stamp-86400, self.stamp, 1)[1])

    def test_private_join_cascade_and_api_only_task_is_not_generation(self):
        def iso(delta):
            return dt.datetime.fromtimestamp(self.stamp+delta, dt.timezone.utc).isoformat()
        last = dict(StartTimeUtc=iso(-100), EndTimeUtc=iso(-20), Status="Completed", Name="PRIVATE_TITLE")
        tasks = sources.tasks([dict(Key="RefreshTrickplayImages", LastExecutionResult=last),
                               dict(Name="PRIVATE_TITLE", LastExecutionResult=last)], True)
        self.sample(0, [dict(NowPlayingItem=dict(Path=VIDEO))], dict(tasks=tasks))
        imported = dict(id=45, date=iso(-40), eventType="downloadFolderImported", sourceTitle="PRIVATE_TITLE",
                        data=dict(importedPath=VIDEO, droppedPath="/PRIVATE_OTHER"))
        data = sources.history_rows(dict(records=[imported], totalRecords=1))
        with store.db() as c:
            service = c.execute("SELECT * FROM services WHERE id=2").fetchone()
            collector.persist(c, service, data)
            join = c.execute("SELECT match FROM import_links WHERE service=2 AND remote='45'").fetchone()[0]
            self.assertEqual(join, jellyfin.path_key(VIDEO))
            self.assertNotEqual(join, jellyfin.path_key(VIDEO.lower()))
            self.assertIsNone(jellyfin.path_key("relative"))
            self.assertNotIn(join, json.dumps(collector.view(c)))
            self.assertNotIn("PRIVATE_", "\n".join(c.iterdump()))
            c.execute("DELETE FROM events")
            self.assertFalse(c.execute("SELECT * FROM import_links").fetchone())
        run, sample = self.history()
        self.assertEqual((run["task"], run["end"]-run["start"]), ("RefreshTrickplayImages", 80))
        self.assertEqual((run["processed"], run["skipped"], run["bytes"]), (None, None, None))
        self.assertEqual(run["decode"], "Unknown")
        self.assertEqual(sample["match"], join)

    def test_native_manager_log_pairing_skips_and_unrelated_paths(self):
        def line(clock, message, level="INF"):
            return (f"[2026-03-01 11:{clock}.450 +02:00] [{level}] [18] "
                    f"Jellyfin.Server.Implementations.Trickplay.TrickplayManager: {message}")
        begin = f'Creating trickplay files at 320 width, for "{VIDEO}" [ID: {GUID}]'
        finish = f'Finished creation of trickplay files for "{VIDEO}"'
        lines = [line("01:00", begin), line("03:09", finish), line("03:10", begin),
                 line("03:11", finish.replace("PRIVATE_FILE", "PRIVATE_OTHER")),
                 line("03:12", begin), line("03:13", "Error creating trickplay images.", "ERR"),
                 line("03:15", finish), line("03:16", f"Found existing trickplay files for {GUID}.", "DBG"),
                 line("03:17", begin), line("03:18", "PRIVATE_LOG")]
        created, existing = list(jellyfin.native(lines))
        self.assertEqual(created["end"]-created["start"], 129)
        self.assertEqual(created["match"], jellyfin.path_key(VIDEO))
        self.assertEqual((created["processed"], created["skipped"]), (1, None))
        self.assertEqual((created["decode"], created["encode"], created["trigger"]), ("Unknown",)*3)
        self.assertEqual((existing["processed"], existing["skipped"]), (0, 1))
        self.assertNotIn("PRIVATE_", json.dumps([created, existing]))
        self.assertNotIn(GUID, json.dumps([created, existing]))

    def test_feed_and_review_restart_unknown_missing_and_private_values(self):
        scan = self.stamp-185
        processed = dict(status="processed", path=VIDEO, bytes=1230000000, decode="Hardware", encode="Software")
        skipped = dict(status="skipped", bytes=8000000000, path="/PRIVATE_SKIPPED")
        event = dict(version=1, start=scan+2, end=scan+131, trigger="Library scan", scanStart=scan,
                     videos=[processed, skipped], title="PRIVATE_TITLE", log="PRIVATE_LOG")
        full = jellyfin.measured(json.dumps(event))
        self.assertEqual((full["processed"], full["skipped"], full["bytes"], full["sized"]), (1, 1, 1230000000, 1))
        self.assertEqual((full["scanStart"], full["decode"], full["encode"]), (scan, "Hardware", "Software"))
        empty = jellyfin.measured(json.dumps(dict(event, trigger="Scheduled", start=scan-60, end=scan-57, videos=[])))
        self.assertEqual((empty["processed"], empty["skipped"], empty["bytes"]), (0, 0, 0))
        self.assertIsNone(empty["scanStart"])
        unknown = dict(status="processed", decode="PRIVATE_MODE", hwEnabled=True, bytes=-1)
        partial = jellyfin.measured(json.dumps(dict(event, start=scan-90, end=scan-80,
                                                    trigger="PRIVATE_TRIGGER", videos=[processed, unknown])))
        self.assertEqual((partial["processed"], partial["sized"], partial["bytes"]), (2, 1, 1230000000))
        self.assertEqual((partial["decode"], partial["encode"], partial["trigger"]), ("Unknown",)*3)
        for _ in range(2):
            self.sample(15, [], dict(_jobs=[full, empty, partial]))
            store.init()
        # A backwards clock step must still remove all internal evidence
        # fields before a snapshot can be served or backed up.
        self.sample(-5, [], dict(_jobs=[full]))
        self.assertEqual(len(self.history()), 3)
        with store.db() as c:
            changes = review.report(c, None, review.latest(c, self.stamp))
            self.assertEqual(changes["counts"]["trickplay"], 3)
            self.assertNotIn("PRIVATE_", "\n".join(c.iterdump()))
            self.assertNotIn(full["match"], json.dumps(changes))
            self.assertNotIn(full["match"], json.dumps(collector.view(c)))
            c.execute("DELETE FROM services WHERE id=1")
            self.assertEqual(review.report(c, None, review.latest(c, self.stamp))["total"], 0)
            self.assertIsNone(c.execute("PRAGMA foreign_key_check").fetchone())

    def test_optional_log_disabled_and_mount_guards(self):
        log = self.root / "one.jsonl"
        log.write_text('{"version":1,"start":1,"end":2,"videos":[]}\nPRIVATE_BAD\n')
        self.enterContext(patch.object(jellyfin, "LOG_ROOT", self.root))
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        features = [dict(id="trickplayLog", status="Not configured")]
        data = dict(capabilities=dict(features=features))
        asyncio.run(jellyfin.optional_log(1, data))
        self.assertNotIn("_jobs", data)
        os.environ[jellyfin.LOG_ENV+"1"] = str(log)
        asyncio.run(jellyfin.optional_log(1, data))
        self.assertEqual(features[0]["status"], "Permission denied")
        with patch.object(os, "fstatvfs", return_value=SimpleNamespace(f_flag=os.ST_RDONLY)):
            asyncio.run(jellyfin.optional_log(1, data))
            self.assertEqual(len(data["_jobs"]), 1)
            self.assertIn("Limited", features[0]["detail"])
            self.assertNotIn("PRIVATE_", json.dumps(data))
            os.environ[jellyfin.LOG_ENV+"3"] = str(log)
            with self.assertRaises(ValueError):
                jellyfin.read_log(str(log))
            with self.assertRaises(ValueError):
                jellyfin.read_log(str(log.parent.parent / log.name))
