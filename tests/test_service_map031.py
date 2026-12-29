"""Instance-level dependency discovery, correction and removal."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi import HTTPException
from pydantic import ValidationError

from app import alert_actions, main, service_map, sources, store


class ServiceMap(unittest.TestCase):
    def setUp(self):
        temp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(store, "ROOT", temp))
        self.enterContext(patch.object(store, "DB", temp / "lab.db"))
        self.stamp = 1800000000
        self.enterContext(patch.object(main, "now", side_effect=lambda: self.stamp))
        store.init()
        with store.db() as c:
            for i, kind in enumerate(("Sonarr", "Sonarr", "qBittorrent", "Prowlarr", "Byparr",
                                      "Jellyfin", "qBittorrent"), 1):
                snap = {}
                if i < 3:
                    snap = dict(queue=[dict(ref="PRIVATE_ID")])
                if i == 3:
                    snap = dict(torrents={"PRIVATE_ID": {}})
                c.execute("""INSERT INTO services(kind,name,enabled,checked,success,snapshot,url)
                             VALUES(?,?,1,?,?,?,'https://private.invalid')""",
                          (kind, kind+str(i), self.stamp, self.stamp, json.dumps(snap)))
            c.executemany("""INSERT INTO prowlarr_queries(service,remote,at,indexer,source,origin,kind,category)
                             VALUES(4,?,?,1,'Sonarr',?,'RSS','Unknown')""",
                          [(1, self.stamp-10, 1), (2, self.stamp-5, None)])

    @staticmethod
    def links(data):
        return {(r["source"], r["target"]): r for r in data["links"]}

    def change(self, source, target, mode, old=None):
        data = old or main.dependency_map()
        return main.update_map(service_map.Change(
            source=source, target=target, mode=mode, revision=data["revision"]))

    def test_unsafe_plugin_task_names_do_not_replace_the_rss_timer(self):
        names = ["RssSync", "http://private.invalid/?title=x", "ApiKey PRIVATE", "sync PRIVATE"]
        tasks = sources.tasks([{"taskName": name} for name in names], credential="private")
        self.assertEqual([task["key"] for task in tasks], ["RssSync"])

    def test_exact_shared_transfer_and_ambiguous_search(self):
        data = main.dependency_map()
        self.assertEqual(set(self.links(data)), {(1, 3), (2, 3), (1, 4)})
        self.assertEqual(data["uncertain"][0]["candidates"], [1, 2])
        self.assertEqual(self.links(data)[1, 4]["observed"], self.stamp-10)
        self.assertNotIn("private", json.dumps(data).lower())
        with store.db() as c:
            c.execute("UPDATE services SET snapshot=(SELECT snapshot FROM services WHERE id=3) WHERE id=7")
        data = main.dependency_map()
        self.assertEqual(set(self.links(data)), {(1, 4)})
        self.assertEqual([u["candidates"] for u in data["uncertain"] if u["direction"] == "Outgoing"],
                         [[3, 7], [3, 7]])

    def test_correction_is_local_and_reversible(self):
        old = main.dependency_map()
        new = self.change(1, 4, "Excluded", old)
        self.assertEqual(self.links(new)[1, 4]["mode"], "Excluded")
        self.assertTrue(self.links(new)[1, 4]["evidence"])
        with self.assertRaises(HTTPException) as stale:
            self.change(1, 4, "Required", old)
        self.assertEqual(stale.exception.status_code, 409)
        self.change(4, 5, "Optional")
        store.init()
        self.assertEqual(self.links(main.dependency_map())[4, 5]["mode"], "Optional")
        automatic = self.links(self.change(4, 5, "Automatic"))[4, 5]
        self.assertEqual(automatic["mode"], "Automatic")
        self.assertEqual(automatic["updated"], self.stamp)
        self.assertIsNone(automatic["observed"])
        self.assertIsNone(automatic["evidence"])
        self.assertEqual(self.links(self.change(1, 4, "Automatic"))[1, 4]["mode"], "Automatic")
        with store.db() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM prowlarr_queries").fetchone()[0], 2)
            for table in ("rss_slots", "outbox", "incidents"):
                self.assertEqual(c.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0)

    def test_suggestions_require_exact_missing_endpoints_without_activity(self):
        with store.db() as c:
            c.execute("DELETE FROM prowlarr_queries")
            c.execute("UPDATE services SET snapshot='{}'")
            for kind in ("Radarr", "Whisparr", "Prowlarr", "Byparr"):
                c.execute("INSERT INTO services(kind,name,enabled) VALUES(?,?,1)", (kind, kind+"Extra"))

        def pairs(data):
            suggestions = data["suggestions"]
            result = {(s["source"], s["target"]): s["mode"] for s in suggestions}
            self.assertEqual(len(result), len(suggestions))
            return result

        expected = {(source, target): "Required"
                    for source in (1, 2, 8, 9) for target in (4, 10, 3, 7)}
        expected.update({(source, target): "Optional" for source in (4, 10) for target in (5, 11)})
        original = main.dependency_map()
        self.assertEqual(pairs(original), expected)
        self.assertEqual(original["links"], [])
        self.assertEqual(main.dependency_map()["revision"], original["revision"])
        for source, target, mode in ((2, 4, "Excluded"), (8, 7, "Required"),
                                     (10, 11, "Optional"), (1, 3, "Automatic")):
            saved = self.change(source, target, mode)
            expected.pop((source, target))
            self.assertEqual(pairs(saved), expected)
            self.assertEqual(self.links(saved)[source, target]["mode"], mode)
        with store.db() as c:
            c.execute("DELETE FROM services WHERE id=10")
        self.assertEqual(pairs(main.dependency_map()), {p: m for p, m in expected.items() if 10 not in p})

    def test_three_automatic_pairs_follow_independent_transfer_evidence(self):
        with store.db() as c:
            for sid, kind, token in ((1, "Radarr", "PRIVATE_ID"), (2, "Sonarr", "PRIVATE_2"),
                                     (6, "Whisparr", "PRIVATE_6")):
                c.execute("UPDATE services SET kind=?,snapshot=? WHERE id=?",
                          (kind, json.dumps({"queue": [{"ref": token}]}), sid))
        observed = self.links(main.dependency_map())[1, 3]
        self.assertIsNone(observed["updated"])
        self.assertTrue(observed["observed"])
        for sid in (1, 2, 6):
            data = self.change(sid, 3, "Automatic")
            self.assertEqual(self.links(data)[sid, 3]["updated"], self.stamp)
        saved = data["revision"]
        for matching in ((1,), (1, 2), (2, 6), (), (1,)):
            self.stamp += 1
            with store.db() as c:
                torrents = {"PRIVATE_ID" if sid == 1 else f"PRIVATE_{sid}": {} for sid in matching}
                c.execute("UPDATE services SET snapshot=?,checked=? WHERE id=3",
                          (json.dumps(dict(torrents=torrents)), self.stamp))
            store.init()
            data = main.dependency_map()
            self.assertEqual(data["revision"], saved)
            self.assertNotIn("PRIVATE", json.dumps(data))
            self.assertEqual([link["source"] for link in data["links"] if link["target"] == 3],
                             [1, 2, 6])
            for sid in (1, 2, 6):
                row = self.links(data)[sid, 3]
                self.assertEqual(row["mode"], "Automatic")
                self.assertEqual(bool(row["observed"]), sid in matching)
                self.assertEqual(bool(row["evidence"]), sid in matching)
                if sid not in matching:
                    self.assertNotIn(row["state"], ("Degraded", "Failed"))
        with store.db() as c:
            c.execute("UPDATE services SET snapshot='{}' WHERE id IN (1,2,6)")
        self.assertEqual(self.change(1, 3, "Automatic")["revision"], saved)
        self.assertEqual({s for s, t in self.links(main.dependency_map()) if t == 3}, {1, 2, 6})

    def test_stalled_acknowledgement_is_neutral_for_this_occurrence_only(self):
        def check(state, label=False):
            data = main.dependency_map()
            node = next(n for n in data["nodes"] if n["id"] == 1)
            self.assertEqual(node["state"], state)
            self.assertEqual(bool(node.get("acknowledged")), label)
            self.assertEqual(self.links(data)[1, 3]["state"], state)

        def acknowledge(incident, action="acknowledge"):
            with store.db() as c:
                rev = alert_actions.revision(alert_actions.lookup(c, incident))
                change = alert_actions.Change(revision=rev, action=action)
                alert_actions.change_action(c, incident, change, self.stamp)

        with store.db() as c:
            iid = c.execute("INSERT INTO incidents(service,code,opened) VALUES(1,'Stalled download',?)",
                            (self.stamp,)).lastrowid
        check("Degraded")
        acknowledge(iid)
        check("Healthy", True)
        acknowledge(iid, "unacknowledge")
        check("Degraded")
        acknowledge(iid)
        with store.db() as c:
            c.execute("INSERT INTO incident_dismissals VALUES(?,?)", (iid, self.stamp))
        store.init()
        check("Healthy")
        with store.db() as c:
            self.assertIsNone(c.execute("SELECT closed FROM incidents WHERE id=?", (iid,)).fetchone()[0])
            second = c.execute("INSERT INTO incidents(service,code,opened) VALUES(1,'Queue warning',?)",
                               (self.stamp,)).lastrowid
        acknowledge(second)
        check("Degraded")
        with store.db() as c:
            c.execute("UPDATE incidents SET closed=? WHERE id=?", (self.stamp+1, second))
            c.execute("UPDATE services SET error='PRIVATE_ERROR' WHERE id=1")
        check("Failed")
        with store.db() as c:
            c.execute("UPDATE services SET error=NULL WHERE id=1")
            c.execute("UPDATE incidents SET closed=? WHERE id=?", (self.stamp+2, iid))
        check("Healthy")
        with store.db() as c:
            c.execute("INSERT INTO incidents(service,code,opened) VALUES(1,'Stalled download',?)",
                      (self.stamp+3,))
        check("Degraded")
        with store.db() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM incidents").fetchone()[0], 3)
            self.assertEqual(c.execute("SELECT count(*) FROM outbox").fetchone()[0], 0)
            self.assertFalse(c.execute("PRAGMA foreign_key_check").fetchall())

    def test_status_age_disabled_and_failure_do_not_propagate(self):
        self.change(4, 5, "Required")
        with store.db() as c:
            c.execute("UPDATE services SET error='PRIVATE_ERROR' WHERE id=5")
            c.execute("UPDATE services SET checked=checked-90 WHERE id=6")
            c.execute("UPDATE services SET enabled=0 WHERE id=7")
            c.execute("INSERT INTO incidents(service,code,opened) VALUES(2,'Queue warning',?)", (self.stamp,))
            c.execute("UPDATE prowlarr_queries SET at=at-86400")
        data = main.dependency_map()
        self.assertEqual([n["state"] for n in data["nodes"]],
                         ["Healthy", "Degraded", "Healthy", "Healthy", "Failed", "Unknown", "Unknown"])
        self.assertEqual(self.links(data)[4, 5]["state"], "Failed")
        self.assertEqual(self.links(data)[1, 4]["state"], "Unknown")
        self.assertTrue(self.links(data)[1, 4]["stale"])
        self.assertNotIn("PRIVATE", json.dumps(data))

    def test_missing_timeout_counter_does_not_imply_healthy(self):
        node = main.dependency_map()["nodes"][4]
        self.assertEqual(node["state"], "Degraded")
        self.assertIn("408", node["reason"])

    def test_failed_or_stale_poll_does_not_refresh_transfer_evidence(self):
        with store.db() as c:
            c.execute("UPDATE services SET error='Failed',success=checked-120 WHERE id=3")
        for age in (0, 100):
            self.stamp += age
            link = self.links(main.dependency_map())[1, 3]
            self.assertTrue(link["stale"])
            self.assertEqual(link["observed"], 1800000000-120)

    def test_invalid_deleted_or_renamed_instances(self):
        for target in (1, 88):
            with self.assertRaises(HTTPException) as bad:
                self.change(1, target, "Optional")
            self.assertEqual(bad.exception.status_code, 400)
        for target in (True, -1, 2**64):
            with self.assertRaises(ValidationError):
                self.change(1, target, "Required")
        before = self.change(1, 5, "Optional")
        with store.db() as c:
            c.execute("UPDATE services SET name='Renamed' WHERE id=1")
        with self.assertRaises(HTTPException) as stale:
            self.change(1, 5, "Required", before)
        self.assertEqual(stale.exception.status_code, 409)
        with store.db() as c:
            c.execute("DELETE FROM services WHERE id=1")
            self.assertFalse(c.execute("PRAGMA foreign_key_check").fetchall())
        data = main.dependency_map()
        self.assertEqual(set(self.links(data)), {(2, 3)})
        self.assertEqual(data["uncertain"][0]["candidates"], [2])
