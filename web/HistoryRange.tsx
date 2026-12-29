import {createContext, useContext, useEffect, useRef, useState} from "react";
import {CalendarDays} from "lucide-react";
import {api} from "./api";
import {localTime} from "./NotificationRules";
import {zone} from "./format";
import {ViewState} from "./ViewState";
import type {Bounds} from "./navigation";
import "./history.css";

export type Span={start:number; end:number; startLocal:string; endLocal:string; seconds:number; dst:boolean};
type Result={zone:string; now:number; current:Span; baseline:Span|null; revisions:{at:number;mode:string}[]};
type Boundaries={start:string; end:string; beforeStart:string; beforeEnd:string};
const periods=[
  ["15m","Last 15 minutes"],["1h","Last hour"],["6h","Last 6 hours"],["12h","Last 12 hours"],
  ["24h","Last 24 hours"],["7d","Last 7 days"],["14d","Last 14 days"],["30d","Last 30 days"],
  ["today","Today"],["yesterday","Yesterday"],["night","Last night"],["custom","Custom"]
];
const comparisons=[
  ["today","Today vs yesterday"],["night","Last two nights"],["week","Last two full weeks"],
  ["revision","Schedule revision"],["custom","Custom"]
];
export const HistoryView=createContext({active:true, refresh:0});

// Freeze custom dates and compare like-for-like snapshots. Discard a superseded
// request, including when another page opens above a preserved investigation.
export function useHistory<T>(url?:string, stamp=0) {
  const {active,refresh}=useContext(HistoryView);
  const last=useRef<string>(undefined);
  const [response,set]=useState<{url:string;data?:T;error?:string}>();
  useEffect(()=>{
    if(!url||!active)return;
    const request=JSON.stringify([url,refresh,stamp]);
    if(last.current===request)return;
    const controller=new AbortController();
    api(url,undefined,"GET",controller.signal).then(data=>{
      if(!controller.signal.aborted){last.current=request;set({url,data})}
    }).catch(e=>{if(!controller.signal.aborted){last.current=undefined;set({url,error:e.message})}});
    return ()=>controller.abort();
  },[url,active,refresh,stamp]);
  return response?.url===url?response:undefined;
}

export function useRange(initial:string, compare=false, at?:number, enabled=true) {
  const {options,locked,sample,update}=useContext(ViewState);
  const {active}=useContext(HistoryView);
  const [choice,choose]=useState(enabled?options.period??initial:initial);
  const period=locked?"fixed":choice;
  const fixed=locked??options.fixed;
  const [revision,setRevision]=useState(at);
  const [custom,commit]=useState<Boundaries>();
  const [attempt,retry]=useState(0);
  function apply(value?:Boundaries) {commit(value);retry(n=>n+1)}
  const [draft,setDraft]=useState<Boundaries>({start:"",end:"",beforeStart:"",beforeEnd:""});
  const [revisions,saveRevisions]=useState<Result["revisions"]>([]);
  const params=new URLSearchParams({period});
  if(period==="fixed"&&fixed){
    params.set("start",String(fixed.start));params.set("end",String(fixed.end));
    if(compare&&fixed.beforeStart&&fixed.beforeEnd){
      params.set("beforeStart",String(fixed.beforeStart));params.set("beforeEnd",String(fixed.beforeEnd));
    }
  }
  if(period==="revision"&&revision!=null)params.set("revision",String(revision));
  if(period==="custom"&&custom) {
    params.set("start",custom.start);params.set("end",custom.end);
    if(compare){params.set("beforeStart",custom.beforeStart);params.set("beforeEnd",custom.beforeEnd)}
  }
  const pending=period==="custom"&&!custom;
  // Resolve rolling boundaries on entry, an explicit selection or Refresh.
  // Live status polls must not replace the table under an active keyboard user.
  const response=useHistory<Result>(enabled&&!pending?"ranges?"+params:undefined,attempt);
  const data=response?.data;
  useEffect(()=>{if(data)saveRevisions(data.revisions)},[data]);
  useEffect(()=>{
    if(!enabled||!active||locked)return;
    const span=data&&data.current.seconds&&data.current.end<=data.now?boundaries(data,compare):undefined;
    sample?.(span);
    if(data){
      const exact=period==="fixed"||period==="custom"||period==="revision";
      update({period:exact?(span?"fixed":undefined):period,fixed:exact?span:undefined});
    }
  },[enabled,active,data,locked,period,compare]);
  function select(key:string) {
    if(key==="custom"&&data){
      setDraft({start:data.current.startLocal,end:data.current.endLocal,
        beforeStart:data.baseline?.startLocal??"",beforeEnd:data.baseline?.endLocal??""});
      apply(undefined);
    }
    if(key==="revision"&&revision==null)setRevision(revisions[0]?.at);
    choose(key);
  }
  return {locked,period,select,compare,revision,setRevision,custom,apply,draft,setDraft,revisions,
    data,error:response?.error,pending,span:data?.current.seconds?data.current:undefined};
}
type RangeState=ReturnType<typeof useRange>;

export function interval(span:Pick<Span,"start"|"end">) {
  return "start="+span.start+"&end="+span.end;
}

