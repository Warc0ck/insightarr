// Fresh internal fixture stack per engine. Use LAB_MODE=scheduling.
const assert=require("node:assert/strict");
const {lab,button,fixture,step,failure}=require("./lab030.cjs");

async function run({p,api,fresh,writes}){
  await api("services/save",{kind:"Sonarr",name:"North",url:fixture+"/Sonarr",key:"fixture-only"});
  await fresh();
  await button(p.locator("aside"),"Settings").click();
  await button(p.locator("#nav-Settings"),"Scheduling").click();
  const panel=p.locator(".rss-grid");
  const checkbox=label=>panel.getByRole("checkbox",{name:label,exact:true});
  const save=button(panel,"Save Schedule");
  const cancel=button(panel,"Cancel");
  const start=panel.getByLabel("Start time");
  const minutes=panel.getByLabel("North minutes");
  step("first rehearsal draft");
  await panel.getByText("Upcoming slots · Saved schedule").waitFor();
  await button(panel,"Add blackout").click();
  assert(await save.isDisabled());
  await cancel.click();
  await checkbox("North").check();
  await minutes.fill("10,40");
  await checkbox("Enable Dry Run").check();
  await panel.getByText(/Saving starts a 12-hour/).waitFor();
  await button(panel,"Add blackout").click();
  await start.fill("01:10");
  await panel.getByLabel("Duration").selectOption("30");
  await panel.getByText(/Resumes at 01:40/).waitFor();
  const preview=panel.locator(".draft-preview");
  await preview.getByText("60 min gap → 75 min proposed backup").waitFor();
  await preview.getByText(/Skipped in the next 24 hours · 1/).click();
  await preview.locator("details li").filter({hasText:"01:10"}).waitFor();
  assert.equal(await preview.locator(".rss-slot").count(),8);
  for(const [width,height] of [[320,640],[390,844],[844,390],[768,1024],[1024,768],[834,1194],[1194,834],[1440,960]]){
    await p.setViewportSize({width,height});
    assert(await preview.evaluate(el=>[document.documentElement,el,...el.querySelectorAll(".rss-slot,.draft-service,summary")]
      .every(x=>x.scrollWidth<=x.clientWidth+1)));
  }
  assert.equal((await api("rss")).mode,"Off");
  await save.click();
  await panel.getByText("Schedule saved",{exact:true}).waitFor();
  const plan=await api("rss");
  assert.equal(plan.mode,"Dry Run");
  assert.equal(plan.rows[0].fallback,75);
  assert(await button(panel,"Activate Managed").isDisabled());
  step("discard and review");
  await minutes.fill("11,12");
  await preview.getByText(/Allow 10 minutes/).waitFor();
  assert.equal(await preview.locator(".rss-slot").count(),0);
  await minutes.fill("15,35,55");
  await preview.getByText(/15, 35, 55 min past/).waitFor();
  assert.equal((await api("rss")).version,plan.version);
  await panel.getByText(/60 min gap → 75 min backup/).waitFor();
  await panel.getByText(/Saving restarts the 12-hour/).waitFor();
  await start.fill("23:55");
  await panel.getByText(/Resumes at 00:25 next day/).waitFor();
  await checkbox("Enable Dry Run").uncheck();
  await panel.getByText(/Saving stops Dry Run/).waitFor();
  await preview.getByText(/Example times only/).waitFor();
  await cancel.click();
  assert.equal(await preview.count(),0);
  assert.equal(await minutes.inputValue(),"10,40");
  assert.equal(await start.inputValue(),"01:10");
  assert(await checkbox("Enable Dry Run").isChecked());
  assert.equal((await api("rss")).version,plan.version);
  assert.equal(writes.filter(path=>path==="/api/rss").length,1);
  assert(!writes.includes("/api/rss/control"));
  assert.equal(await (await p.request.get(fixture+"/monitoring/writes")).json(),0);
}
lab(process.argv[2],"seed","1.0.0",run).catch(failure);
