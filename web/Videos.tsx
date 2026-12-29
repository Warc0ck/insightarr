import {useState} from "react";
import {ChevronDown} from "lucide-react";
import {gigabytes} from "./format";
import {DataTable,displayValue} from "./Tables";
import {JourneyButton,JourneyStages,seconds,timestamp,useEvidence} from "./Journey";
import {useVideoTitles,type EventScope} from "./Titles";

type Row=Record<string,any>;
type Reading=number|null;
type Video={
  item:Reading;kind:"Movie"|"Episode"|"Unknown";year:Reading;season:Reading;episode:Reading;
  width:Reading;height:Reading;bytes:Reading;hdr:string;
};
type Item=Video&{item:number;available:Reading;preview:string;processing:boolean};
type Job=Video&{
  id:number;start:Reading;end:Reading;observed:Reading;duration:Reading;result:string;
  progress:Reading;stale:boolean;decode:string;encode:string;source:string;
  overlaps:{task:string;service:number;start:number;end:number;seconds:number;exact:boolean}[];
};
type Group={
  library:string;kind:string;total:number;available:number;missing:number;unknown:number;
  processing:number;skippedVirtual:number;percent:Reading;partial:boolean;checked:Reading;
};
export type VideoReport={
  status:string;checked:Reading;limited:boolean;coverage:Group[];history:Job[];
};
type Scope={service:Row;stamp:number;events?:EventScope};
type Context=Scope&{services:Row[]};
const stampCell=(n:Reading)=>displayValue(n,timestamp(n));
const elapsedCell=(n:Reading)=>displayValue(n,seconds(n));
const sizeCell=(row:Video)=>displayValue(row.bytes,row.bytes==null?"Unknown":gigabytes(row.bytes));
const resolution=(row:Video)=>row.width&&row.height?row.width+" × "+row.height:"Unknown";
const label=(row:Video,titles?:Row)=>row.item!=null&&titles?.[row.item]||"—";
const detailName=(row:Video)=>row.kind==="Unknown"?"Job details":row.kind+" details";
const groupId=(g:Group)=>g.library+"-"+g.kind;

function Progress({job}:{job:Job}){
  const elapsed=job.duration??(job.observed!=null&&job.start!=null?Math.max(0,job.observed-job.start):null);
  return <div className="video-progress">
    {job.stale&&<span className="warn">Stale observation</span>}
    {job.progress!=null?<span>
      <progress aria-label="Trickplay progress" value={job.progress} max={100}/> {job.progress}%
    </span>:<span>Percentage unknown</span>}
    <small>Elapsed · {seconds(elapsed)} · Last observed · {timestamp(job.observed)}</small>
  </div>;
}

function JobDetails({job,services,service,stamp,titles}:Context&{job:Job;titles?:Row}){
  const [expanded,expand]=useState(false);
  return <section className="journey preview-detail" aria-label={detailName(job)}>
    <div className="split">
      <h3>{detailName(job)}{titles&&<> · {label(job,titles)}</>}</h3>
      <JourneyButton open={expanded} toggle={()=>expand(!expanded)}/>
    </div>
    {job.item==null&&<p>No verified Jellyfin item. This job remains anonymous.</p>}
    <dl>
      {job.kind==="Movie"&&<div><dt>Year</dt><dd>{job.year??"Unknown"}</dd></div>}
      {job.kind==="Episode"&&<>
        <div><dt>Season</dt><dd>{job.season??"Unknown"}</dd></div>
        <div><dt>Episode</dt><dd>{job.episode??"Unknown"}</dd></div>
      </>}
      <div><dt>Video decoding</dt><dd>{job.decode??"Unknown"}</dd></div>
      <div><dt>MJPEG encoding</dt><dd>{job.encode??"Unknown"}</dd></div>
      <div><dt>Source</dt><dd>{job.source}</dd></div>
      <div><dt>Last observed</dt><dd>{timestamp(job.observed)}</dd></div>
    </dl>
    {job.result==="Processing"&&<>
      <h3>Trickplay progress</h3>
      <Progress job={job}/>
    </>}
    {expanded&&<JourneyStages service={service.id} target={{job:job.id}} stamp={stamp}/>}
    <h3>Concurrent work</h3>
    {!job.overlaps.length?<p>No concurrent work observed.</p>:
      <ul className="video-overlap">{job.overlaps.map((o,i)=><li key={i}>
        <b>{services.find(s=>s.id===o.service)?.name??"Unknown service"} · {o.task}</b>
        <span>{seconds(o.seconds)} · {o.exact?"Recorded":"Sampled"}</span>
        <small>{timestamp(o.start)} – {timestamp(o.end)}</small>
      </li>)}</ul>}
  </section>;
}

function History({jobs,...context}:Context&{jobs:Job[]}){
  const [picked,select]=useState<number>();
  const titles=useVideoTitles(context.events,context.service,jobs);
  const index=jobs.findIndex(job=>job.id===picked);
  const active=jobs.filter(job=>job.result==="Processing");
  return <>
    {!!active.length&&<section aria-label="Trickplay progress" className="active-videos">
      <h3>Trickplay progress</h3>
      {active.map(job=><div key={job.id}>
        <b>{job.kind}{titles&&<> · {label(job,titles)}</>}</b>
        <Progress job={job}/>
      </div>)}
    </section>}
    <DataTable key={"jobs-"+!!titles} name="Trickplay History"
      heads={["Video",...(titles?["Title"]:[]),"Resolution","HDR","Source size","Started","Finished","Duration","Result"]}
      rowKeys={jobs.map(job=>String(job.id))}
      rows={jobs.map(job=>[job.kind,...(titles?[label(job,titles)]:[]),resolution(job),job.hdr,
        sizeCell(job),stampCell(job.start),stampCell(job.end),elapsedCell(job.duration),job.result])}
      action={{column:"Video",render:i=>
        <button type="button" aria-expanded={index===i} onClick={()=>select(index===i?undefined:jobs[i].id)}>
          <ChevronDown aria-hidden="true"/> {detailName(jobs[i])}
        </button>}}
      detail={index<0?undefined:{index,content:
        <JobDetails key={jobs[index].id} {...context} job={jobs[index]} titles={titles}/>}}/>
  </>;
}

