"""Private observations must stay scoped even when two managers share clients."""
import json
import test_external080 as base
from app import external, rss, store


class Assistant(base.unittest.TestCase):
    setUp = base.External.setUp
    issue = base.External.issue
    request = base.External.request

    def services(self, key, query=""):
        return self.request("/api/v1/services"+query,key).json()["items"]

    def add_live(self):
        with store.db() as c:
            for kind, snap in (("qBittorrent", {"down":0,"up":123}), ("Jellyfin", {"playing":2,"paused":1})):
                c.execute("INSERT INTO services(kind,name,enabled,checked,success,snapshot) VALUES(?,?,1,?,?,?)",
                          (kind,kind,self.now,self.now,json.dumps(snap)))

    def test_scope_dependencies_and_safe_labels(self):
        for scope in ("live","service_names"):
            with self.assertRaises(base.HTTPException) as error:
                self.issue([scope])
            self.assertEqual(error.exception.status_code,400)
        with store.db() as c:
            c.execute("UPDATE incidents SET code='Anomaly: PRIVATE' WHERE id=1")
        key=self.issue(["alerts"],services=[1])
        self.assertEqual(self.request("/api/v1/alerts",key).json()["items"][0]["type"],"Performance anomaly")

    def test_explicit_rights(self):
        self.add_live()
        basic = self.issue(external.PROFILES["Home Assistant"])
        rows = self.services(basic, "?names=true")
        self.assertNotIn("name",rows[0])
        self.assertNotIn("downloadBps",rows[3])
        self.assertNotIn("playing",rows[4])
        self.request("/api/v1/scheduling/status",basic,403)
        self.request("/api/v1/health",basic,403)
        with store.db() as c:
            c.execute("UPDATE services SET name='North' WHERE id=1")
        named=self.issue(["services","service_names"],services=[1])
        self.assertEqual(self.services(named,"?names=true")[0]["name"],"North")
        self.assertNotIn("name",self.services(named)[0])

    def test_shared_clients_and_zero(self):
        self.add_live()
        extended=external.PROFILES["Home Assistant Extended"]
        full=self.issue(extended)
        rows=self.services(full,"?names=true")
        self.assertEqual((rows[3]["downloadBps"],rows[3]["uploadBps"],rows[3]["rateUnit"]),(0,123,"B/s"))
        self.assertEqual(rows[4]["playing"],2)
        restricted=self.issue(extended,services=[1,4,5])
        mixed=self.services(restricted)
        self.assertTrue(mixed[1]["online"])
        self.assertIsNone(mixed[1]["uploadBps"])
        self.assertIsNone(mixed[2]["playing"])
        self.clock.return_value += 90
        self.assertIsNone(self.services(full)[4]["playing"])

    def test_health_and_alert(self):
        key=self.issue()
        with store.db() as c:
            c.execute("UPDATE services SET snapshot=? WHERE id=1",(json.dumps(dict(checksAt=self.now-240,health=1)),))
            c.execute("UPDATE incidents SET code='Health · PRIVATE',opened=? WHERE id=1",(self.now+1,))
            c.execute("INSERT INTO incident_details(incident,severity,reason) VALUES(1,'error','PRIVATE')")
            c.execute("INSERT INTO alert_actions(incident,acknowledged) VALUES(1,?)",(self.now,))
        self.assertEqual(self.services(key)[0]["health"],"Error")
        self.assertTrue(self.services(key)[0]["online"])
        data=self.request("/api/v1/alerts?limit=1",key).json()
        self.assertEqual(data["unacknowledged"],2)
        self.assertEqual(self.request("/api/v1/alerts?offset=9",key).json()["unacknowledged"],2)
        self.assertEqual(data["items"][0]["type"],"Service health")
        self.assertTrue(data["items"][0]["acknowledged"])
        self.assertIsNone(data["items"][0]["dismissed"])
        with store.db() as c:
            c.execute("UPDATE services SET snapshot=? WHERE id=1",(json.dumps(dict(checksAt=self.now-400,health=0)),))
        self.assertIsNone(self.services(key)[0]["health"])

    def test_plan_and_evidence(self):
        key=self.issue(services=[1])
        def read():
            return self.request("/api/v1/scheduling/status",key).json()["items"][0]
        self.assertEqual(read()["mode"],"Off")
        plan=dict(mode="Managed", activated=self.now-100, since=self.now-1000, tz=rss.timezone(),
                  rules={"1":dict(minutes=[5],kind="Sonarr",revision="r")}, windows="",
                  version="v", fallback={"1":75})
        with store.db() as c:
            store.put(c,"rss_plan",json.dumps(plan))
            c.execute("UPDATE services SET revision='r',snapshot=? WHERE id=1",
                      (json.dumps(dict(tasks=[dict(key="RssSync",interval=75,next=self.now+2700)])),))
            c.execute("INSERT INTO rss_slots VALUES(1,?,?,'v','Submitted')",(self.now-30,self.now-30))
            c.execute("INSERT INTO rss_execution(service,due,state,observed) VALUES(1,?,'Accepted',?)",
                      (self.now-30,self.now-20))
        row=read()
        self.assertEqual(row["nativeFallbackDue"],self.now+2700)
        self.assertGreater(row["nextPlanned"],self.now)
        self.assertEqual(row["lastResult"],"Accepted")
        self.assertIsNone(row["lastDurationSeconds"])
        with store.db() as c:
            c.execute("UPDATE rss_execution SET state='Completed',started=?,ended=?",(self.now-20,self.now-9))
        self.assertEqual(read()["lastDurationSeconds"],11)
        with store.db() as c:
            plan.update(mode="Recovery",pausedAt=self.now-8)
            store.put(c,"rss_plan",json.dumps(plan))
            c.execute("INSERT INTO rss_slots VALUES(1,?,?,'v','Missed')",(self.now-5,self.now-5))
        self.assertEqual(read()["lastResult"],"Completed")
        with store.db() as c:
            del plan["activated"]
            store.put(c,"rss_plan",json.dumps(plan))
        self.assertIsNone(read()["lastResult"])
        plan["activated"]=self.now-100
        with store.db() as c:
            store.put(c,"rss_plan",json.dumps(plan))
        with store.db() as c:
            c.execute("UPDATE rss_execution SET state='Unconfirmed'")
        self.assertIsNone(read()["lastDurationSeconds"])
        with store.db() as c:
            plan["mode"]="Dry Run"
            store.put(c,"rss_plan",json.dumps(plan))
        self.assertIsNone(read()["nextPlanned"])
        self.assertIsNone(read()["nativeFallbackDue"])
        self.assertIsNone(read()["lastResult"])

    def test_identity_across_keys_and_pages(self):
        with store.db() as c:
            c.executemany("INSERT INTO services(kind,name,enabled) VALUES('Sonarr',?,1)",
                          [(str(i),) for i in range(101)])
        first=self.request("/api/v1/services?limit=100",self.issue()).json()
        store.init()
        last=self.request("/api/v1/services?offset=100",self.issue()).json()
        self.assertEqual(len(last["items"]),4)
        self.assertEqual(len(first["installation"]),32)
        self.assertEqual(first["installation"],last["installation"])

    def test_scoped_alert_summary_includes_shared_actions_only(self):
        key = self.issue(["alerts"], services=[1, 2])
        with store.db() as c:
            c.executemany("INSERT INTO alert_actions(incident,acknowledged,snoozed_until) VALUES(?,?,?)",
                          [(1, self.now, self.now+60), (2, None, self.now), (3, None, self.now+60)])
        for page in ("?offset=9", "?limit=1"):
            data = self.request("/api/v1/alerts"+page, key).json()
            self.assertEqual([data[k] for k in ("total","needsAttention","acknowledged","snoozed")],
                             [2, 1, 1, 1])
        self.assertEqual(self.request("/api/v1/alerts?service=1", key).json()["needsAttention"], 0)

    def test_current_scheduler_is_independent_of_historical_uncertainty(self):
        key = self.issue(["status", "scheduling"], services=[1])
        def read():
            return self.request("/api/v1/scheduling/status", key).json()
        self.assertIsNone(read()["reliability24h"])
        due = self.now // 3600 * 3600 - 3600
        plan = dict(mode="Managed", activated=due-1, since=due-1, tz=rss.timezone(),
                    rules={"1":dict(minutes=[0],kind="Sonarr",revision="r")}, windows="",
                    version="v", fallback={"1":75})
        with store.db() as c:
            store.put(c, "rss_plan", json.dumps(plan))
            c.execute("UPDATE services SET revision='r',snapshot=? WHERE id=1",
                      (json.dumps(dict(tasks=[dict(key="RssSync",interval=75)])),))
            c.execute("INSERT INTO service_identity VALUES(1,'synthetic')")
            c.execute("INSERT INTO rss_slots VALUES(1,?,?,'v','Unconfirmed')", (due,due))
            c.execute("INSERT INTO rss_confirmations VALUES(1,?,?)", (due,due+45))
            c.execute("INSERT INTO rss_slots VALUES(1,?,?,'v','Submitted')", (due+3600,due+3600))
            c.execute("INSERT INTO rss_execution(service,due,state) VALUES(1,?,'Completed')", (due+3600,))
        data = read()
        self.assertEqual((data["schedulerHealth"],data["rss"],data["items"][0]["lastResult"]),
                         ("Healthy","Degraded","Completed"))
        self.assertEqual(data["reliability24h"],dict(due=2,completed=1,failed=0,skipped=0,pending=0,
                                                     unconfirmed=1,confirmedPercent=50.0))
        summary = self.request("/api/v1/status", key).json()
        self.assertEqual(summary["rss"],"Degraded")
        self.assertNotIn("reliability24h",summary)
        with store.db() as c:
            c.execute("UPDATE rss_execution SET state='Running',observed=?", (self.now,))
        self.assertEqual(read()["reliability24h"]["pending"],1)
        self.assertEqual(read()["reliability24h"]["failed"],0)
        with store.db() as c:
            c.execute("UPDATE rss_execution SET state='Failed'")
        self.assertEqual(read()["reliability24h"]["failed"],1)
        self.assertEqual(read()["reliability24h"]["skipped"],0)
        with store.db() as c:
            c.execute("UPDATE rss_slots SET outcome='Missed' WHERE due=?", (due,))
        self.assertEqual(read()["reliability24h"]["skipped"],1)
        self.assertEqual(read()["reliability24h"]["unconfirmed"],0)
        with store.db() as c:
            plan["activated"]=self.now-1
            plan["rules"]["1"]["minutes"]=[5]
            store.put(c, "rss_plan", json.dumps(plan))
        self.assertIsNone(read()["reliability24h"]["confirmedPercent"])
        with base.patch.object(rss,"heartbeat",self.now-100):
            self.assertEqual(read()["schedulerHealth"],"Degraded")
