import {useAccess} from "./Access";
import {useEffect, useRef, useState} from "react";
import {ArrowRight, CircleCheck, CircleHelp, CircleX, Pencil, RotateCcw, Save, TriangleAlert} from "lucide-react";
import {api} from "./api";
import {time, zone} from "./format";
import {Mark} from "./ServiceCard";
import type {Navigate, Report} from "./Investigation";

type Row=Record<string,any>;
const icons={Healthy:CircleCheck,Degraded:TriangleAlert,Failed:CircleX,Unknown:CircleHelp};
type State=keyof typeof icons;
type Node={id:number;acknowledged:boolean;state:State;checked:number|null;reason:string};
const effects={
  Automatic:"Keep this pair visible. Only a matching observation confirms activity.",
  Required:"Mark the dependency as required for normal operation.",
  Optional:"Mark the dependency as optional. Other functions may still work without it.",
  Excluded:"Exclude this pair from the active paths. Keep the observation for review."
};
type Mode=keyof typeof effects;
type Pair={source:number;target:number;suggested?:Mode};
type Link=Pair & {
  mode:Mode; evidence:string|null; observed:number|null; updated:number|null; stale:boolean; state:State;
};
type MapData={
  revision:string; at:number; nodes:Node[]; links:Link[];
  suggestions:(Pair & {mode:Mode})[];
  uncertain:{service:number; candidates:number[]; evidence:string; at:number; direction:"Incoming"|"Outgoing"}[];
};
type Draft={data:MapData; services:Row[]; pair?:Pair};

function Status({state}:{state:State}) {
  const Icon=icons[state];
  return <span className="map-status" data-state={state}><Icon aria-hidden="true"/>{state}</span>;
}

function Dependency({draft,stale,close,save}:{
  draft:Draft; stale:boolean; close:()=>void;
  save:(value:Pair & {mode:Mode;revision:string})=>Promise<void>;
}) {
  const dialog=useRef<HTMLDialogElement>(null);
  const {data,services,pair}=draft;
  const [source,selectSource]=useState(pair?.source??0);
  const [target,selectTarget]=useState(pair?.target??0);
  const [change,setChange]=useState<Mode|undefined>(pair?.suggested);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  useEffect(()=>{
    const box=dialog.current!;
    box.showModal();
    return ()=>box.close();
  },[]);
  const saved=data.links.find(l=>l.source===source&&l.target===target);
  const current=saved?.mode??"Automatic";
  const mode=change??current;
  const complete=source>0&&target>0&&source!==target;
  const dirty=complete&&(mode!==current||saved?.updated==null);
  const name=(id:number)=>services.find(s=>s.id===id)?.name;
  return <dialog ref={dialog} className="service-dialog dependency-dialog" aria-labelledby="dependency-heading"
    onCancel={e=>{e.preventDefault();if(!busy)close()}}>
    <form className="panel modal" aria-label="Dependency" onSubmit={async e=>{
      e.preventDefault();
      if(!complete||!dirty||busy||stale)return;
      setBusy(true);
      try {
        await save({revision:data.revision,source,target,mode});
        close();
      } catch {
        setError("Could not save this dependency. Check for changes in another session, then close and reopen the editor.");
        setBusy(false);
      }
    }}>
      <div className="split"><h2 id="dependency-heading">{pair?"Edit Dependency":"Add Dependency"}</h2></div>
      <label>Service<select aria-label="Service" value={source} disabled={busy||!!pair} onChange={e=>{
        const next=Number(e.target.value);
        selectSource(next);
        if(next===target)selectTarget(0);
        setChange(undefined);setError("");
      }}>
        <option value="0">Choose a service</option>
        {services.map(s=><option key={s.id} value={s.id}>{s.name}</option>)}
      </select></label>
      <label>Depends on<select aria-label="Depends on" value={target} disabled={busy||!!pair} onChange={e=>{
        selectTarget(Number(e.target.value));setChange(undefined);setError("");
      }}>
        <option value="0">Choose a dependency</option>
        {services.filter(s=>s.id!==source).map(s=><option key={s.id} value={s.id}>{s.name}</option>)}
      </select></label>
      <label>Mapping<select aria-label="Mapping" value={mode} disabled={!complete||busy} onChange={e=>{
        setChange(e.target.value as Mode);setError("");
      }}>
        {Object.keys(effects).map(key=><option key={key}>{key}</option>)}
      </select></label>
      <p>{!complete ? "Choose two different instances, then select a mapping." :
        dirty ? <>{name(source)} → {name(target)} · {saved?.updated==null?"Unsaved":current} → {mode}. {effects[mode]}</> :
        "Use Required or Optional to define this dependency. Excluded suppresses the link. Automatic follows observations."}
      </p>
      <p>Manager links to Jellyfin affect journey matching and future library warnings. Source settings and RSS timers stay unchanged.</p>
      {(stale||error) && <p role="alert" className="warning">{stale ?
        "This map changed in another session. Close and reopen the editor to review the latest mappings." : error}</p>}
      <div className="split">
        <button type="button" disabled={busy} onClick={close}>{dirty?"Cancel":"Close"}</button>
        <button className="primary" type="submit" disabled={!dirty||!complete||busy||stale}>
          <Save aria-hidden="true"/> {busy?"Saving…":"Save"}
        </button>
      </div>
    </form>
  </dialog>;
}