type Page={items:Item[];total:number;offset:number};
function LibraryItems({group,all,service,events,stamp}:Scope&{group:Group;all:boolean}){
  const [offset,setOffset]=useState(0);
  const [selected,select]=useState<number>();
  const name=all?"Library items":"Missing previews";
  const path="trickplay/missing?"+new URLSearchParams({service:String(service.id),library:group.library,
    kind:group.kind,offset:String(offset),all:String(all)});
  const result=useEvidence<Page>(path,stamp);
  const page=result?.data;
  const items=page?.items??[];
  const titles=useVideoTitles(events,service,items);
  const index=items.findIndex(v=>v.item===selected);
  function change(from:number){select(undefined);setOffset(from)}
  return <div className="library-items">
    <div className="split">
      <h3>{name} · {group.library} · {group.kind}</h3>
      {page&&(offset>0||page.total>items.length)&&<div className="inline">
        <button type="button" disabled={!offset} onClick={()=>change(Math.max(offset-100,0))}>Previous</button>
        <span>{offset+1}–{offset+items.length} of {page.total}</span>
        <button type="button" disabled={offset+items.length>=page.total}
          onClick={()=>change(offset+100)}>Next</button>
      </div>}
    </div>
    {!result?<p role="status">Loading library items…</p>:
      !page?<p role="alert" className="warning">Items unavailable. Refresh to check the library.</p>:
      <DataTable name={name} key={path+"-"+!!titles}
        heads={["Video",...(titles?["Title"]:[]),"Resolution","HDR","Source size","First available","Preview","Processing"]}
        rowKeys={items.map(v=>String(v.item))}
        rows={items.map(v=>[v.kind,...(titles?[label(v,titles)]:[]),resolution(v),v.hdr,
          sizeCell(v),stampCell(v.available),v.preview,v.processing?"Yes":"No"])}
        action={{column:"Video",render:i=>
          <JourneyButton open={i===index} toggle={()=>select(i===index?undefined:items[i].item)}/>}}
        detail={index<0?undefined:{index,content:<div className="journey">
          {titles&&<h3>{label(items[index],titles)}</h3>}
          <JourneyStages service={service.id} target={{video:items[index].item}} stamp={stamp}/>
        </div>}}/>}
  </div>;
}

function Coverage({data,...context}:Scope&{data:VideoReport}){
  const [picked,select]=useState<{group:string;all:boolean}>();
  const groups=data.coverage;
  const index=groups.findIndex(g=>groupId(g)===picked?.group);
  const count=(i:number,all:boolean)=>{
    const g=groups[i], n=all?g.total:g.missing;
    const expanded=index===i&&picked?.all===all;
    return n?<button type="button" className="count-link" aria-expanded={expanded}
      aria-label={"Show "+n+(all?" items":" missing previews")+" · "+g.library+" · "+g.kind}
      onClick={()=>select(expanded?undefined:{group:groupId(g),all})}>{n}</button>:n;
  };
  const percentage=(g:Group)=>g.total>0&&!g.partial&&!g.unknown?g.percent:null;
  return <>
    <h3>Trickplay Coverage</h3>
    <p>Inventory · {data.status} · Last check · {timestamp(data.checked)}.
      {" "}Open a total or missing count to inspect videos. Regenerating a preview can count as both available and processing.</p>
    <small>Coverage counts unique videos with previews out of all videos with files.
      {" "}Virtual items have no video file and are excluded from totals and missing counts.
      {" "}Empty, incomplete or unknown results have no percentage.</small>
    <DataTable name="Trickplay Coverage" rowKeys={groups.map(groupId)}
      heads={["Library","Video","Coverage","Total","Available","Missing","Unknown","Processing","Last check"]}
      rows={groups.map(g=>[g.library,g.kind,displayValue(percentage(g),percentage(g)==null?
        g.partial?"Partial":"Unknown":percentage(g)+"%"),g.total,g.available,g.missing,g.unknown,g.processing,stampCell(g.checked)])}
      cells={{Total:i=><div className="coverage-ratio">{count(i,true)}
          <small>Virtual items skipped · {groups[i].skippedVirtual}</small>
        </div>,Missing:i=>count(i,false),
        Coverage:(i,text)=><div className="coverage-ratio">
          <span>{text}</span><small>{groups[i].available} of {groups[i].total}</small>
        </div>}}
      detail={index<0||!picked?undefined:{index,content:
        <LibraryItems key={picked.group+"-"+picked.all} group={groups[index]} all={picked.all} {...context}/>}}/>
  </>;
}

export function Videos({data,events,...context}:Context&{data:VideoReport}){
  // Drop cached labels immediately if a refresh no longer verifies the inventory.
  const live=data.status==="Complete"||data.status==="Partial"?events:undefined;
  return <div className="video-tables">
    <h3>Trickplay History</h3>
    <small>Individual jobs require video evidence. A task completion or an existing preview alone cannot identify a job.</small>
    {data.limited&&<p className="warning">Limited history. Some jobs or concurrent work may be missing.</p>}
    <History jobs={data.history} events={live} {...context}/>
    <Coverage data={data} events={live} {...context}/>
  </div>;
}