export function elapsed(seconds:number) {
  const hours=Math.floor(seconds/3600),minutes=Math.floor(seconds/60)%60,s=Math.floor(seconds%60);
  return [hours&&hours+" h",minutes&&minutes+" min",s&&s+" s"].filter(Boolean).join(" ")||"0 s";
}
export function ExactTime({span}:{span:Span}) {
  return <div className="exact-time">
    <time>{localTime(span.start)}</time> – <time>{localTime(span.end)}</time>
    {" · "}{elapsed(span.seconds)}
    {span.dst&&<span className="warn"> · UTC offset changes during this period (daylight saving)</span>}
  </div>;
}

export function PeriodChoice({range,history=false}:{range:RangeState; history?:boolean}) {
  const {period,compare,revisions}=range;
  if(range.locked)return null;
  const items=compare?comparisons:periods;
  // Preserve the established numeric values on Task Timeline.
  const value=(key:string)=>(history&&/^\d+h$/.test(key)||key==="24h")?key.slice(0,-1):key==="7d"?"168":key;
  const picker=<select value={value(period)} aria-label={history?"History window":"Period"}
    onChange={e=>range.select(items.find(([key])=>value(key)===e.target.value)![0])}>
    {period==="fixed"&&<option value="fixed">Fixed window</option>}
    {items.map(([key,label])=><option key={key} value={value(key)}
      disabled={key==="revision"&&!revisions.length&&range.revision==null}>{label}</option>)}
  </select>;
  return history?picker:<label>Period{picker}</label>;
}

export function RangeDetails({range,retention}:{range:RangeState;retention?:string}) {
  const {data,compare,period,draft,setDraft,apply,revisions,revision,setRevision}=range;
  const {lock,locked,sample}=useContext(ViewState);
  const custom=period==="custom";
  const changed=custom&&JSON.stringify(draft)!==JSON.stringify(range.custom);
  const field=(key:keyof Boundaries,label:string)=><label>{label}
    <input required type="datetime-local" value={draft[key]}
      onChange={event=>setDraft({...draft,[key]:event.target.value})}/>
  </label>;
  return <div className="history-range">
    {period==="revision"&&<label>Schedule revision
      <select value={revision??""} onChange={event=>setRevision(Number(event.target.value))}>
        {revision!=null&&!revisions.some(r=>r.at===revision)&&<option value={revision}>{localTime(revision)}</option>}
        {revisions.map(({at,mode})=><option key={at} value={at}>{localTime(at)} · {mode}</option>)}
      </select>
    </label>}
    {custom&&<form onSubmit={event=>{event.preventDefault();apply({...draft})}} className="notify-fields">
      {compare&&<>{field("beforeStart","Baseline start")}{field("beforeEnd","Baseline end")}</>}
      {field("start","Start")}{field("end","End")}
      <button disabled={!changed&&!range.error} type="submit">Apply range</button>
    </form>}
    <div className="range-info">
      <CalendarDays aria-hidden="true"/>
      <div>
        <b>{data?.zone??zone}</b> · End excluded · Up to 31 days per period
        {retention&&<div>{retention}</div>}
        {data&&<div>Snapshot · {localTime(data.now)} · Use Refresh to update history.</div>}
        {data&&!compare&&<ExactTime span={data.current}/>}
        {data?.baseline&&compare&&<>
          <div>Baseline <ExactTime span={data.baseline}/></div>
          <div>Current <ExactTime span={data.current}/></div>
        </>}
        {data&&!data.current.seconds&&!compare&&<div className="warn">No elapsed time in this period yet.</div>}
        {compare&&data&&!revisions.length&&<div>No retained schedule revisions.</div>}
        {changed&&data&&<div className="warn">Apply range to update the results.</div>}
      </div>
      {data&&!locked&&sample&&<button type="button" disabled={!data.current.seconds||data.current.end>data.now||changed}
        onClick={()=>lock(boundaries(data,compare))}>Lock time range</button>}
      {data&&!locked&&!custom&&<button type="button" onClick={()=>range.select("custom")}>Edit boundaries</button>}
    </div>
    {range.error?<p role="alert" className="warning">{range.error}</p>:
      !data&&!range.pending&&<p role="status">Loading time range…</p>}
  </div>;
}

function boundaries(data:Result,compare:boolean):Bounds {
  return {start:data.current.start,end:data.current.end,
    ...(compare&&data.baseline?{beforeStart:data.baseline.start,beforeEnd:data.baseline.end}:{})};
}

export function TimeLock({now,warning}:{now:number;warning:boolean}){
  const {locked,lock}=useContext(ViewState);
  if(!locked)return null;
  const {start,end}=locked;
  const size=end-start;
  function move(delta:number){
    lock({start:start+delta,end:end+delta,
      ...(locked?.beforeStart&&locked.beforeEnd?{beforeStart:locked.beforeStart+delta,beforeEnd:locked.beforeEnd+delta}:{})});
  }
  return <section className="time-lock" aria-label="Locked time range" data-start={start} data-end={end}>
    <div><strong>Time range locked · This tab</strong>
      <div>{localTime(start)} – {localTime(end)} · {zone} · {elapsed(size)}</div>
      <small>Collection continues. Live counts, queues, schedules and playback show current data.</small>
      {warning&&<p role="alert">Browser storage unavailable. Reload will release the lock.</p>}
    </div>
    <div className="inline">
      <button disabled={Math.min(start,locked.beforeStart??start)-size<now-366*86400} onClick={()=>move(-size)}>Previous window</button>
      <button disabled={Math.max(end,locked.beforeEnd??end)+size>now} onClick={()=>move(size)}>Next window</button>
      <button className="primary" onClick={()=>lock()}>Return to Live</button>
    </div>
  </section>;
}
