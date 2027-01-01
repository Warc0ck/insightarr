// Run once per engine on a fresh internal network via tests/run_browser.py with lab030.cjs.
const assert=require("node:assert/strict");
const {lab,button,fixture,step,failure}=require("./lab030.cjs");
const engine=process.argv[2];
async function run({p,api,view,fresh,zoom}){
  step("lock an earlier range before the first incident");
  await button(p.locator("aside"),"Alerts").click();
  await button(p,"Lock time range").click();
  await button(p,"Return to Live").waitFor();
  await button(p.locator("aside"),"Overview").click();
  step("one empty queue and two independent stalled transfers");
  assert.equal((await p.request.post(fixture+"/map/pair")).status(),200);
  for(const kind of ["Sonarr","Radarr","qBittorrent"])
    await api("services/save",{kind,name:kind,url:fixture+"/"+kind,key:"fixture-only"});
  await api("journey/thresholds",{service:2,version:0,stall:1,unmatched:30,failures:5,
    backlog:5,importDelay:60,libraryDelay:60});
  const data=await fresh();
  assert.equal(data.services.find(s=>s.id===1).stats.total,0);
  assert.equal(data.services.find(s=>s.id===2).stats.total,2);
  await p.reload();
  step("service check from Overview using keyboard");
  const health=p.getByRole("region",{name:"Service health",exact:true});
  const tabs=p.getByRole("group",{name:"Service views"});
  const monitor=button(p,"Monitor Sonarr");
  await monitor.press("Enter");
  await health.getByText("Recommended action",{exact:true}).waitFor();
  assert.match(await health.innerText(),/IndexerLongTermStatusCheck/);
  assert.equal(await button(health,"Details").getAttribute("aria-expanded"),"true");
  assert(await button(health,"Details").evaluate(el=>el===document.activeElement));
  const fit=async()=>{
    assert(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1&&
      [...document.querySelectorAll("main,.dismissed-alerts,.service-health,.journey-warnings,.journey-stages")]
      .every(el=>el.scrollWidth<=el.clientWidth+1)));
  };
  const layouts=async()=>{
    for(const [width,height] of [[320,740],[390,844],[844,390],[768,1024],[1024,768],[834,1194],
      [1194,834],[1280,800],[1920,1080],[1440,950]]){
      step("fit "+width+" "+(await health.count()?"health":"journey"));
      await p.setViewportSize({width,height});
      await fit();
    }
    if(engine==="chromium")for(const scale of [1.25,1.5,1]){await zoom(scale);await fit()}
  };
  await layouts();
  step("source issue retained through acknowledgement and personal dismissal");
  await button(health,"Acknowledge").tap();
  await button(health,"Undo acknowledgement").waitFor();
  await button(p,"Active alerts · 0").waitFor();
  await button(health,"Dismiss").click();
  await button(health,"Restore").waitFor();
  await health.getByText("Acknowledged · 1",{exact:true}).waitFor();
  await health.getByText("Dismissed · 1",{exact:true}).waitFor();
  await button(tabs,"Queue").click();
  await button(p,"Health issues · 1").click();
  await button(health,"Restore").click();
  await button(health,"Undo acknowledgement").click();
  await button(p,"Active alerts · 1").waitFor();
  await button(health,"Dismiss").click();
  await button(health,"Restore").waitFor();
  await button(p.locator("aside"),"Overview").click();
  await monitor.waitFor({state:"hidden"});
  step("dismissed alert opens the exact occurrence despite a saved filter");
  const notice=p.locator(".dismissed-alerts");
  await button(notice,"Return to Live and view alert").click();
  await button(p,"Monitor Sonarr").waitFor();
  await button(p.locator("aside"),"Overview").click();
  await api("preferences",{filters:{Alerts:{status:"Acknowledged"}}});
  await p.reload();
  await notice.getByText("1 dismissed alert still needs acknowledgement").waitFor();
  assert.equal(await p.getByText("No alerts need attention.").count(),0);
  await layouts();
  await button(notice,"View alert").press("Enter");
  await button(p,"Show all alerts").waitFor();
  await button(p,"Monitor Sonarr").waitFor();
  assert.equal((await api("preferences")).filters.Alerts.status,"Acknowledged");
  await button(p,"Manage").click();
  await button(p,"Acknowledge").tap();
  await button(p,"Undo acknowledgement").waitFor();
  await button(p.locator("aside"),"Overview").click();
  await button(p,"Customize").waitFor();
  await notice.waitFor({state:"hidden"});
  await button(p.locator("aside"),"Alerts").click();
  await button(p,"Reset").click();
  await button(p,"Monitor Sonarr").click();
  await button(health,"Restore").click();
  await button(health,"Undo acknowledgement").click();
  await button(health,"Acknowledge").waitFor();
  await button(p,"Active alerts · 1").click();
  await button(p,"Monitor Sonarr").tap();
  await health.getByText("Recommended action",{exact:true}).waitFor();
  await button(health,"Dismiss").click();
  await button(health,"Restore").waitFor();
  await button(p.locator("aside"),"Overview").click();
  await notice.waitFor();
  step("real minute of zero speed on two transfers");
  for(let n=0;n<55;n++){
    if((await view()).journeyWarnings.filter(w=>w.service===2).length===2)break;
    await p.waitForTimeout(2000);
  }
  await p.reload();
  const warnings=p.getByRole("region",{name:"Journey warnings"});
  await button(p,"Monitor Radarr").click();
  const stages=warnings.getByRole("region",{name:"Journey stages"});
  await stages.getByText("Download speed",{exact:true}).waitFor();
  assert.match(await stages.innerText(),/seeders/);
  assert.equal(await stages.locator("details[open]").count(),0);
  assert.equal(await warnings.locator("ul > li").count(),2);
  await layouts();
  step("one personal dismissal and one shared acknowledgement");
  await button(warnings,"Dismiss").first().tap();
  await button(warnings,"Dismiss").nth(1).waitFor({state:"hidden"});
  await button(warnings,"Acknowledge").click();
  await warnings.waitFor({state:"hidden"});
  await button(p,"Active alerts · 0").waitFor();
  await p.reload();
  step("mixed group joins the personal dismissal list exactly once");
  await button(p.locator("aside"),"Overview").click();
  await notice.getByText("2 dismissed alerts still need acknowledgement").waitFor();
  await notice.locator("summary").tap();
  assert.equal(await notice.getByRole("button").count(),2);
  await notice.getByRole("button",{name:/Radarr/}).tap();
  await button(p,"Show all alerts").waitFor();
  await button(p,"Monitor Radarr").click();
  const controls=p.locator(".queue-table:visible .current-stage:visible");
  await controls.nth(1).waitFor();
  assert.equal(await warnings.count(),0);
  for(let i=0;i<2;i++){
    step("restore handled item "+i);
    if(!await button(controls.nth(i),"Hide Journey").count())
      await button(controls.nth(i),"View Journey").click();
    const region=p.locator(".queue-table:visible .journey-actions:visible");
    await region.waitFor();
    await (await button(region,"Restore").count()?button(region,"Restore"):button(region,"Undo acknowledgement")).click();
    await button(warnings,"Dismiss").nth(i).waitFor();
  }
  assert.equal((await view()).journeyWarnings.filter(w=>w.service===2).length,2);
  assert.equal((await (await p.request.get(fixture+"/monitoring/writes")).json()),0);
  console.log("PASS empty queue, direct Health, retained source warning, mixed actions, two stalls, reload, restore and layout");
}
lab(engine,"seed","1.0.1",run).catch(error=>{
  console.error(error.stack?.match(/alerts093\.cjs:\d+:\d+/g));
  failure(error);
});
