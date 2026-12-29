import {useEffect,useRef,useState} from "react";
import {AlertTriangle,ChevronDown,Save,Settings} from "lucide-react";
import {api} from "./api";
import {useAccess} from "./Access";
import {dur,time,zone,speed} from "./format";
import {OpenService} from "./ServiceCard";
import "./journey.css";

type Moment=number|null;
export type Control={code:string;incident:number;evidence:number;revision:string;acknowledged:Moment;dismissed:Moment};
type Reload=()=>Promise<void>;
type Row=Record<string,any>;
type Summary={
  stage:string; since:Moment; elapsed:Moment; lastProgress:Moment;
  evidence:string; warnings:string[]; controls?:Control[];
};
type Warning={service:number;name:string;id:number;journey:Summary};
type Journey=Summary & {
  captured?:number;
  stages:{stage:string;state:string;start:Moment;end:Moment;elapsed:Moment;evidence:string}[];
  availabilityTime:Moment;generationTime:Moment;totalTime:Moment;
};
type Target={item:number;incident?:number;evidence?:number}|{video:number}|{job:number};

export const seconds=(n:Moment)=>n==null?"Unknown":Math.round(n*1000)/1000+" s";
export const timestamp=(n:Moment)=>{
  if(n==null)return "Unknown";
  const ms=Math.round(n*1000);
  return time(Math.floor(ms/1000),true)+(ms%1000?"."+String(ms%1000).padStart(3,"0"):"");
};

// Keep the current row through refreshes. Never show another row's evidence while loading.
export function useEvidence<T>(path:string,stamp:number){
  const [result,set]=useState<{path:string;data?:T}>();
  useEffect(()=>{
    const request=new AbortController();
    api(path,undefined,"GET",request.signal).then(data=>{
      if(!request.signal.aborted)set({path,data});
    }).catch(()=>{if(!request.signal.aborted)set({path})});
    return ()=>request.abort();
  },[path,stamp]);
  return result?.path===path?result:undefined;
}

function When({start,end}:{start:Moment;end:Moment}){
  if(start==null&&end==null)return <>Time unknown</>;
  if(start===end)return <>{timestamp(start)}</>;
  return <>{start==null?"Start unknown":timestamp(start)} – {end==null?"Finish unknown":timestamp(end)}</>;
}

function duration(value:number){
  return value<3600?dur(value):Math.floor(value/3600)+" h "+Math.floor(value%3600/60)+" min";
}

function readableEvidence(value:string){
  return value.replace(/No progress and zero speed for (\d+) s\./,(_,seconds)=>
    "No progress and zero speed for "+duration(Number(seconds))+".");
}

function StageList({stages}:{stages:Journey["stages"]}){
  return <ol>{stages.map((s,i)=>
    <li key={i} data-state={s.state}>
      <div><b>{s.stage}</b> <span>{s.state}</span></div>
      <div><When start={s.start} end={s.end}/></div>
      <div>{seconds(s.elapsed)}</div>
      <small>{s.evidence}</small>
    </li>)}</ol>;
}

const suggestions:Record<string,string>={
  "Stalled download":"Check available seeders, connected peers and speed limits in the download client.",
  "Unmatched client":"Check the download client connection and queue. A shared ID must match exactly once.",
  "Delayed import":"Check import activity, available space and access to the completed download.",
  "Repeated failures":"Check the recent failures in the source service before retrying.",
  "Growing queue":"Compare incoming downloads with completed downloads and check available capacity.",
  "Late library update":"Check library scans and confirm the imported file is visible to the library.",
};

