"""Synthetic schedules, command evidence and timer restoration. No live HTTP."""
import datetime as dt
import json
import unittest
from unittest.mock import MagicMock, patch

from app import rss, rss_control as ctl, rss_health as health, store
import test_release021 as base

stamp = base.stamp


def iso(stamp):
    return dt.datetime.fromtimestamp(stamp,dt.timezone.utc).isoformat()


def command(due, status="completed", trigger="manual", number=11, start=4):
    return dict(name="RssSync", id=number, trigger=trigger, status=status,
                queued=iso(due+2), started=iso(due+start),
                ended=None if status=="started" else iso(due+start+5),
                message="redacted-provider-content")


class SchedulerHealth(unittest.TestCase):
    settings = base.Release021.settings
    configure = base.Release021.configure

    def setUp(self):
        base.Release021.setUp(self)
        self.guard = patch("httpx.Client.send",side_effect=AssertionError)
        self.guard.start()
        self.addCleanup(self.guard.stop)
        self.due = stamp("01:55")
        self.plan = self.configure(windows="02:25-02:55",rules=[dict(service=1,minutes="25,55")])
        self.plan.update(mode="Managed",activated=stamp(),original={"1":30},
                         fallback=ctl.minimum_fallbacks(self.plan))
        with store.db() as c:
            rss.store_plan(c,self.plan,stamp(),"Activate")
        self.refresh(self.due)

    def refresh(self, at, interval=None):
        data = {"tasks":[dict(key="RssSync",interval=interval or self.plan["fallback"]["1"])]}
        with store.db() as c:
            c.execute("UPDATE services SET success=?,snapshot=?,error=NULL WHERE id=1",
                      (at,json.dumps(data)))

    def dispatch(self, lost=False):
        api = MagicMock()
        if lost:
            api.post.side_effect = TimeoutError
        else:
            api.post.return_value.json.return_value = {"id":11}
        with patch("app.recovery.check_identity"), patch.object(ctl,"clients",return_value={"1":api}),patch.object(ctl,"check_idle"), \
             patch.object(ctl,"fetch",return_value={"rssSyncInterval":self.plan["fallback"]["1"]}), \
             patch.object(ctl,"now",return_value=self.due+2):
            rss.tick(self.due)
            store.init()
            ctl.dispatch(self.plan["version"],1,self.due)
        api.post.assert_called_once()

    def observe(self, at, commands, run=None):
        with store.db() as c:
            if run:
                c.execute("INSERT INTO runs VALUES(1,'RssSync',?,?,'Observed')",run)
            service = c.execute("SELECT * FROM services WHERE id=1").fetchone()
        with patch("app.recovery.check_identity"), patch.object(ctl,"client") as client, patch.object(ctl,"fetch",return_value=commands), \
             patch.object(ctl,"now",return_value=at):
            ctl.reconcile(service)
            client.return_value.__enter__.return_value.post.assert_not_called()

    def report(self, at, hours=24):
        with store.db() as c:
            before = c.total_changes
            result = health.report(c,at,hours)
            self.assertEqual(c.total_changes,before)
            self.assertNotIn("redacted-provider-content",json.dumps(result))
            return result

    def test_ack_running_completed_and_restart(self):
        self.assertIsNone(self.report(stamp())["rows"][0]["adherence"])
        self.dispatch()
        due = self.due
        self.assertEqual(self.report(due+2)["executions"][0]["state"],"Accepted")
        self.observe(due+5,[command(due,"started")])
        self.assertEqual(self.report(due+5)["executions"][0]["state"],"Running")
        self.observe(due+10,[command(due)],(due+4,due+9))
        store.init()
        result = self.report(due+11)
        record, = result["executions"]
        self.assertEqual((record["decision"],record["state"]),("Submitted","Completed"))
        self.assertEqual((record["dispatchDelay"],record["startDelay"],record["duration"]),(2,2,5))
        self.assertEqual(result["rows"][0]["adherence"],100)
        self.assertEqual(result["signals"],[])

    def test_failed_and_late(self):
        self.dispatch()
        self.observe(self.due+30,[command(self.due,"failed",start=23)])
        result = self.report(self.due+31)
        self.assertEqual(result["executions"][0]["state"],"Failed")
        self.assertEqual(result["rows"][0]["missed"],1)
        self.assertEqual({s["signal"] for s in result["signals"]},
                         {"Managed RSS run missed","RSS schedule drift"})

    def test_manual_match_without_ack_never_proves_dispatch(self):
        self.dispatch(lost=True)
        due = self.due
        self.observe(due+15,[command(due)],(due+4,due+9))
        result = self.report(due+15)
        row = result["rows"][0]
        self.assertEqual((row["expected"],row["unconfirmed"],row["completed"],row["fallback"]),(1,1,0,0))
        self.assertIn("RSS execution unconfirmed",{s["signal"] for s in result["signals"]})
        self.assertEqual(result["executions"][-1]["origin"],"Possible Managed")

    def test_wrong_id_and_expired_ack(self):
        self.dispatch()
        due = self.due
        self.observe(due+15,[command(due,number=12)],(due+4,due+9))
        self.refresh(due+310)
        result = self.report(due+310)
        self.assertEqual(result["rows"][0]["unconfirmed"],1)
        self.assertIn("Unexpected RSS execution",{s["signal"] for s in result["signals"]})

    def test_completion_after_pause_and_restart_requires_same_identity(self):
        self.dispatch()
        due = self.due
        with patch("app.recovery.check_identity"), patch.object(ctl,"clients",return_value={"1":"1"}),patch.object(ctl,"write_interval"), \
             patch.object(ctl,"fetch",return_value={"rssSyncInterval":30}), \
             patch.object(ctl,"now",return_value=due+3):
            ctl.switch("restore",self.plan["version"])
        store.init()
        from app import recovery
        info = {"instanceName":"Test instance","appName":"Radarr"}
        with store.db() as c:
            c.execute("UPDATE services SET url='http://fixture' WHERE id=1")
            c.execute("INSERT OR REPLACE INTO service_identity VALUES(1,?)",(recovery.identity(info,"http://fixture"),))
            service = c.execute("SELECT * FROM services WHERE id=1").fetchone()
        with patch.object(ctl,"client") as client, patch.object(ctl,"fetch") as fetch, \
             patch.object(ctl,"now",return_value=due+12):
            fetch.return_value = dict(info,instanceName="Different")
            ctl.reconcile(service)
            self.assertEqual(fetch.call_count,1)
            self.assertEqual(self.report(due+12)["rows"][0]["completed"],0)
            fetch.side_effect = [info,[command(due)]]
            ctl.reconcile(service)
            self.assertEqual(self.report(due+12)["rows"][0]["completed"],1)
            client.return_value.__enter__.return_value.post.assert_not_called()
            client.return_value.__enter__.return_value.put.assert_not_called()

    def test_changed_connection_cannot_claim_old_command(self):
        self.dispatch()
        with store.db() as c:
            c.execute("UPDATE services SET revision='new' WHERE id=1")
        with patch.object(ctl,"client") as client,patch.object(ctl,"now",return_value=self.due+15):
            with store.db() as c:
                service = c.execute("SELECT * FROM services WHERE id=1").fetchone()
            ctl.reconcile(service)
            client.assert_not_called()
        self.assertEqual(self.report(self.due+15)["rows"][0]["completed"],0)

    def test_blackout_native_fallback_and_missed_slot_across_restart(self):
        due = stamp("02:25")
        self.refresh(due)
        store.init()
        rss.tick(due+20)
        self.observe(due+25,[command(due,trigger="scheduled")],(due+4,due+9))
        result = self.report(due+25)
        row = result["rows"][0]
        self.assertEqual((row["missed"],row["fallback"],row["blackout"],row["expected"]),(1,1,1,1))
        self.assertEqual(row["adherence"],0)
        self.assertIn("Native fallback detected",{s["signal"] for s in result["signals"]})
        self.assertEqual(result["executions"][1]["state"],"Blackout")
        # Blackout end is an allowed start, even with no scheduler decision.
        later = self.report(stamp("02:56"))["rows"][0]
        self.assertEqual((later["expected"],later["missed"]),(2,2))

    def test_stale_peer_and_changed_backup_timer(self):
        self.plan["rules"]["2"] = dict(self.plan["rules"]["1"],kind="Sonarr",minutes=[5])
        self.plan["fallback"]["2"] = 75
        ctl.record(self.plan)
        self.refresh(self.due,interval=20)
        rss.tick(self.due)
        result = self.report(self.due+1)
        self.assertEqual({s["signal"] for s in result["signals"]},
                         {"Backup timer changed","Managed RSS run missed","Scheduler degraded"})
        self.assertIn("Stale collection · Sonarr",result["executions"][0]["reason"])
        self.assertTrue(result["rows"][0]["incomplete"])

    def test_revisions_and_recovery_boundaries(self):
        self.dispatch()
        switched = stamp("02:15")
        plan = dict(self.plan, version="second", activated=switched, since=switched)
        with store.db() as c:
            rss.store_plan(c,plan,switched,"Apply changes")
        ctl.record(dict(plan,mode="Recovery",pausedAt=stamp("02:30")))
        result = self.report(stamp("03:00"))
        self.assertEqual([(r["plan"],r["expected"],r["blackout"]) for r in result["rows"]],
                         [("second",0,1),(self.plan["version"],1,0)])

    def test_restore_verifies_every_service_before_exit(self):
        self.plan["rules"]["2"] = dict(self.plan["rules"]["1"],kind="Sonarr",minutes=[5])
        self.plan["fallback"]["2"] = 75
        self.plan["original"]["2"] = 15
        ctl.record(self.plan)
        intervals = {"1":30,"2":75}
        with patch("app.recovery.check_identity"), patch.object(ctl,"clients",return_value={"1":"1","2":"2"}), \
             patch.object(ctl,"write_interval"), patch.object(ctl,"now",return_value=stamp("02:15")), \
             patch.object(ctl,"fetch",side_effect=lambda key,path: {"rssSyncInterval":intervals[key]}):
            with self.assertRaises(ctl.Refused):
                ctl.switch("restore",self.plan["version"])
            store.init()
            with store.db() as c:
                partial = rss.read(c)
                self.assertEqual((partial["mode"],partial["restored"]),("Recovery",["1"]))
            intervals["2"] = 15
            ctl.switch("restore",self.plan["version"])
            with store.db() as c:
                self.assertEqual(rss.read(c)["mode"],"Dry Run")
                self.assertNotIn("pausedAt",rss.read(c))
