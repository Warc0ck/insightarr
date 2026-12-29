import {useAccess} from "./Access";
import {ViewState} from "./ViewState";
import {useContext} from "react";
import {useLayoutEffect, useRef, useState} from "react";
import {Plus} from "lucide-react";
import {api} from "./api";
import {zone} from "./format";
import {instanceName, localTime, ServiceSelection} from "./NotificationRules";
import {DataTable, displayValue} from "./Tables";
import {interval, PeriodChoice, RangeDetails, useHistory, useRange} from "./HistoryRange";

type Row=Record<string,any>;
type Entry={id:number;revision:number;title:string;note:string;start:number;end:number|null;services:number[];window:number|null};
type Wording=Pick<Entry,"title"|"note">;

function localDate(seconds:number) {
  const parts=new Intl.DateTimeFormat("en-GB",{timeZone:zone,year:"numeric",month:"2-digit",day:"2-digit",
    hour:"2-digit",minute:"2-digit",hourCycle:"h23"}).formatToParts(seconds*1000);
  const fields=Object.fromEntries(parts.map(({type,value})=>[type,value]));
  return fields.year+"-"+fields.month+"-"+fields.day+"T"+fields.hour+":"+fields.minute;
}

export function AnnotationFields({value,change}:{value:Wording;change:(v:Wording)=>void}) {
  return <div className="annotation-fields">
    <label>Annotation title<input maxLength={120} required value={value.title} spellCheck={false} autoCorrect="off"
      onChange={event=>change({...value,title:event.target.value})}/></label>
    <label>Annotation note<textarea rows={3} maxLength={1000} value={value.note} spellCheck={false} autoCorrect="off"
      placeholder="Optional" onChange={event=>change({...value,note:event.target.value})}/></label>
    <p>Signed-in users can read the encrypted title and note across devices. Keep secrets and media names out.
      External reports can include only times and counts within the destination’s scope.</p>
  </div>;
}

