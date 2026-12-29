import {useContext, useState} from "react";
import {ChevronDown, Play} from "lucide-react";
import {api} from "./api";
import {PeriodChoice, RangeDetails, useRange} from "./HistoryRange";
import {DataTable, displayValue, durationCell, Table} from "./Tables";
import {instanceName, localTime} from "./NotificationRules";
import {BackupWindows, validWindows} from "./Trickplay";
import {AnnotationTrack} from "./Annotations";

type Row=Record<string,any>;
type Rule={service:number;name:string;selected:boolean;minutes:string};
type Counts={starts:number|null;modeled:number|null;overlaps:number|null;overlapMinutes:number|null;
  backupConflicts:number|null;backupMinutes:number|null;trickplayOverlaps:number|null;trickplayMinutes:number|null};
type Result={start:number;end:number;tz:string;mode:string;actual:Counts;recorded:Counts;proposed:Counts;
  samples:{service:number;name:string;task:string;count:number;seconds:number|null;minutes:number;total:number}[];
  uncertain:{service:number|null;start:number;end:number;reason:string}[];more:number;assumptions:string[];
  revisions:{start:number;end:number;mode:string;tz:string}[]};

function Results({result,services}:{result:Result;services:Row[]}) {
  const count=(label:string,r:Counts)=>[label,r.starts,r.modeled,r.overlaps,r.overlapMinutes,
    r.backupConflicts,r.backupMinutes,r.trickplayOverlaps,r.trickplayMinutes].map(n=>n??"—");
  const date=(t:number)=>displayValue(t,localTime(t));
  return <section aria-label="Replay results">
    <h3>Replay results · {result.mode}</h3>
    <p>Observed starts and simulated eligible starts are shown separately. A dash means unavailable.
      Planned backup windows do not confirm a backup ran.</p>
    <Table heads={["Source","RSS starts","With duration","RSS overlaps","RSS min","Backup conflicts","Backup min",
      "Trickplay overlaps","Trickplay min"]} rows={[
      count("Measured · Actual",result.actual),count("Simulated · Recorded plan",result.recorded),
      count("Simulated · Proposal",result.proposed)]}/>
    <AnnotationTrack start={result.start} end={result.end} services={services}/>
    <h3>Duration samples and coverage</h3>
    <DataTable name="Duration samples" heads={["Service","Task","Samples","Duration","Covered minutes","Full minutes"]}
      rows={result.samples.map(r=>[r.name,r.task,r.count,durationCell(r.seconds),r.minutes,r.total])}/>
    <details>
      <summary>Recorded plan periods · {result.revisions.length}</summary>
      <Table heads={["Start","End","Mode","Plan time zone"]} rows={result.revisions.map(r=>[
        localTime(r.start),localTime(r.end),r.mode,r.tz])}/>
    </details>
    <details>
      <summary className={result.uncertain.length?"warn":""}>Uncertain intervals · {result.uncertain.length+result.more}</summary>
      <DataTable name="Uncertain intervals" heads={["Start","End","Service","Reason"]}
        rows={result.uncertain.map(row=>[date(row.start),date(row.end),
          row.service==null?"Plan":instanceName(services,row.service),row.reason])}/>
      {result.more>0&&<p>{result.more} additional intervals. Choose a shorter period to inspect them.</p>}
    </details>
    <details>
      <summary>Assumptions</summary>
      <ul>{result.assumptions.map(text=><li key={text}>{text}</li>)}</ul>
    </details>
  </section>;
}

