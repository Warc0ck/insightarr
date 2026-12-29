import {useEffect, useState} from "react";
import {AlertTriangle, ArrowDown, ArrowUp, ChevronDown, ChevronUp, CircleCheck, RotateCcw} from "lucide-react";
import {api} from "./api";
import {dur, time, zone} from "./format";
import {Table,Severity} from "./Tables";
import {Coverage} from "./Coverage";
import {SchedulerHealth} from "./SchedulerHealth";
import "./system.css";

export type Warning = {component:string; service:number|null; message:string; ref:string|null};
type Snapshot = {
  version:string; uptime:number; dbBytes:number; freeBytes:number|null;
  integrityAt:number|null; integrityOk:boolean|null;
  maintenanceAt:number|null; backupAt:number|null; backupOk:boolean|null;
  collectorAge:number|null; schedulerAge:number|null;
  mode:string; pending:number; failed:number; warnings:Warning[];
};
type EventRow = {
  at:number; severity:string; component:string; service:number|null; name:string|null;
  ref:string; message:string; incident:number|null; due:number|null; decision:string|null; reason:string|null;
};
type EventPage = {
  rows:EventRow[]; total:number; components:string[]; services:{id:number; name:string}[];
};

// Keep refreshed rows visible while polling, but never render a previous filter's result.
function useReport<T>(path:string,stamp:number) {
  const [result,setResult]=useState<{path:string;data:T}>();
  const [error,setError]=useState<string>();
  useEffect(()=>{
    let active=true;
    api(path).then(data=>{
      if(active){setResult({path,data});setError(undefined)}
    }).catch(()=>{if(active)setError(path)});
    return ()=>{active=false};
  },[path,stamp]);
  return {data:result?.path===path?result.data:undefined,previous:result?.data,failed:error===path};
}

function storage(bytes:number|null) {
  if(bytes==null) return "Unknown";
  const exponent=Math.min(4,Math.max(0,Math.floor(Math.log2(bytes)/10)));
  return (bytes/1024**exponent).toLocaleString("en-GB",{maximumFractionDigits:2})+" "+["B","KiB","MiB","GiB","TiB"][exponent];
}
const checked=(at:number|null)=>at==null?"Never checked":time(at,true);
const age=(seconds:number|null)=>seconds==null?"No heartbeat yet":dur(seconds)+" ago";

export function Status({stamp,events}:{stamp:number;events:(filter:Warning)=>void}) {
  const {data:s,failed}=useReport<Snapshot>("system/status",stamp);
  return <>
    {failed?<p className="warning" role="alert">Status unavailable. Refresh to check again.</p>:
      !s?<p role="status">Loading status…</p>:<section className="system-status" aria-label="Insightarr health">
        {s.warnings.length?<div className="warning">
          {s.warnings.map((w,index)=><div className="status-issue" key={w.ref??index}>
            <AlertTriangle aria-hidden="true"/>
            <div><strong>{w.component}</strong>{w.message}</div>
            <button onClick={()=>events(w)} aria-label={"View events for "+w.message}>View events</button>
          </div>)}
        </div>:<strong className="ok"><CircleCheck aria-hidden="true"/>No current warnings</strong>}
        <dl className="system-readings">
          <div><dt>Insightarr</dt><dd>{s.version}</dd><dd>Uptime · {dur(s.uptime)}</dd></div>
          <div><dt>Collector</dt><dd>{age(s.collectorAge)}</dd><dd>Last heartbeat</dd></div>
          <div><dt>RSS scheduler</dt><dd>{s.mode}</dd><dd>Heartbeat · {age(s.schedulerAge)}</dd></div>
          <div><dt>Deliveries</dt><dd>{s.pending} pending</dd><dd>{s.failed} failed</dd></div>
          <div><dt>Database size</dt><dd>{storage(s.dbBytes)}</dd><dd>{storage(s.freeBytes)} free</dd></div>
          <div><dt>Database integrity</dt><dd>{s.integrityAt==null?"Never checked":s.integrityOk==null?"Unknown":s.integrityOk?"Passed":"Failed"}</dd>
            {s.integrityAt!=null&&<dd>{checked(s.integrityAt)}</dd>}</div>
          <div><dt>Last maintenance</dt><dd>{s.maintenanceAt==null?"Never run":checked(s.maintenanceAt)}</dd></div>
          <div><dt>Last backup</dt><dd>{s.backupAt==null?"Never run":checked(s.backupAt)}</dd></div>
        </dl>
      </section>}
    <SchedulerHealth stamp={stamp}/>
    <Coverage hours={24} stamp={stamp}/>
  </>;
}

