import {useEffect,useState} from "react";
import {Check, ListChecks} from "lucide-react";
import {AnnotationTrack} from "./Annotations";
import {api} from "./api";
import {time} from "./format";
import {DataTable,dateCell} from "./Tables";
import {eventTitle,useEventTitles,type EventScope} from "./Titles";

type Point={seq:number;at:number};
type Scope="shared"|"local";
type Report={
  from:Point|null;through:Point;started:number;truncated:boolean;total:number;unresolved:number;
  counts:Record<string,number>;rows:{service:number;remote?:string;name:string;kind:string;at:number;detail:string}[];
};
export type Period=Pick<Report,"from"|"through"> & {scope:Scope};
const groups:Record<string,string>={
  runs:"Completed runs", events:"Activity events", skipped:"Skipped RSS starts", otherRss:"Dry Run or paused skips",
  gaps:"Collection gaps", opened:"Opened incidents", recovered:"Recovered incidents",
  timeouts:"Byparr timeouts",
  trickplay:"Trickplay evidence",
};
const savedKey="insightarr.review.";
function readLocal(key:string):Point|null {
  const v=JSON.parse(localStorage.getItem(key)||"null");
  if(v && (!Number.isSafeInteger(v.seq)||!Number.isSafeInteger(v.at)))throw Error("Invalid checkpoint");
  return v;
}
function periodQuery(start:Point|null,end?:Point,offset=0){
  const q=new URLSearchParams({after:String(start?.seq??0),offset:String(offset)});
  if(start)q.set("since",String(start.at));
  if(end){q.set("before",String(end.seq));q.set("until",String(end.at))}
  return "?"+q;
}

export function Review({instance,period,open,back,events,services=[]}:{
  services?:Record<string,any>[];
  instance:string;period?:Period;open?:(range:Period)=>void;back?:()=>void;events?:EventScope;
}){
  const key=savedKey+instance;
  const [scope,setScope]=useState<Scope>(()=>{
    if(period)return period.scope;
    try{return localStorage.getItem(key+".scope")==="local"?"local":"shared"}catch{return "shared"}
  });
  const [offset,setOffset]=useState(0);
  const [version,refresh]=useState(0);
  const [report,setReport]=useState<Report>();
  const titles=useEventTitles(period?events:undefined,report?.rows.filter(r=>r.kind==="events")??[]);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const [note,setNote]=useState("");
  useEffect(()=>{
    // Freeze the period while it is being read, including across page changes.
    let live=true;
    async function load(){
      try{
        const query=period?periodQuery(period.from,period.through,offset)
          :scope==="local"?periodQuery(readLocal(key)):"";
        const data=await api("review"+query);
        if(live){setReport(data);setError("")}
      }catch(e:any){if(live)setError(e.message||"Review unavailable")}
    }
    load();
    return ()=>{live=false};
  },[key,scope,offset,version,period]);
  function retry(){
    setError("");setNote("");setReport(undefined);refresh(n=>n+1);
  }
  async function mark(){
    if(!report||busy)return;
    const through=report.through;
    setBusy(true);
    try{
      if(scope==="local"){
        const current=readLocal(key);
        if(current && (current.seq>through.seq||current.at>through.at))
          throw Error("A newer period was reviewed in another tab. Refresh the summary.");
        localStorage.setItem(key,JSON.stringify(through));
      }else await api("review",{through});
      if(back){back();return}
      retry();
      setNote("Reviewed through "+time(through.at,true));
    }catch(e:any){setError(e.message)}
    finally{setBusy(false)}
  }
  return <section className="panel review" aria-label="Since Last Visit">
    <div className="split">
      <h3>Since Last Visit</h3>
      {period?<strong>{scope==="local"?"This browser":"My account"}</strong>:
        <label>Checkpoint <select value={scope} disabled={busy} onChange={e=>{
          const next=e.target.value as Scope;
          try{localStorage.setItem(key+".scope",next)}catch{
            if(next==="local"){setError("Browser storage unavailable. Use My account.");return}
          }
          setScope(next);retry();
        }}>
          <option value="shared">My account</option><option value="local">This browser</option>
        </select></label>}
    </div>
    {error&&<p role="alert" className="warning">{error}
      {scope==="local"&&!period&&<button onClick={()=>{
        try{localStorage.removeItem(key);retry()}catch{setError("Storage unavailable. Use My account.")}
      }}>Forget local checkpoint</button>}</p>}
    {note&&<p role="status" className="ok">{note}</p>}
    {report&&<>
      <p>{!report.from&&"First visit · Tracking since "}{time(report.from?.at??report.started,true)}
        {" – "}{time(report.through.at,true)} · Newly recorded observations</p>
      {report.truncated&&<p className="warning">History is incomplete. Some records expired or were removed.</p>}
      {!report.total&&<strong>No changes in retained history.</strong>}
      <dl>{Object.entries(groups).filter(([k])=>report.counts[k]!=null).map(([k,name])=><div key={k}>
        <dt>{name}</dt><dd>{report.counts[k]}</dd>
      </div>)}</dl>
      {!!report.counts.timeouts&&<p>Byparr timeouts count measured HTTP 408 responses. One observation can include several responses.</p>}
      {!!report.counts.trickplay&&<p>Trickplay evidence counts logged jobs and preview observations.
        A scheduled task appears under Completed runs. See Monitoring → Jellyfin → Trickplay for video counts.</p>}
      <p><strong className={report.unresolved?"warn":"ok"}>{report.unresolved} unresolved now</strong>
        {" · "}Includes dismissed incidents. Marking a period leaves alerts unchanged.</p>
      {period&&<>
        <AnnotationTrack start={report.from?.at??report.started} end={report.through.at+1} services={services}/>
        <p>Newest arrivals first. Source times can precede this period. Gaps appear on recovery.</p>
        <DataTable key={offset+"-"+!!titles} name="Review Activity"
          heads={["Source time","Service","Change","Detail",...(titles?["Title"]:[])]}
          rows={report.rows.map(r=>[dateCell(r.at),r.name,groups[r.kind],r.detail,
            ...(titles?[r.kind==="events"?eventTitle(titles,r):null]:[])])}/>
        {report.total>100&&<div className="inline">
          <button disabled={!offset} onClick={()=>{setReport(undefined);setOffset(offset-100)}}>Previous</button>
          {offset+1}–{Math.min(offset+100,report.total)} of {report.total}
          <button disabled={offset+100>=report.total} onClick={()=>{setReport(undefined);setOffset(offset+100)}}>Next</button>
        </div>}
      </>}
    </>}
    <div className="inline">
      {open&&report&&<button onClick={()=>open({from:report.from,through:report.through,scope})}><ListChecks/> Review Activity</button>}
      {back&&<button onClick={back}>Overview</button>}
      {(!period||error)&&<button disabled={busy} onClick={retry}>Refresh summary</button>}
      {report&&<button disabled={busy||!!error} onClick={mark}><Check/> Mark as Reviewed</button>}
    </div>
  </section>;
}
