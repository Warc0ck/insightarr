import {useContext,useEffect,useRef,useState} from "react";
import {useAccess} from "./Access";
import {api} from "./api";
import {time,dur} from "./format";
import {Investigate,Investigations} from "./Investigation";
import {OpenService} from "./ServiceCard";

type Row=Record<string,any>;
export type IncidentFocus={incident:number;occurrence:string};

export function needsAttention(r:Row){
  return r.closed==null && (r.needsAttention??(r.dismissed==null&&r.acknowledged==null));
}

export function incidentState(r:Row){
  return r.split?"Split":r.closed!=null?"Closed":needsAttention(r)?"Open":
    r.dismissed!=null?"Dismissed":r.acknowledged!=null?"Acknowledged":"Handled";
}

const health=(r:Row)=>r.code.startsWith("Health · ")||r.code==="Service health warning";
const queue=["Queue warning","Stalled download","Unmatched client","Repeated failures","Growing queue","Delayed import","Late library update"];

export function MonitorIncident({item}:{item:Row}){
  const navigate=useContext(Investigations);
  const {can}=useAccess();
  if(!navigate||!can("monitoring")||item.closed!=null)return null;
  const view=health(item)?"Health":item.code==="RSS sync overdue"&&can("scheduling")?"RSS Sync":
    queue.includes(item.code)?"Queue":item.code==="Task failed"?"Tasks":item.code==="Byparr timeouts"?"Timeouts":undefined;
  return <button type="button" className="link" aria-label={"Monitor "+item.name}
    onClick={()=>navigate({kind:"Monitoring",service:item.service,view,
      focus:{incident:item.id,occurrence:item.occurrence}})}>Monitor</button>;
}

export async function dismissOccurrence(item:Row){
  const check=new URLSearchParams({service:String(item.service),occurrence:item.occurrence});
  if(item.revision)check.set("revision",item.revision);
  await api("incidents/"+item.id+"/dismiss?"+check,{},item.dismissed==null?"POST":"DELETE");
}

export function QuickActions({item,reload,ackOnly=false}:{item:Row;reload:()=>Promise<void>;ackOnly?:boolean}){
  const {can}=useAccess();
  const [busy,save]=useState(false);
  const [error,warn]=useState("");
  if(!can("alerts")||item.closed!=null)return null;
  const ack=item.acknowledged!=null,hidden=item.dismissed!=null;
  async function change(acknowledge:boolean){
    if(busy)return;
    warn("");save(true);
    try{
      if(acknowledge)await api("incidents/"+item.id+"/manage",
        {revision:item.revision,action:ack?"unacknowledge":"acknowledge"});
      else await dismissOccurrence(item);
      await reload();
    }catch(e:any){
      warn(e.message);
      if(e.status===409)await reload();
    }finally{save(false)}
  }
  return <>
    {can("acknowledge")&&<button type="button" disabled={busy} onClick={()=>change(true)}
      title={ack?"Remove the shared acknowledgement":"Clear attention for everyone. Notifications continue."}>
      {ack?"Undo acknowledgement":"Acknowledge"}
    </button>}
    {!ackOnly&&<button type="button" disabled={busy} onClick={()=>change(false)}
      title={hidden?"Undo your dismissal":"Hide this occurrence for you until recovery"}>
      {hidden?"Restore":"Dismiss"}
    </button>}
    {error&&<small role="alert" className="warn">{error}</small>}
  </>;
}