const sortFields:Record<string,string>={Time:"at",Severity:"severity",Component:"component",Instance:"name"};
const defaults={hours:"24",component:"",severity:"",service:"",ref:"",column:"Time",desc:true,offset:0};
type Query = typeof defaults;
function pathFor(q:Query) {
  const params=new URLSearchParams({hours:q.hours,sort:sortFields[q.column],desc:String(q.desc),offset:String(q.offset)});
  for(const field of ["severity","component","service","ref"] as const) {
    if(q[field])params.set(field,q[field]);
  }
  return "system/events?"+params;
}

export function Events({stamp,initial,incidents,openIncident,openLogs}:{
  openLogs:(ref:string)=>void;
  stamp:number; initial?:Warning; incidents:{id:number;service:number;opened:number}[]; openIncident:(id:number)=>void
}) {
  const [q,setQuery]=useState(()=>initial?{...defaults,hours:"2160",ref:initial.ref??"",
    component:initial.component,service:initial.service==null?"":String(initial.service)}:defaults);
  const [expanded,setExpanded]=useState<string|null>(initial?.ref??null);
  const {data,previous,failed}=useReport<EventPage>(pathFor(q),stamp);
  function update(patch:Partial<Query>) {
    setExpanded(null);
    setQuery({...q,offset:0,...patch});
  }
  const sort=(column:string)=>update({column,desc:q.column===column?!q.desc:column==="Time"});
  const components=new Set(previous?.components??[]);
  if(q.component)components.add(q.component);
  const services=previous?.services??[];
  const rows=data?.rows??[];
  const index=rows.findIndex(r=>r.ref===expanded);
  const item=rows[index];
  const total=data?.total??0;
  return <section className="system-events" aria-label="Operational history">
    <p>Insightarr operations · {zone}. Select an event to see its reference and supporting details.</p>
    <div className="alert-filters" role="group" aria-label="Event filters">
      <label>Period<select value={q.hours} onChange={e=>update({hours:e.target.value})}>
        <option value="1">Last hour</option>
        <option value="24">Last 24 hours</option>
        <option value="168">Last 7 days</option>
        <option value="720">Last 30 days</option>
        <option value="2160">Last 90 days</option>
      </select></label>
      <label>Severity<select value={q.severity} onChange={e=>update({severity:e.target.value})}>
        <option value="">All</option>
        {["Error","Warning","Info"].map(v=><option key={v}>{v}</option>)}
      </select></label>
      <label>Component<select value={q.component} onChange={e=>update({component:e.target.value})}>
        <option value="">All</option>
        {[...components].sort().map(v=><option key={v}>{v}</option>)}
      </select></label>
      <label>Instance<select value={q.service} onChange={e=>update({service:e.target.value})}>
        <option value="">All</option>
        {services.map(s=><option key={s.id} value={s.id}>{s.name}</option>)}
        {q.service&&!services.some(s=>String(s.id)===q.service)&&<option value={q.service}>Instance #{q.service}</option>}
      </select></label>
      <button disabled={Object.entries(defaults).every(([key,value])=>q[key as keyof Query]===value)} onClick={()=>{setExpanded(null);setQuery(defaults)}}><RotateCcw/> Reset</button>
    </div>
    {q.ref&&<div className="event-reference">Reference <code>{q.ref}</code>
      <button onClick={()=>update({ref:""})}>Show related events</button>
    </div>}
    <div className="alert-order">
      <label>Sort by<select value={q.column} onChange={e=>sort(e.target.value)}>
        {Object.keys(sortFields).map(field=><option key={field}>{field}</option>)}
      </select></label>
      <button aria-label="Reverse order" onClick={()=>sort(q.column)}>
        {q.desc?<><ArrowDown/> DESC</>:<><ArrowUp/> ASC</>}
      </button>
      <span role="status">{data?(rows.length?(q.offset+1)+"–"+(q.offset+rows.length)+" of "+total:"0 of "+total)+" events":
        failed?"":"Loading events…"}</span>
    </div>
    {failed&&<p role="alert" className="warning">Could not refresh events. Refresh to check again.</p>}
    {data&&<Table heads={[...Object.keys(sortFields),"Event"]}
      rowKeys={rows.map(r=>r.ref)}
      sorting={{active:{column:q.column,direction:q.desc?"descending":"ascending"},select:sort,skip:"Event"}}
      empty="No events match these filters."
      rows={rows.map(r=>[
        <time>{time(r.at,true)}</time>,
        <Severity level={r.severity}/>,
        r.component,r.name??(r.service==null?"—":"#"+r.service),
        <button className="event-toggle" aria-expanded={r.ref===expanded} aria-controls={r.ref===expanded?"event-detail":undefined}
          onClick={()=>setExpanded(expanded===r.ref?null:r.ref)}>
          {expanded===r.ref?<ChevronUp/>:<ChevronDown/>}{r.message}
        </button>
      ])}
      detail={item&&{index,content:<div className="event-detail" id="event-detail">
        <div>Reference · <code>{item.ref}</code></div>
        <button onClick={()=>openLogs(item.ref)}>View logs</button>
        {item.due!=null&&<div>Due · {time(item.due,true)}</div>}
        {item.decision&&<div>Decision · {item.decision}</div>}
        {item.reason&&<div>Reason · {item.reason}</div>}
        {item.incident!=null&&(incidents.some(r=>r.id===item.incident&&r.service===item.service&&r.opened<=item.at)?
          <button onClick={()=>openIncident(item.incident!)}>Open incident #{item.incident}</button>:
          <div>Incident #{item.incident} · Outside the current Alerts list</div>)}
      </div>}}
    />}
    {(q.offset>0||total>100)&&<div className="event-paging">
      <button disabled={!q.offset} onClick={()=>update({offset:Math.max(0,q.offset-100)})}>Previous</button>
      <button disabled={q.offset+100>=total} onClick={()=>update({offset:q.offset+100})}>Next</button>
    </div>}
  </section>;
}

export function Maintenance({stamp}:{stamp:number}) {
  const {data:s,failed}=useReport<Snapshot>("system/status",stamp);
  if(failed)return <p role="alert" className="warning">Maintenance status unavailable.</p>;
  if(!s)return <p role="status">Loading maintenance status…</p>;
  return <>
    <h2>Insightarr maintenance</h2>
    <p>These tasks run inside Insightarr. Connected applications report their schedules under Activity → Tasks.</p>
    <Table heads={["Task","Timing","Last evidence","Status"]} rows={[
      ["Service collection","Continuous",age(s.collectorAge),s.collectorAge==null?"Awaiting heartbeat":s.collectorAge>=90?"Delayed":"Running"],
      ["RSS scheduler","Every minute",age(s.schedulerAge),s.schedulerAge==null?"Awaiting heartbeat":s.schedulerAge>=90?"Delayed":s.mode],
      ["Retention cleanup","Hourly",checked(s.maintenanceAt),s.warnings.some(w=>w.component==="Maintenance"&&w.message==="Maintenance failed")?"Check Status":s.maintenanceAt?"Completed":"Pending"],
      ["Database backup","Daily",checked(s.backupAt),s.backupOk===null?"No result":s.backupOk?"Verified":"Failed"],
      ["Notification delivery","Continuous",s.pending+" pending",s.failed+" failed"],
    ]}/>
  </>;
}
