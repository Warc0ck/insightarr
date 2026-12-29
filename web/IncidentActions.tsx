import {useAccess} from "./Access";
import {useEffect, useRef, useState} from "react";
import {AnnotationFields,AnnotationTrack,MaintenanceAnnotation} from "./Annotations";
import {api} from "./api";
import {zone} from "./format";
import {countLabel} from "./Tables";
import {instanceName, localTime, PausePolicy, RulePreview, ServiceSelection} from "./NotificationRules";

type Row=Record<string,any>;
type Note={at:number; text:string};
type Connection={
  count:number; downtime:number; state:string; start:number; end:number; stableSince:number|null;
  transitions:{opened:number; closed:number|null}[]; truncated?:boolean; unknown?:number;
};
type Window={
  id:number; annotation?:number|null; services:number[]; start:string; end:string; days:number[]; active:boolean;
  nextStart:number|null; nextEnd:number|null;
};
const weekdays=["Mon","Tue","Wed","Thu","Fri","Sat","Sun"];

function duration(seconds:number) {
  const values=Math.max(0,Math.floor(seconds));
  const hours=Math.floor(values/3600), minutes=Math.floor((values%3600)/60);
  return [hours&&hours+" h",minutes&&minutes+" min",values%60+" s"].filter(Boolean).join(" ");
}

// Read the calendar in the application zone. Adding 24 hours to the current
// instant can land on the wrong day across a summer time transition.
function nextMorning(now:number) {
  const parts=new Intl.DateTimeFormat("en-GB",{
    timeZone:zone,year:"numeric",month:"numeric",day:"numeric",hour:"numeric",hourCycle:"h23"
  }).formatToParts(new Date(now*1000));
  const value=(key:string)=>Number(parts.find(part=>part.type===key)?.value);
  const date=new Date(Date.UTC(value("year"),value("month")-1,value("day")+Number(value("hour")>=8)));
  return date.toLocaleDateString("en-GB",{timeZone:"UTC",day:"2-digit",month:"short",year:"numeric"})+" 08:00 "+zone;
}

export function IncidentSummary({incident,now}:{incident:Row; now:number}) {
  const link:Connection|undefined=incident.instability;
  return <>
    {link&&<small className="operator-status">{link.state} · {countLabel(link.count,"interruption")} · {duration(link.downtime)} down</small>}
    {incident.acknowledged!=null&&<small className="operator-status">Acknowledged · {localTime(incident.acknowledged)}</small>}
    {incident.closed==null&&incident.snoozedUntil>now&&
      <small className="operator-status">Snoozed until {localTime(incident.snoozedUntil)}</small>}
    {!!incident.noteCount&&<small className="operator-status">{countLabel(incident.noteCount,"note")}</small>}
  </>;
}

function Instability({link}:{link:Connection}) {
  return <section className="instability">
    <dl>
      <div><dt>Interruptions</dt><dd>{link.count}</dd></div>
      <div><dt>Total downtime</dt><dd>{duration(link.downtime)}</dd></div>
      <div><dt>Current state</dt><dd>{link.state}</dd></div>
      <div><dt>Observation window</dt><dd>{localTime(link.start)} – {localTime(link.end)}</dd></div>
    </dl>
    {link.stableSince!=null&&<p>Connected since {localTime(link.stableSince)}.</p>}
    {link.state==="Stabilizing"&&<p>Recovery requires 10 minutes of stable observations.
      {link.stableSince!=null&&<> Earliest recovery · {localTime(link.stableSince+600)}.</>}</p>}
    {!!link.unknown&&<p className="warn">{duration(link.unknown)} without observations excluded from downtime.</p>}
    <details>
      <summary>Connection history</summary>
      {link.truncated&&<p>Showing the latest {link.transitions.length} interruptions.</p>}
      <ol>{link.transitions.map(({opened,closed},i)=><li key={i}>
        Disconnected {localTime(opened)} · {closed==null?"No observed recovery":"Reconnected "+localTime(closed)}
      </li>)}</ol>
    </details>
  </section>;
}

