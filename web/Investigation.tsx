import {useAccess} from "./Access";
import {createContext, useContext, useEffect, useLayoutEffect, useRef, useState, type ReactNode} from "react";
import {ArrowLeft, Link2, Network, Plus, RefreshCw, Search, Timer} from "lucide-react";
import {AnnotationTrack} from "./Annotations";
import {Anomalies, type AnomalySource} from "./Anomalies";
import {HistoryHelp} from "./HistoryHelp";
import {api} from "./api";
import {safeTask} from "./navigation";
import {dur, time, zone} from "./format";
import {Mark,OpenService} from "./ServiceCard";
import {ServiceMap} from "./ServiceMap";
import "./analysis.css";

type Row = Record<string,any>;
type Source = {service:number; hours:number} & ({incident:number;occurrence:string} | {task:string; start:number});
type Observation = {
  at:number; end:number|null; kind:string; label:string; service:number;
  confidence:"Source"|"Verified"|"Coincidence"; evidence:string;
  origin:number|null; indexer:number|null; incident:number|null; overlap?:number;
};
export type Report = {
  service:number; hours:number; incident:number|null; task:string|null; title:string;
  opened:number; closed:number|null; duration:number; impact:string; checks:string[];
  affected:number[]; mode:string; blackout:string; peakQueue:number|null;
  from:number; to:number; limited:boolean; timeline:Observation[];
};
export type Route =
  | {kind:"History";service?:number;start:number;end:number}
  | {kind:"Investigate"; source:Source}
  | ({kind:"Service Performance"} & AnomalySource)
  | {kind:"Timeline"; id:string; start:number; end:number}
  | {kind:"Service Map"; report?:Report}
  | {kind:"Monitoring"; service:number; view?:string; hours?:number; focus?:{incident:number;occurrence:string}};
export type Navigate = (route:Route)=>void;
export const Investigations = createContext<Navigate|null>(null);

export function Investigate({item,hours=24,alert=false}:{item:Row;hours?:number;alert?:boolean}) {
  const navigate=useContext(Investigations);
  const {can}=useAccess();
  if(!navigate||!can("alerts")||!can("activity"))return null;
  if(!alert && (!item.start || !item.end || item.end<item.start))return <small>No completed run</small>;
  // Historical plugin labels predate the collector's allowlist. Keep them out of request URLs.
  const task=item.task??item.key;
  if(!alert && !safeTask(task))return <small>Task identifier unavailable</small>;
  const source:Source = alert ?
    {service:item.service,hours,incident:item.id,occurrence:item.occurrence} :
    {service:item.service,hours,task,start:item.start};
  return <button type="button" className="investigate" onClick={()=>navigate({kind:"Investigate",source})}>
    <Search aria-hidden="true"/> Investigate
  </button>;
}