function Simulator({d,schedule}:{d:Row;schedule:Row}) {
  const [planned]=useContext(BackupWindows);
  // Keep the sample boundaries fixed while editing a local proposal.
  const range=useRange("24h");
  const preset=()=>({version:schedule.version,rows:schedule.rows as Rule[],windows:schedule.windows as string,
    backups:planned,mode:"Typical"});
  const [draft,setDraft]=useState(preset);
  const [busy,working]=useState(false);
  const [warning,warn]=useState("");
  const [response,show]=useState<{key:string;result:Result}>();
  const rules=draft.rows.filter(r=>r.selected).map(({service,minutes})=>({service,minutes}));
  const span=range.span;
  const proposal={rules,mode:draft.mode,windows:draft.windows.trim(),backups:draft.backups.trim()};
  const request={proposal,start:span?.start,end:span?.end};
  const key=JSON.stringify(request);
  const stale=schedule.version!==draft.version;
  const invalid=!rules.length?"Select at least one RSS service.":
    rules.some(r=>!r.minutes.trim())?"Enter minutes for every selected service.":
    !validWindows(draft.windows)||!validWindows(draft.backups)?"Enter daily windows as HH:MM-HH:MM, separated by commas.":"";
  function change(row:Rule,patch:Partial<Rule>){
    setDraft({...draft,rows:draft.rows.map(r=>r===row?{...row,...patch}:r)});
  }
  async function run(){
    if(!span||busy||invalid)return;
    warn("");working(true);show(undefined);
    try {show({key,result:await api("replay",request)})}
    catch(e:any) {warn(e.message)}
    finally {working(false)}
  }
  return <>
    <p>Compare a proposal with the recorded plan using the same observed durations.
      Replay cannot change timers, send RSS commands or advance Dry Run. It cannot predict timeouts.</p>
    <div className="stat-controls"><PeriodChoice range={range}/></div>
    <RangeDetails range={range} retention="31 days of minute coverage · 90 days of measured tasks"/>
    <form onSubmit={event=>{event.preventDefault();run()}}>
      <fieldset disabled={busy}>
        <legend>Proposed hourly start minutes</legend>
        <p>Start from saved settings. Separate minutes with commas. Allow 10 minutes per service and 5 minutes between services.</p>
        {draft.rows.map(row=><div className="rss-rule" key={row.service}>
          <label className="check"><input type="checkbox" checked={row.selected}
            onChange={event=>change(row,{selected:event.target.checked})}/>{row.name}</label>
          <input value={row.minutes} maxLength={60} disabled={!row.selected} aria-label={row.name+" minutes"}
            onChange={event=>change(row,{minutes:event.target.value})}/>
        </div>)}
        <div className="notify-fields">
          <label>Duration model<select value={draft.mode} onChange={event=>setDraft({...draft,mode:event.target.value})}>
            <option>Typical</option><option>Conservative</option>
          </select></label>
          <label>Daily RSS blackouts<input value={draft.windows} maxLength={200} placeholder="01:55-02:15"
            onChange={event=>setDraft({...draft,windows:event.target.value})}/></label>
          <label>Daily backup windows<input value={draft.backups} maxLength={128} placeholder="01:00-03:00"
            onChange={event=>setDraft({...draft,backups:event.target.value})}/></label>
        </div>
        <p>Typical uses the median. Conservative uses the 95th percentile.
          Enter local windows as HH:MM-HH:MM. Separate multiple windows with commas.</p>
        {stale&&<p className="warn">Saved settings changed. Reset proposal to start from the latest schedule.</p>}
        {invalid&&<p className="warn">{invalid}</p>}
        <div className="custom-actions">
          <button type="submit" className="primary" disabled={!span||!!invalid}><Play/> Run replay</button>
          <button type="button" onClick={()=>{setDraft(preset());show(undefined);warn("")}}>Reset proposal</button>
        </div>
      </fieldset>
    </form>
    {warning&&<p className="warning" role="alert">{warning}</p>}
    {busy&&<p role="status">Replaying recorded and proposed plans…</p>}
    {response?.key===key&&<Results result={response.result} services={d.services}/>}
  </>;
}

export function ScheduleReplay({d,schedule}:{d:Row;schedule:Row}) {
  const [open,expand]=useState(false);
  return <section className="panel schedule-replay" aria-label="Schedule Replay">
    <h3><button aria-expanded={open} onClick={()=>expand(!open)}>Schedule Replay <ChevronDown aria-hidden="true"/></button></h3>
    {open&&<Simulator d={d} schedule={schedule}/>}
  </section>;
}