function Notes({id,count,occurrence}:{id:number; count:number; occurrence:string}) {
  const [data,setData]=useState<Note[]>();
  const [failed,setFailed]=useState(false);
  const [attempt,retry]=useState(0);
  useEffect(()=>{
    if(!count)return;
    const controller=new AbortController();
    setFailed(false);
    api("incidents/"+id+"/notes?occurrence="+encodeURIComponent(occurrence),undefined,"GET",controller.signal).then(result=>{
      if(!controller.signal.aborted)setData(result.notes);
    }).catch(()=>{if(!controller.signal.aborted)setFailed(true)});
    return ()=>controller.abort();
  },[id,occurrence,count,attempt]);
  if(!count)return null;
  return <section className="operator-notes" aria-label="Private notes">
    <h3>Private notes</h3>
    {failed?<p className="warn" role="alert">Could not load notes. <button onClick={()=>retry(attempt+1)}>Retry</button></p>:
      !data?<p role="status">Loading notes…</p>:
        data.map(({at,text},i)=><div key={i}><small>{localTime(at)}</small><p dir="auto">{text}</p></div>)}
  </section>;
}

export function MaintenanceWindows({d,service,reload}:{
  d:Row; service?:number; reload:()=>Promise<void>
}) {
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const windows:Window[]=(d.maintenance??[]).filter((w:Window)=>service==null||w.services.includes(service));
  if(!windows.length&&!error)return null;
  async function remove(w:Window){
    if(busy||!confirm("Remove this maintenance window for all selected services? Notifications may resume immediately."))return;
    setError("");setBusy(true);
    try {
      await api("maintenance/"+w.id,undefined,"DELETE");
      await reload();
    } catch(e:any) {setError(e.message)}
    finally {setBusy(false)}
  }
  return <section className="notify-windows" aria-label="Maintenance windows">
    <h3>Maintenance windows</h3>
    {windows.map(w=><div key={w.id} className="window-row">
      <div>
        <strong>{w.services.map(id=>instanceName(d.services,id)).join(", ")}</strong>
        <div>{w.days.length?w.days.map(day=>weekdays[day]).join(", "):"Once"} · {w.start.replace("T"," ")} – {w.end.replace("T"," ")} {zone}</div>
        {w.active&&w.nextEnd?<div className="warn">Active until {localTime(w.nextEnd)}</div>:
          w.nextStart&&w.nextEnd?<div className="muted">Next · {localTime(w.nextStart)} – {localTime(w.nextEnd)}</div>:
          <div className="muted">No upcoming window</div>}
        {w.annotation!=null&&<MaintenanceAnnotation id={w.id}/>}
      </div>
      <button disabled={busy} onClick={()=>remove(w)}>Remove window</button>
    </div>)}
    {error&&<p role="alert" className="warning">{error}</p>}
  </section>;
}

type Editor="note"|"snooze"|"maintenance";
type Change=
  | {action:"acknowledge"|"unacknowledge"|"resume";revision:string}
  | {action:"note";revision:string;text:string}
  | {action:"snooze";revision:string;duration:string;until?:string}
  | {action:"maintenance";services:number[];start:string;end:string;days:number[];annotation?:{title:string;note:string}};

