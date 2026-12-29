"""Report values, permissions and maintenance masks on disposable stores."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi import Response
import httpx

from app import access, collector, main, report_metrics, reports, store, users


class ReportScope(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for module, name, value in ((store, "ROOT", root), (store, "DB", root/"synthetic.db"),
                                    (main, "ROOT", root), (main, "sessions", {})):
            self.enterContext(patch.object(module, name, value))
        store.init()
        self.end = 1800000000
        for module in (main, store):
            self.enterContext(patch.object(module, "now", return_value=self.end))
        self.start = a = self.end - 600
        self.period = dict(start=a, end=self.end)
        self.compare = dict(self.period, beforeStart=a-600, beforeEnd=a)
        with store.db() as c:
            for sid, kind in enumerate(("Sonarr", "Sonarr", "Prowlarr", "Jellyfin", "qBittorrent"), 1):
                c.execute("""INSERT INTO services(id,name,kind,token,url,enabled,checked,success)
                             VALUES(?,?,?,?,?,1,?,?)""",
                          (sid, "Example "+str(sid), kind, store.crypto().encrypt(b"test"),
                           f"https://service{sid}.invalid", self.end, self.end))
                for minute in range(a-600, self.end, 60):
                    c.execute("INSERT INTO coverage_minutes VALUES(?,?,?,0,0,0,0)", (sid, minute, minute+10))
            for sid in (1, 2):
                c.execute("INSERT INTO events VALUES(?, '1', ?, 'grabbed', 'ref')", (sid, a+10))
                c.execute("INSERT INTO incidents(service,code,opened) VALUES(?,'PRIVATE_ISSUE',?)", (sid, a))
            c.execute("""INSERT INTO annotations(revision,start,end,services,title,note)
                         VALUES(1,?,?,'[1]','PRIVATE_TITLE','PRIVATE_NOTE')""", (a, a+10))
            for services, at in (("[1,2]", a+60), ("[2]", a+120)):
                c.execute("""INSERT INTO notification_windows(created,starts,ends,days,services,once_start,once_end)
                             VALUES(?,'00:00','00:01','[]',?,?,?)""", (a, services, at, at+60))
            users.create_external(c, "owner", "Owner", "Administrator", None, True)
            self.uid = users.create_external(c, "limited", "Limited", "Custom", [1,3,4,5], True)
        state = main.issue_session(Response(), self.uid)
        self.client = httpx.AsyncClient(base_url="https://app.example.test/api/",
            headers={"X-Insightarr":"1", "X-Insightarr-Session":state["ref"]},
            cookies={"sid":next(iter(main.sessions))}, transport=httpx.ASGITransport(app=main.app))
        self.addAsyncCleanup(self.client.aclose)

    def permissions(self, *extra):
        with store.db() as c:
            c.execute("UPDATE accounts SET permissions=? WHERE id=?",
                      (json.dumps(["reports", *extra]), self.uid))

    async def request(self, route, params, expected=200):
        response = await self.client.get(route, params=params)
        self.assertEqual(response.status_code, expected)
        self.assertNotIn("PRIVATE_", response.text)
        return response.json()

    def restricted(self, row, baseline):
        self.assertEqual(row["status"], "Restricted", row["id"])
        self.assertEqual(row["baselineStatus"], "Restricted" if baseline else None)
        for key in ("current", "baseline", "delta", "percent"):
            self.assertIsNone(row[key], row["id"])

    async def test_report_only_does_not_infer_zero_from_hidden_tables(self):
        self.permissions()
        report = await self.request("reports/summary", dict(self.period, includeAnomalies=True))
        self.assertGreaterEqual(report["generatedAt"], self.end)
        self.assertEqual(report["serviceCount"], 4)
        self.assertEqual({row["service"] for row in report["current"]["serviceCoverage"]}, {1,3,4,5})
        self.assertEqual(report["current"]["annotationTimes"], [])
        rows = {r["id"]: r for r in report["metrics"]}
        self.assertEqual(rows["health.enabled"]["current"], 4)
        for key in ("downloads.grabs", "incidents.open", "incidents.opened", "anomalies.opened",
                    "annotations.count", "prowlarr.queries", "library.scans", "transfers.downloaded"):
            self.restricted(rows[key], False)
        await self.request("reports/compare", self.compare, 403)
        await self.request("reports/summary", dict(self.period, service=1), 403)

    async def test_grants_restore_true_zero_and_scoped_counts_on_each_read(self):
        self.permissions("generate")
        params = dict(self.compare, service=1, includeAnomalies=True)
        report = await self.request("reports/compare", params)
        rows = {r["id"]: r for r in report["metrics"]}
        for key in ("downloads.grabs", "incidents.opened", "anomalies.opened", "annotations.count"):
            self.restricted(rows[key], True)
        self.restricted(rows["incidents.open"], False)
        await self.request("reports/compare", dict(params, service=2), 404)
        for permission in ("activity", "monitoring"):
            self.permissions("generate", permission, "alerts")
            report = await self.request("reports/compare", params)
            rows = {r["id"]: r for r in report["metrics"]}
            for key in ("downloads.grabs", "incidents.opened"):
                self.assertEqual(rows[key]["current"], 1)
                self.assertEqual(rows[key]["baseline"], 0)
                self.assertEqual(rows[key]["delta"], 1)
            self.assertEqual(rows["anomalies.opened"]["current"], 0)
            self.assertEqual(rows["incidents.open"]["current"], 1)
            self.restricted(rows["annotations.count"], True)

    async def test_scoped_maintenance_is_applied_and_no_other_service_ids_are_published(self):
        self.permissions("generate", "statistics")
        report = await self.request("reports/compare", dict(self.compare, excludeMaintenance=True))
        comparison = await self.request("compare", dict(self.compare, exclude=True))
        for data in (report, comparison):
            for period in ("current", "baseline"):
                self.assertEqual(data[period]["excludedSeconds"], 60)
                self.assertEqual(data[period]["excludedSamples"], 4)
        row = next(r for r in comparison["metrics"] if r["label"] == "Prowlarr queries")
        self.assertIsNone(row["current"])
        self.assertIsNone(row["baseline"])
        self.assertIsNone(row["delta"])
        self.assertEqual((await self.request("view", {}))["maintenance"], [])
        with store.db() as c:
            me = users.load(c, self.uid)
        token = users.identity.set(me)
        try:
            with store.db() as c:
                self.assertEqual([json.loads(r[0]) for r in c.execute("SELECT services FROM notification_windows")],
                                 [[1]])
        finally:
            users.identity.reset(token)

    async def test_shared_client_only_exposes_health_not_hidden_history(self):
        self.permissions("generate", "alerts", "activity")
        with store.db() as c:
            c.execute("INSERT INTO incidents(service,code,opened) VALUES(3,'PRIVATE_SHARED',?)", (self.start,))
            c.execute("INSERT INTO gaps VALUES(3,?,?)", (self.start, self.start+10))
        report = await self.request("reports/compare", dict(self.compare, service=3, includeAnomalies=True))
        rows = {r["id"]: r for r in report["metrics"]}
        self.assertEqual(rows["health.online"]["current"], 1)
        self.assertEqual(rows["health.enabled"]["current"], 1)
        self.assertEqual(rows["health.stale"]["current"], 0)
        self.assertEqual(rows["byparr.timeouts"]["status"], "Not applicable")
        for key in ("incidents.opened", "anomalies.opened", "health.gaps", "health.failures",
                    "performance.failures", "prowlarr.queries"):
            self.restricted(rows[key], True)
        self.restricted(rows["incidents.open"], False)

    async def test_external_aggregate_permissions_and_unrestricted_reports(self):
        with store.db() as c:
            full = report_metrics.calculate(c, **self.period)
            rows = {r["id"]: r for r in full["metrics"]}
            self.assertEqual(rows["annotations.count"]["current"], 1)
            self.assertEqual(rows["prowlarr.queries"]["current"], 0)
            self.assertEqual(rows["downloads.grabs"]["current"], 2)
            access.install(c, [1,3], users.ALL, external=True)
            scoped = report_metrics.calculate(c, **self.period, services=[1,3], strictAnnotations=True)
            rows = {r["id"]: r for r in scoped["metrics"]}
            self.assertEqual(rows["annotations.count"]["current"], 1)
            self.assertEqual(rows["downloads.grabs"]["current"], 1)
            self.assertEqual(rows["incidents.open"]["current"], 1)
            self.restricted(rows["prowlarr.queries"], False)

    async def test_report_test_rechecks_session_and_destination_after_preview_validation(self):
        with store.db() as c:
            c.execute("""INSERT INTO destinations(name,kind,config,rules)
                         VALUES('Receiver','Webhook',?,'{}')""", (store.crypto().encrypt(b'{}'),))
        prepare = reports.prepare
        for change, expected in (("session", 401), ("destination", 409), ("role", 403)):
            state = main.issue_session(Response(), 1)
            self.client.cookies.set("sid", next(sid for sid, row in main.sessions.items() if row is state))
            self.client.headers["X-Insightarr-Session"] = state["ref"]
            item = dict(destination=1, destinationRevision=1, sections=["health"])
            preview = await self.client.post("report-settings/preview", json=item)
            self.assertEqual(preview.status_code, 200)
            item.update(confirmed=True, previewToken=preview.json()["previewToken"])

            def changed(*args):
                result = prepare(*args)
                with store.db() as c:
                    if change == "session":
                        main.sessions.clear()
                    elif change == "destination":
                        c.execute("UPDATE destinations SET enabled=0 WHERE id=1")
                    else:
                        c.execute("UPDATE accounts SET role='Viewer' WHERE id=1")
                return result

            with patch.object(collector, "send") as send, patch.object(reports, "prepare", side_effect=changed):
                result = await self.client.post("report-settings/test", json=item)
                self.assertEqual(result.status_code, expected)
                send.assert_not_awaited()
            with store.db() as c:
                c.execute("UPDATE destinations SET enabled=1 WHERE id=1")
