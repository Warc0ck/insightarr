import {useEffect, useState} from "react";
import {api} from "./api";

type Slot={service:number;name:string;due:number;excluded:boolean};
type Projection={
  mode:string;tz:string;planTz?:string;warnings?:string[];upcoming:Slot[];
  rows:{service:number;name:string;minutes:number[];fallback:number;next:number|null;skipped:number[]}[];
};

export function ScheduleWarnings({warnings,tz,planTz}:{warnings?:string[];tz?:string;planTz?:string}){
  const mismatch=tz&&planTz&&tz!==planTz;
  if(!mismatch&&!warnings?.length)return null;
  return <div className="warning" role="alert">
    {mismatch&&<p>Saved time zone · {planTz}. Current time zone · {tz}.</p>}
    {warnings?.map((message,i)=><p key={i}>{message}</p>)}
  </div>;
}

export function DraftPreview({request,minute}:{request:string;minute:number}) {
  const [result,setResult]=useState<Projection>();
  const [error,setError]=useState("");
  useEffect(()=>{
    // The parent keys this component by the complete request. Old results disappear on edit.
    const controller=new AbortController();
    const load=async()=>{
      try{
        const data=await api("rss/preview",JSON.parse(request),"POST",controller.signal);
        if(!controller.signal.aborted){setResult(data);setError("")}
      }catch(e:any){
        if(!controller.signal.aborted){setResult(undefined);setError(e.message)}
      }
    };
    const timer=setTimeout(load,350);
    return ()=>{clearTimeout(timer);controller.abort()};
  },[request,minute]);
  const format=new Intl.DateTimeFormat("en-GB",{timeZone:result?.tz,month:"short",day:"numeric",
    hour:"2-digit",minute:"2-digit",timeZoneName:"shortOffset"});
  const at=(stamp:number)=>format.format(stamp*1000);
  return <section className="rss-preview draft-preview" aria-label="Unsaved schedule">
    <h3>Unsaved schedule</h3>
    <div aria-live="polite">
      {error?<p className="warning">Preview unavailable. {error}</p>:!result?<p>Calculating…</p>:<>
        <p>{result.mode==="Off"?"Off · Example times only. No runs will be scheduled.":
          result.mode==="Managed"?"Managed · Estimate only. Test Schedule still checks live timers.":
          "Dry Run · Simulated starts only."} {result.tz}</p>
        <ScheduleWarnings {...result}/>
        {!result.rows.length&&<p>No services selected.</p>}
        {result.rows.map(row=><div className="draft-service" key={row.service}>
          <strong>{row.name}</strong> · {row.minutes.map(m=>String(m).padStart(2,"0")).join(", ")} min past the hour
          <div>{row.fallback-15} min gap → {row.fallback} min proposed backup</div>
          <div>Next allowed · {row.next?at(row.next):"None in the next 24 hours"}</div>
          {row.skipped.length?<details>
            <summary>Skipped in the next 24 hours · {row.skipped.length}</summary>
            <ul>{row.skipped.map(t=><li key={t}>{at(t)}</li>)}</ul>
          </details>:<small>Skipped in the next 24 hours · 0</small>}
        </div>)}
        {result.upcoming.map(slot=><div key={slot.due} className="rss-slot">
          <time>{at(slot.due)}</time><strong>{slot.name}</strong>
          <span className={slot.excluded?"warning":""}>{slot.excluded?"Blackout":"Allowed"}</span>
        </div>)}
      </>}
    </div>
  </section>;
}
