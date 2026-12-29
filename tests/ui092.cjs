// One fresh internal stack via tests/run_browser.py per engine. Use LAB_MODE=scheduling.
// Only the isolated fixture is contacted. Never log response bodies or form values.
const assert=require("node:assert/strict");
const {request}=require("playwright-core");
const {lab,button,fixture,site,step,failure}=require("./lab030.cjs");

async function run({p,api,view,fresh,signIn,writes,zoom}){
  const nav=p.locator("aside");
  const open=async(group,name)=>{
    const section=button(nav,group);
    if(await section.getAttribute("aria-expanded")!=="true")await section.click();
    if(name==="Queue")await nav.getByRole("button",{name:/^Queue/}).click();
    else await button(nav,name).click();
  };
  const action=(scope,name)=>button(scope,name).click();
  const refresh=()=>action(p.locator(".toolbar"),"Refresh");
  const wait=async(selector,pattern)=>p.locator(selector).filter({hasText:pattern}).first().waitFor();
  const fit=async selector=>{
    for(const [width,height] of [[320,640],[390,844],[844,390],[768,1024],[1024,768],
      [834,1194],[1194,834],[1440,960],[1920,1080]]){
      await p.setViewportSize({width,height});
      assert(await p.evaluate(selector=>[document.documentElement,...document.querySelectorAll(selector)]
        .every(el=>el.scrollWidth<=el.clientWidth+1),selector),"Overflow at "+width);
    }
    await p.setViewportSize({width:1440,height:960});
    for(const factor of [1.25,1.5,1]){
      if(process.argv[2]==="chromium")await zoom(factor);
      else await p.setViewportSize({width:Math.round(1440/factor),height:Math.round(960/factor)});
      assert(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),"Zoom overflow");
    }
  };
  step("menu focus, touch, rotation and Escape");
  await p.setViewportSize({width:390,height:844});
  const menu=button(p,"Menu");
  await menu.waitFor();
  // Finish the desktop-to-phone media query change before the first key gesture.
  await p.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
  await menu.press("Enter");
  await p.waitForFunction(()=>document.activeElement?.closest("aside"));
  for(let i=0;i<16;i++){
    await p.keyboard.press("Tab");
    assert(await p.evaluate(()=>!!document.activeElement?.closest("aside,.hamb")));
  }
  await p.keyboard.press("Escape");
  assert(await menu.evaluate(el=>el===document.activeElement));
  await menu.tap();
  await p.setViewportSize({width:844,height:390});
  await p.waitForFunction(()=>!document.querySelector("main").inert);
  await p.setViewportSize({width:390,height:844});
  await nav.waitFor({state:"hidden"});
  await menu.tap();
  await button(nav,"System").tap();
  await button(nav,"Backup").tap();
  await wait("article p",/SQLite file itself is not encrypted/);
  await p.route("**/api/backup",route=>route.fulfill({status:503,json:{detail:"Unavailable"}}));
  await action(p,"Back Up Now");
  await wait("[role=alert]",/Could not confirm the backup/);
  assert.equal(await p.locator("footer").filter({hasText:"Dashboard offline"}).count(),0);
  await fit("article");
  console.log("PASS menu, Escape, rotation, touch, backup guidance and isolated error");

  step("renamed service during schedule editing");
  await api("services/save",{kind:"Sonarr",name:"North",url:fixture+"/Sonarr",key:"fixture-only"});
  await fresh();
  const peer=await request.newContext();
  await signIn(peer);
  const rename=async name=>{
    const {id,kind,url,editVersion}=(await view()).services.find(s=>s.kind==="Sonarr");
    const res=await peer.post(site+"/api/services/save",
      {headers:{"X-Insightarr":"1"},data:{id,kind,url,editVersion,name}});
    assert.equal(res.status(),200);
  };
  try{
    await open("Settings","Scheduling");
    const grid=p.locator(".rss-grid");
    await grid.getByLabel("North minutes").waitFor();
    await rename("South");
    await refresh();
    await grid.getByLabel("South minutes").waitFor();
    await grid.getByLabel("South",{exact:true}).check();
    await grid.getByLabel("South minutes").fill("00,30");
    await grid.getByLabel("Enable Dry Run").check();
    await action(grid,"Add blackout");
    await grid.getByLabel("Start time").fill("03:00");
    await grid.getByLabel("Duration").selectOption("60");
    await wait(".draft-preview",/105 min proposed backup/);
    await wait(".draft-preview",/native timer may run/);
    await rename("West");
    await refresh();
    await button(grid,"Reload Schedule").waitFor();
    assert(await button(grid,"Save Schedule").isDisabled());
    assert.equal(await grid.getByLabel("South minutes").inputValue(),"00,30");
    await wait(".rss-actions",/Current services · West/);
    await action(grid,"Reload Schedule");
    await grid.getByLabel("West minutes").waitFor();
    assert(await button(grid,"Save Schedule").isDisabled());
    step("RSS refresh failed independently, blocked Managed schedule and recovery");
    const plan=await api("rss"),dataNow=(await view()).now;
    let mode="failed",version="one",native=15;
    await p.route("**/api/rss",route=>{
      if(mode==="failed")return route.fulfill({status:503,json:{}});
      if(mode==="Dry Run")return route.fulfill({json:{...plan,mode,version,since:dataNow-50000,
        summary:{verified:1,total:1,rehearsal:{eligible:true,minimum:43200,elapsed:50000,remaining:0,
          recorded:1,expected:1,counts:[],reasons:[]}},
        rows:plan.rows.map(r=>({...r,selected:true,state:"Observed",native,fallback:105}))}});
      return route.fulfill({json:{...plan,mode,version,planTz:"America/New_York",blocked:true,previous:true,
        warnings:["Time zone changed. Check the saved time zone."],
        summary:{verified:1,total:1},rows:plan.rows.map(r=>({...r,selected:true,state:"Verified",fallback:105}))}});
    });
    await p.route("**/api/rss/recovery",route=>route.fulfill({json:{rows:[]}}));
    await refresh();
    await wait("[role=alert]",/Schedule refresh failed/);
    mode="Managed";
    await action(p,"Retry schedule");
    await wait("[role=alert]",/Saved time zone · America/);
    assert(await button(grid,"Edit Schedule").isDisabled());
    assert(await button(grid,"Restore Previous Schedule").isDisabled());
    await action(grid,"Pause Scheduling");
    await button(grid,"Confirm Pause").waitFor();
    version="two";
    await refresh();
    await button(grid,"Confirm Pause").waitFor({state:"hidden"});
    await action(grid,"Pause Scheduling");
    await action(grid,"Cancel");
    mode="failed";
    await refresh();
    await wait(".plan-summary",/Last recorded checks/);
    assert(await button(grid,"Pause Scheduling").isEnabled());
    mode="Recovery";
    await action(p,"Retry schedule");
    await button(grid,"Restore Native Timers").waitFor();
    assert(await button(grid,"Restore Native Timers").isEnabled());
    await fit(".rss,.rss-actions,.rss-grid");
    mode="Dry Run";
    await refresh();
    await action(grid,"Activate Managed");
    await button(grid,"Confirm Activation").waitFor();
    native=20;
    await refresh();
    await button(grid,"Confirm Activation").waitFor({state:"hidden"});
    await wait(".rss-grid [role=status]",/timer readings changed/);
    assert(!writes.includes("/api/rss/control")&&!writes.includes("/api/rss"));
    console.log("PASS clock change, second session, stale draft, failed refresh, blocked control and restoration");

    step("stale API service grant and failed comparison");
    await open("Settings","API Access");
    const access=p.locator(".api-access"),form=access.locator("form");
    await action(access,"Add API Key");
    await form.getByLabel("Name",{exact:true}).fill("Trial");
    await form.getByLabel("Selected services only").check();
    await form.getByLabel("West",{exact:true}).check();
    await rename("East");
    await action(form,"Save");
    await button(form,"Review changes").waitFor();
    assert(await button(form,"Save").isDisabled());
    await p.route("**/api/access",route=>route.fulfill({status:503,json:{}}),{times:1});
    await action(form,"Review changes");
    await wait(".grant-review",/Could not load/);
    await action(form,"Review changes");
    await wait(".grant-review",/West → East/);
    await fit(".api-access,.grant-review");
    await action(form,"Continue editing");
    assert.equal(await form.getByLabel("Name",{exact:true}).inputValue(),"Trial");
    assert(await form.getByLabel("East",{exact:true}).isChecked());
    assert.equal(writes.filter(path=>path==="/api/access/create").length,1);
    step("removed instance keeps original identifier until explicitly removed");
    const settings=await api("access");
    await p.route("**/api/access/create",route=>route.fulfill({status:409,json:{}}),{times:1});
    await p.route("**/api/access",route=>route.fulfill({json:{...settings,services:[]}}),{times:1});
    await action(form,"Save");
    await action(form,"Review changes");
    await wait(".grant-review",/East → Removed/);
    await action(form,"Continue editing");
    assert(await button(form,"Save").isDisabled());
    await action(form,"Remove unavailable service #"+settings.services[0].id);
    assert(await button(form,"Save").isDisabled());
    assert.equal(writes.filter(path=>path==="/api/access/create").length,2);
    await action(form,"Cancel");
    assert.equal((await api("access")).keys.length,0);

    step("OIDC review preserves masked input and requires another test");
    await open("Settings","Authentication");
    const wizard=p.locator("section.oidc");
    await button(wizard,"Setup").first().click();
    await action(wizard,"Next");
    await wizard.getByLabel("Authentik URL").fill("https://auth.example.invalid");
    await wizard.getByLabel("Client ID").fill("synthetic-client");
    const secret=wizard.getByLabel("Client Secret");
    await secret.fill("fixture-only");
    await rename("Center");
    await action(wizard,"Test");
    const provider=await api("oidc");
    await p.route("**/api/oidc",route=>route.fulfill({json:{...provider,configRevision:"synthetic-change"}}),{times:1});
    await action(wizard,"Review changes");
    await wait(".grant-review",/East → Center/);
    assert(!(await wizard.innerText()).includes("fixture-only"));
    await fit(".oidc,.grant-review");
    assert(await button(wizard,"Continue editing").isDisabled());
    await wizard.getByLabel(/I reviewed the saved provider settings/).check();
    await action(wizard,"Continue editing");
    assert(await button(wizard,"Next").isDisabled());
    assert(await secret.evaluate(el=>el.type==="password"&&el.value==="fixture-only"));
    assert.equal(writes.filter(path=>path==="/api/oidc/test").length,1);
    assert(!writes.includes("/api/oidc/enable"));
    await action(wizard,"Cancel");
    console.log("PASS stale API and OIDC service names, review retry, explicit continuation, no replay");
  }finally{await peer.dispose()}

  step("hidden tab aborts pending lookup and restarts only on visibility");
  await p.evaluate(()=>{
    const real=window.fetch,probe=window.probe={started:0,aborted:0,hidden:false};
    Object.defineProperty(document,"hidden",{get:()=>probe.hidden,configurable:true});
    window.fetch=(url,options)=>{
      if(!String(url).startsWith("/api/titles/"))return real(url,options);
      probe.started++;
      return new Promise((resolve,reject)=>options.signal.addEventListener("abort",()=>{
        probe.aborted++;reject(new DOMException("Aborted","AbortError"));
      }));
    };
  });
  await open("Activity","Queue");
  await action(p.locator(".toolbar"),"Show titles");
  const visibility=hidden=>p.evaluate(hidden=>{
    window.probe.hidden=hidden;
    document.dispatchEvent(new Event("visibilitychange"));
  },hidden);
  await p.waitForFunction(()=>window.probe.started===1);
  await visibility(true);
  await p.waitForFunction(()=>window.probe.aborted===1);
  await action(p.locator(".toolbar"),"Hide titles");
  await action(p.locator(".toolbar"),"Show titles");
  assert.equal(await p.evaluate(()=>window.probe.started),1);
  await visibility(false);
  await p.waitForFunction(()=>window.probe.started===2);
  await action(p.locator(".toolbar"),"Hide titles");
  await p.waitForFunction(()=>window.probe.aborted===2);
  console.log("PASS simulated visibility, pending title abort, no hidden lookup and visible restart");

  step("synthetic personal subscriptions and moving reports");
  const data=await view();
  const me={...data.me,role:"Custom",permissions:["overview","statistics","reports","generate","alerts"]};
  let now=data.now;
  await p.route(/\/api\/view(\?|$)/,route=>route.fulfill({json:{...data,me,now}}));
  let revision=1;
  const attempts=[];
  await p.route("**/api/subscriptions",route=>{
    if(route.request().method()==="GET")return route.fulfill({json:{destinations:[
      {id:1,name:revision===1?"First":"Second",revision,alerts:false,reports:false}]}});
    attempts.push(route.request().postDataJSON().revision);
    revision=2;
    return route.fulfill({status:409,json:{detail:"Destination changed."}});
  });
  const ends=[];
  await p.route("**/api/reports/summary?*",route=>{
    const params=new URL(route.request().url()).searchParams;
    const start=Number(params.get("start")),end=Number(params.get("end"));
    ends.push(end);
    return route.fulfill({json:{generatedAt:now,current:{start,end,seconds:end-start,coverage:100,
      samples:1,status:"Complete",excludedSeconds:0,excludedSamples:0},baseline:null,
      metrics:[{id:"sample",label:"Measurement",current:null,status:"Restricted"}]}});
  });
  await p.reload();
  await p.locator(".account-menu>button").click();
  await action(p.locator(".account-menu"),"My Account");
  await action(p.locator(".account nav"),"Subscriptions");
  const personal=p.locator(".personal-subscription");
  await personal.getByLabel("Alerts").check();
  await action(personal,"Save");
  await action(personal,"Discard draft and reload");
  await wait(".personal-subscription","Second");
  assert(!await personal.getByLabel("Alerts").isChecked());
  assert(await button(personal,"Save").isDisabled());
  assert.deepEqual(attempts,[1]);
  await open("Statistics","Statistics / Reports");
  assert.equal(await button(nav,"Statistics / Events").count(),0);
  await action(p,"Generate report");
  await wait(".report-result",/Restricted measurements/);
  now+=600;
  const updated=p.waitForResponse(response=>response.url().includes("/api/reports/summary?"));
  await refresh();
  await updated;
  await wait(".report-result",/Restricted measurements/);
  await action(p,"Generate report");
  await wait(".report-result",/Restricted measurements/);
  assert.deepEqual(ends,[now-600,now,now]);
  step("locked reports retain their interval after refresh");
  await open("Statistics","Statistics / Task Runs");
  await action(p,"Lock time range");
  const locked=Number(await p.locator(".time-lock").getAttribute("data-end"));
  await open("Statistics","Statistics / Reports");
  await action(p,"Generate report");
  await wait(".report-result",/Restricted measurements/);
  now+=1200;
  const repeated=p.waitForResponse(response=>response.url().includes("/api/reports/summary?"));
  await refresh();
  await repeated;
  await wait(".report-result",/Restricted measurements/);
  assert.deepEqual(ends.slice(-2),[locked,locked]);
  assert.equal(await (await p.request.get(fixture+"/monitoring/writes")).json(),0);
  console.log("PASS subscription conflict, scoped statistics, restricted metrics, moving and locked reports");
}

lab(process.argv[2],"seed","1.0.0",run).catch(error=>{
  console.error(error.stack?.match(/ui092\.cjs:\d+:\d+/g)??[]);
  failure(error);
});
