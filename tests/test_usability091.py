"""Concurrent service edits must be checked before accepting an apparent no-op."""
import asyncio
import unittest
from unittest.mock import patch

from fastapi import HTTPException
from app import collector, main, store
import test_release021 as base


class ServiceConflict(unittest.TestCase):
    setUp = base.Release021.setUp

    def test_equal_values_still_require_the_current_version(self):
        with store.db() as c:
            c.execute("UPDATE services SET url='http://radarr:7878',token=? WHERE id=1",
                      (store.crypto().encrypt(b"synthetic"),))
            row = c.execute("SELECT * FROM services WHERE id=1").fetchone()
        draft = main.Service(id=1, kind=row["kind"], name="Shared change", url=row["url"],
                             editVersion=collector.edit_version(row))
        with patch.object(main, "probe", side_effect=AssertionError):
            asyncio.run(main.connect("save", draft))
            with self.assertRaises(HTTPException) as conflict:
                asyncio.run(main.connect("save", draft))
            self.assertEqual(conflict.exception.status_code, 409)
            with store.db() as c:
                saved = c.execute("SELECT * FROM services WHERE id=1").fetchone()
                self.assertEqual(saved["name"], draft.name)
                self.assertEqual(saved["token"], row["token"])
            draft.editVersion = collector.edit_version(saved)
            self.assertEqual(asyncio.run(main.connect("save", draft)), {"id": 1})


class DraftProjection(unittest.TestCase):
    setUp = base.Release021.setUp
    settings = base.Release021.settings
    configure = base.Release021.configure

    def preview(self, **overrides):
        args = dict(windows="01:10-01:40", rules=[dict(service=1, minutes="10,40")])
        with patch.object(main, "now", return_value=base.stamp("01:00")), \
             patch.object(main.rss_control, "client", side_effect=AssertionError), \
             patch.object(main.rss_edit, "guard", side_effect=AssertionError):
            return main.rss_preview(self.settings(**{**args, **overrides}))

    def test_preview_includes_blackout_start_and_allows_end_without_writes(self):
        def snapshot():
            with store.db() as c:
                return list(c.iterdump())
        before = snapshot()
        result = self.preview()
        self.assertEqual([(v["due"], v["excluded"]) for v in result["upcoming"][:2]],
                         [(base.stamp("01:10"), True), (base.stamp("01:40"), False)])
        row = result["rows"][0]
        self.assertEqual((row["fallback"], row["skipped"], row["next"]), (75, [base.stamp("01:10")], base.stamp("01:40")))
        self.assertEqual(self.preview(enabled=False)["mode"], "Off")
        self.assertEqual(self.preview(enabled=False, rules=[])["upcoming"], [])
        self.assertEqual(self.preview(windows="23:40-00:10")["rows"][0]["fallback"], 75)
        self.assertEqual(snapshot(), before)

    def test_stale_invalid_and_recovery(self):
        for bad in (dict(version="stale"), dict(rules=[]), dict(windows="01:10-01:10"),
                    dict(rules=[dict(service=1, minutes="01,02")]),
                    dict(rules=[dict(service=42, minutes="10")])):
            with self.assertRaises(HTTPException) as error:
                self.preview(**bad)
            self.assertEqual(error.exception.status_code, 400)
        with store.db() as c:
            store.put(c, "rss_plan", '{"mode":"Recovery","version":"r"}')
        with self.assertRaises(HTTPException):
            self.preview(version="r")

    def test_real_minutes_through_both_clock_changes(self):
        from datetime import datetime
        for day, expected in (("2026-03-29", 0), ("2026-10-25", 2)):
            with patch.object(main, "now", return_value=base.stamp("02:50", day)):
                result = main.rss_preview(self.settings(windows="03:10-03:40",
                    rules=[dict(service=1, minutes="10,40")]))
            skipped = [r["due"] for r in result["upcoming"] if r["excluded"]]
            self.assertEqual(len(set(skipped)), expected)
            # A rolling 24-hour window reaches the next 03:10 after the short spring day.
            full_day = skipped if expected else [base.stamp("03:10", "2026-03-30")]
            self.assertEqual(result["rows"][0]["skipped"], full_day)
            self.assertTrue(all(datetime.fromtimestamp(t, base.ZONE).hour == 3 for t in skipped))

    def test_managed_projection_does_not_run_test_schedule(self):
        import json
        plan = self.configure(windows="", rules=[dict(service=1, minutes="10,40")])
        plan.update(mode="Managed", original={"1":15}, fallback={"1":45})
        with store.db() as c:
            store.put(c, "rss_plan", json.dumps(plan))
        def project(minutes):
            return self.preview(version=plan["version"], windows="", rules=[dict(service=1, minutes=minutes)])
        self.assertEqual(project("10")["rows"][0]["fallback"], 75)
        for minutes in ("10,30", "10,40"):
            with self.assertRaises(HTTPException):
                project(minutes)
        with store.db() as c:
            self.assertEqual(main.rss.read(c), plan)
