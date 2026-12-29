import {useEffect,useState} from "react";
import {api} from "./api";
import {DataTable,dateCell,durationCell} from "./Tables";

type Instance = {name:string; service:number; plan:string};
type Summary = Instance & {expected:number; completed:number; missed:number; unconfirmed:number;
  skipped:number; blackout:number; fallback:number; adherence:number|null; incomplete:boolean; lastCompleted:number|null};
type Decision = Instance & {due:number; decision:string; reason:string};
type Signal = Decision & {signal:string; lastCompleted:number|null};
type Execution = Decision & {state:string; origin:string; dispatchDelay:number|null; startDelay:number|null; duration:number|null};
type Health = {rows:Summary[]; signals:Signal[]; executions:Execution[]; limited:boolean};

export function SchedulerHealth({stamp}:{stamp:number}) {
  const [hours,setHours]=useState(24);
  const [data,show]=useState<Health>();
  const [error,fail]=useState(false);
  useEffect(()=>{
    let live=true;
    api("rss/health?hours="+hours).then(d=>{if(live){show(d);fail(false)}})
      .catch(()=>{if(live)fail(true)});
    return ()=>{live=false};
  },[hours,stamp]);
  return <section aria-label="Scheduler Health">
    <div className="split">
      <h3>Scheduler Health</h3>
      <label>Period <select value={hours} onChange={e=>{show(undefined);setHours(+e.target.value)}}>
        <option value="1">Last hour</option><option value="24">Last 24 hours</option><option value="168">Last 7 days</option>
      </select></label>
    </div>
    {error?<p role="alert" className="warning">Scheduler evidence unavailable. Try Refresh.</p>:
      !data?<p role="status">Loading scheduler evidence…</p>:
      !data.rows.length?<p>No Managed schedule in this period.</p>:<>
        <p>Adherence counts confirmed completions out of due starts outside blackouts. Missed includes skipped and failed starts.
          A native run never replaces a missed start.</p>
        <DataTable name="Scheduler Health" heads={["Instance","Adherence","Due","Completed","Missed","Unconfirmed",
          "Skipped","Blackout","Native fallback","Coverage","Last completed","Revision"]}
          rows={data.rows.map(r=>[r.name,r.adherence==null?"—":{raw:r.adherence,text:r.adherence+"%"},r.expected,
            r.completed,r.missed,r.unconfirmed,r.skipped,r.blackout,r.fallback,r.incomplete?"Incomplete":"Complete",
            dateCell(r.lastCompleted),r.plan])}/>
        {data.limited&&<p className="warning">Showing up to 200 recent signals and 200 executions. Totals cover the selected period.</p>}
        <details className="timer-checks" open={data.signals.length>0}>
          <summary>Scheduler signals · {data.signals.length}</summary>
          <DataTable name="Scheduler signals" heads={["Due or observed","Instance","Signal","Decision","Reason","Last completed","Revision"]}
            rows={data.signals.map(r=>[dateCell(r.due),r.name,r.signal,r.decision,r.reason,dateCell(r.lastCompleted),r.plan])}/>
        </details>
        <details className="timer-checks">
          <summary>Execution evidence · {data.executions.length}</summary>
          <p>Dispatch delay starts at the due time. Start delay begins at dispatch. Duration covers the observed run only.</p>
          <DataTable name="Execution evidence" heads={["Due or observed","Instance","Decision","State","Origin","Dispatch delay","Start delay","Duration","Reason","Revision"]}
            rows={data.executions.map(r=>[dateCell(r.due),r.name,r.decision,r.state,r.origin,durationCell(r.dispatchDelay),
              durationCell(r.startDelay),durationCell(r.duration),r.reason,r.plan])}/>
        </details>
      </>}
  </section>;
}
