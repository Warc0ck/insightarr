// No server or real credentials. Intercept every request before it leaves the browser.
const { chromium, webkit } = require("playwright-core");
const assert = require("node:assert/strict");
const path = require("node:path");
const dist = process.argv[2] || path.resolve(__dirname, "../web/dist");
const site = "http://insightarr.invalid";
const stamp = 1800000000;
const servers = [3, 17].map(id=>({
  id, kind:"Jellyfin", name:"PRIVATE_SERVER_"+id, enabled:true, online:true,
  url:"http://server-"+id+".invalid", editVersion:"fixture-"+id, checked:stamp, success:stamp,
  stats:{playing:1, transcoding:0, paused:0}
}));
const row = {service:1, name:"North", plan:"fixture", due:stamp-800, decision:"Blocked",
  state:"Skipped", reason:"Stale collection", origin:"Managed", signal:"Managed RSS run missed",
  dispatchDelay:null, startDelay:null, duration:null, lastCompleted:null, expected:1, completed:0,
  adherence:0, incomplete:true, missed:1, skipped:1, unconfirmed:0, blackout:0, fallback:0};
const me = {id:1, username:"admin", display:"Administrator", role:"Administrator",
  permissions:[], services:null, temporary:false, local:true, revision:1};
const fixture = {
  "/api/me": me,
  "/api/views": {revision:0,views:[]},
  "/api/setup": {setup:false},
  "/api/view": {me,privacySession:"fixture",preferences:{filters:{}},services:servers,incidents:[],overview:[],queue:[],tasks:[],runs:[],now:stamp,tz:"UTC"},
  "/api/system/status": {version:"1.0.0",uptime:40,dbBytes:1024,freeBytes:2048,
    integrityAt:null,maintenanceAt:null,backupAt:null,collectorAge:1,schedulerAge:1,
    mode:"Managed",pending:0,failed:0,warnings:[]},
  "/api/rss/health": {rows:[row],signals:[row],executions:[row],limited:false},
  "/api/coverage": {hours:24,rows:[]},
  "/api/system/events": {rows:[],total:0,components:[],services:[]}
};
async function checkVerificationTimer(page,context) {
  const wizard=page.locator("section.oidc");
  const button=(name,area=wizard)=>area.getByRole("button",{name,exact:true});
  const timer=wizard.getByRole("timer");
  const save=button("Save & Enable");
  let attempt=0, verified=false, saves=0;
  await context.route(site+"/fixture-login",route=>route.fulfill({body:"Synthetic sign-in"}));
  await page.route(site+"/api/**",route=>{
    const req=route.request(), name=new URL(req.url()).pathname.slice(5);
    if(name==="oidc")return route.fulfill({json:{revision:"fixture",config:null,services:[]}});
    if(name==="oidc/test")return route.fulfill({json:{ok:true}});
    if(name==="oidc/test-signin"){
      assert.equal(req.postDataJSON().config.client,"fixture-client");
      return route.fulfill({json:{url:site+"/fixture-login",state:"attempt-"+(++attempt),expiresIn:300}});
    }
    if(name==="account/oidc/result")
      return route.fulfill({json:{status:verified?"verified":"waiting",expiresIn:verified?75:272}});
    if(name==="oidc/enable"){
      assert.equal(req.postDataJSON().state,"attempt-3");
      saves++;
      return route.fulfill({json:{ok:true}});
    }
    return route.fallback();
  });
  const start=Date.now();
  const jump=async (seconds,event="visibilitychange")=>{
    await page.clock.setFixedTime(new Date(start+seconds*1000));
    await page.evaluate(e=>(e==="pageshow"?window:document).dispatchEvent(new Event(e)),event);
  };
  const test=async ()=>{
    const popup=context.waitForEvent("page");
    await button("Test Sign-In").click();
    const child=await popup;
    await child.waitForURL(site+"/fixture-login");
    await child.close();
    await page.bringToFront();
  };
  await button("Settings",page.locator("aside")).click();
  await button("Authentication",page.locator("aside")).click();
  await button("Setup").first().click();
  await button("Next").click();
  await wizard.getByLabel("Authentik URL").fill("https://auth.example.test");
  await wizard.getByLabel("Client ID").fill("fixture-client");
  await wizard.getByLabel("Client Secret").fill("fixture-only");
  await button("Test").click();
  await button("Next").click();
  await button("Next").click();
  await jump(0);
  await test();
  await timer.filter({hasText:"5:00 remaining"}).waitFor();
  await page.clock.setFixedTime(new Date(start+1000));
  await timer.filter({hasText:"4:59 remaining"}).waitFor();
  await jump(28);
  await wizard.getByText("4:32 remaining",{exact:true}).waitFor();
  assert(await save.isDisabled());
  for(const [width,height] of [[320,680],[390,844],[844,390],[834,1194],[1194,834]]){
    await page.setViewportSize({width,height});
    assert(await page.evaluate(()=>[document.documentElement,...document.querySelectorAll(".oidc,.oidc-countdown,.oidc-actions")]
      .every(el=>el.scrollWidth<=el.clientWidth+1)));
  }
  await jump(301,"pageshow");
  await wizard.getByRole("alert").filter({hasText:/Verification expired/}).waitFor();
  assert(await save.isDisabled() && await timer.count()===0);
  verified=true;
  await test();
  await wizard.getByText(/Identity verified/).waitFor();
  await wizard.getByText("1:15 remaining",{exact:true}).waitFor();
  assert(await save.isEnabled());
  await jump(375);
  await wizard.getByText("0:01 remaining",{exact:true}).waitFor();
  await jump(376);
  await wizard.getByText(/Verification expired/).waitFor();
  assert(await save.isDisabled() && saves===0);
  await test();
  await wizard.getByText(/Identity verified/).waitFor();
  await save.click();
  await wizard.getByText("External sign-in enabled.").waitFor();
  assert.equal(saves,1);
  assert.equal(await timer.count(),0);
}
async function run(engine) {
  const browser = await engine.launch();
  try {
    const context = await browser.newContext({serviceWorkers:"block"});
    context.setDefaultTimeout(6000);
    const page = await context.newPage();
    const errors = [];
    let allowTitles = false;
    page.on("pageerror", e=>errors.push(e.name));
    await context.route("**/*",route=>{
      const req=route.request(), url=new URL(req.url()), p=url.pathname;
      if(url.origin===site && req.method()==="POST" && p==="/api/preferences"){
        const body=req.postDataJSON();
        if(req.headers()["x-insightarr-session"]!=="fixture" || /PRIVATE_/.test(req.postData()) ||
            Object.keys(body).length!==1 || !body.filters) errors.push("unsafe personal settings");
        return route.fulfill({json:body});
      }
      if(url.origin===site && req.method()==="GET"){
        if(p==="/api/view" && url.searchParams.has("service")){
          const id=Number(url.searchParams.get("service"));
          return route.fulfill({json:{...fixture[p],services:servers.filter(s=>s.id===id)}});
        }
        if(allowTitles && p==="/api/titles/playing")
          return route.fulfill({json:{3:["PRIVATE_TITLE_3"],17:["PRIVATE_TITLE_17"]}});
        if(fixture[p]) return route.fulfill({json:fixture[p]});
        if(["/","/application.css","/application.js","/favicon.png","/insightarr.svg","/apple-touch-icon.png"].includes(p))
          return route.fulfill({path:path.join(dist,p==="/"?"index.html":p)});
      }
      errors.push("unexpected request");
      return route.abort();
    });
    await page.goto(site);
    const button=(area,name)=>page.locator(area).getByRole("button",{name,exact:true});
    await button("aside","Overview").waitFor();
    assert.equal(await page.locator('header [aria-label="Service settings"]').count(),0);
    await button("aside","System").click();
    await button("aside","Status").click();
    await page.getByText("Managed RSS run missed",{exact:true}).waitFor();
    await page.getByText("Execution evidence",{exact:false}).click();
    await page.getByText("Skipped",{exact:true}).filter({visible:true}).last().waitFor();
    for(const width of [360,834,1440]){
      await page.setViewportSize({width,height:900});
      assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
    }
    await button(".toolbar","Events").click();
    await page.getByText("No events match these filters.").waitFor();
    const heading=(tab,name)=>tab.getByRole("heading",{level:1,name,exact:true}).waitFor();
    const privateState=async()=>assert(await page.evaluate(()=>
      !/PRIVATE_/i.test(decodeURIComponent(location.href)+JSON.stringify(history.state))
    ),"Private text entered the URL or browser history");
    const reload=async name=>{
      await heading(page,name);
      await privateState();
      await page.reload();
      await heading(page,name);
      await privateState();
    };
    await reload("System / Events");
    await page.getByText("No events match these filters.").waitFor();

    await button("aside","Activity").click();
    await button("aside","Now Playing").click();
    await button(".toolbar","Show titles").waitFor();
    allowTitles=true;
    await button(".toolbar","Show titles").click();
    await page.getByText("PRIVATE_TITLE_17",{exact:true}).waitFor();
    await privateState();
    await page.getByRole("searchbox",{name:"Filter rows"}).fill("PRIVATE_QUERY");
    await page.getByText("No matching rows",{exact:true}).waitFor();
    await privateState();
    await button(".toolbar","Hide titles").click();
    allowTitles=false;
    await reload("Activity / Now Playing");
    await button(".toolbar","Show titles").waitFor();

    await button("aside","Settings").click();
    await button("aside","Services").click();
    await button("article","Capabilities").click();
    await page.getByRole("region",{name:"Capabilities · "+servers[1].name}).waitFor();
    await reload("Settings / Services");
    await page.getByRole("region",{name:"Capabilities · "+servers[1].name}).waitFor();

    await page.getByPlaceholder("Find a page or service").fill(servers[1].name);
    await button(".finder",servers[1].name).click();
    await button(".monitoring","Library Scans").click();
    const period=page.locator(".service-actions").getByRole("combobox",{name:"Period"});
    await period.selectOption("168");
    const scans=page.getByRole("heading",{name:"Library scans · Last 7 days",exact:true});
    await scans.waitFor();
    const other=await context.newPage();
    other.on("pageerror",e=>errors.push(e.name));
    await other.goto(site);
    await heading(other,"Overview");
    await reload("Monitoring / "+servers[1].name);
    await scans.waitFor();
    assert.equal(await period.inputValue(),"168");
    await heading(other,"Overview");
    await other.close();

    await page.goto(site+"/#alerts");
    await reload("Alerts");
    await page.getByText("No alerts recorded",{exact:true}).waitFor();
    await button("aside","Overview").click();
    await reload("Overview");
    assert.equal(new URL(page.url()).hash,"");
    await checkVerificationTimer(page,context);
    assert.deepEqual(errors,[]);
    console.log("PASS isolated "+engine.name()+" status, scheduler, events, layout, reload, two tabs, navigation privacy and OIDC countdown");
  } finally {await browser.close()}
}
(async()=>{for(const engine of [chromium,webkit]) await run(engine)})().catch(e=>{console.error(e.name, e.stack?.match(/browser_ci\.cjs:\d+:\d+/g)); process.exitCode=1});