const labels:Record<string,string>={
  IndexerLongTermStatusCheck:"Indexer unavailable for an extended period",
  IndexerStatusCheck:"Indexer temporarily unavailable",
  IndexerRssCheck:"RSS indexer settings",IndexerSearchCheck:"Search indexer settings",
  DownloadClientStatusCheck:"Download client unavailable",DiskSpaceCheck:"Low disk space",
};
function HealthRow({r,s,d,target,reload}:{r:Row;s:Row;d:Row;target:boolean;reload:()=>Promise<void>}){
  const [open,expand]=useState(target);
  const button=useRef<HTMLButtonElement>(null);
  useEffect(()=>{
    if(target){
      expand(true);
      button.current?.focus({preventScroll:true});
      button.current?.scrollIntoView({block:"center"});
    }
  },[target]);
  const check=r.code.replace(/^Health · /,"");
  const indexer=check.startsWith("Indexer");
  const providers=indexer?d.services.filter((p:Row)=>p.enabled&&p.kind==="Prowlarr"&&!p.limited):[];
  return <li className={needsAttention(r)?"needs-action":""}>
    <div className="split">
      <div>
        <strong>{labels[check]??check}</strong>
        <small>{r.severity} · {check} · {dur(d.now-r.opened)}</small>
        <div className={needsAttention(r)?"warn":"muted"}>{needsAttention(r)?"Needs attention":incidentState(r)}</div>
      </div>
      <div className="inline">
        <button ref={button} type="button" aria-expanded={open} onClick={()=>expand(!open)}>Details</button>
        <QuickActions item={r} reload={reload}/>
      </div>
    </div>
    {open&&<div className="health-detail">
      <p>{r.reason||"Review this check in the source service."}</p>
      <dl>
        <div><dt>Source</dt><dd>{s.name} · Health</dd></div>
        <div><dt>First detected</dt><dd>{time(r.opened,true)}</dd></div>
        <div><dt>Last detected</dt><dd>{time(r.last_seen,true)}</dd></div>
        {r.acknowledged!=null&&<div><dt>Acknowledged</dt><dd>{time(r.acknowledged,true)}</dd></div>}
        {r.dismissed!=null&&<div><dt>Dismissed for you</dt><dd>{time(r.dismissed,true)}</dd></div>}
        {r.snoozedUntil>d.now&&<div><dt>Snoozed until</dt><dd>{time(r.snoozedUntil,true)}</dd></div>}
      </dl>
      <strong>Recommended action</strong>
      <p>Open {s.name} → System → Status → Health for the original message.
        {indexer&&" Check the affected indexers and recent failures. If you use Prowlarr, compare its Indexers and Queries."}</p>
      <div className="inline">
        <Investigate item={r} alert/>
        <OpenService url={s.url} name={s.name}/>
        {providers.map((p:Row)=><OpenService key={p.id} url={p.url} name={p.name}/>)}
      </div>
    </div>}
  </li>;
}

export function ServiceHealth({s,d,focus,reload}:{s:Row;d:Row;focus?:IncidentFocus;reload:()=>Promise<void>}){
  const issues:Row[]=d.incidents.filter((r:Row)=>r.service===s.id&&r.closed==null&&health(r));
  const pending=issues.filter(needsAttention).length;
  const acknowledged=issues.filter(r=>r.acknowledged!=null).length;
  const dismissed=issues.filter(r=>r.dismissed!=null).length;
  const checked=s.stats.checksAt;
  const matches=(r:Row)=>r.id===focus?.incident&&r.occurrence===focus?.occurrence;
  const current=s.online&&s.stats.health!=null&&checked!=null&&d.now>=checked&&d.now-checked<390;
  return <section className="service-health" aria-label="Service health">
    <h3>Service health</h3>
    <p className="inline">
      <span>Source issues · {s.stats.health??"—"}</span>
      <span className={pending?"warn":""}>Needs attention · {pending}</span>
      <span>Acknowledged · {acknowledged}</span>
      <span>Dismissed · {dismissed}</span>
    </p>
    <small>Last source check · {time(checked,true)}. Only a clear source check resolves an issue.</small>
    {!current&&<p role="status">No fresh health reading. Open issues show the last known state.</p>}
    {focus&&!issues.some(matches)&&<p role="status">The selected issue is no longer open. Check Alerts for its history.</p>}
    {!issues.length&&current&&s.stats.health===0&&<p className="ok">No health issues reported.</p>}
    {current&&s.stats.health!==issues.length&&<p role="status">Counts and details differ. Refresh to check the latest observations.</p>}
    {!!issues.length&&<>
      <p className="muted">Acknowledge clears attention for everyone. Dismiss hides the warning for you. An issue can count in both groups.
        Notifications continue unless paused in Alerts.</p>
      <ul>{issues.map(r=><HealthRow key={r.occurrence} r={r} s={s} d={d} target={matches(r)} reload={reload}/>)}</ul>
    </>}
  </section>;
}
