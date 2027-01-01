// Use tests/run_browser.py for the internal network, read-only inspection and disposable volumes.
const { chromium, webkit } = require("playwright-core");
const { createHash } = require("node:crypto");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const assert = require("node:assert/strict");

const site = "http://insightarr:18374", fixture = "http://fixtures:8000";
const headers = { "X-Insightarr": "1" };
const button = (scope, name) => scope.getByRole("button", { name, exact: true });
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
const privateMarker = /PRIVATE_|fixture-only/;
const legacy = ["Sonarr", "Radarr", "Whisparr", "qBittorrent", "Jellyfin"];
const rules = ["05,35", "15,45", "25,55"].map((minutes, i) => ({service:i+1, minutes}));
const windows = "01:55-02:15";
const digest = value => createHash("sha256").update(JSON.stringify(value)).digest("hex");
let phase = "launch";
const step = name => { phase = name; };

async function lab(engine, stage, version, run, titleRequests) {
  assert(["chromium", "webkit"].includes(engine));
  const options = { hasTouch:true, locale:"en-GB", viewport:{width:1440, height:950} };
  let context, browser, extension;
  try {
    if (engine === "webkit") {
      browser = await webkit.launch();
      context = await browser.newContext(options);
    } else {
      // Use Chromium's own per-tab zoom, including reflow.
      extension = fs.mkdtempSync(path.join(os.tmpdir(), "insightarr-zoom-"));
      fs.writeFileSync(path.join(extension, "manifest.json"), JSON.stringify({
        manifest_version:3, name:"Isolated tab zoom", version:"1", background:{service_worker:"zoom.js"}
      }));
      fs.writeFileSync(path.join(extension, "zoom.js"), "chrome.runtime.onInstalled.addListener(() => {});");
      context = await chromium.launchPersistentContext("", {
        ...options, executablePath:fs.existsSync("/usr/bin/chromium")?"/usr/bin/chromium":chromium.executablePath(),
        args:["--no-sandbox", "--disable-extensions-except=" + extension, "--load-extension=" + extension],
      });
    }
    const p = context.pages()[0] || await context.newPage();
    p.setDefaultTimeout(12000);
    const errors = [], writes = [], probes = [], preferences = [];
    p.on("pageerror", e => {
      const kind = /ResizeObserver loop/.test(e.message) ? "ResizeObserver loop" :
        ["Error","TypeError","RangeError","ReferenceError","SyntaxError","AbortError"].includes(e.name) ? e.name : "Page error";
      const place = e.stack?.match(/application\.js:\d+:\d+/)?.[0] || "no frame";
      errors.push(kind+" "+place);
    });
    p.on("request", r => {
      const url = new URL(r.url());
      if (url.pathname.startsWith("/api/titles/") && titleRequests && url.origin===site)
        titleRequests.push(url.pathname.slice("/api/titles/".length)+url.search);
      else if (url.pathname.startsWith("/api/titles/") || url.origin === fixture) errors.push("unexpected lookup");
      if(["0.8.1","0.8.2","0.9.1","0.9.2","0.9.3","1.0.0","1.0.1"].includes(version) && r.method()==="POST" && url.origin===site && url.pathname==="/api/preferences"){
        const body = r.postDataJSON();
        const fields = ["status","severity","direction","sort","order","rss","exclude","alert"];
        if(!body?.filters || Object.keys(body).length!==1 || privateMarker.test(r.postData()) ||
            !r.headers()["x-insightarr-session"] || Object.values(body.filters).some(filters=>
              Object.keys(filters).some(key=>!fields.includes(key)))) errors.push("unsafe preference");
        preferences.push(url.pathname);
      } else if (r.method() !== "GET" && url.pathname !== "/api/titles/videos") writes.push(url.pathname);
      if (url.pathname === "/api/services/test") {
        const payload = r.postDataJSON();
        probes.push([payload.id, "key" in payload, !!payload.key]);
      }
    });
    const api = async (route, data) => {
      const url = site + "/api/" + route;
      const response = data === undefined ? await p.request.get(url) : await p.request.post(url, {headers, data});
      assert.equal(response.status(), 200);
      assert.equal(response.headers()["cache-control"], "no-store");
      const body = await response.json();
      assert(!privateMarker.test(JSON.stringify(body)));
      return body;
    };
    const view = () => api("view");
    const fresh = async () => {
      const before = await view();
      await pause(1100); // timestamps use whole seconds
      await api("refresh", {});
      for (let i=0; i<80; i++) {
        const data = await view();
        if (data.services.length && data.services.every(r => r.checked > before.now)) return data;
        await pause(250);
      }
      throw Error("No fresh collection");
    };
    const seedLegacy = async () => {
      const initial = await view();
      assert.deepEqual(initial.services, []);
      assert.deepEqual(initial.overview.slice().sort(), ["attention", "speeds", "upcoming"]);
      for (const kind of legacy) {
        const name = kind === "Sonarr" ? "Sonarr North" : kind;
        await api("services/save", {kind, name, url:fixture + "/" + kind, key:"fixture-only"});
      }
      const initialPlan = await api("rss");
      assert.equal(initialPlan.mode, "Off");
      const plan = await api("rss", {version:initialPlan.version, enabled:true, windows, rules});
      await api("overview", {previous:initial.overview, panels:["review", "rss"]});
      return plan;
    };
    const verifyLegacy = async (data, originalVersion, extraManagers=[]) => {
      assert.equal(data.services.slice(0,5).length, 5);
      for (const [i, kind] of legacy.entries()) {
        const row = data.services[i];
        assert.equal(row.kind, kind);
        assert.equal(row.id, i+1);
        assert(row.online && !row.error && row.success === row.checked && data.now - row.success < 90);
      }
      const plan = await api("rss");
      assert.equal(plan.mode, "Dry Run");
      assert.equal(plan.version, originalVersion);
      assert.equal(plan.history.length, 1);
      assert.equal(plan.windows, windows);
      assert.equal(plan.rows.length, 3+extraManagers.length);
      for(const id of extraManagers) {
        const extra=plan.rows.find(r=>r.service===id);
        assert(extra && !extra.selected);
      }
      for (const [i, rule] of rules.entries()) {
        const row = plan.rows.find(r => r.service === rule.service);
        assert(row.selected && row.ready);
        assert.equal(row.minutes, rule.minutes);
        assert.equal(row.native, [15,30,30][i]);
        assert.equal(row.fallback, [75,45,75][i]);
      }
      assert.equal((await (await p.request.get(fixture + "/monitoring/writes")).json()), 0);
      return plan;
    };
    const verifyBackup = async () => {
      const backup = await api("backup", {});
      assert.match(backup.file, /^snapshot-\d+\.db$/);
      for (const name of ["insightarr.db", "backups/" + backup.file, "insightarr.db-wal", "insightarr.db-shm"]) {
        const file = "/inspect/" + name;
        if (!fs.existsSync(file) && name.includes(".db-")) continue;
        const bytes = fs.readFileSync(file);
        assert(!bytes.includes("PRIVATE_") && !bytes.includes("fixture-only"));
      }
    };
    const zoom = async factor => {
      const worker = context.serviceWorkers()[0] || await context.waitForEvent("serviceworker", {timeout:8000});
      const actual = await worker.evaluate(async factor => {
        const [tab] = await chrome.tabs.query({active:true, lastFocusedWindow:true});
        await chrome.tabs.setZoom(tab.id, factor);
        return chrome.tabs.getZoom(tab.id);
      }, factor);
      assert(Math.abs(factor - actual) < 0.001);
      await p.waitForFunction(f => Math.abs(devicePixelRatio - f) < 0.001 && Math.abs(innerWidth - 1440/f) <= 1, factor);
    };
    const setup = stage === "seed";
    step("authentication and version " + version);
    for (const route of ["view", "review", "system/status"])
      assert.equal((await p.request.get(site + "/api/" + route)).status(), 401);
    await p.goto(site);
    await p.locator(".auth-version").filter({hasText:"Insightarr " + version}).waitFor();
    const password = "disposable-fixture-only-030";
    if (["0.8.1","0.8.2","0.9.1","0.9.2","0.9.3","1.0.0","1.0.1"].includes(version)) await p.getByLabel("Username", {exact:true}).fill("admin");
    if (setup) {
      if(["0.8.0","0.8.1","0.8.2","0.9.1","0.9.2","0.9.3","1.0.0","1.0.1"].includes(version)) {
        await p.locator('select[name="mode"]').selectOption(process.env.LAB_MODE||"scheduling");
        const original=p.viewportSize();
        for(const width of [320,390]){
          await p.setViewportSize({width,height:844});
          assert(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
        }
        await p.setViewportSize(original);
      }
      await p.getByLabel("Setup code", {exact:true}).fill(fs.readFileSync("/inspect/setup-code", "utf8").trim());
      await p.getByLabel("Confirm password", {exact:true}).fill(password);
    }
    await p.getByLabel("Password", {exact:true}).fill(password);
    await button(p, setup ? "Create account" : "Sign in").click();
    await button(p, "Customize").waitFor();
    assert.equal((await api("system/status")).version, version);
    assert(!fs.existsSync("/inspect/setup-code"));
    writes.length = 0;
    await run({p, api, view, fresh, seedLegacy, verifyLegacy, verifyBackup, writes, preferences, probes, zoom, signIn:async client=>{
      const auth=await client.post(site+"/api/auth",{headers,data:["0.8.1","0.8.2","0.9.1","0.9.2","0.9.3","1.0.0","1.0.1"].includes(version) ? {username:"admin",password} : {password}});
      assert.equal(auth.status(),200);
    }});
    if (errors.length) console.error("Browser errors", errors.slice(0,3));
    if (preferences.length) console.log("Validated personal filter requests", preferences.length);
    assert.deepEqual(errors, []);
    assert(!privateMarker.test(await p.locator("body").innerText()));
    console.log("PASS", version, engine, (browser || context.browser())?.version(), stage, titleRequests?"title requests checked":"no script errors or title requests");
  } finally {
    if (context) await context.close();
    if (browser) await browser.close();
    if (extension) fs.rmSync(extension, {recursive:true});
  }
}

function failure(error) {
  // Avoid Playwright logs, form values, request data, cookies and upstream text.
  const source = error.stack?.match(/((upgrade|search|lab|incident|privacy|journey)03[0123]|service091|schedule091|tables091|upgrade091)\.cjs:\d+:\d+/g) ?? [];
  console.error("FAIL", phase, error.name, source.join(" "));
  process.exitCode = 1;
}

module.exports = {lab, failure, step, digest, button, site, fixture, privateMarker};
