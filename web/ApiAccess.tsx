import {useEffect, useRef, useState} from "react";
import {Copy, KeyRound, Plus, RefreshCw} from "lucide-react";
import {api} from "./api";
import {GrantReview} from "./GrantReview";
import "./api-access.css";

type Grant = {name:string, scopes:string[], services:number[]|null};
type Credential = Grant & {id:number, created:number, expires:number|null, lastUsed:number|null, revoked:number|null};
type Data = {now:number, revision:string, metrics:boolean, profiles:Record<string,string[]>,
  keys:Credential[], services:{id:number,name:string}[]};
type Draft = Grant & {profile:string, duration:string, date:string};
const labels:Record<string,string> = {
  status:"Status summary", health:"Health check", services:"Service status", alerts:"Alerts",
  activity:"Activity", statistics:"Statistics and reports", scheduling:"Scheduler status", metrics:"Prometheus metrics",
  live:"Transfer speeds and playback count", service_names:"Configured service names"
};
function dateLabel(t:number|null, fallback="Never"){
  return t ? new Date(t*1000).toLocaleString() : fallback;
}
function toggle<T>(values:T[], item:T){
  return values.includes(item) ? values.filter(v=>v!==item) : [...values,item];
}
function describe(grant:Grant, data:Data){
  const selected=grant.services?.map(id=>data.services.find(s=>s.id===id)?.name ?? "Removed service");
  return <div className="access-summary">
    <div>{grant.scopes.map(scope=>labels[scope]).join(" · ") || "No permissions"}</div>
    <small>{selected ? selected.join(", ") || "No services selected" : "All current and future services"}</small>
  </div>;
}

