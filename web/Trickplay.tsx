import {createContext, useContext, useEffect, useState} from "react";
import {ChevronDown, Clock} from "lucide-react";
import {api} from "./api";
import {gigabytes,zone} from "./format";
import {Investigations} from "./Investigation";
import {DataTable,displayValue} from "./Tables";
import {eventTitle,useEventTitles,type EventScope} from "./Titles";
import {Videos,type VideoReport} from "./Videos";

type Row=Record<string,any>;
type ImportPoint={name:string;service:number;remote?:string;at:number};
type Match=ImportPoint & {relation:string};
type Run={
  id:string; task:string; start:number; end:number; result:string; exact:boolean;
  source:string; trigger:string; count:number|null; processed:number|null; skipped:number|null;
  bytes:number|null; sized:number|null; decode:string; encode:string;
  scanStart:number|null; scanEnd:number|null; importMatches:Match[];
  overlap:{rss:number; imports:number; planned:number; observed:number};
};
type Report={
  hours:number; start:number; end:number; gaps:number; limited:boolean; windows:string;
  videos?:VideoReport;
  runs:Run[]; imports:(ImportPoint & {action:string;links:{task:string;relation:string}[]})[];
};
export const BackupWindows=createContext<[string,(value:string)=>void]>(["",()=>{}]);

// Share only a valid simulation with other pages in this tab.
export function validWindows(value:string){
  return !value.trim() || value.split(",").every(part=>{
    const [a,b]=part.trim().split("-");
    return a!==b && /^(?:[01]\d|2[0-3]):[0-5]\d-(?:[01]\d|2[0-3]):[0-5]\d$/.test(part.trim());
  });
}

const labels:Record<string,string>={
  RefreshTrickplayImages:"Scheduled task",Trickplay:"Generation",RefreshLibrary:"Library scan",
  Playback:"Active playback",Transcode:"Transcode",Paused:"Paused",PlaybackGap:"Playback gap",
};
const title=(task:string)=>labels[task]??task;
const seconds=(n:number)=>Math.round(n*1000)/1000+" s";
const elapsed=(r:Run)=>r.end-r.start;
const duration=(r:Run)=>displayValue(elapsed(r),seconds(elapsed(r)));
const countValue=(n:number|null)=>displayValue(n,n==null?"Unknown":String(n));
const clock=new Map<string,Intl.DateTimeFormat>();
const preciseTime=(at:number)=>{
  if(!clock.has(zone))clock.set(zone,new Intl.DateTimeFormat("en-GB",{
    timeZone:zone,day:"numeric",month:"short",hour:"2-digit",minute:"2-digit",second:"2-digit",
  }));
  const millis=Math.round(at*1000);
  return clock.get(zone)!.format(millis)+(millis%1000?"."+String(millis%1000).padStart(3,"0"):"");
};
const date=(at:number)=>displayValue(at,preciseTime(at));
const generation=(r:Run)=>["RefreshTrickplayImages","Trickplay"].includes(r.task);

