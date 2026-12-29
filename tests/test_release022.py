import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, AsyncMock

from fastapi import HTTPException
from pydantic import ValidationError
from app import collector as cc, diagnostics, main, messages, store


class Release022(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for p in (patch.object(store,"ROOT",Path(tmp.name)),
                  patch.object(store,"DB",Path(tmp.name)/"test.db"),
                  patch.dict(os.environ,TZ="Europe/Helsinki")):
            p.start()
            self.addCleanup(p.stop)
        store.init()
        with store.db() as c:
            c.execute("""INSERT INTO services(kind,name,url,enabled,revision)
                         VALUES('Radarr','Radarr','https://radarr.invalid/base',1,'r')""")
            self.service=c.execute("SELECT * FROM services").fetchone()
        self.start=1797950520

    def test_saved_connection_probe_preserves_service_and_rss_state(self):
        with store.db() as c:
            c.execute("UPDATE services SET token=?", (store.crypto().encrypt(b"test-only"),))
            store.put(c, "rss_plan", json.dumps({"mode": "Dry Run", "rules": {"1": {"revision": "r"}}}))
            c.execute("INSERT INTO rss_slots VALUES(1,?,?,?,?)", (self.start, self.start, "plan", "Would run"))
        # Commit the setup transaction, including its configuration journal,
        # before comparing the entire database around the read-only probe.
        with store.db() as c:
            before = list(c.iterdump())

        service = main.Service(id=1, name="Radarr", kind="Radarr", url=self.service["url"])
        with patch.object(main, "probe", new_callable=AsyncMock) as probe:
            probe.return_value = {"version": "1.0"}
            self.assertEqual(asyncio.run(main.connect("test", service)), {"version": "1.0"})
            probe.assert_awaited_once_with("Radarr", service.url, "test-only")
            probe.side_effect = main.Invalid("Connection timed out")
            with self.assertRaises(HTTPException) as failure:
                asyncio.run(main.connect("test", service))
            self.assertEqual(failure.exception.status_code, 400)
        with store.db() as c:
            self.assertEqual(before, list(c.iterdump()))

    def save(self,name,fmt="Standard",**changes):
        args=dict(name=name,kind="Telegram",target="-123",secret="123:fictional",
                  message_format=fmt,daily=True)
        args.update(changes)
        asyncio.run(main.destination("save",main.Destination(**args)))

    def observe(self,c,stamp,active=True,severity="warning"):
        record={"source":"IndexerLongTermStatusCheck","type":severity,"message":"PRIVATE_MEDIA",
                "wikiUrl":"https://hidden.invalid?api=PRIVATE_API_KEY"}
        cc.reconcile_health(c,self.service,diagnostics.checks([record] if active else []),stamp)

    def test_three_formats_and_recovery(self):
        for fmt in ("Compact","Standard","Detailed"):
            self.save(fmt,fmt)
        with store.db() as c:
            self.observe(c,self.start)
            self.observe(c,self.start+60,severity="error")
            self.observe(c,self.start+1560,False)
            self.observe(c,self.start+1600,severity="notice")
            rows=c.execute("SELECT * FROM outbox ORDER BY id").fetchall()
            self.assertEqual(len(rows),9)
            for i,fmt in enumerate(("Compact","Standard","Detailed")):
                alert,resolved,repeated=[r["msg"] for r in rows[i::3]]
                self.assertEqual(rows[i]["message_format"],fmt)
                self.assertIn("🟠 Radarr",alert)
                self.assertIn("🟢 Radarr",resolved)
                self.assertIn("26 min",resolved)
                self.assertIn("🔵 Radarr",repeated)
                if i==0:
                    self.assertNotIn("\n",alert)
                else:
                    self.assertIn("Possible impact",alert)
                    self.assertIn("Recommended action",alert)
                    self.assertIn("Previous severity · Error",resolved)
                    self.assertIn("EET",resolved)
                    self.assertNotIn("Possible impact",resolved)
                self.assertEqual("IndexerLongTermStatusCheck" in alert,i==2)
            self.assertIn("Occurrences in 24 h · 2",rows[-1]["msg"])
            self.assertIn("Last observed",rows[5]["msg"])
            self.assertNotIn("PRIVATE_",str(list(c.iterdump())))

    def test_daily_route_and_window(self):
        for fmt in ("Compact","Standard","Detailed"):
            self.save(fmt,fmt,alerts=False,recoveries=False)
        with store.db() as c:
            self.observe(c,self.start)
            self.observe(c,self.start+30,False)
            for _ in range(2):
                cc.notify(c,cc.report(c,self.start+100),"Daily","2026-12-22")
            rows=c.execute("SELECT msg FROM outbox ORDER BY id").fetchall()
            self.assertEqual(len(rows),3)
            self.assertNotIn("\n",rows[0][0])
            self.assertIn("New incidents · 1",rows[1][0])
            self.assertIn("Resolved incidents · 1",rows[2][0])
            self.assertIn("Still open · 0",rows[2][0])

    def test_unknown_health_and_other_incidents(self):
        self.save("QA","Detailed")
        with store.db() as c:
            items=diagnostics.checks([{"source":"PRIVATE_NAME","message":"PRIVATE_MESSAGE"}])
            cc.reconcile_health(c,self.service,items,self.start)
            for code in messages.EVENTS:
                cc.incident(c,self.service,code,True,reason="PRIVATE_REASON",observed=self.start)
                cc.incident(c,self.service,code,False,observed=self.start+32)
            rows=c.execute("SELECT msg FROM outbox").fetchall()
            self.assertEqual(set(messages.EVENTS), {"Unstable connection", "Service unavailable", "Queue warning",
                             "Task failed", "RSS sync overdue", "Byparr timeouts", "Stalled download",
                             "Unmatched client", "Repeated failures", "Growing queue",
                             "Delayed import", "Late library update"})
            self.assertEqual(len(rows),1 + 2 * len(messages.EVENTS))
            self.assertIn("Health check issue",rows[0][0])
            for row in rows:
                self.assertNotIn("PRIVATE",row[0])
            self.assertEqual(set(diagnostics.REASONS),set(messages.CHECKS))

    def test_prior_format_retained_and_link_revocation(self):
        self.save("Phone","Detailed",include_links=True,dashboard_url="https://dash.invalid")
        with store.db() as c:
            self.observe(c,self.start)
        self.save("Phone","Compact",id=1,revision=1,secret="",include_links=False)
        with store.db() as c:
            self.observe(c,self.start+90,False)
            store_text=c.execute("SELECT msg FROM outbox ORDER BY id").fetchall()
            self.assertIn("IndexerLongTermStatusCheck",store_text[0][0])
            self.assertNotIn("\n",store_text[1][0])
        with patch.object(cc,"send",new_callable=AsyncMock) as send:
            asyncio.run(cc.deliver())
            self.assertEqual(send.await_args.args[0]["_buttons"],[])
            self.assertIn("IndexerLongTermStatusCheck",send.await_args.args[1])
            self.assertEqual(send.await_args.args[0]["secret"],"123:fictional")

    def test_telegram_markup_and_opt_in(self):
        self.save("Private","Standard")
        self.save("Buttons","Detailed",include_links=True,dashboard_url="https://dashboard.invalid/sub/")
        with store.db() as c:
            c.execute("UPDATE services SET name='A <B> & C'")
            self.service=c.execute("SELECT * FROM services").fetchone()
            self.observe(c,self.start)
            self.assertNotIn("dashboard.invalid",str(list(c.iterdump())))
            self.assertNotIn("dashboard.invalid",json.dumps(cc.view(c)["destinations"]))
        with patch.object(cc.httpx.AsyncClient,"post",new_callable=AsyncMock) as post:
            post.return_value=cc.httpx.Response(200,json={"ok":True})
            asyncio.run(cc.deliver())
            self.assertEqual(post.await_count,2)
            plain,linked=sorted([call.kwargs["json"] for call in post.await_args_list],
                                key=lambda x:"reply_markup" in x)
            self.assertNotIn("reply_markup",plain)
            self.assertNotIn(".invalid",str(plain))
            self.assertIn("A &lt;B&gt; &amp; C",linked["text"])
            self.assertIn("<b>Recommended action</b>",linked["text"])
            self.assertEqual([x["url"] for x in linked["reply_markup"]["inline_keyboard"][0]],
                             ["https://radarr.invalid/base","https://dashboard.invalid/sub/#alerts"])

    def test_all_transports_and_button_rejection(self):
        cfg=dict(kind="Telegram",target="123",secret="synthetic",user="qa@example.invalid",
                 recipient="inbox@example.invalid",_buttons=[("View in Insightarr","https://dash.invalid/#alerts")])
        with patch.object(cc,"validate_url"), patch.object(cc.httpx.AsyncClient,"post",new_callable=AsyncMock) as post, patch.object(cc.smtplib,"SMTP_SSL") as smtp:
            ok=cc.httpx.Response(200,json={"ok":True})
            post.side_effect=[cc.httpx.Response(400,json={"description":"Button URL invalid"}),ok]
            asyncio.run(cc.send(cfg,"sample"))
            self.assertEqual(post.await_count,2)
            self.assertNotIn("reply_markup",post.await_args.kwargs["json"])
            post.side_effect=None
            post.return_value=ok
            for kind in cc.CHANNELS:
                if kind=="Telegram":
                    continue
                asyncio.run(cc.send(dict(cfg,kind=kind),messages.samples("Detailed")["Recovery"]))
                if kind=="SMTP":
                    envelope=smtp.return_value.__enter__.return_value.send_message.call_args.args[0]
                    self.assertIn("Indexer issue resolved",str(envelope["Subject"]))
                    payload=envelope.get_content()
                else:
                    payload=str(post.await_args.kwargs)
                self.assertIn("26 min",payload)
                self.assertIn("https://dash.invalid/#alerts",payload)

    def test_format_and_url_validation(self):
        with self.assertRaises(ValidationError):
            self.save("invalid","Verbose")
        for value in ("file:///tmp/x","http://u:p@host","https://host/#private",
                      "https://host/?apiKey=x","http://host:99999","http://host/../user"):
            with self.assertRaises(HTTPException):
                self.save("Blocked",include_links=True,dashboard_url=value)
        self.assertEqual(messages.elapsed(90062),"1 d 1 h 1 min 2 s")
        self.assertEqual(messages.elapsed(0),"0 s")

    def test_dry_preview_and_draft(self):
        with patch.object(cc,"send",new_callable=AsyncMock) as send:
            sample=main.preview("Detailed")
            self.assertEqual(set(sample),{"Alert","Recovery","Daily"})
            send.assert_not_called()
            args=main.Destination(name="Test",kind="Telegram",target="123",secret="1:test",
                                  message_format="Compact",alerts=False,recoveries=True)
            asyncio.run(main.destination("test",args))
            self.assertIn("Test notification",send.await_args.args[1])
            self.assertIn("26 min",send.await_args.args[1])
            self.assertNotIn("IndexerLongTermStatusCheck",send.await_args.args[1])
        with store.db() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM destinations").fetchone()[0],0)
