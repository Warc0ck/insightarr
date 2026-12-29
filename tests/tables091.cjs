// Fresh internal fixture stack per engine. No titles or live upstream commands.
const {lab,button,fixture,site,step,failure}=require("./lab030.cjs");
const assert=require("node:assert/strict");
const engine=process.argv[2];
const widths=[[320,640],[390,844],[844,390],[768,1024],[1024,768],[834,1194],[1194,834],[1920,1080],[1440,960]];
async function run({p,api,fresh,zoom}){
  step("empty Queue");
  const nav=p.locator("aside");
  await button(nav,"Activity").click();
  await p.locator("#nav-Activity").getByRole("button",{name:/^Queue/}).click();
  await p.locator(".queue-table").getByText("No items in connected *arr queues",{exact:true}).waitFor();
  await button(nav,"Overview").click();
  for(const [suffix,name] of [["Sonarr","Series North"],["SonarrArchive","Series Archive"]])
    await api("services/save",{kind:"Sonarr",url:fixture+"/"+suffix,key:"fixture-only",name});
  await fresh();
  await p.reload();
  await button(nav,"Activity").click();
  await p.locator("#nav-Activity").getByRole("button",{name:/^Queue/}).click();
  const queue=p.locator(".queue-table");
  const rows=table=>table.locator(":scope > .scroll > table > tbody > tr:not(.detail-row)");
  await rows(queue).nth(31).waitFor();
  const filter=p.locator(".queue-filters").getByLabel("Service");
  await filter.selectOption("Series Archive");
  assert.equal(await rows(queue).count(),1);
  await button(queue,"View Journey").click();
  await queue.getByText("Download Journey · #11").waitFor();
  await button(queue,"Hide Journey").click();
  await filter.selectOption("Series North");
  await button(queue,"Item").click();
  await button(queue,"Item").click();
  const item=rows(queue).filter({has:p.getByText("#11",{exact:true})});
  assert.equal(await item.getByRole("button").count(),1);
  const scope=async(table,kind)=>{
    const row=kind==="queue"?item:rows(table).first();
    const toggle=row.locator(kind==="queue"?".journey-toggle":".row-toggle");
    const secondary=row.locator(".secondary-field").first();
    const fit=async()=>{
      const issues=await table.evaluate(el=>[document.documentElement,...el.querySelectorAll(".scroll, .journey,td,th,button")]
        .filter(x=>x.clientWidth && x.scrollWidth>x.clientWidth+1)
        .map(x=>[x.tagName,x.className,x.clientWidth,x.scrollWidth]).slice(0,5));
      if(issues.length)console.error(kind,issues);
      assert.deepEqual(issues,[]);
    };
    let count=0;
    const check=async(touch)=>{
      const w=await p.evaluate(()=>innerWidth);
      step(kind+" "+w);
      await fit();
      const compact=await table.locator(":scope > .scroll").evaluate(el=>el.clientWidth<=1040);
      assert.equal(await secondary.isVisible(),!compact);
      if(kind==="queue"||compact){
        if(touch)await toggle.tap();else await toggle.press("Enter");
        await secondary.waitFor();
        if(kind==="queue"){
          await queue.locator(".journey-stages").waitFor();
          await queue.getByText("Download Journey · #11").waitFor();
          assert.equal(await toggle.innerText(),"Hide Journey");
          assert.equal(await filter.inputValue(),"Series North");
          assert.equal(await queue.locator("th[aria-sort=descending]").count(),1);
        }
        assert.equal(await toggle.getAttribute("aria-expanded"),"true");
        await fit();
        if(!touch)assert(await toggle.evaluate(el=>el===document.activeElement));
        if(touch)await toggle.tap();else await toggle.press("Enter");
        assert.equal(await toggle.getAttribute("aria-expanded"),"false");
        assert.equal(await secondary.isVisible(),!compact);
      }
      count++;
    };
    for(const [width,height] of widths){
      await p.setViewportSize({width,height});
      await check(width<1200);
    }
    for(const factor of [1.25,1.5]){
      if(engine==="chromium")await zoom(factor);
      else await p.setViewportSize({width:1440/factor,height:960/factor});
      await check(false);
    }
    if(engine==="chromium")await zoom(1);
    await p.setViewportSize({width:1440,height:960});
    console.log("PASS",kind,count,"sizes");
  };
  await scope(queue,"queue");
  step("stable row, sort and position");
  await p.setViewportSize({width:768,height:1024});
  const mid=rows(queue).nth(15).locator(".journey-toggle");
  await mid.evaluate(el=>el.scrollIntoView({block:"center"}));
  const top=await p.evaluate(()=>scrollY);
  await mid.press("Enter");
  await queue.locator(".journey-stages").waitFor();
  await mid.press("Enter");
  assert(Math.abs(top-await p.evaluate(()=>scrollY))<=1);
  await p.setViewportSize({width:1440,height:960});
  await button(p.locator("#nav-Activity"),"Timeline").click();
  step("return to filtered queue");
  await p.goBack();
  await rows(queue).nth(30).waitFor();
  assert.equal(await filter.inputValue(),"Series North");
  assert.equal(await queue.locator("th[aria-sort=descending]").count(),1);
  await p.goForward();
  const runs=p.locator('[aria-label="Recent runs"]');
  await rows(runs).nth(1).waitFor();
  await runs.getByLabel("Filter rows").fill("Series North");
  await button(runs,"Started").click();
  await scope(runs,"runs");
  assert.equal(await runs.getByLabel("Filter rows").inputValue(),"Series North");
  assert.equal(await runs.locator("th[aria-sort=ascending]").count(),1);
  const data=await api("rss");
  // Exercise decision layout with a synthetic browser response only.
  data.recent=[{name:"Series North",service:1,due:1800000000,seen:1800000003,outcome:"Would run"},
    {name:"Series Archive",service:2,due:1800000600,seen:1800000600,outcome:"Unconfirmed",observed:true}];
  await p.route(site+"/api/rss",route=>route.fulfill({json:data}));
  await button(nav,"Settings").click();
  await button(p.locator("#nav-Settings"),"Scheduling").click();
  await button(p.locator('[aria-label="Scheduling views"]'),"History").click();
  const decisions=p.locator(".decision-table");
  await decisions.getByText("Would run").waitFor();
  await scope(decisions,"decisions");
  assert.equal(await (await p.request.get(fixture+"/monitoring/writes")).json(),0);
}
lab(engine,"seed","1.0.0",run).catch(failure);