function Details({row:r,windows,titles}:{row:Run;windows:string;titles?:Row}){
  const navigate=useContext(Investigations);
  const partial=r.processed==null || r.sized==null || r.sized<r.processed || r.bytes==null;
  return <section className="journey preview-detail" aria-label="Run evidence">
    <div className="split">
      <h3>{title(r.task)} · {r.source} · {r.result}</h3>
      <button type="button" onClick={()=>navigate?.({kind:"Timeline",id:r.id,start:r.start,end:r.end})}>
        <Clock aria-hidden="true"/> View on Timeline
      </button>
    </div>
    <p>{preciseTime(r.start)} – {preciseTime(r.end)} · {seconds(elapsed(r))} · {zone}
      {" · "}{r.exact?"Recorded interval":"Sampled interval"}</p>
    {generation(r) && <>
      {r.task==="RefreshTrickplayImages" && <p>Jellyfin reports the scheduled task as a whole.
        Its completion alone cannot confirm any previews.</p>}
      <dl>
        <div><dt>Trigger</dt><dd>{r.trigger??"Unknown"}</dd></div>
        <div><dt>Processed</dt><dd>{r.processed??"Unknown"}</dd></div>
        <div><dt>Skipped</dt><dd>{r.skipped??"Unknown"}</dd></div>
        <div><dt>Estimated size</dt><dd>{r.bytes==null?"Unknown":gigabytes(r.bytes)}</dd></div>
        <div><dt>Video decoding</dt><dd>{r.decode??"Unknown"}</dd></div>
        <div><dt>MJPEG encoding</dt><dd>{r.encode??"Unknown"}</dd></div>
      </dl>
      <p><span className={partial?"warn":"ok"}>{partial?"Incomplete coverage":"Complete size coverage"}</span>
        {" · "}{r.processed==null || r.sized==null?"Source sizes unavailable.":
          r.processed===0?"No videos processed.":<>Source sizes available for {r.sized} of {r.processed} processed videos.</>}
        {" "}
        Source sizes cannot measure disk reads, writes or NFS traffic. Hardware settings alone cannot confirm actual use.</p>
      {r.scanEnd!=null && <p>{r.scanStart!=null?"Linked library scan":"Library scan · Time only"} ended at {preciseTime(r.scanEnd)}.
        {r.end>r.scanEnd && <> Work continued for {seconds(r.end-Math.max(r.start,r.scanEnd))} after the scan.</>}</p>}
      <h3>Time in common</h3>
      <dl>
        <div><dt>RSS syncs</dt><dd>{seconds(r.overlap.rss)}</dd></div>
        <div><dt>File imports</dt><dd>{seconds(r.overlap.imports)}</dd></div>
        <div><dt>Planned backup</dt><dd>{windows?seconds(r.overlap.planned):"No windows"}</dd></div>
        <div><dt>Observed backup</dt><dd>{seconds(r.overlap.observed)}</dd></div>
      </dl>
      <p>Planned windows · {windows||"None"} · {zone}. Each category counts a second once within the selected period.
        File imports measure command time, which can include a scan without a transfer. A zero means no overlap was observed. Timing cannot establish the cause of a slowdown.</p>
    </>}
    {r.importMatches?.length>0 && <>
      <h3>Imports during this interval</h3>
      {titles && <small>Import titles identify *arr events only. They cannot confirm which video Jellyfin processed.</small>}
      <ul>{r.importMatches.map((m,i)=><li key={i}>
        {preciseTime(m.at)} · {m.name} · <b>{m.relation}</b>
        {titles && <> · Import title · {eventTitle(titles,m)}</>}
      </li>)}</ul>
    </>}
  </section>;
}

function RunTable({runs,windows,work,titles}:{runs:Run[];windows:string;work:boolean;titles?:Row}){
  const [picked,select]=useState<string>();
  const index=runs.findIndex(r=>r.id===picked);
  const heads=work?["Activity","Started","Finished","Duration","Processed","Skipped","Source","Trigger","Result"]:
    ["Activity","From","Until","Duration","Sessions","Imports","Source"];
  return <DataTable name={work?"Trickplay runs":"Playback and scans"} heads={heads}
    rowKeys={runs.map(r=>r.id)}
    rows={runs.map(r=>[title(r.task),date(r.start),date(r.end),duration(r),
      work?countValue(r.processed):r.count,
      work?countValue(r.skipped):r.importMatches?.length,r.source,...(work?[r.trigger,r.result]:[])])}
    action={{column:"Activity",render:i=><button type="button" aria-expanded={index===i}
      onClick={()=>select(index===i?undefined:runs[i].id)}>
      <ChevronDown aria-hidden="true"/> Details
    </button>}}
    detail={index<0?undefined:{index,content:<Details row={runs[index]} windows={windows} titles={titles}/>}}/>;
}