function Editor({source,services,now,close,saved}:{source?:Entry;services:Row[];now:number;close:()=>void;saved:()=>void}) {
  const box=useRef<HTMLDialogElement>(null);
  const [original]=useState(()=>({
    start:localDate(source?.start??now),end:source?.end?localDate(source.end):"",
    title:source?.title??"",note:source?.note??"",services:source?.services??[]
  }));
  const [edit,update]=useState(original);
  const [busy,setBusy]=useState(false);
  const [error,warn]=useState("");
  useLayoutEffect(()=>{
    const dialog=box.current!;
    dialog.showModal();
    return ()=>dialog.close();
  },[]);
  const dirty=JSON.stringify(original)!==JSON.stringify(edit);
  const unchangedTimes=source&&edit.start===original.start&&edit.end===original.end;
  const invalid=!edit.start?"Enter a start time.":!unchangedTimes&&edit.end&&edit.start>=edit.end?"End must be after Start.":
    edit.services.some(id=>!source?.services.includes(id)&&!services.some(service=>service.id===id))?"Clear removed services before saving.":"";
  async function save(){
    if(!dirty||invalid||!edit.title.trim()||busy)return;
    warn("");setBusy(true);
    try {
      await api("annotations",{
        ...(source&&{id:source.id,revision:source.revision}),...edit,title:edit.title.trim(),note:edit.note.trim(),
        // Keep seconds and repeated-hour offsets if only the text or scope changed.
        start:source&&edit.start===original.start?source.start:edit.start,
        end:source&&edit.end===original.end?source.end:edit.end||null
      });
      saved();
    } catch(e:any) {warn(e.message)}
    finally {setBusy(false)}
  }
  return <dialog ref={box} className="customize-box annotation-editor" aria-labelledby="annotation-heading"
    onCancel={event=>{event.preventDefault();if(!busy)close()}}>
    <h2 id="annotation-heading">{source?"Edit annotation":"Add annotation"}</h2>
    <form autoComplete="off" onSubmit={event=>{event.preventDefault();save()}}>
      <fieldset disabled={busy}>
        <AnnotationFields value={edit} change={fields=>update({...edit,...fields})}/>
        <div className="notify-fields">
          <label>Start<input required type="datetime-local" value={edit.start}
            onChange={event=>update({...edit,start:event.target.value})}/></label>
          <label>End (optional)<input type="datetime-local" value={edit.end}
            onChange={event=>update({...edit,end:event.target.value})}/></label>
        </div>
        <p>{zone} · Leave the end empty for a single point.</p>
        <ServiceSelection services={services} selected={edit.services} change={ids=>update({...edit,services:ids})}/>
        {!edit.services.length&&<p>System-wide annotation. Only unrestricted destinations can report its time.</p>}
        {source?.window!=null&&<p>Linked to maintenance window #{source.window}. Its schedule stays unchanged.</p>}
        <p>Save keeps this annotation until deleted. Measurements, notification rules and RSS decisions stay unchanged.</p>
        {invalid&&<p className="warn">{invalid}</p>}
        {error&&<p role="alert" className="warning"><span>{error}</span></p>}
        <div className="custom-actions save-layout">
          <button type="submit" className="primary" disabled={!dirty||!!invalid||!edit.title.trim()}>Save</button>
          <button type="button" onClick={close}>{dirty?"Cancel":"Close"}</button>
        </div>
      </fieldset>
    </form>
  </dialog>;
}

function Scope({entry,services}:{entry:Entry;services:Row[]}) {
  return <small>
    {entry.services.length?entry.services.map(id=>instanceName(services,id)).join(", "):"System-wide"}
    {entry.window!=null&&<> · Maintenance window #{entry.window}</>}
  </small>;
}

// The marker track is aligned to the selected interval. Text remains available
// without hovering, even for coincident markers or very short intervals.
export function AnnotationTrack({start,end,services,selected=[],label="Annotations"}:{
  start:number;end:number;services:Row[];selected?:number[];label?:string;
}) {
  const {admin}=useAccess();
  const from=Math.max(1,Math.floor(start)), to=Math.max(from+1,Math.ceil(end));
  const result=useHistory<{rows:Entry[]}>(admin?"annotations?"+interval({start:from,end:to})+
    (selected.length===1?"&service="+selected[0]:""):undefined);
  if(!result)return null;
  if(result.error)return <p className="warn" role="status">Annotations unavailable. Try Refresh.</p>;
  const rows=result.data!.rows.filter(row=>!selected.length||!row.services.length||row.services.some(id=>selected.includes(id)));
  if(!rows.length)return null;
  const position=(at:number)=>Math.min(100,Math.max(0,100*(at-from)/(to-from)));
  return <details className="annotation-track">
    <summary>{label} · {rows.length}
      <span className="annotation-axis" aria-hidden="true">
        {rows.map(row=><span key={row.id} style={{left:"min("+position(row.start)+"%, calc(100% - 3px))",
          width:"max(3px,"+(position(row.end??row.start)-position(row.start))+"%)"}}/>)}
      </span>
    </summary>
    {rows.map(row=><div key={row.id}>
      <strong dir="auto">{row.title}</strong>
      <time>{localTime(row.start)}{row.end&&" – "+localTime(row.end)}</time>
      <Scope entry={row} services={services}/>
      {row.note&&<p dir="auto">{row.note}</p>}
    </div>)}
  </details>;
}

export function MaintenanceAnnotation({id}:{id:number}) {
  const [open,show]=useState(false);
  const result=useHistory<{rows:Entry[]}>(open?"annotations?window="+id:undefined);
  const entries=result?.data?.rows.filter(entry=>entry.window===id);
  return <details onToggle={event=>show(event.currentTarget.open)} className="window-annotations">
    <summary>Linked annotations</summary>
    {open&&(result?.error?<p role="alert">Annotations unavailable.</p>:!entries?"Loading…":!entries.length?"No linked annotations.":
      entries.map(row=><div key={row.id}><strong dir="auto">{row.title}</strong>
        <time>{localTime(row.start)}{row.end&&" – "+localTime(row.end)}</time>
        {row.note&&<p dir="auto">{row.note}</p>}
      </div>))}
  </details>;
}

export function Annotations({d}:{d:Row}) {
  const {locked,options}=useContext(ViewState);
  const [every,toggle]=useState(!options.period);
  const all=every&&!locked;
  const range=useRange("24h",false,undefined,!all);
  const [version,refresh]=useState(0);
  const [message,setMessage]=useState("");
  const [error,warn]=useState("");
  const [busy,setBusy]=useState(false);
  const [edit,open]=useState<Entry|"new">();
  const [detail,expand]=useState<number>();
  const result=useHistory<{rows:Entry[]}>(all?"annotations":range.span?"annotations?"+interval(range.span):undefined,version);
  const rows=result?.data?.rows??[];
  const index=rows.findIndex(entry=>entry.id===detail);
  const picked=rows[index];
  function begin(entry:Entry|"new"){warn("");setMessage("");open(entry)}
  function changed(text:string){
    open(undefined);setMessage(text);warn("");expand(undefined);toggle(true);refresh(n=>n+1);
  }
  async function remove(entry:Entry){
    if(busy||!confirm("Delete this annotation on all devices? Measurements and maintenance windows will stay unchanged."))return;
    setBusy(true);setMessage("");warn("");
    try {
      await api("annotations/"+entry.id+"?revision="+entry.revision,undefined,"DELETE");
      changed("Annotation deleted.");
    } catch(e:any) {warn(e.message);refresh(n=>n+1)}
    finally {setBusy(false)}
  }
  return <section className="annotations">
    <div className="split">
      <h2>Annotations</h2>
      <button className="primary" aria-haspopup="dialog" onClick={()=>begin("new")}><Plus/> Add annotation</button>
    </div>
    <div className="stat-controls">
      <label>Show<select disabled={!!locked} value={all?"all":"period"} onChange={event=>toggle(event.target.value==="all")}>
        <option value="all">All dates</option><option value="period">Selected period</option>
      </select></label>
      {!all&&<PeriodChoice range={range}/>}
    </div>
    {all?<p>Includes future maintenance. Annotations remain until you delete them. Times use {zone}. Use Refresh to see changes from other devices.</p>:<RangeDetails range={range}/>}
    {message&&<p className="ok" role="status">{message}</p>}
    {error&&<p className="warning" role="alert">{error}</p>}
    {result?.error?<p className="warning" role="alert">{result.error}</p>:result?.data?
      <DataTable name="Annotations" heads={["Start","End","Title","Services","Maintenance"]} rowKeys={rows.map(r=>String(r.id))}
        rows={rows.map(row=>[displayValue(row.start,localTime(row.start)),displayValue(row.end,row.end?localTime(row.end):"Point"),
          row.title,row.services.length?row.services.map(id=>instanceName(d.services,id)).join(", "):"System-wide",row.window])}
        cells={{Title:(i,title)=><button className="link" aria-expanded={rows[i].id===detail}
          onClick={()=>expand(detail===rows[i].id?undefined:rows[i].id)} dir="auto">{title}</button>}}
        detail={picked?{index,content:<div className="annotation-detail">
          <Scope entry={picked} services={d.services}/>
          <p dir="auto">{picked.note||"No note."}</p>
          <div className="custom-actions">
            <button disabled={busy} aria-haspopup="dialog" onClick={()=>begin(picked)}>Edit</button>
            <button disabled={busy} onClick={()=>remove(picked)}>Delete</button>
          </div>
        </div>}:undefined}/>:!range.pending&&<p role="status">Loading annotations…</p>}
    {edit&&<Editor services={d.services} now={d.now} source={edit==="new"?undefined:edit}
      close={()=>{open(undefined);expand(undefined);refresh(n=>n+1)}} saved={()=>changed("Annotation saved.")}/>}
  </section>;
}
