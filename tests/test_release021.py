import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo
from pydantic import ValidationError
from app import rss, schedule, store

ZONE = ZoneInfo("Europe/Helsinki")


def stamp(clock="01:50",day="2026-12-23"):
    return int(dt.datetime.fromisoformat(day+"T"+clock).replace(tzinfo=ZONE).timestamp())


class Release021(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for p in (patch.object(store,"ROOT",Path(tmp.name)),
                  patch.object(store,"DB",Path(tmp.name)/"test.db"),
                  patch.dict("os.environ",{"TZ":str(ZONE)})):
            p.start()
            self.addCleanup(p.stop)
        store.init()
        with store.db() as c:
            store.put(c, "operating_mode", "scheduling")
        with store.db() as c:
            for kind in (*rss.DEFAULTS,"Jellyfin"):
                snap=json.dumps({"tasks":[{"key":"RssSync","interval":15,"next":stamp()+60}]})
                c.execute("""INSERT INTO services(kind,name,revision,enabled,snapshot,success)
                             VALUES(?,?,?,1,?,?)""",(kind,kind,"v1",snap,stamp()))

            c.execute("INSERT INTO service_identity SELECT id,'synthetic' FROM services WHERE kind!='Jellyfin'")

    def settings(self,**changes):
        args=dict(version="",enabled=True,windows="01:55-02:15",
                  rules=[dict(service=i,minutes=m) for i,m in enumerate(rss.DEFAULTS.values(),1)])
        return rss.Settings(**{**args,**changes})

    def configure(self,**changes):
        with store.db() as c:
            rss.save(c,self.settings(**changes),stamp())
            return rss.read(c)

    def test_default_and_validation(self):
        with store.db() as c:
            self.assertEqual(rss.report(c,stamp())["mode"],"Off")
        for spec in ("24:00-01:00","00:00-00:00","01:55-02:15,","00:00-23:59"):
            with self.assertRaises(ValueError):
                self.configure(windows=spec)
        for a,b in (("58","01"),("15","15"),("20","60"),("02,58","30"),("12,12","30")):
            with self.assertRaises(ValueError):
                self.configure(rules=[dict(service=1,minutes=a),dict(service=2,minutes=b)])
        with self.assertRaises(ValueError):
            self.configure(rules=[dict(service=4,minutes="35")])
        with self.assertRaises(ValidationError):
            self.configure(mode="Managed")
        self.configure()
        with self.assertRaises(ValueError):
            self.configure()

    def test_full_day_with_restart_no_network(self):
        plan=self.configure()
        start=stamp()
        with patch("httpx.Client.send",side_effect=AssertionError),patch("httpx.AsyncClient.send",side_effect=AssertionError):
            for sid,due,excluded in rss.slots(plan,start,start+86400):
                with store.db() as c:
                    c.execute("UPDATE services SET success=?",(due,))
                rss.tick(due+1)
                store.init()
                rss.tick(due+2)
        with store.db() as c:
            result=rss.audit(c,start+86400+3)
            self.assertTrue(result["ok"])
            self.assertEqual(result["counts"],{"Would run":190,"Blackout":2})
            rows=c.execute("SELECT service,due FROM rss_slots WHERE outcome='Blackout' ORDER BY due").fetchall()
            self.assertEqual(list(map(tuple,rows)),[(3,stamp("01:55")),(2,stamp("02:05"))])
            self.assertEqual(c.execute("SELECT outcome FROM rss_slots WHERE due=?",(stamp("02:15"),)).fetchone()[0],"Would run")
            c.execute("DELETE FROM rss_slots WHERE due=?",(stamp("01:55"),))
            self.assertFalse(rss.audit(c,start+86400+3)["ok"])

    def test_skip_missed_and_stale(self):
        self.configure()
        rss.tick(stamp("02:15"))
        with store.db() as c:
            self.assertEqual(rss.audit(c,stamp("02:15"))["counts"],{"Missed":2,"Unavailable":1})
            self.assertFalse(rss.audit(c,stamp("02:15"))["ok"])
            self.assertNotIn("revision",json.dumps(rss.report(c,stamp("02:15"))))

    def test_midnight_and_dst(self):
        windows=rss.periods("23:55-00:05, 14:31-14:35")
        self.assertTrue(all(rss.blocked(t,windows) for t in ("00:00","23:55","14:33")))
        self.assertFalse(rss.blocked("00:05",windows))
        plan=self.configure(windows="")
        for start,end,hours in (("2026-03-29","2026-03-30",23),("2026-10-25","2026-10-26",25)):
            jobs=list(rss.slots(plan,stamp("00:00",start),stamp("00:00",end)))
            self.assertEqual(len(set(jobs)),8*hours)

    def test_disable_and_no_backfill(self):
        plan=self.configure()
        self.configure(version=plan["version"],enabled=False)
        rss.tick(stamp("03:00"))
        with store.db() as c:
            self.assertFalse(rss.report(c,stamp())["recent"])

    def test_native_wait_after_finish(self):
        with store.db() as c,patch.object(schedule,"now",return_value=stamp()):
            c.execute("UPDATE services SET enabled=0 WHERE id=4")
            for sid in (1,2,3):
                c.execute("INSERT INTO runs VALUES(?,?,?,?,?)",(sid,"RssSync",stamp()-60,stamp(),"Observed"))
            # 60 s execution + 900 s native wait = 90 runs per day.
            self.assertEqual(schedule.calculate(c,1,0,"")["baseline"]["concurrent"],5400)

    def test_managed_gate_and_rollback(self):
        from app import rss_control as control, main
        from fastapi import HTTPException
        plan=self.configure()
        self.assertEqual(control.minimum_fallbacks(plan),{"1":45,"2":45,"3":75})
        original={"1":30,"2":15,"3":30}
        intervals=original.copy()
        changed=[]
        def write(sid,previous,after):
            if sid=="2" and after==45:
                raise control.Refused()
            self.assertIn(intervals[sid],(previous,after))
            intervals[sid]=after
            changed.append(sid)
        def config(sid,path):
            return {"rssSyncInterval":intervals[sid]}
        finish=stamp("16:00")
        with patch("app.recovery.check_identity"), patch.object(control,"clients",return_value={i:i for i in original}), \
             patch.object(control,"check_idle"),patch.object(control,"fetch",side_effect=config), \
             patch.object(control,"now",return_value=finish),patch.object(control,"write_interval",side_effect=write):
            with self.assertRaises(control.Refused):
                control.switch("activate",plan["version"],original)
            self.assertFalse(changed)
            for _,due,_ in rss.slots(plan,plan["since"],finish):
                with store.db() as c:
                    c.execute("UPDATE services SET success=?",(due,))
                rss.tick(due)
            with store.db() as c:
                c.execute("UPDATE services SET success=?",(finish,))
            rss.tick(finish)
            with self.assertRaises(control.Refused):
                control.switch("activate",plan["version"],original)
            self.assertTrue(changed)
            self.assertEqual(intervals,original)
            with store.db() as c:
                self.assertEqual(rss.read(c)["mode"],"Dry Run")
            plan["mode"]="Recovery"
            control.record(plan)
            with self.assertRaises(HTTPException):
                main.delete(1)
            with self.assertRaises(ValueError):
                self.configure(version=plan["version"])

    def test_active_command_and_ambiguous_post(self):
        from app import rss_control as control
        from unittest.mock import Mock
        plan=self.configure(windows="")
        original={"1":30,"2":15,"3":30}
        plan.update(mode="Managed",fallback=original)
        control.record(plan)
        api=Mock()
        api.post.side_effect=TimeoutError
        with patch("app.recovery.check_identity"), patch.object(control,"clients",return_value={k:api for k in original}), \
             patch.object(control,"fetch",return_value={"rssSyncInterval":30}):
            with patch.object(control,"check_idle",side_effect=control.Refused()):
                due=stamp("01:55")
                with store.db() as c:
                    c.execute("UPDATE services SET success=?",(due,))
                rss.tick(due)
                self.assertFalse(api.post.called)
            with patch.object(control,"check_idle"),patch.object(control,"fetch",return_value={"rssSyncInterval":30}):
                plan["fallback"]={k:30 for k in original}
                control.record(plan)
                due=stamp("02:05")
                with store.db() as c:
                    c.execute("UPDATE services SET success=?",(due,))
                with patch.object(control,"now",return_value=due):
                    rss.tick(due)
                    rss.tick(due+1)
                    control.dispatch(plan["version"],2,due)
                self.assertEqual(api.post.call_count,1)
                with store.db() as c:
                    self.assertEqual([x[0] for x in c.execute("SELECT outcome FROM rss_slots ORDER BY due")],
                                     ["Blocked","Unconfirmed"])