const serviceName=(services:Row[],id:number)=>services.find(s=>s.id===id)?.name ?? "Removed service";
function ObservationLine({row,services,navigate}:{row:Observation;services:Row[];navigate:Navigate}) {
  const Icon=row.confidence==="Coincidence"?Timer:Link2;
  const app=(id:number)=>services.some(s=>s.id===id) ?
    <button className="link" onClick={()=>navigate({kind:"Monitoring",service:id})}>{serviceName(services,id)}</button> :
    <span>Removed service</span>;
  return <li data-confidence={row.confidence}>
    <div className="observation-time">
      <time>{time(row.at,true)}</time>
      {row.end!=null && <small>Until {time(row.end,true)} · {dur(row.end-row.at)}</small>}
    </div>
    <div className="observation-body">
      <div className="observation-links">
        {app(row.service)}
        {row.origin!=null && row.origin!==row.service && <> · From {app(row.origin)}</>}
        {row.indexer!=null && <span> · Indexer #{row.indexer}</span>}
        {row.incident!=null && <span> · Incident #{row.incident}</span>}
      </div>
      <strong>{row.label}</strong>
      {row.overlap!=null && row.overlap>0 && <span>RSS overlap · {dur(row.overlap)}</span>}
      <small>{row.evidence}</small>
    </div>
    <span className="confidence"><Icon aria-hidden="true"/> {row.confidence}</span>
  </li>;
}

function IncidentTimeline({report,services,navigate}:{report:Report;services:Row[];navigate:Navigate}) {
  const [picked,select]=useState("All events");
  const rows=report.timeline.filter(r=>picked==="All events"||
    (picked==="Coincidences" ? r.confidence==="Coincidence" : r.confidence!=="Coincidence"));
  const byId=(id:number)=>services.find(s=>s.id===id);
  const closed=report.closed!=null;
  return <section className="investigation" aria-label="Investigation">
    <div className="incident-summary panel">
      <div>
        <small>{report.incident!=null?"Incident #"+report.incident:"Task run"} · {serviceName(services,report.service)}</small>
        <h2>{report.title}</h2>
        <div className="incident-period">
          <time>{time(report.opened,true)}</time> – {closed ? time(report.closed,true) : "Ongoing"}
          {" · "}{dur(report.duration)} · {zone}
        </div>
        <h3>Impact</h3>
        <p>{report.impact}</p>
        <div className="affected-services">
          {report.affected.map(id=>{
            const s=byId(id);
            if(!s)return <span key={id}>Removed service</span>;
            return <div key={id}>
              <button onClick={()=>navigate({kind:"Monitoring",service:id})} title="Open Monitoring">
                <Mark kind={s.kind}/>{s.name}
              </button>
              <OpenService url={s.url}/>
            </div>;
          })}
        </div>
      </div>
      <div className="incident-checks">
        <h3>What to check</h3>
        <ul>{report.checks.map((check,i)=><li key={i}>{check}</li>)}</ul>
      </div>
    </div>
    <dl className="service-metrics">
      <div><dt>Peak Byparr queue</dt><dd>{report.peakQueue??"Unknown"}</dd></div>
      <div><dt>RSS mode at start</dt><dd>{report.mode}</dd></div>
      <div><dt>Blackout at start</dt><dd>{report.blackout}</dd></div>
    </dl>
    <h2>Incident timeline</h2>
    <small>Selected range · {report.hours} h. Evidence window · {time(report.from,true)} – {time(report.to,true)} · {zone}</small>
    <p>Source marks the selected event. Verified links have supporting observations.
      Coincidences share the time window only. Timing and mapped dependencies alone cannot establish cause.</p>
    {report.limited && <p className="warning">Limited history. Some observations may be missing.</p>}
    <div className="stat-tabs" role="group" aria-label="Timeline evidence">
      {["All events","Source and verified","Coincidences"].map(choice=>
        <button key={choice} aria-pressed={choice===picked} onClick={()=>select(choice)}>{choice}</button>)}
    </div>
    <AnnotationTrack start={report.from} end={report.to+1} services={services} selected={report.affected}/>
    <ol className="incident-timeline">
      {rows.map((row,i)=><ObservationLine row={row} key={[row.at,row.service,row.kind,i].join("-")}
        services={services} navigate={navigate}/>)}
    </ol>
    {!rows.length && <p className="empty">No events match this view.</p>}
  </section>;
}

export function Analysis({route,d,navigate,back,reload,monitor,timeline,timelineButton}:{
  route:Route; d:Row; navigate:Navigate; back?:()=>void; reload:()=>Promise<void>;
  monitor:(id:number)=>ReactNode; timeline:ReactNode; timelineButton:ReactNode;
}) {
  const heading=useRef<HTMLHeadingElement>(null);
  const {admin,can}=useAccess();
  const services:Row[]=d.services;
  const [add,setAdd]=useState(0);
  const [report,setReport]=useState<Report>();
  const [error,setError]=useState(false);
  const source=route.kind==="Investigate"?route.source:undefined;
  useLayoutEffect(()=>{
    window.scrollTo(0,0);
    heading.current?.focus({preventScroll:true});
  },[]);
  useEffect(()=>{
    if(!source)return;
    const params=new URLSearchParams();
    for(const [key,value] of Object.entries(source))params.set(key,String(value));
    let live=true;
    api("investigate?"+params).then((result:Report)=>{
      if(!live)return;
      const matches="incident" in source ? result.incident===source.incident :
        result.task===source.task && result.opened===source.start;
      if(!matches || result.service!==source.service || result.hours!==source.hours)throw Error();
      setReport(result);
      setError(false);
    }).catch(()=>{if(live)setError(true)});
    return ()=>{live=false};
  },[source,d]);
  return <>
    <div className="toolbar">
      {back && <button onClick={back}><ArrowLeft/> {route.kind==="Service Performance"?"Back to Alerts":"Back"}</button>}
      {route.kind!=="Monitoring" && <button onClick={reload}><RefreshCw/> Refresh</button>}
      {(route.kind==="Timeline"||route.kind==="History") && timelineButton}
      {admin&&route.kind==="Service Map" && <button disabled={services.length<2} onClick={()=>setAdd(n=>n+1)}>
        <Plus/> Add Dependency
      </button>}
      {can("map")&&route.kind==="Investigate" && <button disabled={!report||error}
        onClick={()=>navigate({kind:"Service Map",report})}><Network/> Service Map</button>}
    </div>
    <article>
      <div className="split title">
        <h1 ref={heading} tabIndex={-1}>{["History","Timeline"].includes(route.kind)?"Activity / "+route.kind:route.kind}
          {route.kind==="Monitoring" && " / "+serviceName(services,route.service)}</h1>
        <div className="page-tools"><HistoryHelp page={route.kind}/><small>Dashboard · Updated {time(d.now)}</small></div>
      </div>
      {route.kind==="Service Map" &&
        <ServiceMap admin={admin} services={services} stamp={d} report={route.report} navigate={navigate} add={add}/>}
      {route.kind==="Monitoring" && monitor(route.service)}
      {route.kind==="Service Performance"&&<Anomalies services={services} source={route}/>}
      {(route.kind==="Timeline"||route.kind==="History") && timeline}
      {source && <>
        {error && <p role="alert" className="warning">Investigation unavailable.
          {report?" Showing the last valid result.":""} Try Refresh or return to the source and check its history.</p>}
        {report ? <IncidentTimeline report={report} services={services} navigate={navigate}/> :
          !error && <p role="status">Loading observations…</p>}
      </>}
    </article>
  </>;
}
