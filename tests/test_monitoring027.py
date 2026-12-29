"""0.2.7 monitoring and review contracts on disposable, synthetic stores."""

import asyncio
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fastapi import HTTPException, Response
import httpx

from app import collector, diagnostics, main, rss, rss_health, store


def source(c, sid=1):
    return c.execute("SELECT * FROM services WHERE id=?", (sid,)).fetchone()


def add_service(c, sid, name, stamp, kind="Sonarr"):
    c.execute("""INSERT INTO services(id,name,kind,url,token,revision,enabled,checked,success)
                 VALUES(?,?,?,?,?,?,1,?,?)""",
              (sid, name, kind, f"http://fixture.invalid/{sid}", store.crypto().encrypt(b"synthetic"),
               f"revision-{sid}", stamp, stamp))


def sample(stamp):
    return dict(version="4.0", total=0, queue=[],
                tasks=[dict(key="RssSync", start=stamp-41, end=stamp-21,
                            next=stamp+879, result="Observed", interval=15)],
                events=[dict(id=11, at=stamp-30, action="grabbed", ref="")])


class IsolatedStore(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.stamp = store.now()
        self.enterContext(patch.object(store, "ROOT", self.root))
        self.enterContext(patch.object(store, "DB", self.root / "test.db"))
        self.enterContext(patch.object(main, "ROOT", self.root))
        self.enterContext(patch.object(main, "sessions", {}))
        for module in (main, store, collector):
            self.enterContext(patch.object(module, "now", side_effect=lambda: self.stamp))


class Upgrade(IsolatedStore):
    def previous(self, panels=None):
        # A pre-monitoring database and matching key, without review triggers.
        (self.root / "secret.key").write_bytes(store.Fernet.generate_key())
        with store.db() as c:
            c.executescript(store.SCHEMA)
            store.migrate_channels(c)
            if panels is not None:
                store.put(c, "overview_panels", json.dumps(panels))
            add_service(c, 1, "North", self.stamp)

    def test_implicit_legacy_layout_and_old_observations(self):
        self.previous()
        with store.db() as c:
            collector.persist(c, source(c), sample(self.stamp))
        store.init()
        with store.db() as c:
            self.assertEqual(collector.overview_panels(c), ["speeds", "attention", "rss"])
            self.assertEqual(len(collector.view(c)["runs"]), 1)
            self.assertEqual(len(collector.view(c)["events"]), 1)
            # The first post-upgrade poll can return the same completed run.
            collector.persist(c, source(c), sample(self.stamp))
        self.assertEqual(main.review_activity()["total"], 0)
        self.stamp += 60
        with store.db() as c:
            collector.persist(c, source(c), sample(self.stamp))
        self.assertEqual(main.review_activity()["counts"]["runs"], 1)

    def test_existing_custom_layout_survives_upgrade_and_restart(self):
        layout = ["tasks", "events", "queue", "attention", "rss"]
        self.previous(layout)
        store.init()
        store.init()
        with store.db() as c:
            self.assertEqual(collector.overview_panels(c), layout)

    def test_explicit_cards_only_survives_upgrade_and_restart(self):
        self.previous([])
        store.init()
        store.init()
        with store.db() as c:
            self.assertEqual(collector.overview_panels(c), [])

    def test_first_install_layout_and_stale_device(self):
        store.init()
        default = ["speeds", "attention", "upcoming"]
        with store.db() as c:
            self.assertEqual(collector.overview_panels(c), default)
        layout = ["rss", "review", "upcoming"]
        main.save_overview(main.OverviewLayout(previous=default, panels=layout))
        with self.assertRaises(HTTPException) as stale:
            main.save_overview(main.OverviewLayout(previous=default, panels=[]))
        self.assertEqual(stale.exception.status_code, 409)
        store.init()
        with store.db() as c:
            self.assertEqual(collector.overview_panels(c), layout)
            self.assertEqual(json.loads(store.get(c, "overview_panels")), ["rss"])
            # Simulate saving a new selection on the earlier image.
            store.put(c, "overview_panels", '["tasks"]')
        store.init()
        with store.db() as c:
            self.assertEqual(collector.overview_panels(c), ["tasks"])


class Monitoring(IsolatedStore):
    def setUp(self):
        super().setUp()
        store.init()
        with store.db() as c:
            store.put(c, "operating_mode", "scheduling")
            add_service(c, 1, "North", self.stamp)
            add_service(c, 2, "West", self.stamp)

    def mark(self, through):
        return main.mark_reviewed(main.MarkReviewed(through=through))

    def test_empty_first_visit_local_namespace_and_restart(self):
        first = main.review_activity()
        self.assertIsNone(first["from"])
        self.assertEqual(first["total"], 0)
        self.assertFalse(first["truncated"])
        self.assertEqual(first["rows"], [])
        namespace = main.view()["reviewNamespace"]
        self.assertTrue(namespace)
        self.mark(first["through"])
        self.stamp += 45
        store.init()
        new = main.review_activity()
        self.assertEqual(new["from"], first["through"])
        self.assertEqual(new["started"], first["started"])
        self.assertEqual(new["total"], 0)
        self.assertEqual(main.view()["reviewNamespace"], namespace)
        self.assertIsNone(main.review_activity(after=0)["from"])

    def test_repeated_polls_do_not_duplicate_runs_or_events(self):
        for _ in range(3):
            with store.db() as c:
                for sid in (1, 2):
                    collector.persist(c, source(c, sid), sample(self.stamp))
        observed = main.review_activity()
        self.assertEqual(observed["total"], 4)
        self.assertEqual(observed["counts"]["runs"], 2)
        self.assertEqual(observed["counts"]["events"], 2)
        self.assertEqual({r["service"] for r in observed["rows"]}, {1, 2})
        self.mark(observed["through"])
        store.init()
        with store.db() as c:
            collector.persist(c, source(c), sample(self.stamp))
        self.assertEqual(main.review_activity()["total"], 0)

    def test_arrival_during_review_same_second_and_old_source_time(self):
        with store.db() as c:
            collector.persist(c, source(c), sample(self.stamp))
        first = main.review_activity()
        point = first["through"]
        with store.db() as c:
            late = sample(self.stamp)
            late["events"].append(dict(id=12, at=self.stamp-86400, action="downloadFailed",
                                       ref="a"*40))
            collector.persist(c, source(c), late)
        fixed = main.review_activity(after=0, before=point["seq"], until=point["at"])
        self.assertEqual(fixed, first)
        self.assertIsNone(main.review_activity()["from"])
        self.mark(point)
        remaining = main.review_activity()
        self.assertEqual(remaining["from"], point)
        self.assertEqual(remaining["total"], 1)
        self.assertEqual(remaining["rows"][0]["at"], self.stamp-86400)
        self.assertEqual(remaining["rows"][0]["detail"], "downloadFailed")
        self.assertNotIn("a"*40, json.dumps(remaining))
        self.mark(remaining["through"])
        local = main.review_activity(after=point["seq"], since=point["at"])
        self.assertEqual(local, remaining)
        with self.assertRaises(HTTPException) as conflict:
            self.mark(point)
        self.assertEqual(conflict.exception.status_code, 409)
        self.assertEqual(main.review_activity()["total"], 0)

    def test_review_paging_stays_fixed_and_does_not_mark(self):
        with store.db() as c:
            c.executemany("INSERT INTO events VALUES(1,?,?,'grabbed','')",
                          [(str(i), self.stamp-i) for i in range(215)])
        report = main.review_activity()
        self.assertEqual(report["total"], 215)
        with store.db() as c:
            c.execute("INSERT INTO events VALUES(2,'1',?,'grabbed','')", (self.stamp,))
        point = report["through"]
        pages = [main.review_activity(after=0, before=point["seq"], until=point["at"], offset=i)
                 for i in (0, 100, 200)]
        self.assertEqual([len(page["rows"]) for page in pages], [100, 100, 15])
        seqs = [r["seq"] for page in pages for r in page["rows"]]
        self.assertEqual(seqs, sorted(set(seqs), reverse=True))
        self.assertEqual(pages[0], report)
        self.assertEqual(main.review_activity()["total"], 216)
        self.assertIsNone(main.review_activity()["from"])

    def test_history_expiry_and_removed_instance_are_disclosed(self):
        with store.db() as c:
            collector.persist(c, source(c), sample(self.stamp))
        original = main.review_activity()["through"]
        with store.db() as c:
            c.execute("DELETE FROM events WHERE service=1")
        self.assertTrue(main.review_activity()["truncated"])
        self.mark(original)
        self.assertFalse(main.review_activity()["truncated"])
        old = main.review_activity(after=0, since=self.stamp-100)
        self.assertTrue(old["truncated"])
        with store.db() as c:
            collector.persist(c, source(c, 2), sample(self.stamp))
            revision = collector.edit_version(source(c, 2))
        main.delete(2, revision)
        report = main.review_activity()
        self.assertTrue(report["truncated"])
        self.assertEqual(report["total"], 0)
        self.assertEqual([s["name"] for s in main.view()["services"]], ["North"])
        with store.db() as c:
            self.assertIsNone(c.execute("PRAGMA foreign_key_check").fetchone())

    def test_review_incidents_dismissal_recovery_recurrence_and_split(self):
        with store.db() as c:
            s = source(c)
            incident = collector.incident(c, s, "Queue warning", True, reason="PRIVATE_RESPONSE")
            collector.incident(c, s, "Queue warning", True, reason="PRIVATE_RESPONSE")
        current = main.review_activity()
        self.assertEqual(current["counts"]["opened"], 1)
        self.assertEqual(current["unresolved"], 1)
        self.assertNotIn("PRIVATE_", json.dumps(current))
        self.mark(current["through"])
        main.visibility(incident, SimpleNamespace(method="POST"))
        self.assertEqual(main.review_activity()["total"], 0)
        self.assertEqual(main.review_activity()["unresolved"], 1)
        with store.db() as c:
            collector.incident(c, s, "Queue warning", False)
            repeated = collector.incident(c, s, "Queue warning", True)
            self.assertNotEqual(incident, repeated)
            collector.incident(c, s, diagnostics.GROUP, True)
            collector.reconcile_health(c, s, diagnostics.checks([{"source": "AllowedHostsCheck"}]), self.stamp)
        after = main.review_activity()
        self.assertEqual(after["counts"]["recovered"], 1)
        self.assertEqual(after["counts"]["opened"], 3)
        self.assertEqual(after["unresolved"], 2)
        self.assertEqual(after["from"], current["through"])

    def test_disabled_connection_is_not_a_recovery(self):
        with store.db() as c:
            s = source(c)
            collector.incident(c, s, "Service unavailable", True)
        self.mark(main.review_activity()["through"])
        draft = main.Service(id=s["id"], kind=s["kind"], name=s["name"], url=s["url"],
                             editVersion=collector.edit_version(s), enabled=False)
        asyncio.run(main.connect("save", draft))
        report = main.review_activity()
        self.assertEqual(report["unresolved"], 0)
        self.assertEqual(report["counts"]["recovered"], 0)
        self.assertFalse(main.view(service=1)["services"][0]["enabled"])

    def test_two_interruptions_in_one_second_have_unique_review_rows(self):
        with store.db() as c:
            for _ in range(2):
                collector.persist(c, source(c), {}, failure="Unavailable")
                collector.persist(c, source(c), sample(self.stamp))
            retained = c.execute("SELECT count(*) FROM gaps WHERE service=1").fetchone()[0]
        report = main.review_activity()
        self.assertEqual(retained, 2)
        self.assertEqual(report["counts"]["gaps"], retained)
        # Both raw reconnections survive. The second opens the 0.4.0
        # group, which is not a confirmed recovery until ten stable minutes.
        self.assertEqual(report["counts"]["opened"], 2)
        self.assertEqual(report["counts"]["recovered"], 1)
        self.assertEqual(len({r["seq"] for r in report["rows"]}), report["total"])
        group, = (i for i in main.view()["incidents"] if i["code"] == "Unstable connection")
        self.assertEqual(group["instability"]["state"], "Stabilizing")
        self.assertEqual(group["instability"]["transitions"],
                         [{"opened": self.stamp, "closed": self.stamp}] * 2)
        with store.db() as c:
            for _ in range(10):
                self.stamp += 60
                collector.persist(c, source(c), sample(self.stamp))
        stable = main.review_activity()
        self.assertEqual(stable["counts"]["opened"], 2)
        self.assertEqual(stable["counts"]["recovered"], 2)
        self.assertEqual(stable["counts"]["gaps"], retained)
        self.assertEqual(len({r["seq"] for r in stable["rows"]}), stable["total"])

    def test_skipped_rss_includes_blocked_transitions_once(self):
        outcomes = ["Blackout", "Missed", "Unavailable", "Paused", "Pending", "Would run",
                    "Sending", "Submitted", "Unconfirmed", "Blackout", "Unavailable"]
        plan = dict(tz=rss.timezone(), rules={})
        with store.db() as c:
            for i, status in enumerate(outcomes):
                due = self.stamp-i*60
                c.execute("INSERT INTO rss_slots VALUES(1,?,?,?,?)",
                          (due, self.stamp, "example", status))
                if i in (0, 1, 2, 4, 6, 7, 8):
                    rss_health.decision(c, plan, {}, 1, due, self.stamp, status)
        self.assertEqual(main.review_activity()["counts"]["skipped"], 3)
        with store.db() as c:
            for _ in range(2):
                c.execute("UPDATE rss_slots SET outcome='Blocked' WHERE due=?", (self.stamp-240,))
        report = main.review_activity()
        self.assertEqual(report["counts"]["skipped"], 4)
        self.assertEqual(report["counts"]["otherRss"], 3)
        self.assertEqual({r["detail"] for r in report["rows"] if r["kind"] == "skipped"},
                         {"Blocked", "Blackout", "Missed", "Unavailable"})
        self.assertEqual({r["detail"] for r in report["rows"] if r["kind"] == "otherRss"},
                         {"Paused", "Blackout", "Unavailable"})
        self.assertEqual(report["counts"]["runs"], 0)

    def test_instance_filter_precedes_shared_limits(self):
        with store.db() as c:
            for sid, length, age in ((1, 1, 5000), (2, 220, 0)):
                for i in range(length):
                    t = self.stamp-age-i*2
                    c.execute("INSERT INTO events VALUES(?,?,?,'grabbed','')", (sid, str(i), t))
                    c.execute("INSERT INTO runs VALUES(?,'Import',?,?,'Observed')", (sid, t-1, t))
                    c.execute("INSERT INTO gaps VALUES(?,?,?)", (sid, t-1, t))
                    c.execute("INSERT INTO incidents(service,code,opened,closed) VALUES(?,'Queue warning',?,?)",
                              (sid, t-1, t))
        shared = main.view()
        selected = main.view(service=1, hours=24)
        for group, limit in (("events", 150), ("runs", 200), ("gaps", 100), ("incidents", 100)):
            with self.subTest(group=group):
                self.assertEqual(len(shared[group]), limit)
                self.assertEqual({r["name"] for r in shared[group]}, {"West"})
                self.assertEqual([r["name"] for r in selected[group]], ["North"])

    def test_time_bounds_and_service_statistics_at_one_instant(self):
        with store.db() as c:
            for sid in (1, 2):
                for i, lag in enumerate((-1, 0, 86400, 86401, 604800, 604801)):
                    c.execute("INSERT INTO events VALUES(?,?,?,'grabbed','')", (sid, str(i), self.stamp-lag))
        for hours, count in ((24, 2), (168, 4)):
            selected = main.view(service=1, hours=hours)
            shared = main.view(hours=hours)
            self.assertEqual(len(selected["events"]), count)
            self.assertEqual(selected["events"], [r for r in shared["events"] if r["service"] == 1])
            self.stamp += 10
            stats = main.statistics_view("events", hours, 1, at=selected["now"])
            self.assertEqual(sum(r["n"] for r in stats["rows"]), count)
            self.assertEqual(sum(r["n"] for r in stats["heat"].values()), count)
            self.stamp -= 10

    def test_cross_service_matching_preserves_the_correct_instances_history(self):
        ref = "b"*40
        with store.db() as c:
            add_service(c, 3, "Transfer", self.stamp, "qBittorrent")
            transfer = dict(torrents={ref: dict(progress=0.25, speed=100, _item=1)})
            c.execute("UPDATE services SET snapshot=? WHERE id=3", (json.dumps(transfer),))
            for sid, action in ((1, "grabbed"), (2, "downloadFailed")):
                data = sample(self.stamp)
                data.update(total=1, queue=[dict(id=11, ref=ref, status="downloading", warning=False)])
                data["events"][0].update(action=action, ref=ref)
                collector.persist(c, source(c, sid), data)
        shared = main.view()
        for sid, action in ((1, "grabbed"), (2, "downloadFailed")):
            selected = main.view(service=sid)
            self.assertEqual(selected["queue"], [r for r in shared["queue"] if r["service"] == sid])
            self.assertEqual(selected["queue"][0]["client"], "Transfer")
            self.assertEqual([step["action"] for step in selected["queue"][0]["steps"]], [action])
            self.assertEqual([s["id"] for s in selected["services"]], [sid])
            self.assertNotIn(ref, json.dumps(selected))

    def test_overlaps_and_heatmap_include_selected_peer_only(self):
        with store.db() as c:
            add_service(c, 3, "Third", self.stamp)
            for sid, start, end in [(1, 120, 80), (2, 100, 60), (3, 70, 50)]:
                c.execute("INSERT INTO runs VALUES(?,'RssSync',?,?,'Observed')",
                          (sid, self.stamp-start, self.stamp-end))
        self.assertEqual(main.view()["pairCount"], 2)
        selected = main.view(overlap=1)
        self.assertEqual(selected["pairCount"], 1)
        self.assertEqual(selected["overlaps"], [
            dict(a="North", b="West", at=self.stamp-100, duration=20)])
        self.assertEqual(sum(map(sum, selected["heat"])), 1)

    def test_read_only_endpoints_do_not_poll_or_mutate_the_store(self):
        with store.db() as c:
            collector.persist(c, source(c), sample(self.stamp))
            before = list(c.iterdump())
        with patch.object(collector, "wake") as wake, patch.object(collector, "probe") as probe:
            for _ in range(2):
                main.view(service=1, hours=24)
                main.statistics_view("events", 24, 1)
                main.review_activity()
            wake.set.assert_not_called()
            probe.assert_not_called()
        with store.db() as c:
            self.assertTrue(before == list(c.iterdump()))

    def test_timeline_selection_filters_before_limit_and_counts_only_its_gaps(self):
        with store.db() as c:
            for sid in (1, 2):
                collector.persist(c, source(c, sid), sample(self.stamp - 10*(2-sid)))
                c.execute("INSERT INTO gaps VALUES(?,?,?)",(sid,self.stamp-500,self.stamp-20))
        with patch("app.schedule.LIMIT",1):
            combined=main.activity_timeline(1,"1,2")
            self.assertTrue(combined["limited"])
            self.assertEqual(combined["gaps"],2)
            north=main.activity_timeline(1,"1")
            self.assertEqual(north["gaps"],1)
            self.assertFalse(north["limited"])
            self.assertEqual([r["service"] for r in north["runs"]],[1])
        for invalid in ("-1","1,", "1, 2", "0"):
            with self.assertRaises(HTTPException):
                main.activity_timeline(1,invalid)

    def test_partial_first_check_creates_gap_and_blocks_clean_rehearsal(self):
        with store.db() as c:
            c.execute("UPDATE services SET success=NULL WHERE id=1")
            collector.persist(c,source(c),dict(sample(self.stamp),partial=True))
            self.assertIsNone(source(c)["success"])
        with store.db() as c:
            rss.save(c,rss.Settings(enabled=True,windows="",version="",
                     rules=[rss.Rule(service=1,minutes="05")]),self.stamp)
        self.stamp+=30
        with store.db() as c:
            collector.persist(c,source(c),sample(self.stamp))
            self.assertEqual(rss.audit(c,self.stamp)["gaps"],1)
            self.assertEqual(main.review_activity()["counts"]["runs"],1)
        self.assertEqual(main.review_activity()["counts"]["gaps"],1)

    def test_http_permissions_and_invalid_query_ranges(self):
        async def run():
            headers = {"X-Insightarr": "1"}
            body = {"through": {"seq": 0, "at": self.stamp}}
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app),
                                         base_url="http://test") as client:
                for route in ("review", "view?service=1", "statistics?metric=events&service=1"):
                    self.assertEqual((await client.get("/api/" + route)).status_code, 401)
                self.assertEqual((await client.post("/api/review", headers=headers, json=body)).status_code, 401)
                with store.db() as account_db:
                    account_db.execute("INSERT OR IGNORE INTO accounts(id,username,role) VALUES(1,'fixture','Administrator')")
                main.issue_session(Response())
                client.cookies.set("sid", next(iter(main.sessions)))
                self.assertEqual((await client.post("/api/review", json=body)).status_code, 403)
                for route, status in (
                    ("view?service=3", 404), ("view?overlap=-1", 404), ("view?hours=1", 400),
                    ("statistics?metric=tasks&at=" + str(self.stamp+10), 400),
                    ("review?after=-1", 400), ("review?since=1", 400), ("review?after=1", 400),
                    ("review?before=0", 400), ("review?until=1", 400), ("review?offset=-1", 400),
                ):
                    with self.subTest(route=route):
                        self.assertEqual((await client.get("/api/" + route)).status_code, status)
                for seq, at, status in ((1, self.stamp, 409), (0, self.stamp+1, 409),
                                        (-1, self.stamp, 422), (False, self.stamp, 422)):
                    response = await client.post("/api/review", headers=headers,
                                                 json={"through": {"seq": seq, "at": at}})
                    self.assertEqual(response.status_code, status)
                response = await client.get("/api/review")
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.headers["cache-control"], "no-store")
                self.assertIsNone(response.json()["from"])
                self.assertEqual((await client.post("/api/review", headers=headers, json=body)).status_code, 200)
                self.assertEqual((await client.get("/api/review")).json()["from"], body["through"])
        asyncio.run(run())