export function JourneyStages({service,target,stamp,row,services}:{service:number;target:Target;stamp:number;row?:Row;services?:Row[]}){
  const id="item" in target?"item="+target.item+(target.incident?"&incident="+target.incident+"&evidence="+target.evidence:""):"job" in target?"job="+target.job:"video="+target.video;
  const result=useEvidence<Journey>("journey?service="+service+"&"+id,stamp);
  const journey=result?.data;
  if(!result)return <p role="status">Loading journey…</p>;
  if(!journey)return <p className="warning" role="alert">Journey unavailable. Refresh to check the latest evidence.</p>;
  const known=journey.stages.filter(s=>s.state!=="Gap"&&s.state!=="Unknown");
  const gaps=journey.stages.filter(s=>s.state==="Gap");
  const missing=journey.stages.filter(s=>s.state==="Unknown");
  const progress=row?.transfer?.progress??row?.progress;
  const client=services?.find(s=>s.kind==="qBittorrent"&&s.name===row?.client&&!s.limited);
  const measured=journey.availabilityTime!=null||journey.generationTime!=null||journey.totalTime!=null;
  const current:Summary=row?.journey??journey;
  return <section className="journey-stages" aria-label="Journey stages">
    <div className="split">
      <h3>Journey stages</h3>
      {current.lastProgress!=null&&<small>{zone} · Last progress · {timestamp(current.lastProgress)}</small>}
    </div>
    {journey.captured!=null&&<p>Evidence at alert · {timestamp(journey.captured)}</p>}
    {"item" in target&&<>
      <dl className="journey-times">
        <div><dt>{journey.captured!=null?"Stage at alert":"Current stage"}</dt><dd>{current.stage}</dd></div>
        {current.elapsed!=null&&<div><dt>Time in stage</dt><dd>{duration(current.elapsed)}</dd></div>}
        {progress!=null&&<div><dt>Progress</dt><dd>{Math.round(progress*100)}%</dd></div>}
        {row?.transfer?.speed!=null&&<div><dt>Download speed</dt><dd>{speed(row.transfer.speed)}</dd></div>}
        {row?.client&&<div><dt>Download client</dt><dd>{row.client}</dd></div>}
      </dl>
      <p>{readableEvidence(current.evidence)}</p>
      {current.warnings?.map(code=>suggestions[code]&&<p key={code}>{suggestions[code]}</p>)}
      {client&&<OpenService url={client.url} name={client.name}/>}
    </>}
    {measured&&<>
      <dl className="journey-times">
        {journey.availabilityTime!=null&&<div><dt>Time to availability</dt><dd>{seconds(journey.availabilityTime)}</dd></div>}
        {journey.generationTime!=null&&<div><dt>Generation duration</dt><dd>{seconds(journey.generationTime)}</dd></div>}
        {journey.totalTime!=null&&<div><dt>Total elapsed</dt><dd>{seconds(journey.totalTime)}</dd></div>}
      </dl>
      <small>Elapsed time uses observed endpoints. Parallel stages can overlap. A video can be ready before previews finish.</small>
    </>}
    {!!known.length&&<StageList stages={known}/>}
    {!!missing.length&&<details>
      <summary>Stages without enough evidence · {missing.length}</summary>
      <StageList stages={missing}/>
    </details>}
    {!!gaps.length&&<details>
      <summary>Collection gaps · {gaps.length} shown</summary>
      <p>These are gaps in observation. A gap alone does not establish a download failure.</p>
      <StageList stages={gaps}/>
    </details>}
    {!journey.stages.length&&<p>No stages could be linked to this item.</p>}
  </section>;
}

export function ItemActions({control,reload}:{control:Control;reload:Reload}){
  const {can}=useAccess();
  const [busy,save]=useState(false);
  const [error,warn]=useState("");
  if(!can("alerts")||!(can("activity")||can("monitoring")))return null;
  const ack=control.acknowledged!=null,hidden=control.dismissed!=null;
  async function change(action:string){
    if(busy)return;
    warn("");save(true);
    try{
      const {evidence,revision,incident}=control;
      await api("incidents/"+incident+"/journey",{evidence,revision,action});
      await reload();
    }catch(e:any){
      warn(e.message);
      if(e.status===409)await reload();
    }finally{save(false)}
  }
  return <div className="journey-actions" role="group" aria-label={control.code}>
    <span>{control.code}{ack&&" · Acknowledged"}{hidden&&" · Dismissed"}</span>
    {can("acknowledge")&&<button type="button" disabled={busy} onClick={()=>change(ack?"unacknowledge":"acknowledge")}>
      {ack?"Undo acknowledgement":"Acknowledge"}
    </button>}
    <button type="button" disabled={busy} onClick={()=>change(hidden?"restore":"dismiss")}>
      {hidden?"Restore":"Dismiss"}
    </button>
    {error&&<small role="alert" className="warn">{error}</small>}
  </div>;
}

