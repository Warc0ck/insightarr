"""Cross-instance checks through HTTP and request-specific SQLite connections."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi import Response
import httpx

from app import journey, main, rss, store, users


class Scope081(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        for obj, key, value in ((store,"ROOT",root),(store,"DB",root/"test.db"),(main,"ROOT",root),
                                (main,"sessions",{})):
            self.enterContext(patch.object(obj,key,value))
        store.init()
        self.now = store.now()
        self.rules = [dict(service=1,minutes="05"),dict(service=2,minutes="15")]
        with store.db() as c:
            store.put(c,"operating_mode","scheduling")
            for name,kind in (("Allowed","Sonarr"),("OutOfScope","Sonarr"),("Shared","qBittorrent")):
                c.execute("""INSERT INTO services(name,kind,token,url,enabled,checked,success,snapshot)
                               VALUES(?,?,?,?,1,?,?,?)""",
                          (name,kind,store.crypto().encrypt(b"test"),"https://private.example.test/"+name,self.now,self.now,
                           json.dumps({"total":8991234} if kind=="qBittorrent" else {})))
            for sid in (1,2):
                c.execute("INSERT INTO runs VALUES(?,'RssSync',?,?,'Completed')",(sid,self.now-20,self.now-10))
                c.execute("INSERT INTO gaps VALUES(?,?,?)",(sid,self.now-70,self.now-50))
                c.execute("INSERT INTO events VALUES(?,?,?,'grabbed','ref')",(sid,str(54000+sid),self.now-10))
                c.execute("""INSERT INTO journey_events(service,remote,token,target,at,action,fresh)
                             VALUES(?,'10','ref','same',?,'downloadfailed',1)""",(sid,self.now-100))
            c.execute("INSERT INTO service_links VALUES(2,3,'Required',1,'x')")
            users.create_external(c,"owner","Owner","Administrator",None,True)
            uid = users.create_external(c,"limited","Limited","Operator",[1,3],True)
            c.execute("UPDATE accounts SET permissions=? WHERE id=?",(json.dumps(["scheduling","titles"]),uid))
        state = main.issue_session(Response(),uid)
        self.client = httpx.AsyncClient(base_url="https://app.example.test/api/",
            headers={"X-Insightarr":"1","X-Insightarr-Session":state["ref"]},cookies={"sid":next(iter(main.sessions))},
            transport=httpx.ASGITransport(app=main.app))
        self.addAsyncCleanup(self.client.aclose)

    async def request(self,path,body=None,status=200):
        response = await (self.client.get(path) if body is None else self.client.post(path,json=body))
        self.assertEqual(response.status_code,status,path)
        for marker in ("OutOfScope","private.example.test","8991234","Removed service #2",'"54002"'):
            self.assertNotIn(marker,response.text,path)
        return response.json()

    def save_plan(self,rules):
        with store.db() as c:
            plan = rss.build(c,rss.Settings(version="",enabled=True,rules=rules,windows=""),self.now-7200)
            rss.store_plan(c,plan,self.now-7200,"Save")
            return plan["version"]

    async def test_history_timeline_retries_and_checkpoints(self):
        before = await self.request("review")
        self.assertEqual(before["total"],3)
        self.assertEqual({row["service"] for row in before["rows"]},{1})
        await self.request("review",{"through":before["through"]})
        with store.db() as c:
            c.execute("DELETE FROM events WHERE service=2")
            c.execute("INSERT INTO gaps VALUES(2,?,?)",(self.now-25,self.now-15))
            me=users.load(c,2)
        after = await self.request("review")
        self.assertFalse(after["truncated"])
        self.assertEqual(after["through"]["seq"],before["through"]["seq"])
        self.assertEqual(after["rows"],[])
        with store.db() as c:
            c.execute("INSERT INTO events VALUES(1,'54003',?,'grabbed','ref')",(self.now,))
        last=await self.request("review")
        self.assertEqual(last["through"]["seq"],before["through"]["seq"]+1)
        self.assertEqual([r["seq"] for r in last["rows"]],[4])
        with store.db() as c:
            c.execute("DELETE FROM events WHERE remote='54003'")
        self.assertTrue((await self.request("review"))["truncated"])
        await self.request("timeline")
        token = users.identity.set(me)
        try:
            with store.db() as c:
                self.assertEqual(journey._failures(c,1,"ref"),1)
                self.assertEqual(journey._failures(c,2,"ref"),0)
        finally:
            users.identity.reset(token)

    async def test_hidden_and_shared_data_never_requested_or_projected(self):
        response = await self.request("view")
        self.assertEqual([s["id"] for s in response["services"]],[1,3])
        self.assertEqual([e["remote"] for e in response["events"]],["54001"])
        self.assertEqual(response["services"][1]["stats"],{})
        graph = await self.request("service-map")
        self.assertEqual([s["id"] for s in graph["nodes"]],[1,3])
        self.assertEqual(graph["links"],[])
        self.assertEqual({link["source"] for link in graph["suggestions"]},{1})
        with patch.object(main,"fetch") as fetch:
            for path in ("view?service=2","view?overlap=2","titles/torrents?service=3","titles/queue?service=2"):
                await self.request(path,status=404)
            fetch.assert_not_called()
        period=f"start={self.now-3600}&end={self.now}"
        for path in ("overview/summary","statistics?metric=tasks","statistics?metric=events",
                     "statistics?metric=overlaps","coverage","performance?"+period,"reports/summary?"+period):
            with self.subTest(path=path):
                await self.request(path)

    async def test_replay_hides_current_and_retained_rules(self):
        version = self.save_plan(self.rules)
        for path in ("rss","rss/health"):
            await self.request(path,status=403)
        await self.request("rss/preview",dict(version=version,enabled=False,rules=[],windows=""),403)
        await self.request("rss",dict(version=version,enabled=False,rules=[],windows=""),403)
        data = await self.request("replay",dict(start=self.now-3600,end=self.now,
            proposal=dict(rules=self.rules[:1],mode="Typical")))
        self.assertEqual([item["service"] for item in data["samples"]],[1])
        self.assertTrue(all(item.get("service") in (None,1) for item in data["uncertain"]))
        with store.db() as c:
            self.assertEqual(rss.read(c)["version"],version)

    async def test_scoped_dry_run_write_preserves_hidden_history(self):
        self.save_plan(self.rules[1:])
        version = self.save_plan(self.rules[:1])
        preview = await self.request("rss/preview",dict(version=version,enabled=True,rules=self.rules[:1],windows=""))
        self.assertEqual([row["service"] for row in preview["rows"]], [1])
        await self.request("rss/preview",dict(version=version,enabled=True,rules=self.rules,windows=""),400)
        data = await self.request("rss",dict(version=version,enabled=True,rules=self.rules[:1],windows=""))
        self.assertEqual(data["mode"],"Dry Run")
        self.assertTrue(all(row["service"]==1 for entry in data["history"] for row in entry["rows"]))
        with store.db() as c:
            self.assertEqual([entry["rows"][0]["service"] for entry in rss.history(c)],[1,1,2])
            self.assertEqual(c.execute("SELECT COUNT(*) FROM operations WHERE component='Scheduler'").fetchone()[0],3)

    async def test_custom_permissions_exclude_tasks_alerts_and_titles(self):
        with store.db() as c:
            c.execute("UPDATE accounts SET role='Custom',permissions='[]' WHERE id=2")
            c.execute("INSERT INTO incidents(service,code,opened) VALUES(1,'Stalled download',?)",(self.now-10,))
        view=await self.request("view")
        for field in ("runs","gaps","queue","tasks","events","incidents","journeyWarnings","samples"):
            self.assertEqual(view[field],[],field)
        self.assertFalse(view["services"])
        for path in ("overview/summary","service-map","view?service=1"):
            await self.request(path,status=403)
        with store.db() as c:
            c.execute("UPDATE accounts SET permissions=? WHERE id=2",(json.dumps(["monitoring"]),))
        self.assertEqual(len((await self.request("view?service=1"))["events"]),1)
        self.assertFalse((await self.request("view"))["events"])
        with store.db() as c:
            c.execute("UPDATE accounts SET permissions=? WHERE id=2",(json.dumps(["overview","map"]),))
        self.assertEqual(await self.request("overview/summary"),{})
        self.assertEqual(len((await self.request("service-map"))["nodes"]),2)
        for path in ("timeline","review","reports/summary","titles/queue?service=1","statistics?metric=tasks",
                     "rss/health","investigate?service=1"):
            await self.request(path,status=403)
        with store.db() as c:
            c.execute("UPDATE accounts SET permissions=? WHERE id=2",(json.dumps(["alerts"]),))
        self.assertEqual(len((await self.request("view"))["incidents"]),1)
        await self.request("investigate?service=1&task=RssSync",status=403)
