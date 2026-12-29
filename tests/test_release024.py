"""Managed editing with isolated, synthetic timers."""
from contextlib import ExitStack
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch, MagicMock
import tempfile
import datetime as dt

from app import rss, rss_control as ctl, rss_edit as edit, store
from rss_fixture import FALLBACK, ORIGINAL, replay, WINDOW_START


class Managed(TestCase):
    def setUp(self):
        stack=ExitStack()
        self.addCleanup(stack.close)
        root=Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.object(store,"ROOT",root))
        stack.enter_context(patch.object(store,"DB",root/"test.db"))
        stack.enter_context(patch.dict("os.environ",{"TZ":"Europe/Helsinki"}))
        stack.enter_context(patch("httpx.Client.send",side_effect=AssertionError))
        plan=replay()
        self.stamp=WINDOW_START
        with store.db() as c:
            c.execute("INSERT INTO service_identity SELECT id,'synthetic' FROM services")
        stack.enter_context(patch("app.recovery.check_identity"))
        self.timers=ORIGINAL.copy()
        for module in (edit,ctl):
            stack.enter_context(patch.object(module,"now",side_effect=lambda:self.stamp))
        stack.enter_context(patch.object(ctl,"clients",return_value={i:i for i in ORIGINAL}))
        stack.enter_context(patch.object(ctl,"fetch",side_effect=lambda sid,_:{"rssSyncInterval":self.timers[sid]}))
        self.idle=stack.enter_context(patch.object(ctl,"check_idle",return_value={
            "lastExecution":dt.datetime.fromtimestamp(self.stamp-300,dt.timezone.utc).isoformat()}))
        self.write=stack.enter_context(patch.object(ctl,"write_interval",side_effect=self.set_timer))
        ctl.switch("activate",plan["version"],ORIGINAL)
        self.write.reset_mock()
        self.req=edit.Request(action="apply",version=plan["version"],draft=rss.Settings(
            version=plan["version"],enabled=True,windows=plan["windows"],
            rules=[dict(service=int(i),minutes="05,35" if i=="2" else rss.DEFAULTS[r["kind"]])
                   for i,r in plan["rules"].items()]))

    def set_timer(self,sid,old,new):
        self.assertIn(self.timers[sid],(old,new))
        self.timers[sid]=new

    def test_preview_apply_restore_pause(self):
        before=edit.execute(self.req.model_copy(update={"action":"test"}))
        self.assertEqual((before["spacing"],before["hourly"],before["daily"]),(10,6,142))
        self.write.assert_not_called()
        result=edit.execute(self.req)
        self.write.assert_called_once_with("2",45,75)
        self.assertEqual(self.timers,dict(FALLBACK,**{"2":75}))
        with self.assertRaises(edit.Invalid):
            edit.execute(self.req)
        self.assertTrue(result["previous"])
        previous=edit.execute(edit.Request(action="previous",version=result["version"]))
        self.assertEqual(previous["daily"],190)
        restored=edit.execute(edit.Request(action="restore",version=result["version"]))
        self.assertEqual(self.timers,FALLBACK)
        paused=edit.execute(edit.Request(action="pause",version=restored["version"]))
        self.assertEqual(self.timers,ORIGINAL)
        self.assertEqual(paused["mode"],"Dry Run")
        self.assertEqual(len(paused["recent"]),96)
        self.assertEqual(len(paused["history"]),5)
        with self.assertRaises(ctl.Refused):
            edit.execute(edit.Request(action="activate",version=paused["version"],original=ORIGINAL))

    def test_new_minutes_or_services_or_windows_need_rehearsal(self):
        for minutes in ["00,35","05,15","05,35,35","05,36","35,05,50,20"]:
            req=self.req.model_copy(deep=True)
            req.draft.rules[1].minutes=minutes
            with self.assertRaises(edit.Invalid):
                edit.execute(req)
        req=self.req.model_copy(deep=True)
        req.draft.windows=""
        with self.assertRaises(edit.Invalid):
            edit.execute(req)
        self.req.draft.rules.pop()
        with self.assertRaises(edit.Invalid):
            edit.execute(self.req)
        self.write.assert_not_called()

    def test_drift_and_unavailability(self):
        self.timers["1"]=30
        with self.assertRaises(edit.Invalid):
            edit.execute(self.req)
        self.timers.update(FALLBACK)
        with store.db() as c:
            c.execute("UPDATE services SET error='offline' WHERE id=4")
        with self.assertRaises(edit.Invalid):
            edit.execute(self.req)
        self.write.assert_not_called()

    def test_older_install_history_and_due_restore(self):
        with store.db() as c:
            c.execute("DELETE FROM settings WHERE k='rss_history'")
        result=edit.execute(self.req)
        self.assertEqual(result["history"][1]["action"],"Previous schedule")
        self.idle.return_value={"lastExecution":dt.datetime.fromtimestamp(self.stamp-3000,dt.timezone.utc).isoformat()}
        with self.assertRaises(edit.Invalid):
            edit.execute(edit.Request(action="restore",version=result["version"]))
        self.assertEqual(self.timers["2"],75)

    def test_slot_guard(self):
        self.stamp+=240
        with store.db() as c:
            c.execute("UPDATE services SET success=?",(self.stamp,))
        rss.tick(self.stamp)
        with self.assertRaises(edit.Invalid):
            edit.execute(self.req)
        self.write.assert_not_called()

    def test_lost_put_restores_previous(self):
        def fail(sid,old,new):
            self.set_timer(sid,old,new)
            if old!=new and new==75:
                raise TimeoutError
        self.write.side_effect=fail
        with self.assertRaises(edit.Invalid):
            edit.execute(self.req)
        with store.db() as c:
            self.assertEqual(rss.read(c)["mode"],"Managed")
            self.assertEqual(rss.read(c)["version"],self.req.version)
        self.assertEqual(self.timers,FALLBACK)

    def test_recovery_accepts_both_known_intervals(self):
        def fail(sid,old,new):
            if new==75:
                self.set_timer(sid,old,new)
            raise TimeoutError
        self.write.side_effect=fail
        with self.assertRaises(edit.Invalid):
            edit.execute(self.req)
        with store.db() as c:
            self.assertEqual(rss.read(c)["mode"],"Recovery")
        self.write.side_effect=self.set_timer
        edit.execute(edit.Request(action="pause",version=self.req.version))
        self.assertEqual(self.timers,ORIGINAL)

    def test_lost_ack_keeps_original_evidence(self):
        due=self.stamp-60
        with store.db() as c:
            row=c.execute("SELECT * FROM services WHERE id=2").fetchone()
            c.execute("INSERT INTO rss_slots VALUES(2,?,?,?,'Unconfirmed')",(due,due,self.req.version))
            c.execute("INSERT INTO runs VALUES(2,'RssSync',?,?,'Observed')",(due+10,due+35))
        def iso(t):
            return dt.datetime.fromtimestamp(due+t,dt.timezone.utc).isoformat()
        cmd=dict(name="RssSync",status="completed",trigger="manual",id=2,queued=iso(9),started=iso(10),ended=iso(35))
        api=MagicMock()
        with patch.object(ctl,"client",return_value=api),patch.object(ctl,"fetch") as fetch:
            for records in [[],[cmd,cmd],[dict(cmd,trigger="scheduled")],[dict(cmd,status="failed")],[dict(cmd,ended=iso(34))]]:
                fetch.return_value=records
                ctl.reconcile(row)
                with store.db() as c:
                    self.assertFalse(c.execute("SELECT * FROM rss_confirmations").fetchall())
            fetch.return_value=[cmd]
            ctl.reconcile(row)
            ctl.reconcile(row)
            with store.db() as c:
                item=rss.report(c,self.stamp)["recent"][0]
                self.assertEqual(item["outcome"],"Unconfirmed")
                self.assertTrue(item["observed"])
            api.__enter__.return_value.post.assert_not_called()
