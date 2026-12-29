// Fresh internal project via tests/run_browser.py per engine. No screenshots, traces, credentials or response dumps.
const assert=require("node:assert/strict");
const {randomBytes}=require("node:crypto");
const {request}=require("playwright-core");
const {lab,button,site,fixture,step,failure}=require("./lab030.cjs");
const engine=process.argv[2];
const headers={"X-Insightarr":"1"};
const url=route=>site+"/api/"+route;
const username="observer";
const display="LongDisplayName".repeat(5);
const password=randomBytes(24).toString("base64url");
async function run({p,api,view,zoom,signIn,fresh}){
  const aside=p.locator("aside");
  const modal=p.getByRole("dialog");
  const editor=p.locator(".user-editor");
  const details=p.locator(".user-detail");
  const label=(scope,name)=>scope.getByLabel(name,{exact:true});
  async function nav(group,name){
    step("Navigate "+name);
    if(!await button(aside,name).isVisible())await button(aside,group).click();
    await button(aside,name).click();
  }
  async function fit(where){
    for(const [width,height] of [[320,680],[375,800],[390,844],[844,390],[768,1024],[1024,768],
                                  [834,1194],[1194,834],[1440,950],[1920,1080]]){
      step(where+" "+width);
      await p.setViewportSize({width,height});
      await p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
      const issues=await p.evaluate(()=>{
        const nodes=[document.documentElement,...document.querySelectorAll(
          "header,.account-menu .options,.account,.account .profile,.account nav,.account-admin,.user-detail,.user-sessions,.user-editor,.grant-grid,.account-admin .scroll,.user-sessions .scroll,.landing")];
        return nodes.filter(el=>el.clientWidth&&el.scrollWidth>el.clientWidth+1)
          .map(el=>[el.tagName,el.className,el.clientWidth,el.scrollWidth]);
      });
      if(issues.length)console.log("Overflow",JSON.stringify(issues.slice(0,4)));
      assert(!issues.length);
    }
    await p.setViewportSize({width:1440,height:950});
    if(engine==="chromium")for(const f of [1.25,1.5,1]){
      await zoom(f);
      assert(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    }
  }
  async function exit(){
    await p.locator(".account-menu>button").click();
    await button(p,"Sign Out").click();
    await button(p,"Sign in").waitFor();
  }
  async function confirmAction(scope,name){
    p.once("dialog",dialog=>dialog.accept());
    await button(scope,name).click();
  }
  async function noTraces(temporary){
    const traces=await p.evaluate(()=>JSON.stringify([localStorage,sessionStorage,history.state,location.href]));
    assert(![password,temporary,display,username,"Restricted"].some(value=>traces.includes(value)));
  }
  step("Two instances and a shared client");
  for(const [kind,name,path] of [["Sonarr","North","Sonarr"],["Sonarr","Restricted","SonarrArchive"],
                                  ["qBittorrent","Downloads","qBittorrent"]]){
    await api("services/save",{kind,name,url:fixture+"/"+path,key:"fixture-only"});
  }
  const data=await fresh();
  const north=data.services.find(s=>s.name==="North").id;
  const shared=data.services.find(s=>s.name==="Downloads").id;
  for(const name of ["Assigned","Unassigned"]){
    await api("destination/save",{kind:"Webhook",name,target:fixture+"/incident-inbox/"+name,
      alerts:false,recoveries:false,daily:false,secret:"fixture-only",rules:{services:[north]}});
  }
  await nav("Settings","Users");
  step("Create viewer and recover from a duplicate name");
  await button(p,"Add User").and(p.locator("button:enabled")).press("Enter");
  await modal.waitFor();
  assert(await button(editor,"Save").isDisabled());
  await label(editor,"Username").fill("admin");
  await label(editor,"Display Name").fill(display);
  await label(editor,"North").check();
  await label(editor,"Downloads").check();
  await label(editor,"Assigned").check();
  assert(!await label(editor,"Restricted").isChecked());
  assert(!await label(editor,"Show media titles").isChecked());
  await button(editor,"Save").click();
  await editor.getByRole("alert").waitFor();
  assert(await label(editor,"North").isChecked());
  await label(editor,"Username").fill(username);
  await fit("User editor");
  await p.setViewportSize({width:390,height:844});
  await button(editor,"Save").tap();
  const temporary=await label(editor,"One-time password").inputValue();
  assert(temporary.length>=12);
  await button(editor,"Close").tap();
  await button(p,username).tap();
  await button(details,"Edit").tap();
  assert(await button(editor,"Save").isDisabled());
  await editor.getByRole("combobox",{name:"Role"}).selectOption("Custom");
  await label(editor,"Show media titles").check();
  await button(editor,"Cancel").tap();
  await fit("User details");
  step("Stale revision and draft isolation");
  const record=(await api("users")).users.find(u=>u.username===username);
  assert.equal(record.role,"Viewer");
  assert.deepEqual(record.services.sort(),[north,shared].sort());
  await button(details,"Edit").click();
  await label(editor,"Display Name").fill("Stale draft");
  await api("users",{action:"save",id:record.id,revision:record.revision,username,display,
                     role:record.role,services:record.services,permissions:[],destinations:record.destinations});
  await button(editor,"Save").click();
  await editor.getByRole("alert").waitFor();
  assert.equal(await label(editor,"Display Name").inputValue(),"Stale draft");
  await p.keyboard.press("Escape");
  await modal.waitFor({state:"hidden"});
  await noTraces(temporary);
  step("Broadcast sign-out clears other tabs");
  const second=await p.context().newPage();
  try{
    await second.goto(site);
    await button(second,"Customize").waitFor();
    await exit();
    await button(second,"Sign in").waitFor();
    assert(!(await second.locator("body").innerText()).includes("Restricted"));
  }finally{await second.close()}
  step("Temporary login");
  await label(p,"Username").fill(username);
  await label(p,"Password").fill(temporary);
  await button(p,"Sign in").press("Enter");
  await label(p,"Current password").waitFor();
  assert.equal((await p.request.get(url("view"))).status(),403);
  await fit("Temporary password form");
  step("First sign-in and scoped dashboard");
  await label(p,"Current password").fill(temporary);
  await label(p,"New password").fill(password);
  await label(p,"Confirm new password").fill(password);
  const changed=p.waitForResponse(response=>response.url()===url("account/password"));
  await button(p,"Change Password").click();
  assert.equal((await changed).status(),200);
  assert(!(await api("me")).temporary);
  await view();
  await button(p,"Customize").waitFor();
  await p.locator(".service-name").filter({hasText:"North"}).waitFor();
  const listing=await view();
  assert.deepEqual(listing.services.map(s=>s.id).sort(),[north,shared].sort());
  assert(!JSON.stringify(listing).includes("Restricted"));
  assert(!await p.getByText("Restricted",{exact:true}).count());
  for(const name of ["Users","System","API Access","Scheduling","Service settings","Authentication"])
    assert(!await button(p,name).count());
  assert.equal((await p.request.get(url("view?service="+data.services.find(s=>s.name==="Restricted").id))).status(),404);
  assert(listing.services.find(s=>s.id===shared).limited);
  assert.deepEqual(listing.services.find(s=>s.id===shared).stats,{});
  assert.equal((await p.request.get(url("titles/"+north))).status(),403);
  for(const route of ["users","audit","system/status"])
    assert.equal((await p.request.get(url(route))).status(),403);
  await fit("Viewer dashboard");
  await noTraces(temporary);
  const peer=await request.newContext();
  try{
    step("Second session and targeted revocation");
    assert.equal((await peer.post(url("auth"),{headers,data:{username,password}})).status(),200);
    await p.locator(".account-menu>button").click();
    await button(p.locator(".account-menu"),"Active Sessions").click();
    await button(p.locator(".user-sessions"),"Revoke").waitFor();
    await fit("Personal sessions");
    await confirmAction(p.locator(".user-sessions"),"Revoke");
    await button(p.locator(".user-sessions"),"Revoke").waitFor({state:"hidden"});
    assert.equal((await peer.get(url("view"))).status(),401);
    assert.equal((await api("me")).username,username);
    await button(p.locator(".account nav"),"My Account").click();
    await p.locator(".profile").waitFor();
    await fit("My Account");
    step("Assigned destinations and personal subscriptions");
    await button(p.locator(".account nav"),"Subscriptions").click();
    const subscription=p.locator(".personal-subscription");
    await subscription.getByText("Assigned",{exact:true}).waitFor();
    assert(!await p.getByText("Unassigned",{exact:true}).count());
    assert(await button(subscription,"Save").isDisabled());
    await label(subscription,"Alerts").check();
    await button(subscription,"Cancel").click();
    assert(!await label(subscription,"Alerts").isChecked());
    await label(subscription,"Daily report").check();
    await button(subscription,"Save").click();
    await subscription.getByRole("status").waitFor();
    const assigned=await api("subscriptions");
    assert.deepEqual(assigned.destinations,[{id:record.destinations[0],name:"Assigned",revision:1,alerts:false,reports:true}]);
    await fit("Personal subscriptions");
    step("An old tab cannot write after a cookie switch");
    await label(subscription,"Alerts").check();
    const previous=(await api("me")).privacySession;
    await signIn(p.request);
    const rejected=p.waitForResponse(response=>response.url()===url("subscriptions")&&response.request().method()==="POST");
    await button(subscription,"Save").click();
    const response=await rejected;
    assert.equal(response.status(),401);
    assert(response.request().headers()["x-insightarr-session"]===previous);
    await button(p,"Sign in").waitFor();
    assert(!(await p.locator("body").innerText()).includes(display));
    await noTraces(temporary);
    assert.equal((await peer.post(url("auth"),{headers,data:{username,password}})).status(),200);
    assert.equal((await api("me")).role,"Administrator");
    await p.reload();
    await button(p,"Customize").waitFor();
    await nav("Settings","Users");
    step("Disable terminates existing sessions");
    await button(p,username).click();
    await confirmAction(details,"Disable");
    await button(details,"Enable").waitFor();
    assert.equal((await peer.get(url("view"))).status(),401);
    await nav("System","Audit Log");
    step("Audit privacy");
    await p.getByText("Disable user",{exact:true}).first().waitFor();
    const audit=JSON.stringify(await api("audit"));
    assert(![password,temporary,display,"Restricted","http://","fixture-only"].some(value=>audit.includes(value)));
    await fit("Audit Log");
  }finally{await peer.dispose()}
}
lab(engine,"seed","1.0.0",run).catch(error=>{
  console.error(error.stack?.match(/users081\.cjs:\d+:\d+/g)??[]);
  failure(error);
});
