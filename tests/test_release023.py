"""Replay the reviewed timeline with synthetic services, snapshots and revisions."""
import json
import sqlite3
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from pydantic import ValidationError

from app import rss, rss_control, store
from rss_review import Review, fingerprint
from rss_fixture import ORIGINAL, WINDOW_START, MISSED, TIMEOUTS, replay


def historical_ok(c, stamp, review):
    """Evaluate the retired exception only against disposable historical evidence."""
    plan = rss.read(c)
    expected = {(sid, due):"Blackout" if excluded else "Would run"
                for sid, due, excluded in rss.slots(plan, plan["since"], stamp)}
    records = c.execute("SELECT * FROM rss_slots WHERE plan=?", (plan["version"],)).fetchall()
    if not review.verify(c, plan, stamp, expected, records):
        return False
    expected[review.unavailable] = "Unavailable"
    strict = rss.audit(c, stamp)
    return (strict["ready"] and not strict["late"] and
            expected == {(r["service"],r["due"]):r["outcome"] for r in records} and
            int(store.get(c,"rss_cursor","0")) == stamp//60*60)


class Release023(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.object(store, "ROOT", root))
        stack.enter_context(patch.object(store, "DB", root/"test.db"))
        stack.enter_context(patch.dict("os.environ", {"TZ":"Europe/Helsinki"}))
        stack.enter_context(patch("httpx.Client.send",side_effect=AssertionError))
        self.plan = replay(outages=True)
        self.review = Review(plan_sha256=fingerprint(self.plan), window_start=WINDOW_START,
                             unavailable=(2, MISSED), timeouts=TIMEOUTS)
        with store.db() as c:
            c.execute("INSERT INTO service_identity SELECT id,'synthetic' FROM services")
        stack.enter_context(patch("app.recovery.check_identity"))
        self.stamp = self.review.window_start
        self.version = self.plan["version"]
        self.intervals = ORIGINAL.copy()
        stack.enter_context(patch.object(rss_control,"now",return_value=self.stamp))
        stack.enter_context(patch.object(rss_control,"clients",return_value={i:i for i in ORIGINAL}))
        stack.enter_context(patch.object(rss_control,"fetch",side_effect=lambda sid,_: {"rssSyncInterval":self.intervals[sid]}))
        stack.enter_context(patch.object(rss_control,"check_idle"))
        self.write = stack.enter_context(patch.object(rss_control,"write_interval",
            side_effect=lambda sid,old,new:self.intervals.update({sid:new})))

    def test_retired_exception_never_authorizes_a_switch(self):
        with store.db() as c:
            result = rss.audit(c,self.stamp)
            self.assertFalse(result["ok"])
            self.assertTrue(historical_ok(c,self.stamp,self.review))
            self.assertEqual(result["gaps"],11)
            self.assertEqual(result["counts"],{"Would run":95,"Unavailable":1})
        with self.assertRaises(rss_control.Refused):
            rss_control.switch("activate",self.version,ORIGINAL)
        self.write.assert_not_called()
        with self.assertRaises(TypeError):
            rss_control.switch("activate",self.version,ORIGINAL,self.review)
        self.assertEqual(self.intervals,ORIGINAL)
        with store.db() as c:
            self.assertEqual(rss.read(c)["mode"],"Dry Run")
            self.assertEqual(c.execute("SELECT COUNT(*) FROM rss_slots").fetchone()[0],96)

    def test_invalid_or_unrelated_evidence(self):
        with self.assertRaises(ValidationError):
            Review.model_validate_json('{"override":true}')
        with store.db() as c:
            for stamp in (self.stamp-70,self.stamp-1,self.stamp+3600):
                c.execute("UPDATE services SET success=?",(stamp,))
                self.assertFalse(historical_ok(c,stamp,self.review))
            c.execute("UPDATE services SET success=?",(self.stamp,))
            for review in (self.review.model_copy(update={"plan_sha256":"0"*64}),
                           self.review.model_copy(update={"unavailable":(1,self.review.unavailable[1])}),
                           self.review.model_copy(update={"timeouts":self.review.timeouts[:-1]})):
                self.assertFalse(historical_ok(c,self.stamp,review))

    def test_preflight_is_rechecked_before_writes(self):
        for sql in [
            "INSERT INTO gaps SELECT * FROM gaps LIMIT 1",
            "UPDATE gaps SET until=until+1 WHERE service=2",
            "DELETE FROM gaps WHERE service=4",
            "UPDATE incident_details SET reason='Connection failed'",
            "UPDATE incidents SET closed=NULL WHERE id=1",
            "UPDATE incidents SET opened=opened+1 WHERE service=2",
            "INSERT INTO incidents(service,code,opened) VALUES(2,'Service unavailable',1736946000)",
            "UPDATE rss_slots SET outcome='Would run' WHERE outcome='Unavailable'",
            "UPDATE rss_slots SET outcome='Unavailable' WHERE service=4",
            "UPDATE rss_slots SET seen=due+16 WHERE service=1",
            "DELETE FROM rss_slots WHERE service=1",
            "UPDATE services SET revision='edited' WHERE id=4",
            "UPDATE services SET success=success-90 WHERE id=2",
            "UPDATE services SET error='Connection timed out' WHERE id=1",
            "UPDATE services SET enabled=0 WHERE id=4",
            "UPDATE settings SET v='0' WHERE k='rss_cursor'",
        ]:
            with self.subTest(sql=sql):
                with store.db() as c:
                    self.assertTrue(historical_ok(c,self.stamp,self.review))
                    baseline = sqlite3.connect(":memory:")
                    c.backup(baseline)
                    c.execute(sql)
                    self.assertFalse(historical_ok(c,self.stamp,self.review))
                with self.assertRaises(rss_control.Refused):
                    rss_control.switch("activate",self.version,ORIGINAL)
                self.write.assert_not_called()
                # Restore only this temporary test database for the next case.
                with store.db() as c:
                    baseline.backup(c)
                baseline.close()

    def test_other_service_unavailable_blocks_both_modes(self):
        due = self.stamp+300
        for mode in ("Dry Run","Managed"):
            with store.db() as c:
                store.put(c,"rss_plan",json.dumps({**self.plan,"mode":mode}))
                store.put(c,"rss_cursor",str(self.stamp))
                c.execute("DELETE FROM rss_slots WHERE due=?",(due,))
                c.execute("UPDATE services SET success=?",(due,))
                c.execute("UPDATE services SET error='Connection timed out' WHERE id=4")
            with patch.object(rss_control,"dispatch") as send:
                rss.tick(due)
                send.assert_not_called()
            with store.db() as c:
                self.assertEqual(tuple(c.execute("SELECT service,outcome FROM rss_slots WHERE due=?",(due,)).fetchone()),
                                 (2,"Unavailable"))

    def test_later_decisions_are_required(self):
        due = self.stamp+300
        with store.db() as c:
            c.execute("UPDATE services SET success=?",(due,))
            self.assertFalse(historical_ok(c,due,self.review))
        rss.tick(due)
        with store.db() as c:
            self.assertTrue(historical_ok(c,due,self.review))
            c.execute("UPDATE rss_slots SET outcome='Unavailable' WHERE due=?",(due,))
            self.assertFalse(historical_ok(c,due,self.review))
