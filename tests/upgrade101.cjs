// One disposable /config and private /artifacts volume per engine, reused across stages.
const {lab,step,digest,failure,site}=require("./lab030.cjs");
const assert=require("node:assert/strict"), fs=require("node:fs");
const [stage,engine]=process.argv.slice(2);
const versions={seed:"1.0.0",upgrade:"1.0.1",rollback:"1.0.0",return:"1.0.1"};
assert(Object.hasOwn(versions,stage));
const root="/artifacts/";
async function run({api,p,seedLegacy,verifyLegacy,fresh,verifyBackup}){
  step("existing installation and limited grant");
  if(stage==="seed"){
    await seedLegacy();
    const settings=await api("access");
    const grant=await api("access/create",{name:"Basic",scopes:settings.profiles["Home Assistant"],services:null,revision:settings.revision});
    fs.writeFileSync(root+"credential",grant.token,{mode:0o600,flag:"wx"});
  }
  const data=await fresh();
  const rss=await verifyLegacy(data,(await api("rss")).version);
  const token=fs.readFileSync(root+"credential","utf8");
  const response=await p.request.get(site+"/api/v1/services?names=true",{headers:{Authorization:"Bearer "+token}});
  assert.equal(response.status(),200);
  const services=await response.json();
  const status=await p.request.get(site+"/api/v1/status",{headers:{Authorization:"Bearer "+token}});
  assert.equal(status.status(),200);
  const summary=await status.json();
  if(versions[stage]==="1.0.1"){
    const details=await p.request.get(site+"/api/v1/alerts?limit=1",{headers:{Authorization:"Bearer "+token}});
    assert.equal(details.status(),200);
    assert.equal(summary.needsAttention,(await details.json()).needsAttention);
  }else assert(!("needsAttention" in summary));
  assert(services.installation && services.total===5 && services.items.length===5);
  assert(services.items.every(s=>!("name" in s || "downloadBps" in s || "playing" in s)));
  assert(data.services.every(s=>s.editVersion));
  const fingerprint=digest([data.overview,rss.version,rss.windows,services.installation,
    services.items.map(s=>[s.kind,s.id]),data.services.map(s=>s.editVersion)]);
  if(stage==="seed")fs.writeFileSync(root+"before",fingerprint,{flag:"wx"});
  else assert.equal(fs.readFileSync(root+"before","utf8"),fingerprint);
  if(versions[stage]==="1.0.1"){
    step("read-only preview after upgrade");
    const preview=await api("rss/preview",{version:rss.version,enabled:true,
      rules:[{service:1,minutes:"10,40"}],windows:"01:10-01:40"});
    assert.equal(preview.rows.find(r=>r.service===1).fallback,75);
    await verifyLegacy(await fresh(),rss.version);
  }
  step("saved checks and personal filters across rollback");
  if(stage==="upgrade"){
    await api("views",{revision:0,views:[
      {name:"Check",page:"Monitoring",service:1,tab:"Health"},
      {name:"Work",page:"Alerts",filters:{status:"Acknowledged"}}]});
    await api("preferences",{filters:{Alerts:{status:"Handled"}}});
  }
  if(stage!=="seed"){
    const views=(await api("views")).views;
    assert.equal(views.length,2);
    const prefs=(await api("preferences")).filters;
    assert.equal(views[0].tab,"Health");
    assert.equal(views[1].filters.status,"Acknowledged");
    assert.equal(prefs.Alerts.status,"Handled");
  }
  step("backup privacy");
  await verifyBackup();
}
lab(engine,stage,versions[stage],run).catch(failure);
