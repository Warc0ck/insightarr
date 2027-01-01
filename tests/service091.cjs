// One fresh internal stack via tests/run_browser.py per engine. No production endpoints.
const assert=require("node:assert/strict");
const {request}=require("playwright-core");
const {lab,button,fixture,site,step,failure}=require("./lab030.cjs");

async function run({p,view,fresh,signIn,writes}) {
  const sidebar=p.locator("aside");
  const form=p.locator(".service-dialog");
  const field=name=>form.getByLabel(name,{exact:true});
  const name=field("Name"),key=field("API Key");
  const card=p.locator(".svc .card");
  const action=label=>button(form,label).click();
  const status=pattern=>form.getByRole("status").filter({hasText:pattern}).waitFor();
  step("contextual add actions");
  await button(sidebar,"Settings").click();
  await button(sidebar,"Services").click();
  const presets=p.locator(".svc .add");
  assert.equal(await presets.count(),4);
  for(const [index,kind] of ["Sonarr","qBittorrent","Jellyfin","Prowlarr"].entries()){
    const preset=presets.nth(index);
    assert((await preset.getAttribute("aria-label")).includes(kind));
    await preset.press("Enter");
    assert.equal(await form.locator("select").inputValue(),kind);
    await p.keyboard.press("Escape");
    await form.waitFor({state:"hidden"});
    assert(await preset.evaluate(el=>el===document.activeElement));
  }
  step("rejected credential and unreachable service");
  await button(p.locator(".toolbar"),"Add Service").click();
  await name.fill("North");
  await field("URL").fill(fixture+"/Sonarr");
  await key.fill("invalid-example");
  await action("Test");
  await status(/Authentication failed.*Settings → General/);
  await key.fill("fixture-only");
  await field("URL").fill("http://fixtures:8123/Sonarr");
  await action("Test");
  await status(/Check the URL, port/);
  assert.equal((await view()).services.length,0);
  await field("URL").fill(fixture+"/Sonarr");
  await action("Test");
  await status(/Connected · Sonarr/);
  assert.equal(await key.inputValue(),"fixture-only");
  await action("Save");
  await form.waitFor({state:"hidden"});
  await fresh();
  const peer=await request.newContext();
  try {
    await signIn(peer);
    for(let i=1;i<=3;i++){
      step("immediate recovery "+i);
      await card.click();
      await name.fill("Draft "+i);
      await key.fill("fixture-only");
      const {id,kind,url,editVersion}= (await view()).services[0];
      const saved="Other "+i;
      const response=await peer.post(site+"/api/services/save",{
        headers:{"X-Insightarr":"1"},data:{id,kind,url,editVersion,name:saved}
      });
      assert.equal(response.status(),200);
      const count=()=>writes.filter(path=>path==="/api/services/save").length;
      const before=count();
      await action("Save");
      await status(/Service changed/);
      assert.equal(count(),before+1);
      assert.equal(await name.inputValue(),"Draft "+i);
      assert.equal(await key.inputValue(),"fixture-only");
      await action("Cancel");
      await card.click();
      assert.equal(await name.inputValue(),saved);
      assert.equal(await key.inputValue(),"");
      await action("Test");
      await status(/Connected/);
      await action("Close");
      await card.click();
      await name.fill("North "+i);
      await action("Save");
      await card.getByText("North "+i,{exact:false}).first().waitFor();
      assert.equal((await view()).services[0].name,"North "+i);
      assert.equal(count(),before+2);
    }
    step("preserve selected fields across a failed refresh and a second conflict");
    const remote=async label=>{
      const {id,kind,url,editVersion}=(await view()).services[0];
      const response=await peer.post(site+"/api/services/save",{
        headers:{"X-Insightarr":"1"},data:{id,kind,url,editVersion,name:label}
      });
      assert.equal(response.status(),200);
    };
    await card.click();
    await name.fill("Local change");
    await key.fill("fixture-only");
    await remote("Remote change");
    await p.route(site+"/api/view",route=>route.abort(),{times:1});
    await action("Save");
    await status(/Could not refresh/);
    assert(await button(form,"Save").isDisabled());
    await action("Refresh saved values");
    await status(/Service changed/);
    const comparison=form.locator(".service-conflict");
    assert(!(await comparison.innerText()).includes("fixture-only"));
    await comparison.getByText("Remote change").waitFor();
    await p.setViewportSize({width:390,height:844});
    assert(await form.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
    await comparison.getByLabel("Keep my Name").check();
    await comparison.getByLabel("Keep my API Key").check();
    await action("Continue editing");
    assert.equal(await name.inputValue(),"Local change");
    assert.equal(await key.inputValue(),"fixture-only");
    assert.equal((await view()).services[0].name,"Remote change");
    await remote("Remote again");
    await action("Save");
    await status(/Service changed/);
    await comparison.getByText("Remote again").waitFor();
    await comparison.getByLabel("Keep my Name").check();
    p.once("dialog",dialog=>dialog.accept());
    await action("Continue editing");
    assert.equal(await key.inputValue(),"");
    await action("Test");
    await status(/Connected/);
    await name.fill("North 3");
    await action("Save");
    await form.waitFor({state:"hidden"});
    await p.setViewportSize({width:1440,height:950});
    await card.getByText("North 3",{exact:false}).first().waitFor();
  } finally {await peer.dispose()}
  step("saved connection and offline Help");
  await button(p,"Test All").click();
  await p.getByText(/Tested .*1 connected · 0 failed/).waitFor();
  await button(sidebar,"Monitoring").click();
  await button(p.locator("#nav-Monitoring"),"North 3").click();
  await p.locator(".monitoring").waitFor();
  for(const topic of ["Service monitoring","Queue and Download Journey"]){
    if(topic.startsWith("Queue")){
      await button(sidebar,"Activity").click();
      await p.locator("#nav-Activity").getByRole("button",{name:/^Queue/}).click();
      await p.locator(".queue-table").waitFor();
    }
    const help=button(p,"Help");
    await p.context().setOffline(true);
    await help.press("Enter");
    const box=p.locator(".history-help");
    await box.getByText("Help · "+topic,{exact:true}).waitFor();
    await box.getByText("Why is a download unmatched?").waitFor();
    await p.setViewportSize({width:390,height:844});
    await p.setViewportSize({width:844,height:390});
    await button(box,"Close").tap();
    await box.waitFor({state:"hidden"});
    assert(await help.evaluate(el=>el===document.activeElement));
    await p.context().setOffline(false);
    await p.setViewportSize({width:1440,height:950});
  }
  step("concurrent browser editors and removal");
  const second=await require("playwright-core")[process.argv[2]==="chromium"?"webkit":"chromium"].launch();
  try{
    const peer=await second.newPage({viewport:{width:1440,height:950}});
    peer.setDefaultTimeout(12000);
    await signIn(peer.request);
    await peer.goto(site);
    for(const page of [p,peer]){
      const settings=button(page.locator("aside"),"Settings");
      if(await settings.getAttribute("aria-expanded")!=="true")await settings.click();
      await button(page.locator("#nav-Settings"),"Services").click();
      await page.locator(".svc .card").click();
    }
    const remote=peer.locator(".service-dialog");
    await name.fill("Local name");
    await key.fill("fixture-only");
    await remote.getByLabel("Name",{exact:true}).fill("Latest name");
    await button(remote,"Save").click();
    await remote.waitFor({state:"hidden"});
    await action("Save");
    await status(/Service changed/);
    await form.getByLabel("Keep my API Key").check();
    p.once("dialog",dialog=>dialog.accept());
    await action("Continue editing");
    assert.equal(await name.inputValue(),"Latest name");
    assert.equal(await key.inputValue(),"fixture-only");
    await action("Test");
    await status(/Connected/);
    await peer.locator(".svc .card").click();
    peer.once("dialog",dialog=>dialog.accept());
    await button(remote,"Remove").click();
    await remote.waitFor({state:"hidden"});
    await action("Save");
    await status(/service was removed/);
    assert.equal(await key.inputValue(),"fixture-only");
    assert(await button(form,"Save").isDisabled());
    await action("Cancel");
    await form.waitFor({state:"hidden"});
    assert.equal((await view()).services.length,0);
  }finally{await second.close()}
}
lab(process.argv[2],"seed","1.0.1",run).catch(failure);