export function JourneyButton({open,toggle,queue}:{open:boolean;toggle:()=>void;queue?:boolean}){
  return <button type="button" className="journey-toggle" aria-expanded={open} aria-controls={queue&&open?"queue-journey":undefined} onClick={toggle}>
    <ChevronDown aria-hidden="true"/> {open&&queue?"Hide Journey":"View Journey"}
  </button>;
}

// Alert and overview panels stay anonymous. Only a queue or video view can request live names.
type Evidence={id:number;item:number;captured:number;active?:boolean;control?:Control};
export function AlertJourney({service,items,stamp,incident,reload}:{reload:Reload;incident:number;service:number;items:Evidence[];stamp:number}){
  const [picked,select]=useState<number>();
  const selected=items.find(row=>row.id===picked)??items.find(row=>
    row.active&&row.control&&row.control.acknowledged==null&&row.control.dismissed==null)??items[0];
  if(!selected)return null;
  const {item,id}=selected;
  return <section className="alert-journey" aria-label="Download Journey">
    <div className="split">
      <h3>Download Journey</h3>
      {items.length>1?<label>Journey item
        <select value={id} onChange={e=>select(Number(e.target.value))}>
          {items.map((row,i)=><option key={row.id} value={row.id}>
            {row.item>=0?"#"+row.item:"Retained journey "+(i+1)} · {timestamp(row.captured)}
            {!row.active?" · History":row.control?.dismissed!=null?" · Dismissed":
              row.control?.acknowledged!=null?" · Acknowledged":" · Needs attention"}
          </option>)}
        </select>
      </label>:<small>{item>=0?"#"+item:"Retained journey"}</small>}
    </div>
    {selected.active&&selected.control&&<ItemActions key={id} control={selected.control} reload={reload}/>}
    <JourneyStages service={service} target={{item,incident,evidence:id}} stamp={stamp}/>
  </section>;
}

export function CurrentStage({summary,open,toggle,focus}:{summary?:Summary;open:boolean;toggle:()=>void;focus?:boolean}){
  const element=useRef<HTMLDivElement>(null);
  useEffect(()=>{
    if(focus){
      const button=element.current?.querySelector("button");
      button?.focus({preventScroll:true});
      button?.scrollIntoView({block:"center"});
    }
  },[focus]);
  return <div ref={element} className="current-stage">
    {summary&&<><span className={summary.warnings.length?"warn":""}>{summary.stage}
      {" · "}<span className="stage-elapsed">{summary.elapsed==null?"Time unknown":dur(summary.elapsed)}</span>
    </span>
    <small>{readableEvidence(summary.evidence)}</small>
    {summary.controls?.some(c=>c.acknowledged!=null&&c.dismissed==null)&&<small>Acknowledged</small>}</>}
    <JourneyButton queue open={open} toggle={toggle}/>
  </div>;
}

export function JourneyWarnings({warnings=[],services,stamp,service,titles,queue,reload,focus}:{
  queue:Row[];reload:Reload;focus?:number;
  warnings?:Warning[];services:Record<string,any>[];stamp:number;service?:number;titles?:Record<string,any>;
}){
  const target=warnings.find(w=>w.journey.controls?.some(c=>c.incident===focus&&c.acknowledged==null&&c.dismissed==null));
  const [opened,select]=useState(()=>target?target.service+"-"+target.id:"");
  const source=useRef<HTMLLIElement>(null);
  useEffect(()=>{
    source.current?.focus({preventScroll:true});
    source.current?.scrollIntoView({block:"center"});
  },[focus]);
  const list=warnings.filter(w=>service==null||w.service===service);
  if(!list.length)return null;
  return <section className="journey-warnings" aria-label="Journey warnings">
    <h3><AlertTriangle aria-hidden="true"/> Journey warnings</h3>
    <small>Acknowledge clears attention for everyone. Dismiss hides only your warning for this item. Undo either in View Journey on its queue row.</small>
    <ul>{list.map(w=>{
      const key=w.service+"-"+w.id;
      const s=services.find(row=>row.id===w.service);
      const row=queue.find(r=>r.service===w.service&&r.id===w.id);
      const controls=w.journey.controls?.filter(c=>w.journey.warnings.includes(c.code))??[];
      return <li key={key} tabIndex={-1} ref={target===w?source:undefined}>
        <div className="split">
          <div>
            <b>{w.name} · {w.id>=0?"#"+w.id:"Retained journey"} {titles?.[w.service]?.[w.id]}</b>
            <div>{w.journey.stage} · {dur(w.journey.elapsed)} · {readableEvidence(w.journey.evidence)}</div>
            {w.journey.warnings.filter(v=>!controls.some(c=>c.code===v)).map(v=><div key={v} className="warn">{v}</div>)}
          </div>
          <div className="inline">
            <JourneyButton open={key===opened} toggle={()=>select(key===opened?"":key)}/>
            {s&&<OpenService url={s.url}/>}
          </div>
        </div>
        {controls.map(c=><ItemActions key={c.evidence} control={c} reload={reload}/>)}
        {opened===key&&<JourneyStages service={w.service} target={{item:w.id}} row={row} services={services} stamp={stamp}/>}
      </li>;
    })}</ul>
  </section>;
}