export function Trickplay({service,services,hours,stamp,tasks,events,span}:{
  span?:{start:number;end:number};
  service:Row;services:Row[];hours:number;stamp:number;tasks:Row[];events?:EventScope;
}){
  const [windows,setWindows]=useContext(BackupWindows);
  const [draft,edit]=useState(windows);
  const [invalid,warn]=useState(false);
  const [result,setResult]=useState<{path:string;data?:Report}>();
  const path="trickplay?"+new URLSearchParams({service:String(service.id),windows,...(span?{start:String(span.start),end:String(span.end)}:{hours:String(hours)})});
  useEffect(()=>{
    let live=true;
    api(path).then((data:Report)=>{
      if(span?data.start!==span.start||data.end!==span.end:data.hours!==hours)throw Error();
      if(live)setResult({path,data});
    }).catch(()=>{if(live)setResult({path})});
    return ()=>{live=false};
  },[path,hours,stamp]);
  const data=result?.path===path?result.data:undefined;
  const titles=useEventTitles(events,data?.imports??[]);
  const task=tasks.find(t=>t.key==="RefreshTrickplayImages");
  const logs=service.capabilities?.features?.find((f:Row)=>f.id==="trickplayLog");
  return <section className="preview" aria-label="Trickplay activity">
    <div className="split">
      <div>
        <h3>Trickplay</h3>
        <small>Scheduled task · {task?.state??"Unknown"} · Optional log · {logs?.status??"Unknown"}</small>
      </div>
      <form className="scenario" onSubmit={e=>{
        e.preventDefault();
        if(!validWindows(draft)){warn(true);return}
        warn(false);
        setWindows(draft.trim());
      }}>
        <label>Daily backup windows<input value={draft} maxLength={128} placeholder="01:00-03:00, 13:00-13:30"
          aria-invalid={invalid} onChange={e=>{edit(e.target.value);warn(false)}}/></label>
        <button type="submit" disabled={draft.trim()===windows}>Apply windows</button>
      </form>
    </div>
    {invalid&&<p role="alert" className="warning">Enter distinct start and end times as HH:MM-HH:MM, separated by commas.
      The last valid windows still apply.</p>}
    <small>Planned windows · {windows||"None"} · {zone}. Shared with Advisor and Timeline in this tab.
      Applying windows leaves all schedules unchanged.</small>
    {logs?.status==="Supported" && <small className="preview-source">{logs.detail}</small>}
    {result?.path!==path&&<p role="status">Loading Trickplay activity…</p>}
    {result?.path!==path&&!data?null:
      !data?<p role="alert" className="warning">Trickplay history unavailable. Try Refresh.</p>:<>
        {(data.limited||data.gaps>0)&&<p className="warning">
          {data.limited&&"Limited history. "}{data.gaps>0&&<>Collection gaps · {data.gaps}. </>}
          Some intervals and overlaps may be missing.
        </p>}
        {data.videos&&<Videos data={data.videos} service={service} services={services} events={events} stamp={stamp}/>}
        <h3>Generation and task runs</h3>
        <small>Task intervals and individual jobs can overlap. Open Details for evidence, source sizes and backup overlap.
          Without job evidence, video counts and hardware use remain unknown.</small>
        <RunTable work runs={data.runs.filter(generation)} windows={data.windows} titles={titles}/>
        <h3>Playback and scans</h3>
        <small>Sessions are sampled. Transcodes can be part of active playback. Pauses and gaps are separate.</small>
        <RunTable work={false} runs={data.runs.filter(r=>!generation(r))} windows={data.windows} titles={titles}/>
        <h3>Import evidence</h3>
        <small>Exact path links observations of the same path. It cannot prove file identity. Time only means the events coincided.
          Import events mark a point in time. Only recorded import tasks provide durations.</small>
        <DataTable name="Import evidence" key={"imports-"+!!titles}
          heads={["Time","Service","Event",...(titles?["Import title"]:[]),"Links"]}
          rows={data.imports.map(m=>[date(m.at),m.name,m.action,...(titles?[eventTitle(titles,m)]:[]),
            m.links.map(link=>title(link.task)+" · "+link.relation).join(", ")||"No link observed"])}/>
      </>}
  </section>;
}