export function ServiceMap({services,stamp,report,navigate,add,admin}:{
  admin:boolean;
  services:Row[]; stamp:Row; report?:Report; navigate:Navigate; add:number;
}) {
  const canMonitor=useAccess().can("monitoring");
  const [data,setData]=useState<MapData>();
  const [draft,setDraft]=useState<Draft>();
  const [error,setError]=useState(false);
  const [message,setMessage]=useState("");
  const [service,selectService]=useState(0);
  const seq=useRef(0);
  const requested=useRef(0);
  useEffect(()=>{
    const id=++seq.current;
    api("service-map").then((value:MapData)=>{
      if(id===seq.current){setData(value);setError(false)}
    }).catch(()=>{if(id===seq.current)setError(true)});
    return ()=>{++seq.current};
  },[stamp]);
  useEffect(()=>{
    if(admin && data && add>requested.current){
      requested.current=add;
      setMessage("");
      setDraft({data,services});
    }
  },[add,data,services,admin]);
  if(!data)return error ? <p role="alert" className="warning">Service Map unavailable. Try Refresh.</p> :
    <p role="status">Loading connections…</p>;
  const byId=(id:number)=>services.find(s=>s.id===id);
  const name=(id:number)=>byId(id)?.name??"Removed service";
  const monitor=(id:number)=>navigate({kind:"Monitoring",service:id});
  function nodeLink(id:number) {
    const s=byId(id);
    if(s&&!canMonitor)return <span><Mark kind={s.kind}/>{s.name}</span>;
    return s ? <button className="map-link" onClick={()=>monitor(id)} title="Open Monitoring">
      <Mark kind={s.kind}/>{s.name}
    </button> : <span>Removed service</span>;
  }
  const affected=new Set(report?.affected);
  const nearby=new Set(report?.timeline.flatMap(e=>e.confidence==="Coincidence"?[e.service,e.origin]:[]));
  const links=data.links.filter(l=>!service || l.source===service || l.target===service);
  const uncertain=data.uncertain.filter(u=>!service || u.service===service || u.candidates.includes(service));
  const edit=(pair:Pair)=>{setMessage("");setDraft({data,services,pair})};
  function path(l:Link) {
    const excluded=l.mode==="Excluded";
    const both=!excluded&&affected.has(l.source)&&affected.has(l.target);
    const possible=!excluded&&!both&&(affected.has(l.source)||affected.has(l.target));
    return <li key={l.source+"-"+l.target} className={"map-path"+(both?" affected":possible?" possible":"")} data-mode={l.mode}>
      <div className="map-pair">
        {nodeLink(l.source)}
        <ArrowRight aria-label="depends on"/>
        {nodeLink(l.target)}
      </div>
      <div className="map-evidence">
        <strong>{l.mode==="Automatic"?(l.observed==null?"Automatic · Not observed":"Observed"):"Configured · "+l.mode}</strong>
        {l.updated!=null && <small>Administrator · {time(l.updated,true)}</small>}
        {l.observed!=null && <small>Observed · {l.evidence} · {time(l.observed,true)}</small>}
        {l.stale && !excluded && <span className="warn">Stale evidence</span>}
        {both && <span className="warn">Both services affected</span>}
        {possible && <span className="warn">Possible path · unverified</span>}
      </div>
      {excluded ? <span className="muted">Excluded</span> : <Status state={l.state}/>}
      {admin&&<button className="map-edit" onClick={()=>edit(l)} disabled={!byId(l.source)||!byId(l.target)||error}>
        <Pencil aria-hidden="true"/> Edit
      </button>}
    </li>;
  }
  return <section className="service-map" aria-label="Service Map">
    {error && <p role="alert" className="warning">Map refresh failed. These connections may be stale. Try Refresh.</p>}
    {message && <p role="status" className="ok">{message}</p>}
    {report && <div className="map-context">
      <strong>{report.incident!=null?"Incident #"+report.incident:"Task run"} · {name(report.service)} · {report.title}</strong>
      <small>{time(report.from,true)} – {time(report.to,true)} · {zone}</small>
      <p>Highlighted services have evidence in the investigation. Paths show current dependencies.
        Neither a path nor a time coincidence establishes cause.</p>
    </div>}
    <div className="split">
      <h2>Services</h2>
      <small>Current status · {time(data.at,true)} · {zone}</small>
    </div>
    {!services.length ? <p>Connect an instance in Settings → Services to begin.</p> :
      <p>{canMonitor&&"Select a service to open Monitoring. "}Status reflects the latest collection.</p>}
    <div className="map-nodes">
      {data.nodes.map(n=>{
        const s=byId(n.id);
        if(!s)return null;
        return <button disabled={!canMonitor} key={n.id} className={"panel map-node"+(affected.has(n.id)?" affected":"")}
          aria-label={s.name} aria-describedby={"map-status-"+n.id} onClick={()=>monitor(n.id)}>
          <strong><Mark kind={s.kind}/>{s.name}</strong>
          <span id={"map-status-"+n.id}>
            <Status state={n.state}/>
            {affected.has(n.id) ? <span className="map-impact">Affected</span> :
              nearby.has(n.id) && <span className="muted">Time coincidence</span>}
          </span>
          {n.acknowledged&&<small className="muted">Acknowledged</small>}
          <small>{n.reason}</small>
          <small>{n.checked ? time(n.checked,true) : "Never checked"}</small>
        </button>;
      })}
    </div>
    {services.length<2 ? services.length===1 && <p>Add another service to define dependencies.</p> : <>
      <div className="split map-controls">
        <h2>Dependencies</h2>
        <label>Show paths for<select value={service} onChange={e=>selectService(Number(e.target.value))}>
          <option value="0">All services</option>
          {services.map(s=><option key={s.id} value={s.id}>{s.name}</option>)}
          {!!service&&!byId(service)&&<option value={service}>Removed service</option>}
        </select></label>
        <button disabled={!service} onClick={()=>selectService(0)}><RotateCcw aria-hidden="true"/> Reset</button>
      </div>
      <p>The service on the left depends on the one on the right. Observed links come from collected evidence.
        Configured links reflect an administrator’s mapping. Service status alone cannot confirm a request.</p>
      <ul className="map-paths">
        {links.filter(l=>l.mode!=="Excluded").map(path)}
      </ul>
      {!links.some(l=>l.mode!=="Excluded") && <p>No active paths in this view. Use Add Dependency to supply a mapping.</p>}
      {links.some(l=>l.mode==="Excluded") && <>
        <h3>Excluded paths</h3>
        <ul className="map-paths">{links.filter(l=>l.mode==="Excluded").map(path)}</ul>
      </>}
      {admin&&data.suggestions?.some(l=>!service||l.source===service||l.target===service)&&<>
        <h3>Suggested dependencies</h3>
        <p>These suggestions use service types. Confirm each pair before saving.</p>
        <ul className="map-paths">
          {data.suggestions.filter(l=>!service||l.source===service||l.target===service).map(l=>
            <li className="map-path map-suggestion" key={l.source+"-"+l.target}>
              <div className="map-pair">{nodeLink(l.source)}<ArrowRight aria-label="depends on"/>{nodeLink(l.target)}</div>
              <strong>Suggested · {l.mode}</strong>
              <button disabled={error} onClick={()=>edit({...l,suggested:l.mode})}>Review</button>
            </li>)}
        </ul>
      </>}
      {admin&&!!uncertain.length && <>
        <h3>Uncertain matches</h3>
        <p>More evidence is needed to identify an instance. Only map a pair you can confirm.</p>
        {uncertain.map((u,i)=><div className="panel map-uncertain" key={i}>
          <strong>{name(u.service)} · {u.evidence}</strong>
          <small>Observed · {time(u.at,true)} · {u.direction==="Incoming"?"Possible clients":"Possible dependencies"}</small>
          <div>{u.candidates.map(id=><button key={id} disabled={error||!byId(id)||!byId(u.service)}
            onClick={()=>edit(u.direction==="Incoming"?{source:id,target:u.service}:{source:u.service,target:id})}>
            Map {name(id)}
          </button>)}</div>
        </div>)}
      </>}
      <small>Evidence can become stale after 24 hours, a failed collection or 90 seconds without fresh data.
        Explicit mappings remain until you change them.</small>
    </>}
    {admin&&draft && <Dependency draft={draft} stale={draft.data.revision!==data.revision}
      close={()=>setDraft(undefined)} save={async value=>{
        const saved=await api("service-map",value);
        ++seq.current;
        setData(saved);
        setError(false);
        setMessage("Dependency saved.");
      }}/>}
  </section>;
}