function EditorForm({action,incident,d,busy,submit,close}:{
  action:Editor; incident:Row; d:Row; busy:boolean; submit:(change:Change)=>void; close:()=>void
}) {
  const [revision]=useState(incident.revision);
  const [text,setText]=useState("");
  const [period,choose]=useState("");
  const [until,setUntil]=useState("");
  const seconds:Record<string,number>={"15m":900,"1h":3600,"4h":14400};
  const [services,select]=useState<number[]>([incident.service]);
  const [days,check]=useState<number[]>([]);
  const [weekly,repeat]=useState(false);
  const [annotate,toggle]=useState(false);
  const [annotation,write]=useState({title:"",note:""});
  const [start,setStart]=useState("");
  const [end,setEnd]=useState("");
  const stale=action!=="maintenance"&&incident.revision!==revision;
  const missing=services.some(id=>!d.services.some((s:Row)=>s.id===id));
  const range=start&&end&&(weekly?end!==start:end>start);
  const ready=action==="maintenance"?range&&(!weekly||days.length>0)&&services.length>0&&!missing&&(!annotate||annotation.title.trim()):
    action==="snooze"?period&&(period!=="custom"||until)&&incident.closed==null:!!text.trim();
  const dirty=action==="maintenance"?!!(annotate||weekly||start||end||services.length!==1||services[0]!==incident.service):
    action==="snooze"?!!period:!!text;
  return <form autoComplete="off" onSubmit={e=>{
    e.preventDefault();
    if(stale||busy||!ready||!dirty)return;
    if(action==="maintenance")submit({action,services,start,end,days:weekly?days:[],annotation:annotate?annotation:undefined});
    else if(action==="snooze")submit({action,revision,duration:period,until:period==="custom"?until:undefined});
    else submit({action,revision,text:text.trim()});
  }}>
    <fieldset disabled={busy}>
      {action==="note"&&<>
        <label>Private note<textarea required autoFocus spellCheck={false} autoCorrect="off" rows={3} maxLength={1000}
          value={text} onChange={e=>setText(e.target.value)}/></label>
        <p>Save adds an encrypted note to this occurrence and future protected backups.
          Notes never appear in notifications. Keep credentials, paths and media titles out of notes.</p>
      </>}
      {action==="snooze"&&<>
        <div className="notify-fields">
          <label>Snooze for<select autoFocus required value={period} onChange={e=>choose(e.target.value)}>
            <option value="">Choose a duration</option>
            <option value="15m">15 minutes</option>
            <option value="1h">1 hour</option>
            <option value="4h">4 hours</option>
            <option value="morning">Until the next 08:00</option>
            <option value="custom">Custom end time</option>
          </select></label>
          {period==="custom"&&<label>Snooze until<input type="datetime-local" value={until} required
            onChange={e=>setUntil(e.target.value)}/></label>}
        </div>
        <p>Save pauses notifications for this occurrence on all destinations. Times use {zone}.</p>
        {!!seconds[period]&&<p>Estimated end · {localTime(d.now+seconds[period])}. The pause starts when you save.</p>}
        {period==="morning"&&<p>Next morning · {nextMorning(d.now)}</p>}
        <p><PausePolicy/></p>
      </>}
      {action==="maintenance"&&<>
        <ServiceSelection services={d.services} selected={services} change={select}/>
        <div className="notify-fields">
          <label>Repeat<select autoFocus value={weekly?"weekly":"once"} onChange={e=>{
            repeat(e.target.value==="weekly");setStart("");setEnd("");check([]);
          }}>
            <option value="once">Once</option>
            <option value="weekly">Weekly</option>
          </select></label>
          <label>Start<input required type={weekly?"time":"datetime-local"} value={start}
            onChange={e=>setStart(e.target.value)}/></label>
          <label>End<input required type={weekly?"time":"datetime-local"} value={end}
            onChange={e=>setEnd(e.target.value)}/></label>
        </div>
        {weekly&&<fieldset className="notify-checks">
          <legend>Start days</legend>
          {weekdays.map((day,i)=><label className="check" key={day}>
            <input type="checkbox" checked={days.includes(i)}
              onChange={e=>check(e.target.checked?[...days,i].sort():days.filter(n=>n!==i))}/>{day}
          </label>)}
        </fieldset>}
        {weekly&&<p>Choose at least one start day. An earlier end time means the following day.</p>}
        {start&&end&&!range&&<p className="warn">{weekly?"Choose different times.":"End must be after Start."}</p>}
        {(!services.length||missing)&&<p className="warn">Select at least one existing service. Clear removed services.</p>}
        <label className="check"><input type="checkbox" checked={annotate} onChange={event=>toggle(event.target.checked)}/>Add annotation</label>
        {annotate&&<>
          {weekly&&<p>The annotation marks the first occurrence of this weekly window.</p>}
          <AnnotationFields value={annotation} change={write}/>
        </>}
        <p>Times use {zone}. Save pauses alerts and recoveries for every issue on the selected services.
          Collection, RSS plans and rehearsal checks continue unchanged.</p>
        <p><PausePolicy/></p>
      </>}
      {stale&&<p role="alert" className="warning">This incident changed while you were editing.
        Review the latest status, then close and reopen the form.</p>}
      <div className="dest-actions">
        <button type="submit" className="primary" disabled={!dirty||!ready||stale}>Save</button>
        <button type="button" onClick={close}>{dirty?"Cancel":"Close"}</button>
      </div>
    </fieldset>
  </form>;
}

