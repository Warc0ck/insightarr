"""Offline acceptance checks for scheduling projections and service edit conflicts."""
import asyncio
import datetime as dt
import json
import unittest
from unittest.mock import patch

from fastapi import HTTPException
from app import collector, main, rss, rss_control as ctl, rss_view, schedule, sources, store
import test_release021 as base

stamp = base.stamp


class Release025(unittest.TestCase):
    settings = base.Release021.settings
    configure = base.Release021.configure

    def setUp(self):
        base.Release021.setUp(self)
        with store.db() as c:
            c.execute("DELETE FROM services WHERE kind='Jellyfin'")
            for i in range(1, 4):
                c.execute("INSERT INTO runs VALUES(?,?,?,?,?)",
                          (i, "RssSync", stamp()-300, stamp()-240, "Observed"))

    def managed(self, **args):
        plan = self.configure(**args)
        plan.update(mode="Managed", original={"1":30, "2":15, "3":30},
                    fallback=ctl.minimum_fallbacks(plan))
        ctl.record(plan)
        with store.db() as c:
            for i in range(1, 4):
                data = {"tasks":[dict(key="RssSync", interval=plan["fallback"].get(str(i), 30),
                                      start=stamp()-300, end=stamp()-240, next=stamp()+60+10*i)]}
                rss_view.observe_timer(c, rss.sources(c)[i], data, stamp())
                c.execute("UPDATE services SET snapshot=? WHERE id=?", (json.dumps(data), i))
        return plan

    def views(self):
        with store.db() as c, patch.object(collector,"now",return_value=stamp()), \
                patch.object(schedule,"now",return_value=stamp()):
            before = c.total_changes
            result = collector.view(c), schedule.calculate(c,1,5,""), rss.report(c,stamp())
            self.assertEqual(c.total_changes, before)
            return result

    def test_backup_collision_is_not_a_managed_collision(self):
        self.managed()
        dashboard, advisor, status = self.views()
        self.assertEqual(dashboard["estimates"], [])
        self.assertEqual(advisor["baseline"]["concurrent"], 0)
        self.assertGreater(advisor["native"]["concurrent"], 0)
        self.assertGreater(advisor["observed"]["concurrent"], 0)
        expected = [stamp(t) for t in ("02:15","02:20","02:25")]
        for rows in (dashboard["tasks"], advisor["coverage"], status["rows"]):
            self.assertEqual([r["next"] for r in rows], expected)
        self.assertEqual(status["summary"]["nextStart"], expected[0])
        self.assertEqual(status["summary"]["verified"], 3)
        self.assertEqual(status["rows"][0]["nativeDue"],stamp()+70)

    def test_native_collision_and_mixed_services(self):
        self.assertEqual(len(self.views()[0]["estimates"]), 3)
        self.managed(rules=[dict(service=1,minutes="15,45")])
        dashboard, advisor, _ = self.views()
        self.assertEqual(len(dashboard["estimates"]), 1)
        self.assertEqual(advisor["coverage"][1]["next"],stamp()+80)
        self.assertEqual(dashboard["tasks"][1]["mode"],"Native")

    def test_midnight_and_recovery(self):
        plan = self.managed(windows="23:55-00:15")
        times = rss_view.starts(plan, stamp("23:51"), stamp("00:16","2026-12-24"))
        self.assertEqual(dict(times),{1:[stamp("00:15","2026-12-24")]})
        ctl.record(dict(plan,mode="Recovery"))
        dashboard, advisor, status = self.views()
        self.assertTrue(all(t["next"] is None for t in dashboard["tasks"]))
        self.assertFalse(any(t["eligible"] for t in advisor["coverage"]))
        self.assertIsNone(status["summary"]["nextStart"])
        self.assertEqual(status["rows"][0]["state"],"Mismatch")
        with store.db() as c:
            c.execute("UPDATE services SET snapshot=json_set(snapshot,'$.tasks[0].interval',30) WHERE id=1")
            self.assertEqual(rss.report(c,stamp())["rows"][0]["state"],"Restored")

    def test_timer_drift_stale_and_missing(self):
        self.managed()
        with store.db() as c:
            data = {"tasks":[dict(key="RssSync",interval=55)]}
            rss_view.observe_timer(c, rss.sources(c)[1], data, stamp()+1)
            c.execute("UPDATE services SET snapshot=? WHERE id=1",(json.dumps(data),))
            c.execute("UPDATE services SET success=success-90 WHERE id=2")
            c.execute("UPDATE services SET snapshot='{}' WHERE id=3")
            report = rss.report(c, stamp()+1)
            self.assertEqual([r["state"] for r in report["rows"]], ["Mismatch","Stale","Unavailable"])
            self.assertEqual(report["rows"][0]["verifiedAt"],stamp())
            self.assertEqual(report["summary"]["verified"],0)

    def test_clean_and_blocked_rehearsals(self):
        plan = self.configure()
        end = stamp()+13*3600+120
        for due in [t for _,t,_ in rss.slots(plan,stamp(),end)] + [end]:
            with store.db() as c:
                c.execute("UPDATE services SET success=?,snapshot=json_set(snapshot,'$.tasks[0].next',?)",
                          (due,due+600))
            rss.tick(due)
        with store.db() as c:
            def progress():
                return rss.report(c,end)["summary"]["rehearsal"]
            self.assertTrue(progress()["eligible"],progress()["reasons"])
            self.assertEqual(progress()["counts"],{"Would run":102,"Blackout":2})
            c.execute("UPDATE services SET snapshot=json_set(snapshot,'$.tasks[0].next',?) WHERE id=1",(end+30,))
            self.assertIn("idle",progress()["reasons"][0])
            c.execute("UPDATE rss_slots SET outcome='Unavailable' WHERE due=?",(stamp("02:15"),))
            c.execute("DELETE FROM rss_slots WHERE due=?",(stamp("02:20"),))
            result = progress()
            self.assertEqual(result["remaining"],0)
            self.assertFalse(result["eligible"])
            self.assertEqual(result["counts"]["Unavailable"],1)
            self.assertEqual(result["recorded"],result["expected"]-1)
            self.assertFalse(result["auditPassed"])

    def test_limits_and_completion_evidence(self):
        for original, backup in [(9,45),(45,45),(30,121),(None,45)]:
            self.assertTrue(rss_view.interval_reason(original,backup))
        self.assertIsNone(rss_view.interval_reason(10,120))
        event = dict(name="RssSync",status="completed",
                     ended=dt.datetime.fromtimestamp(stamp(),dt.timezone.utc).isoformat())
        self.assertTrue(sources.command_matches(event, stamp()))
        self.assertFalse(sources.command_matches(event, stamp()+3))
        self.assertFalse(sources.command_matches(dict(event,status="failed"), stamp()))

    def test_service_noop_rename_and_stale_clients(self):
        plan = self.configure()
        with store.db() as c:
            c.execute("UPDATE services SET url='http://radarr:7878',token=? WHERE id=1",
                      (store.crypto().encrypt(b"test"),))
            row = c.execute("SELECT * FROM services WHERE id=1").fetchone()
            version = collector.edit_version(row)
        s = main.Service(id=1,kind="Radarr",url=row["url"],name="Radarr",editVersion=version)
        with patch.object(main, "probe", side_effect=AssertionError):
            asyncio.run(main.connect("save",s))
            s.name = "Renamed"
            asyncio.run(main.connect("save",s))
            s.name = "Other session"
            with self.assertRaises(HTTPException) as stale:
                asyncio.run(main.connect("save",s))
            self.assertEqual(stale.exception.status_code,409)
            with self.assertRaises(HTTPException):
                main.delete(1,version)
        with store.db() as c:
            self.assertEqual(rss.read(c),plan)
            live = rss.sources(c)[1]
            self.assertEqual(live["revision"],row["revision"])
            self.assertEqual(live["name"],"Renamed")
            self.assertTrue(rss.ready(live,plan["rules"]["1"],stamp()))
