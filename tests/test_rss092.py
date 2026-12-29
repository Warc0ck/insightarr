"""Managed controls against disposable databases, a synthetic clock and fake services."""
import json
import runpy
import sys
import unittest
from contextlib import redirect_stdout
from io import StringIO
from unittest.mock import MagicMock, patch

from fastapi import HTTPException

from app import main, recovery, rss, rss_control as ctl, rss_edit, rss_health, schedule, store
import test_release021 as base


class GuardedControl(unittest.TestCase):
    settings = base.Release021.settings
    configure = base.Release021.configure

    def setUp(self):
        base.Release021.setUp(self)
        self.enterContext(patch("httpx.Client.send", side_effect=AssertionError("Unexpected network request")))
        self.due = base.stamp("02:05")
        self.clock = self.enterContext(patch.object(ctl,"now",return_value=self.due))
        self.original = {"1":15, "2":15}
        self.urls = {"1":"https://sample.example/One", "2":"https://sample.example/Two"}
        self.apis = {k:MagicMock() for k in self.original}
        self.clients = self.enterContext(patch.object(ctl,"clients",return_value=self.apis))
        self.idle = self.enterContext(patch.object(ctl,"check_idle"))
        with store.db() as c:
            for key, url in self.urls.items():
                c.execute("UPDATE services SET kind='Radarr',url=? WHERE id=?", (url,int(key)))
                self.identify(c,key)

    def identify(self,c,key):
        info = dict(appName="Radarr",instanceName="Example " + key)
        identity = recovery.identity(info,self.urls[key])
        c.execute("INSERT OR REPLACE INTO service_identity VALUES(?,?)",(int(key),identity))
        self.apis[key].get.return_value.raise_for_status.return_value.json.side_effect = [
            info, {"rssSyncInterval":75}]

    def plan(self, *, managed=True):
        plan = self.configure(windows="",rules=[dict(service=1,minutes="05"),dict(service=2,minutes="11")])
        if managed:
            plan.update(mode="Managed",activated=plan["since"],original=self.original,
                        fallback=ctl.minimum_fallbacks(plan))
            ctl.record(plan)
        with store.db() as c:
            c.execute("UPDATE services SET success=?,snapshot=json_set(snapshot,'$.tasks[0].interval',75)",
                      (self.due,))
        return plan

    def assert_blocked(self):
        rss.tick(self.due)
        with store.db() as c:
            row = c.execute("SELECT outcome,blocker,dispatched FROM rss_slots JOIN rss_execution USING(service,due) WHERE due=?",
                            (self.due,)).fetchone()
            self.assertEqual(row["outcome"],"Blocked")
            self.assertIsNone(row["dispatched"])
        for api in self.apis.values():
            api.post.assert_not_called()
            api.put.assert_not_called()
        return row

    def test_normalize_origin_but_preserve_case_sensitive_paths(self):
        for a,b in (("http://RADARR:7878/","http://radarr:7878"),
                    ("http://a.example","HTTP://A.example:80/"),
                    ("https://a.example:443/X","https://A.EXAMPLE/X/"),
                    ("http://[2001:db8::1]","http://[2001:0db8::1]:80")):
            self.assertEqual(rss.endpoint_key(a),rss.endpoint_key(b))
        for other in ("https://sample.example/one","https://sample.example:80/One",
                      "http://sample.example/One",self.urls["2"]):
            self.assertNotEqual(rss.endpoint_key(self.urls["1"]),rss.endpoint_key(other))
        self.assertEqual(len(self.plan()["rules"]),2)

    def test_duplicate_rejected_in_preview_and_save(self):
        with store.db() as c:
            c.execute("UPDATE services SET url='https://SAMPLE.example:443/One/' WHERE id=2")
        draft = self.settings(windows="",rules=[dict(service=1,minutes="05"),dict(service=2,minutes="11")])
        for operation in (main.rss_preview,main.rss_config):
            with self.assertRaises(HTTPException) as error:
                operation(draft)
            self.assertIn("Duplicate",error.exception.detail)
        with store.db() as c:
            self.assertFalse(rss.read(c))

    def test_legacy_duplicate_no_start_or_competing_restore_writes(self):
        plan = self.plan(managed=False)
        with store.db() as c:
            c.execute("UPDATE services SET url='https://SAMPLE.example:443/One/./' WHERE id=2")
            self.assertTrue(rss.report(c,self.due)["blocked"])
        with self.assertRaises(ctl.Refused):
            ctl.switch("activate",plan["version"],self.original)
        plan.update(mode="Managed",activated=plan["since"],original=self.original,
                    fallback=ctl.minimum_fallbacks(plan))
        ctl.record(plan)
        self.assert_blocked()
        self.clients.assert_not_called()
        with patch.object(ctl,"write_interval") as write, self.assertRaises(ctl.Refused):
            ctl.switch("restore",plan["version"])
        write.assert_not_called()
        with store.db() as c:
            self.assertEqual(rss.read(c)["mode"],"Recovery")

    def test_missing_first_identity_and_safe_partial_restore(self):
        self.assertIsNone(recovery.identity({"appName":"Radarr"},self.urls["2"]))
        plan = self.plan(managed=False)
        with store.db() as c:
            c.execute("DELETE FROM service_identity WHERE service=2")
            report=rss.report(c,self.due)
            self.assertTrue(report["blocked"])
            self.assertFalse(report["summary"]["rehearsal"]["eligible"])
            self.assertIn("identity unavailable"," ".join(report["warnings"]))
        with self.assertRaises(ctl.Refused):
            ctl.switch("activate",plan["version"],self.original)
        plan.update(mode="Managed",activated=plan["since"],original=self.original,
                    fallback=ctl.minimum_fallbacks(plan))
        ctl.record(plan)
        self.assert_blocked()
        self.clients.assert_not_called()
        info = dict(appName="Radarr",instanceName="Example 1")
        self.apis["1"].get.return_value.raise_for_status.return_value.json.side_effect = [
            info,info,dict(rssSyncInterval=15)]
        with patch.object(ctl,"write_interval") as write, self.assertRaises(ctl.Refused):
            ctl.switch("restore",plan["version"])
        write.assert_called_once_with(self.apis["1"],75,15)
        self.apis["2"].get.assert_not_called()
        store.init()
        with store.db() as c:
            saved = rss.read(c)
            self.assertEqual((saved["mode"],saved["restored"]),("Recovery",["1"]))
            self.assertEqual(saved["original"],self.original)

    def test_stale_peer_while_waiting_for_live_checks(self):
        self.plan()
        with store.db() as c:
            c.execute("UPDATE services SET success=success-89 WHERE id=2")
        self.clock.return_value = self.due + 4
        self.assertEqual(self.assert_blocked()["blocker"],2)
        self.assertEqual(self.idle.call_count,2)

    def test_failed_collection_during_live_checks(self):
        self.plan()
        def fail(*args):
            with store.db() as c:
                c.execute("UPDATE services SET error='offline' WHERE id=2")
        self.idle.side_effect = fail
        self.assertEqual(self.assert_blocked()["blocker"],2)

    def test_saved_zone_and_current_zone_are_distinct(self):
        self.plan()
        with patch.dict("os.environ",{"TZ":"UTC"}), store.db() as c:
            report = rss.report(c,self.due)
            self.assertEqual((report["planTz"],report["tz"]),("Europe/Helsinki","UTC"))
            self.assertTrue(report["blocked"])
            self.assertIsNone(report["summary"]["nextStart"])
            self.assertEqual(report["upcoming"],[])
            self.assertTrue(all(r["next"] is None for r in report["rows"] if r["selected"]))
            self.assertIn("Time zone changed"," ".join(report["warnings"]))
            self.assertIn("Scheduler degraded",{r["signal"] for r in rss_health.report(c,self.due)["signals"]})

    def test_no_pilot_cli_exception(self):
        for module, args in (("app.rss",["audit","--review"]),
                             ("app.rss_control",["activate","any","{}","--review"])):
            with patch.dict(sys.modules), patch.object(sys,"argv",[module,*args]), \
                    patch.object(sys,"stdin",StringIO("{}")) as source, \
                    redirect_stdout(StringIO()), self.assertRaises(SystemExit) as failure:
                sys.modules.pop(module,None)
                runpy.run_module(module,run_name="__main__")
            self.assertNotEqual(failure.exception.code,0)
            self.assertEqual(source.tell(),0)

    def test_clock_change_window_and_backup_warning(self):
        for day, expected in (("2026-03-29",0),("2026-10-25",2)):
            start,end = base.stamp("02:00",day),base.stamp("05:00",day)
            windows = schedule.windows("03:05-03:15",start,end,base.ZONE)
            self.assertEqual(len(windows),expected)
            self.assertEqual(sum(b-a for a,b in windows),600*expected)
        self.assertEqual(schedule.windows("23:55-00:05",0,100,base.ZONE),[])
        draft = self.settings(windows="03:00-04:00",rules=[dict(service=1,minutes="00,30")])
        stamp = base.stamp("02:15","2026-10-25")
        with store.db() as c:
            preview = rss_edit.project(c,draft,stamp)
            self.assertEqual(preview["rows"][0]["fallback"],105)
            rss.save(c,draft,stamp)
            status = rss.report(c,stamp)
            self.assertEqual(status["warnings"],preview["warnings"])
            self.assertFalse(status["blocked"])
            repeated = rss.report(c, stamp + 2 * 3600)
            self.assertIn("2026-10-25"," ".join(repeated["warnings"]))
            self.assertNotIn("2026-10-25"," ".join(rss.report(c,stamp+86400)["warnings"]))
            warning = " ".join(status["warnings"])
            for phrase in ("2026-10-25","150 min","105 min","native timer may run"):
                self.assertIn(phrase,warning)
