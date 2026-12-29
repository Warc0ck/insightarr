import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, AsyncMock
from zoneinfo import ZoneInfo
from fastapi import HTTPException
from app import collector as cc, main, store, schedule, admin


class Release020(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for key,path in [("ROOT",Path(tmp.name)),("DB",Path(tmp.name)/"test.db")]:
            p=patch.object(store,key,path)
            p.start()
            self.addCleanup(p.stop)
        store.init()

    def save(self, kind, **values):
        target={"Telegram":"-12345","SMTP":"mail.invalid"}.get(kind,"https://fixture.invalid/path")
        params=dict(kind=kind,target=target,secret="123:fictional",name=kind)
        if kind=="SMTP":
            params.update(user="login@example.invalid",recipient="recipient@example.invalid")
        params.update(values)
        with patch.object(main,"validate_url"):
            asyncio.run(main.destination("save",main.Destination(**params)))

    def test_six_channels_and_two_telegram_targets(self):
        for kind in cc.CHANNELS:
            self.save(kind)
        self.save("Telegram",name="Other Telegram",target="123")
        with store.db() as c:
            cc.notify(c,"test")
            self.assertEqual(cc.view(c)["pending"],7)
        with patch.object(cc,"send",new_callable=AsyncMock) as send:
            asyncio.run(cc.deliver())
            self.assertEqual(send.await_count,7)
            self.assertEqual({x.args[0]["kind"] for x in send.await_args_list},set(cc.CHANNELS))
        with store.db() as c:
            self.assertNotIn("fictional",json.dumps(cc.view(c)))
            self.assertNotIn("fictional","".join(c.iterdump()))

    def test_independent_routes_and_retry(self):
        self.save("Telegram")
        self.save("SMTP",alerts=False,recoveries=False,daily=True)
        self.save("Gotify",alerts=False,recoveries=True)
        with store.db() as c:
            cc.notify(c,"down")
            cc.notify(c,"up","Recovery")
            for _ in range(2):
                cc.notify(c,"report","Daily","2026-12-22")
            self.assertEqual(cc.view(c)["pending"],4)
        async def route(cfg,msg):
            if cfg["kind"]=="Telegram":
                raise ValueError()
        with patch.object(cc,"send",side_effect=route) as send:
            asyncio.run(cc.deliver())
            self.assertEqual({(v.args[0]["kind"],v.args[1]) for v in send.await_args_list},
                             {("SMTP","report"),("Telegram","down"),("Gotify","up")})
        with store.db() as c:
            self.assertEqual(cc.view(c)["pending"],2)
            self.assertEqual(c.execute("select sum(attempts) from outbox").fetchone()[0],1)

    def test_previous_configuration_and_outbox(self):
        encoded=store.crypto().encrypt(b'{"kind":"Telegram","target":"123","secret":"123:fixture"}').decode()
        with store.db() as c:
            c.execute("DROP TABLE outbox")
            c.execute("CREATE TABLE outbox(id INTEGER PRIMARY KEY,msg TEXT,attempts INTEGER,due INTEGER,sent INTEGER)")
            c.execute("INSERT INTO outbox VALUES(1,'old',2,1,NULL)")
            for k,v in dict(dest=encoded,channel="Telegram",daily="1",day="2026-12-22").items():
                store.put(c,k,v)
        store.init()
        store.init()
        admin.verify()
        with store.db() as c:
            self.assertEqual(c.execute("select count(*) from destinations").fetchone()[0],1)
            self.assertEqual(c.execute("select config from destinations").fetchone()[0],encoded)
            self.assertFalse(store.get(c,"dest"))
            cc.notify(c,"report","Daily","2026-12-22")
            self.assertEqual(cc.view(c)["pending"],1)
        with patch.object(cc,"send",new_callable=AsyncMock) as send:
            asyncio.run(cc.deliver())
            self.assertEqual(send.await_args.args[1],"old")

    def test_edit_test_disable_and_remove(self):
        self.save("Telegram")
        self.save("SMTP",daily=True)
        d=main.edit_destination(1)
        self.assertNotIn("secret",d)
        draft=main.Destination(**d,secret="")
        draft.name="Renamed"
        with patch.object(cc,"send",new_callable=AsyncMock) as send:
            asyncio.run(main.destination("test",draft))
            self.assertEqual(send.await_args.args[0]["secret"],"123:fictional")
        self.assertEqual(main.edit_destination(1)["name"],"Telegram")
        asyncio.run(main.destination("save",draft))
        self.assertEqual(main.edit_destination(1)["name"],"Renamed")
        with self.assertRaises(HTTPException):
            asyncio.run(main.destination("save",draft))
        main.toggle_destination(1,2)
        with store.db() as c:
            cc.notify(c,"incident")
            self.assertEqual(cc.view(c)["pending"],1)
        main.disconnect(1,3)
        with store.db() as c:
            self.assertEqual(cc.view(c)["pending"],1)

    def test_recipient_guard(self):
        self.save("SMTP")
        with self.assertRaises(HTTPException):
            self.save("SMTP",id=1,revision=1,target="changed.invalid",secret="")
        with store.db() as c:
            cc.notify(c,"queued")
        with self.assertRaises(HTTPException):
            self.save("SMTP",id=1,revision=1,recipient="changed@example.invalid")

    def test_all_http_clients_and_mail(self):
        with patch.object(cc,"validate_url"), patch.object(cc.httpx.AsyncClient,"post",new_callable=AsyncMock) as post, patch.object(cc.smtplib,"SMTP_SSL") as smtp:
            post.return_value=cc.httpx.Response(200,json={"ok":True})
            for kind in cc.CHANNELS:
                asyncio.run(cc.send(dict(kind=kind,target="fixture.invalid",secret="test",user="sender@example.invalid",
                                         recipient="receiver@example.invalid"),"sample"))
            self.assertEqual(post.await_count,5)
            smtp.return_value.__enter__.return_value.send_message.assert_called_once()

    def test_intersections_and_midnight(self):
        result=schedule.overlaps([(1,0,9),(1,2,8),(2,5,12),(3,6,8)],[(1,6),(5,11)])
        self.assertEqual(result,dict(concurrent=4,backup=10))
        self.assertEqual(schedule.windows("23:00-01:30",0,86400,ZoneInfo("UTC")),[(0,5400),(82800,86400)])
        with self.assertRaises(ValueError):
            schedule.windows("23:00-24:30",0,86400,ZoneInfo("UTC"))

    def test_projection_and_coverage(self):
        stamp=1800000000
        with store.db() as c:
            for i,kind in enumerate(("Radarr","Sonarr","Jellyfin"),1):
                task="RssSync" if i<3 else "Scan"
                snap=dict(tasks=[dict(key=task,next=stamp+60 if i<3 else None,interval=60 if i<3 else None)])
                c.execute("INSERT INTO services(kind,name,enabled,success,snapshot) VALUES(?,?,1,?,?)",
                          (kind,kind,stamp,json.dumps(snap)))
                for j in range(100):
                    c.execute("INSERT INTO runs VALUES(?,?,?,?,?)",(i,task,stamp-3010+j*30,stamp-3000+j*30,"Observed"))
            with patch.object(schedule,"now",return_value=stamp):
                result=schedule.calculate(c,1,5,"")
                self.assertEqual(len(result["runs"]),300)
                self.assertEqual(result["observed"]["concurrent"],1000)
                self.assertEqual(result["baseline"]["concurrent"],240)
                self.assertEqual(result["scenario"]["concurrent"],0)
                self.assertEqual(result["coverage"][0]["source"],"No next run")
                self.assertEqual(schedule.calculate(c,1,0,"")["scenario"]["concurrent"],240)