export function IncidentDetails({incident,d,reload}:{incident:Row; d:Row; reload:()=>Promise<void>}) {
  const {admin,can}=useAccess();
  const [editor,setEditor]=useState<Editor>();
  const returnTo=useRef<Editor|undefined>(undefined);
  const actions=useRef<HTMLDivElement>(null);
  const [busy,setBusy]=useState(false);
  const [message,setMessage]=useState("");
  const [error,setError]=useState("");
  useEffect(()=>{
    if(editor){returnTo.current=editor;return}
    if(!busy&&returnTo.current){
      actions.current?.querySelector<HTMLButtonElement>("[data-editor="+returnTo.current+"]")?.focus();
      returnTo.current=undefined;
    }
  },[editor,busy]);
  useEffect(()=>{
    if(!message)return;
    const timer=setTimeout(()=>setMessage(""),6000);
    return ()=>clearTimeout(timer);
  },[message]);
  const {id,service,revision}=incident;
  const open=incident.closed==null;
  const acknowledged=incident.acknowledged!=null;
  const paused=open&&incident.snoozedUntil>d.now;
  const path="incidents/"+id+"/";
  function edit(next?:Editor){
    setError("");setMessage("");setEditor(next);
  }
  async function submit(change:Change) {
    if(busy)return;
    setError("");setMessage("");setBusy(true);
    try {
      if(change.action==="maintenance"){
        const {action,...window}=change;
        await api(path+action,{...window,occurrence:incident.occurrence});
        setMessage("Maintenance window created. Review all windows in Settings → Notifications.");
      } else {
        const response=await api(path+"manage",change);
        const status={note:"Note added",acknowledge:"Acknowledged",unacknowledge:"Acknowledgement removed",
          snooze:response.until?"Snoozed until "+localTime(response.until):"Notifications paused",
          resume:"Snooze ended"};
        setMessage(status[change.action]);
      }
      setEditor(undefined);
      await reload();
    } catch(e:any) {setError(e.message)}
    finally {setBusy(false)}
  }
  return <section className="operator-detail" aria-label="Manage incident">
    <h3>{incident.name} · Incident #{id}</h3>
    {incident.instability&&<Instability link={incident.instability}/>}
    {open&&!editor&&<p>Acknowledge clears attention for everyone. Notifications continue unless paused.
      {admin&&" Snooze applies to this occurrence across all destinations."}</p>}
    {!editor&&<div className="dest-actions" ref={actions}>
      {open&&can("acknowledge")&&<button disabled={busy} onClick={()=>submit({action:acknowledged?"unacknowledge":"acknowledge",revision})}>
        {acknowledged?"Undo acknowledgement":"Acknowledge"}
      </button>}
      {admin&&<>
      <button data-editor="note" disabled={busy} onClick={()=>edit("note")}>Add note</button>
      {open&&<button data-editor="snooze" disabled={busy} onClick={()=>edit("snooze")}>Snooze</button>}
      {paused&&<button disabled={busy} onClick={()=>submit({action:"resume",revision})}>Resume notifications</button>}
      <button data-editor="maintenance" disabled={busy} onClick={()=>edit("maintenance")}>Create maintenance window</button>
      </>}
    </div>}
    {editor&&<EditorForm action={editor} incident={incident} d={d} busy={busy} submit={submit} close={()=>edit()}/>}
    {error&&<p role="alert" className="warning">{error}</p>}
    <div role="status">{busy?"Saving…":message}</div>
    <AnnotationTrack start={incident.opened} end={(incident.closed??d.now)+1} services={d.services} selected={[service]}/>
    {admin&&<>
    <Notes id={id} count={incident.noteCount} occurrence={incident.occurrence}/>
    <MaintenanceWindows d={d} service={service} reload={reload}/>
    <RulePreview d={d} incident={incident}/>
    </>}
  </section>;
}