export function ApiAccess(){
  const [data,setData] = useState<Data>();
  const [draft,setDraft] = useState<Draft>();
  const [revealed,setRevealed] = useState<string>();
  const [copied,setCopied] = useState("");
  const [error,setError] = useState("");
  const [stale,conflict] = useState(false);
  const [busy,setBusy] = useState(false);
  const [revoke,setRevoke] = useState<number>();
  const [metrics,setMetrics] = useState(false);
  const tokenBox=useRef<HTMLElement>(null);

  function loaded(next:Data){
    setData(next);
    setMetrics(next.metrics);
    setRevoke(undefined);
  }
  useEffect(()=>{
    let live=true;
    api("access").then(next=>{if(live) loaded(next)}).catch(e=>{if(live)setError(e.message)});
    return ()=>{live=false};
  },[]);
  useEffect(()=>{if(revealed) tokenBox.current?.focus()},[revealed]);

  async function change(action?:string, body?:object){
    if(busy)return;
    setBusy(true);
    setError("");
    try{
      if(action){
        const result=await api("access/"+action,{...body,revision:data?.revision});
        if(action==="create"){
          setDraft(undefined);
          setCopied("");
          setRevealed(result.token);
        }
      }
      loaded(await api("access"));
    } catch(e:any){
      if(action==="create"&&e.status===409){
        conflict(true);setError("API access or services changed. Review changes before saving.");
      }else setError(e.message);
    } finally{setBusy(false)}
  }
  function update(patch:Partial<Draft>) {
    if(draft)setDraft({...draft,...patch});
  }
  const dirty = draft && (draft.name || draft.profile!=="Homepage" || draft.services!==null ||
                          draft.duration!=="365" || draft.date);
  const editing = busy || !!draft || !!revealed || revoke!==undefined;
  const changedMetrics = data && metrics!==data.metrics;
  const validity = draft?.duration==="custom" ? Date.parse(draft.date+"T00:00:00Z")/1000 : null;
  const invalidDate = draft?.duration==="custom" && (!validity || validity*1000<=Date.now());
  const missingServices = draft && !draft.scopes.includes("services") &&
    draft.scopes.some(s=>s==="live" || s==="service_names");
  const unavailable=draft?.services?.filter(id=>!data?.services.some(s=>s.id===id))??[];
  const cannotSave=!draft?.name.trim()||busy||stale||!draft.scopes.length||draft.services?.length===0||
    !!invalidDate||!!missingServices||!!unavailable.length;
  function create(){
    if(!draft||cannotSave)return;
    const {name,scopes,services,duration}=draft;
    const expires=duration==="never" ? null : duration==="custom" ? validity :
      Math.floor(Date.now()/1000)+Number(duration)*86400;
    change("create",{name, scopes, services, expires});
  }
  return <section className="api-access" aria-label="API access">
    <div className="access-actions">
      <button className="primary" disabled={!data || editing || changedMetrics}
        onClick={()=>{if(data)setDraft({name:"",profile:"Homepage",duration:"365",date:"",
          services:null,scopes:data.profiles.Homepage})}}><Plus/> Add API Key</button>
      <button disabled={editing || changedMetrics} onClick={()=>change()}><RefreshCw/> Refresh</button>
    </div>
    {error && <p className="warning" role="alert">{error}</p>}
    {!data && !error && <p role="status">Loading API keys…</p>}
    {revealed && <section className="panel" tabIndex={-1} ref={tokenBox} aria-label="New API key">
      <h3>Store your key now</h3>
      <p>You can only see this key once. Keep it private and out of screenshots.</p>
      <code className="access-token">{revealed}</code>
      <div className="access-actions">
        <button onClick={async()=>{
          try{ await navigator.clipboard.writeText(revealed);setCopied("Copied") }
          catch{setCopied("Select the key and copy it manually.")}
        }}><Copy/> Copy</button>
        <button onClick={()=>setRevealed(undefined)}>Close</button>
        <span role="status">{copied}</span>
      </div>
    </section>}
    {data && draft && <form className="panel" onSubmit={e=>{e.preventDefault();create()}}>
      <h3>New API key</h3>
      <div inert={busy||stale}>
      <div className="access-fields">
        <label>Name<input autoFocus required value={draft.name} maxLength={80}
          onChange={e=>update({name:e.target.value})}/></label>
        <label>Profile<select value={draft.profile} onChange={e=>{
          const profile=e.target.value;
          update({profile,scopes:data.profiles[profile]??draft.scopes});
        }}>{[...Object.keys(data.profiles),"Custom"].map(name=><option key={name}>{name}</option>)}</select></label>
        <label>Expiration<select value={draft.duration} onChange={e=>update({duration:e.target.value})}>
          <option value="30">30 days</option><option value="90">90 days</option>
          <option value="365">1 year</option><option value="custom">Custom date</option>
          <option value="never">Never expires</option>
        </select></label>
        {draft.duration==="custom" && <label>Expires at midnight UTC<input type="date" required
          value={draft.date} onChange={e=>update({date:e.target.value})}/></label>}
      </div>
      {invalidDate && <p className="warn">Choose a future expiration date.</p>}
      <fieldset><legend>Read permissions</legend>
        <div className="access-options">{Object.entries(labels).map(([scope,title])=>
          <label key={scope} className="check"><input type="checkbox" checked={draft.scopes.includes(scope)}
            onChange={()=>update({scopes:toggle(draft.scopes,scope),profile:"Custom"})}/>{title}</label>)}</div>
      </fieldset>
      {missingServices && <p className="warn" role="alert">Select Service status for live measurements or configured names.</p>}
      {draft.scopes.includes("service_names") && <p className="warn">Clients can read configured names. Use neutral labels and protect client history.</p>}
      {draft.scopes.includes("live") && <p>Shared transfer and playback totals are hidden when a media manager is outside the grant.</p>}
      <fieldset><legend>Service access</legend>
        <label className="check"><input type="radio" name="scope" checked={draft.services===null}
          onChange={()=>update({services:null})}/>All current and future services</label>
        <label className="check"><input type="radio" name="scope" checked={draft.services!==null}
          onChange={()=>update({services:[]})}/>Selected services only</label>
        {draft.services && <div className="access-options">
          {!data.services.length && <span>Add a service first.</span>}
          {data.services.map(s=><label key={s.id} className="check"><input type="checkbox"
            checked={draft.services!.includes(s.id)} onChange={()=>update({services:toggle(draft.services!,s.id)})}/>
            {s.name}</label>)}
          {unavailable.map(id=><button type="button" key={id}
            onClick={()=>update({services:toggle(draft.services!,id)})}>Remove unavailable service #{id}</button>)}</div>}
      </fieldset>
      <strong>Anyone with this key will have immediate read access</strong>
      {describe(draft,data)}
      {draft.scopes.includes("metrics") && !data.metrics &&
        <p className="warn">Metrics remain unavailable until you enable them below.</p>}
      </div>
      {stale&&<GrantReview endpoint="access" original={data} choices={[{label:"Key",services:draft.services}]}
        details={current=><p>Saved keys · {current.keys.length}. Metrics · {current.metrics?"Enabled":"Disabled"}.</p>}
        accept={current=>{loaded(current);conflict(false);setError("")}}/>}
      <div className="access-actions">
        <button type="submit" className="primary" disabled={cannotSave}>Save</button>
        <button type="button" disabled={busy} onClick={()=>{
          setDraft(undefined);setError("");conflict(false);
          if(stale)change();
        }}>{dirty?"Cancel":"Close"}</button>
      </div>
    </form>}
    {data && <>
      <h2>API Keys</h2>
      <p>Use a separate read-only key for each integration. Rotate a key by creating its replacement before revoking it. Times use this device’s clock.</p>
      {!data.keys.length && <p className="panel">No API keys created.</p>}
      {data.keys.map(key=>{
        const state=key.revoked?"Revoked":key.expires && key.expires<=data.now?"Expired":"Active";
        return <article className="panel" key={key.id}>
          <div className="access-actions"><h3><KeyRound/> {key.name}</h3>
            <span className={state==="Active"?"ok":"muted"}>{state}</span></div>
          {describe(key,data)}
          <div className="access-fields">
            <small>Created {dateLabel(key.created)}</small>
            <small>Last used {dateLabel(key.lastUsed)}</small>
            <small>{key.revoked?"Revoked "+dateLabel(key.revoked):"Expires "+dateLabel(key.expires)}</small>
          </div>
          {!key.revoked && (revoke===key.id ? <>
            <p className="warning">Revoking this key stops new requests immediately. This cannot be undone.</p>
            <div className="access-actions">
              <button disabled={busy} onClick={()=>change("revoke",{id:key.id})}>Confirm revoke</button>
              <button disabled={busy} onClick={()=>setRevoke(undefined)}>Cancel</button>
            </div></>:<button disabled={editing || changedMetrics} onClick={()=>setRevoke(key.id)}>Revoke</button>)}
        </article>;
      })}
      <h2>Metrics</h2>
      <div className="panel">
        <label className="check"><input type="checkbox" checked={metrics} disabled={editing}
          onChange={e=>setMetrics(e.target.checked)}/>Enable Prometheus metrics</label>
        <p>{metrics?"Keys with metrics access can read /metrics.":"Prometheus scrapes will be unavailable."}</p>
        <div className="access-actions">
          <button disabled={editing || !changedMetrics} className="primary"
            onClick={()=>change("metrics",{enabled:metrics})}>Save metrics</button>
          {changedMetrics && <button disabled={busy} onClick={()=>setMetrics(data.metrics)}>Cancel</button>}
        </div>
      </div>
      <h2>Integration Examples</h2>
      <div className="panel">
        <h3>Homepage</h3><p>Choose the Homepage profile. Use the Custom API widget with
          <code> GET /api/v1/status</code>. Map <code>serviceDisplay</code>, <code>alerts</code>, <code>queueDisplay</code> and <code>needsAttention</code>.
          Other options include <code>services</code>, <code>rss</code> and <code>freshness</code>.</p>
        <p>Status summary keys can read all open incident counts and the number awaiting shared acknowledgement.
          Personal dismissals do not change these counts.</p>
        <h3>Health check</h3><p>Use a Health Check key for <code>GET /api/v1/health</code>.</p>
        <h3>Request header</h3><p><code>Authorization: Bearer &lt;your key&gt;</code></p>
        <small>Use HTTPS and keep the key on the integration server. Never include it in a URL.</small>
      </div>
    </>}
  </section>;
}
