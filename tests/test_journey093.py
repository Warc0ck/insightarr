"""Private queue controls, legacy account choices and restart on disposable installations."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi import Response
import httpx

from app import admin, collector, journey, journey_actions, main, oidc, saved_views, store, users


class Controls(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for obj, key, value in ((store, "ROOT", root), (store, "DB", root/"test.db"), (main, "sessions", {})):
            self.enterContext(patch.object(obj, key, value))
        self.when = store.now()
        self.enterContext(patch.object(collector, "now", lambda: self.when))
        # Install the previous schema. No item-level state or triggers.
        with patch.object(journey_actions, "SCHEMA", ""), patch.object(journey_actions, "install"):
            store.init()
        with store.db() as c:
            store.put(c, "operating_mode", "scheduling")
            for kind in ("Sonarr", "Radarr", "qBittorrent"):
                c.execute("""INSERT INTO services(kind,name,enabled,revision,url,token)
                             VALUES(?,?,1,'a','https://fixture.invalid',?)""",
                          (kind, kind, store.crypto().encrypt(b"synthetic")))
            journey.save(c, dict(journey.limits(c, 1), stall=1))
            for role, grants in (("Administrator", []), ("Custom", ["alerts", "monitoring"]),
                                 ("Custom", ["activity", "alerts", "acknowledge"]),
                                 ("Custom", ["activity"]), ("Custom", ["alerts"])):
                c.execute("""INSERT INTO accounts(username,role,permissions,services)
                             VALUES(?,?,?,'[1,3]')""", (str(len(grants))+role+str(grants), role, json.dumps(grants)))
        self.when -= 60
        for sec in range(7):
            if sec:
                self.when += 10
            self.poll()
        with store.db() as c:
            self.iid = c.execute("SELECT id FROM incidents WHERE code='Stalled download'").fetchone()[0]
            outside = c.execute("""INSERT INTO incidents(service,code,opened)
                                   VALUES(2,'Stalled download',?)""", (self.when,)).lastrowid
            c.execute("""INSERT INTO incident_journeys(incident,item,evidence,captured,active)
                         VALUES(?,74433,'{}',?,1)""", (outside, self.when))
            self.outside = outside

    def poll(self, count=2, first_speed=0):
        with store.db() as c:
            queue = [dict(id=n, ref=f"{n:040x}", status="downloading", warning=False, progress=.3)
                     for n in range(1, count+1)]
            transfers = {q["ref"]: dict(progress=.3, status="stalledDL", speed=first_speed if n==0 else 0,
                                         bytesDone=100, _item=q["id"]) for n, q in enumerate(queue)}
            for sid, data in ((3, dict(torrents=transfers)), (1, dict(queue=queue, total=count))):
                collector.persist(c, c.execute("SELECT * FROM services WHERE id=?", (sid,)).fetchone(), data)

    def browser(self, uid):
        state = main.issue_session(Response(), uid)
        client = httpx.AsyncClient(base_url="https://test.invalid/api/",
                                   headers={"X-Insightarr": "1","X-Insightarr-Session": state["ref"]},
                                   cookies={"sid": next(reversed(main.sessions))},
                                   transport=httpx.ASGITransport(app=main.app))
        self.addAsyncCleanup(client.aclose)
        return client

    async def view(self, client):
        response = await client.get("view?service=1")
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("74433", response.text)
        data = response.json()
        incident = next(i for i in data["incidents"] if i["id"] == self.iid)
        controls = {q["id"]: q["journey"]["controls"][0] for q in data["queue"] if q["journey"].get("controls")}
        return incident, controls, [w["id"] for w in data["journeyWarnings"]]

    async def change(self, client, item, action, status=200):
        response = await client.post(f"incidents/{item['incident']}/journey",
            json=dict(action=action, revision=item["revision"], evidence=item["evidence"]))
        self.assertEqual(response.status_code, status)

    async def test_two_items_partial_actions_recovery_and_stale_group(self):
        store.init()
        client = self.browser(1)
        initial, controls, warnings = await self.view(client)
        self.assertEqual(warnings, [1,2])
        await self.change(client, controls[1], "dismiss")
        await self.change(client, controls[1], "dismiss", 409)
        incident, items, warnings = await self.view(client)
        self.assertTrue(incident["needsAttention"])
        self.assertEqual(warnings, [2])
        await self.change(client, items[2], "acknowledge")
        incident, items, warnings = await self.view(client)
        self.assertFalse(incident["needsAttention"])
        self.assertFalse(warnings)
        self.assertIsNone(incident["acknowledged"])
        self.assertIsNone(incident["dismissed"])
        store.init()
        self.assertFalse((await self.view(client))[2])
        await self.change(client, items[1], "restore")
        self.assertEqual((await self.view(client))[2], [1])
        await self.change(client, (await self.view(client))[1][1], "acknowledge")
        self.assertIsNotNone((await self.view(client))[0]["acknowledged"])
        old = (await self.view(client))[1][1]
        self.when += 10
        self.poll(first_speed=500)
        await self.change(client, old, "dismiss", 409)
        for _ in range(7):
            self.when += 10
            self.poll()
        current, items, warnings = await self.view(client)
        self.assertEqual(current["id"], initial["id"])
        self.assertNotEqual(old["evidence"], items[1]["evidence"])
        self.assertTrue(current["needsAttention"])
        self.assertEqual(warnings, [1])
        stale = await client.post(f"incidents/{self.iid}/dismiss?revision={initial['revision']}", json={})
        self.assertEqual(stale.status_code,409)
        with store.db() as c:
            self.assertFalse(c.execute("SELECT * FROM journey_sync").fetchall())
            self.assertFalse(c.execute("PRAGMA foreign_key_check").fetchall())

    async def test_scoped_operator_viewer_private_dismiss_and_shared_ack(self):
        store.init()
        admin, viewer, operator = map(self.browser, (1,2,3))
        incident, controls, _ = await self.view(viewer)
        self.assertEqual(incident["journeyItems"], [])
        await self.change(viewer, controls[1], "acknowledge", 403)
        await self.change(viewer, controls[1], "dismiss")
        self.assertIsNotNone((await self.view(viewer))[1][1]["dismissed"])
        self.assertIsNone((await self.view(admin))[1][1]["dismissed"])
        await self.change(operator, controls[1], "acknowledge")
        self.assertIsNotNone((await self.view(admin))[1][1]["acknowledged"])
        await self.change(operator, (await self.view(operator))[1][1], "unacknowledge")
        self.assertIsNone((await self.view(admin))[1][1]["acknowledged"])
        await self.change(operator, dict(controls[1], incident=self.outside), "dismiss", 404)
        for uid in (4,5):
            client = self.browser(uid)
            await self.change(client, controls[1], "dismiss", 403)
            self.assertNotIn('"controls"', (await client.get("view")).text)

    async def test_failed_upgrade_retry_rollback_actions_and_new_member(self):
        with store.db() as c:
            c.execute("INSERT INTO alert_actions(incident,acknowledged) VALUES(?,?)",(self.iid,self.when))
            c.execute("INSERT INTO incident_dismissals VALUES(?,?)",(self.iid,self.when))
            c.execute("INSERT INTO dismissals VALUES(2,?,?)",(self.iid,self.when))
        with patch.object(oidc, "install", side_effect=RuntimeError("test")):
            with self.assertRaises(RuntimeError):
                store.init()
        with store.db() as c:
            self.assertIsNone(c.execute("SELECT name FROM sqlite_master WHERE name='journey_marks'").fetchone())
        store.init()
        admin, viewer = self.browser(1), self.browser(2)
        for client in (admin, viewer):
            incident, items, warnings = await self.view(client)
            self.assertFalse(warnings)
            self.assertTrue(all(i["dismissed"] and i["acknowledged"] for i in items.values()))
        with store.db() as c:
            # 0.9.2 writes only the old aggregate tables.
            c.execute("UPDATE alert_actions SET acknowledged=NULL,version=version+1 WHERE incident=?",(self.iid,))
            c.execute("DELETE FROM incident_dismissals WHERE incident=?",(self.iid,))
            c.execute("""INSERT INTO incident_journeys(incident,item,evidence,captured,active)
                         VALUES(?,3,'{}',?,1)""", (self.iid, self.when))
        store.init()
        incident, items, warnings = await self.view(admin)
        self.assertEqual(warnings, [1,2])
        self.assertTrue(all(not i["dismissed"] and not i["acknowledged"] for i in items.values()))
        incident, items, warnings = await self.view(viewer)
        self.assertTrue(all(i["dismissed"] for i in items.values()))
        self.assertIsNone(incident["dismissed"])
        self.assertTrue(incident["needsAttention"])

    async def test_selector_rollback_and_old_edits(self):
        store.init()
        admin = self.browser(1)
        views = [dict(page="Monitoring", service=1, tab="Health", name="Service"),
                 dict(page="Alerts", filters=dict(status="Acknowledged"), name="Checked")]
        prefs = {"filters":{"Alerts":{"status":"Handled"}}}
        saved = (await admin.post("views",json={"revision":0,"views":views})).json()
        self.assertEqual((await admin.post("preferences",json=prefs)).json(), prefs)
        store.init()
        self.assertEqual((await admin.get("views")).json(), saved)
        self.assertEqual((await admin.get("preferences")).json(), prefs)
        with store.db() as c:
            raw = json.loads(store.crypto().decrypt(store.get(c,saved_views.KEY)))
            self.assertNotIn("tab", raw["views"][0])
            self.assertNotIn("status", raw["views"][1]["filters"])
            self.assertNotIn("Handled", store.get(c,"filters"))
            raw["views"][0]["tab"] = "Tasks"
            store.put(c,saved_views.KEY,store.crypto().encrypt(json.dumps(raw).encode()).decode())
            store.put(c,"filters",json.dumps({"filters":{"Alerts":{"status":"Open"}}}))
        self.assertEqual((await admin.get("views")).json()["views"][0]["tab"], "Tasks")
        self.assertEqual((await admin.get("preferences")).json()["filters"]["Alerts"]["status"], "Open")


    async def test_integrity_checks_each_accounts_selector_data(self):
        store.init()
        viewer = self.browser(2)
        response = await viewer.post("preferences",json={"filters":{"Alerts":{"status":"Acknowledged"}}})
        self.assertEqual(response.status_code, 200)
        admin._verify()
        with store.db() as c:
            self.assertEqual(c.execute("UPDATE personal SET v='invalid' WHERE owner=2 AND k='filter_selectors_093'").rowcount,1)
        with self.assertRaises(saved_views.InvalidToken):
            admin._verify()