const thresholdLabels={
  stall:"Stalled download (minutes)",unmatched:"Unmatched client (minutes)",
  failures:"Repeated failures (count)",backlog:"Consecutive queue increases",
  importDelay:"Waiting for import (minutes)",libraryDelay:"Library update (minutes)",
};
type Field=keyof typeof thresholdLabels;
type Thresholds={service:number;version:number}&Record<Field,number>;
const fields=Object.keys(thresholdLabels) as Field[];
type Draft={base:Thresholds;inputs:Partial<Record<Field,string>>};

export function JourneyThresholds({settings,refresh}:{settings:Thresholds;refresh:()=>Promise<void>}){
  const [open,show]=useState(false);
  const [draft,setDraft]=useState<Draft>();
  const [saved,setSaved]=useState<Thresholds>();
  const [error,warn]=useState("");
  const [pending,busy]=useState(false);
  const [notice,announce]=useState("");
  const current=saved&&saved.version>settings.version?saved:settings;
  const base=draft?.base??current;
  const stale=current.version!==base.version;
  const value=(field:Field)=>draft?.inputs[field]??String(base[field]);
  const dirty=fields.some(field=>Number(value(field))!==base[field]);
  const valid=fields.every(field=>Number.isInteger(Number(value(field)))&&Number(value(field))>=1&&Number(value(field))<=1440);

  function reset(){
    warn("");
    announce("");
    setDraft(undefined);
  }
  async function save(){
    if(!dirty||!valid||stale||pending)return;
    const updated={...base};
    fields.forEach(field=>updated[field]=Number(value(field)));
    busy(true);
    warn("");
    try {
      const confirmed=await api("journey/thresholds",updated);
      setSaved(confirmed);
      setDraft(undefined);
      announce("Journey thresholds saved.");
    } catch(e:any){
      warn(e.message);
    } finally {
      busy(false);
      await refresh();
    }
  }

  return <div className="journey-settings">
    <button type="button" aria-expanded={open} disabled={pending||dirty}
      onClick={()=>{reset();show(!open)}}>
      <Settings aria-hidden="true"/> Journey thresholds
    </button>
    {open&&<form className="panel" aria-label="Journey thresholds" onSubmit={e=>{e.preventDefault();save()}}>
      <p>These limits change warnings for this instance only. Downloads and imports continue unchanged.
        Enter whole numbers from 1 to 1440.</p>
      <div className="threshold-fields">{fields.map(field=>
        <label key={field}>{thresholdLabels[field]}
          <input type="number" min={1} max={1440} required disabled={pending||stale}
            value={value(field)} onChange={e=>{
              announce("");
              warn("");
              setDraft({base,inputs:{...draft?.inputs,[field]:e.target.value}});
            }}/>
        </label>)}</div>
      <div className="inline">
        <button type="submit" className="primary" disabled={!dirty||!valid||stale||pending}><Save aria-hidden="true"/> Save</button>
        <button type="button" disabled={pending} onClick={()=>{reset();if(!dirty&&!stale)show(false)}}>
          {stale?"Use current settings":dirty?"Cancel":"Close"}
        </button>
        {notice&&<span role="status">{notice}</span>}
      </div>
      {(stale||error)&&<p role="alert" className="warning">{stale?
        "Thresholds changed in another session. Use the current settings before editing again.":error}</p>}
    </form>}
  </div>;
}
