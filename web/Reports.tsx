import {useContext,useEffect,useRef,useState} from "react";
import {CalendarDays,ChevronDown,Plus} from "lucide-react";
import {api} from "./api";
import {zone} from "./format";
import {instanceName,localTime,ServiceSelection} from "./NotificationRules";
import {elapsed,HistoryView,useHistory} from "./HistoryRange";
import {DataTable,displayValue,Table} from "./Tables";
import {ViewState} from "./ViewState";
import type {Bounds,Selection} from "./navigation";
import "./reports.css";

type Row=Record<string,any>;
type Draft={
  id?:number;revision?:number;name:string;destination:number;destinationRevision?:number;
  enabled:boolean;template:string;sections:string[];services:number[];period:string;
  starts:string;ends:string;comparison:string;excludeMaintenance:boolean;
  frequency:string;days:number[];time:string;format:string;legacy?:boolean;
};
type Slot={next:number;delivery:number;start:number;end:number};
type Schedule=Draft & {blocked?:string|boolean;next:number|null;delivery:number|null;lastStatus:string|null;lastAt:number|null};
type Listing={
  rows:Schedule[];templates:Record<string,string[]>;
  history:{name:string;destination:number;status:string;at:number;start:number;end:number;due?:number}[];
};
type Side=Bounds & {seconds:number;samples:number;excludedSeconds:number;excludedSamples:number;
  coverage:number|null;originalCoverage:number|null;partial:boolean;dst?:boolean;
  status:string;missingSeconds:number;serviceCoverage:{kind:string;service:number;samples:number;coveredSeconds:number;failed:boolean}[]};
type Value=number|null;
type Summary={generatedAt?:number;current:Side;baseline:Side|null;metrics:{id:string;section:string;label:string;
  unit:string;status:string;baselineStatus:string|null;current:Value;baseline:Value;delta:Value;percent:Value}[]};
type Preview={previewToken?:string;zone:string;slots:Slot[];text:string;summary:Summary};
type OpenComparison=(selection:Selection)=>void;
const sections:Record<string,string>={
  health:"Service Health",incidents:"Incidents",rss:"RSS Activity",scheduling:"RSS Scheduling",
  search:"Search Activity",transfers:"Transfers",downloads:"Downloads & Imports",library:"Library Activity",
  performance:"Performance",anomalies:"Anomalies",annotations:"Annotations",coverage:"Collection Coverage"
};
const periods:Record<string,string>={
  "1h":"Last hour","6h":"Last 6 hours","12h":"Last 12 hours","24h":"Last 24 hours",
  yesterday:"Yesterday",night:"Last night · 00:00–08:00",week:"Last 7 full days",
  previousWeek:"Previous week · Mon–Sun","30d":"Last 30 days",custom:"Custom"
};
const comparisons:Record<string,string>={none:"No comparison",previous:"Previous period",lastWeek:"Same period last week"};
const weekdays=["Monday","Tuesday","Wednesday","Thursday","Friday","Saturday","Sunday"];
const choices=(labels:Record<string,string>)=>Object.entries(labels).map(([v,label])=><option key={v} value={v}>{label}</option>);
const dated=(t:number|null)=>displayValue(t,t?localTime(t):"—");
const measured=(n:Value,unit:string,signed=false)=>displayValue(n,n==null?"—":
  (signed&&n>0?"+":"")+n.toLocaleString("en-GB",{maximumSignificantDigits:7})+(unit==="%"?"%":" "+unit));
const periodLabel=(r:Draft)=>r.period==="custom"?r.starts+"–"+r.ends:periods[r.period];
const destination=(d:Row,id:number)=>d.destinations.find((x:Row)=>x.id===id);
const allowed=(dest?:Row):number[]=>dest?.rules?.services??[];
const scope=(draft:Draft,dest?:Row)=>draft.services.length?draft.services:allowed(dest);
const selection=(d:Row,draft:Draft,dest?:Row)=>scope(draft,dest).map(id=>instanceName(d.services,id)).join(", ")||"All services";
const blocked=(dest?:Row)=>!dest||dest.rulesInvalid||dest.rules===null;
function initial(templates:Listing["templates"]):Draft {
  return {name:"",destination:0,enabled:true,template:"Overview",sections:templates.Overview,services:[],
    period:"24h",starts:"00:00",ends:"08:00",comparison:"none",excludeMaintenance:false,
    frequency:"Daily",days:[],time:"08:00",format:"Default"};
}
// Keep server status fields and destination configuration out of the editor and its requests.
function extract({next,delivery,lastStatus,lastAt,...values}:Schedule):Draft{
  const {id,revision,name,destination,destinationRevision,enabled,template,sections,services,period,starts,ends,
    comparison,excludeMaintenance,frequency,days,time,format,legacy}=values;
  return {id,revision,name,destination,destinationRevision,enabled,template,sections,services,period,starts,ends,
    comparison,excludeMaintenance,frequency,days,time,format,legacy};
}

function Coverage({label,side}:{label:string;side:Side}) {
  return <section className="report-coverage">
    <h3>{label}</h3>
    <div>{localTime(side.start)} – {localTime(side.end)}</div>
    <div>{elapsed(side.seconds)}{side.dst&&<span className="warn"> · UTC offset changes</span>}</div>
    <div>Coverage · {measured(side.coverage,"%").text} · {side.samples} samples
      <span className={side.partial?"warn":"ok"}> · {side.status}</span></div>
    {!!side.missingSeconds&&<div>Missing service-minutes · {(side.missingSeconds/60).toLocaleString("en-GB",{maximumFractionDigits:2})}</div>}
    {!!side.serviceCoverage?.length&&<details className="report-measures">
      <summary>View coverage by service</summary>
      {side.serviceCoverage.map(item=><div key={item.service}>{item.kind} #{item.service} · {item.samples} samples · {elapsed(item.coveredSeconds)}
        {item.failed&&<span className="warn"> · Check failures</span>}</div>)}
    </details>}
    <div>Excluded · {elapsed(side.excludedSeconds)} · {side.excludedSamples} samples</div>
    {!!side.excludedSeconds&&<div>Original coverage · {measured(side.originalCoverage,"%").text}</div>}
  </section>;
}

function Result({data,scheduleOnly,view,standalone}:{data:Preview;scheduleOnly:boolean;view?:()=>void;standalone:boolean}) {
  const title=useRef<HTMLHeadingElement>(null);
  useEffect(()=>{title.current?.focus()},[data]);
  const {current,baseline,metrics}=data.summary;
  return <section className="report-result">
    <h3 ref={title} tabIndex={-1}>{scheduleOnly?"Schedule preview":"Report preview"} · {data.zone}</h3>
    {!scheduleOnly&&data.summary.generatedAt&&<p>Generated {localTime(data.summary.generatedAt)}</p>}
    {!standalone&&data.slots.length>0&&<div className="report-slots">
      <Table heads={["Scheduled","Next delivery","Report period"]} rows={data.slots.map(slot=>[
        localTime(slot.next),<>{localTime(slot.delivery)}{slot.delivery>slot.next&&<span className="warn"> · Quiet hours</span>}</>,
        localTime(slot.start)+" – "+localTime(slot.end)])}/>
    </div>}
    {!scheduleOnly&&<>
      {data.text&&<pre className="report-message">{data.text}</pre>}
      <div className="report-pair">
        <Coverage label="Current" side={current}/>
        {baseline&&<Coverage label="Baseline" side={baseline}/>}
      </div>
      {(current.partial||baseline?.partial)&&<p className="warning">Missing observations may affect totals and comparisons.</p>}
      <details className="report-measures" open={!data.text}>
        <summary>View measured values</summary>
        <p>A dash means the reading is unavailable. A zero baseline only shows the absolute change.</p>
        {metrics.some(m=>m.status==="Restricted"||m.baselineStatus==="Restricted")&&
          <p>Restricted measurements include activity outside your access.</p>}
        <DataTable name="Report metrics" heads={["Section","Metric","Current",...(baseline?["Baseline","Change","Relative change"]:[])]}
          rows={metrics.map(m=>[sections[m.section],m.label,m.current==null?m.status:measured(m.current,m.unit),...(baseline?
            [m.baseline==null?m.baselineStatus:measured(m.baseline,m.unit),measured(m.delta,m.unit==="%"?"pp":m.unit,true),measured(m.percent,"%",true)]:[])])}/>
      </details>
      {view&&baseline&&<button type="button" onClick={view}>View in Compare</button>}
    </>}
  </section>;
}

async function fixedReport(draft:Draft,bounds:Bounds,signal:AbortSignal):Promise<Preview>{
  const {start,end,beforeStart,beforeEnd}=bounds;
  const compare=draft.comparison==="previous";
  const params=new URLSearchParams({start:String(start),end:String(end),
    excludeMaintenance:String(draft.excludeMaintenance),includeAnomalies:"true"});
  if(compare){
    params.set("beforeStart",String(beforeStart??(start-(end-start))));
    params.set("beforeEnd",String(beforeEnd??start));
  }
  draft.services.forEach(id=>params.append("service",String(id)));
  draft.sections.forEach(section=>params.append("section",section));
  const summary=await api("reports/"+(compare?"compare":"summary")+"?"+params,undefined,"GET",signal);
  return {zone,slots:[],text:"",summary};
}

type EditorProps={
  d:Row;listing:Listing;source:Draft;close:()=>void;saved:(id:number)=>void;
  view?:OpenComparison;create?:(draft:Draft)=>void;previewOnOpen?:boolean;
};
function Editor({d,listing,source,close,saved,view,create,previewOnOpen}:EditorProps) {
  const interactive=!!create;
  const {locked}=useContext(ViewState);
  const fixed=interactive?locked:undefined;
  const [draft,setDraft]=useState(source);
  const [limited,setLimited]=useState(!!source.services.length);
  const [busy,setBusy]=useState(false);
  const [conflict,setConflict]=useState(false);
  const [notice,setNotice]=useState("");
  const [error,setError]=useState("");
  const [preview,setPreview]=useState<Preview>();
  const [scheduleOnly,setScheduleOnly]=useState(false);
  const request=useRef<AbortController|null>(null);
  const dest=destination(d,draft.destination);
  const existing=listing.rows.find(r=>r.id===draft.id);
  const stale=conflict||!!draft.id&&(!existing||existing.revision!==draft.revision)||
    !!draft.destination&&(!dest||draft.destinationRevision!==dest.revision);
  const dirty=JSON.stringify({...source,name:source.name.trim()})!==JSON.stringify({...draft,name:draft.name.trim()})||
    limited!==!!source.services.length;
  const services=d.services.filter((s:Row)=>!allowed(dest).length||allowed(dest).includes(s.id));
  const invalid=!interactive&&!draft.destination?"Choose a destination first.":
    !interactive&&blocked(dest)?"Check the routing rules for this destination.":
    !interactive&&!draft.name.trim()?"Enter a report name.":
    limited&&!draft.services.length?"Choose at least one service or use the full scope.":
    scope(draft,dest).some(id=>!services.some((s:Row)=>s.id===id))?
      "Removed service or outside the destination scope. Review the selected services.":
    !fixed&&draft.period==="custom"&&(!draft.starts||!draft.ends||draft.starts===draft.ends)?
      "Choose different start and end times.":
    !interactive&&draft.frequency!=="Daily"&&!draft.days.length?"Choose a delivery day.":
    !interactive&&!draft.time?"Enter a delivery time.":"";
  function change(values:Partial<Draft>) {
    // Restore the original order when reverting a collection of checkboxes.
    // Reordering a set must never convert an existing daily subscription.
    const normalize=<T,>(selected:T[]|undefined,original:T[])=>selected&&
      selected.length===original.length&&selected.every(value=>original.includes(value))?original:selected;
    if(values.sections)values.sections=normalize(values.sections,source.sections);
    if(values.services)values.services=normalize(values.services,source.services);
    if(values.days)values.days=normalize(values.days,source.days);
    setDraft({...draft,...values});
    setError("");setNotice("");setPreview(undefined);
  }
  async function run(action:"report"|"schedule"|"test"|"save"){
    if(busy||invalid||stale||action==="save"&&!dirty)return;
    const test=action==="test";
    if(test&&(!preview||scheduleOnly||!confirm("Send a test report to "+dest.name+" now? This shares the previewed summary data"+
      (dest.include_links?" and may share the Insightarr link":"")+". The schedule and this draft will stay unchanged.")))return;
    const controller=new AbortController();
    request.current=controller;
    setBusy(true);setError("");setNotice("");
    try{
      if(action==="report"||action==="schedule"){
        const result=fixed?await fixedReport(draft,fixed,controller.signal):
          await api("report-settings/preview",draft,"POST",controller.signal);
        if(!controller.signal.aborted){setPreview(result);setScheduleOnly(action==="schedule")}
      }else{
        const result=await api("report-settings/"+action,test?{...draft,confirmed:true,previewToken:preview?.previewToken}:draft,"POST",controller.signal);
        if(controller.signal.aborted)return;
        if(test)setNotice("Test accepted by destination. Your draft is unchanged.");
        else saved(result.id);
      }
    }catch(e:any){
      if(!controller.signal.aborted){
        if(e.status===409)setConflict(true);
        setError(e.message);
      }
    }
    finally{if(!controller.signal.aborted)setBusy(false)}
  }
  useEffect(()=>{
    if(previewOnOpen)void run("report");
    return ()=>request.current?.abort();
  },[]);
  const ready=!busy&&!stale&&!invalid;
  const baseline=preview?.summary.baseline,current=preview?.summary.current;
  const compare=view&&current&&baseline&&draft.services.length<=1?()=>view({
    period:"fixed",fixed:{start:current.start,end:current.end,beforeStart:baseline.start,beforeEnd:baseline.end},
    service:draft.services[0],filters:{exclude:draft.excludeMaintenance}}):undefined;
  const schedule=draft.frequency;
  return <form className="panel report-editor" autoComplete="off"
    onSubmit={event=>{event.preventDefault();void run(interactive?"report":"save")}}>
    <h3>{interactive?"Reports":draft.id?"Edit Report":"Add Report"}</h3>
    {interactive&&<p>Generate a summary from stored observations. Nothing is sent or saved.
      Choose Create schedule to review delivery settings.</p>}
    <fieldset disabled={busy}>
      {!interactive&&<>
        <div className="notify-fields">
          <label>Report name<input name="name" autoFocus maxLength={64} required value={draft.name}
            onChange={event=>change({name:event.target.value})}/></label>
          <label>Destination<select name="destination" value={draft.destination} required disabled={!!draft.id}
            onChange={event=>{
              const id=Number(event.target.value);
              change({destination:id,destinationRevision:destination(d,id)?.revision});
            }}>
            <option value="0">Select destination</option>
            {d.destinations.map((x:Row)=><option key={x.id} value={x.id} disabled={!!blocked(x)}>
              {x.name}{!x.enabled?" · Disabled":""}</option>)}
          </select></label>
        </div>
        <small>Use a neutral name. Keep media titles, credentials and private details out of it.</small>
        <label className="check"><input type="checkbox" name="enabled" checked={draft.enabled}
          onChange={e=>change({enabled:e.target.checked})}/>Enabled</label>
        {dest&&!dest.enabled&&<p className="warn">Destination disabled. New reports will wait for this destination to be enabled.</p>}
        {draft.legacy&&<p className="warning">Daily report at 08:00. Changes beyond the name or enabled state convert this
          to a custom schedule and turn off the destination’s daily shortcut.</p>}
      </>}
      <div className="notify-fields">
        <label>Template<select name="template" value={draft.template} onChange={event=>{
          const template=event.target.value;
          change({template,sections:listing.templates[template],
            ...(!fixed&&template==="Overnight"?{period:"night",comparison:"previous"}:{})});
        }}>{Object.keys(listing.templates).map(label=><option key={label}>{label}</option>)}</select></label>
        <label>Services<select name="scope" value={limited?"selected":"all"} onChange={event=>{
          const selected=event.target.value==="selected";
          setLimited(selected);change({services:selected?draft.services:[]});
        }}>
          <option value="all">{interactive?"All services":"Use destination scope"}</option>
          <option value="selected">Selected services</option>
        </select></label>
        {!fixed&&<label>Message format<select name="format" value={draft.format} onChange={e=>change({format:e.target.value})}>
          <option value="Default">{interactive?"Default":"Use destination format"}</option>
          <option>Compact</option><option>Standard</option><option>Detailed</option>
        </select></label>}
      </div>
      {limited?<ServiceSelection services={services} selected={draft.services} change={ids=>change({services:ids})}/>:
        <p>{!interactive&&!dest?"Choose a destination to see its scope.":selection(d,draft,dest)}</p>}
      <fieldset className="notify-checks">
        <legend>Sections</legend>
        {Object.entries(sections).map(([key,title])=><label key={key} className="check">
          <input type="checkbox" checked={draft.sections.includes(key)} disabled={key==="coverage"}
            onChange={event=>change({sections:Object.keys(sections).filter(k=>k===key?event.target.checked:draft.sections.includes(k))})}/>
          {title}
        </label>)}
      </fieldset>
      <p>All services includes retained history for disabled connections. Overview coverage uses enabled services.</p>
      <p>Changing the template resets sections. Coverage is always included.
        {dest&&!dest.rules?.anomalies&&" This destination excludes performance anomalies."}</p>
      <div className="notify-fields">
        {fixed?<div>Locked period<br/>{localTime(fixed.start)} – {localTime(fixed.end)}</div>:
          <label>Report period<select name="period" value={draft.period} onChange={e=>change({period:e.target.value})}>
            {choices(periods)}</select></label>}
        <label>Compare with<select name="comparison" value={draft.comparison} onChange={e=>change({comparison:e.target.value})}>
          {fixed?<><option value="none">No comparison</option><option value="previous">
            {fixed.beforeStart?"Locked baseline":"Previous period"}</option></>:choices(comparisons)}
        </select></label>
        {!fixed&&draft.period==="custom"&&<>
          <label>Start time<input name="starts" type="time" required value={draft.starts} onChange={e=>change({starts:e.target.value})}/></label>
          <label>End time<input name="ends" type="time" required value={draft.ends} onChange={e=>change({ends:e.target.value})}/></label>
        </>}
      </div>
      {fixed?<p>Choose Return to Live to schedule a recurring report.</p>:<p>Custom periods use the last completed interval.
        An earlier end time means the following day. Times use {zone}.</p>}
      {!fixed&&draft.period==="30d"&&draft.comparison!=="none"&&<p className="warn">
        Some earlier readings may be unavailable. Detailed coverage and transfer samples last 31 days.
        {draft.comparison==="lastWeek"&&" These 30-day periods overlap."}
      </p>}
      <label className="check"><input name="excludeMaintenance" type="checkbox" checked={draft.excludeMaintenance}
        onChange={e=>change({excludeMaintenance:e.target.checked})}/>Exclude maintenance windows</label>
      {draft.excludeMaintenance&&<p>Remove maintenance and matching times from both periods. Recorded observations are preserved.</p>}
      {!interactive&&<>
        <h3>Schedule · {zone}</h3>
        <div className="notify-fields">
          <label>Frequency<select name="frequency" value={schedule} onChange={event=>{
            const frequency=event.target.value;
            change({frequency,days:frequency==="Daily"?[]:frequency==="Weekly"?[draft.days[0]??0]:draft.days});
          }}><option>Daily</option><option>Selected days</option><option>Weekly</option></select></label>
          {schedule==="Weekly"&&<label>Delivery day<select name="day" value={draft.days[0]}
            onChange={event=>change({days:[Number(event.target.value)]})}>
            {weekdays.map((day,i)=><option key={day} value={i}>{day}</option>)}
          </select></label>}
          <label>Delivery time<input name="time" type="time" required value={draft.time} onChange={e=>change({time:e.target.value})}/></label>
        </div>
        {schedule==="Selected days"&&<fieldset className="notify-checks">
          <legend>Delivery days</legend>
          {weekdays.map((day,i)=><label className="check" key={day}><input type="checkbox" checked={draft.days.includes(i)}
            onChange={event=>change({days:event.target.checked?[...draft.days,i].sort():draft.days.filter(v=>v!==i)})}/>{day}</label>)}
        </fieldset>}
        <p>Preview schedule shows the next delivery and any delay during quiet hours. A delay keeps the original period.
          {draft.period==="previousWeek"&&schedule!=="Weekly"&&" Each completed calendar week is reported once."}
          {(!draft.enabled||dest&&!dest.enabled)&&" Times shown are projections for enabled delivery."}</p>
        {dirty&&<p className="notify-effects">{!draft.enabled?"Disabling cancels unsent reports. A delivery in progress may still arrive.":
          "Save applies these settings to future reports. Changing the scope can cancel pending reports."}</p>}
      </>}
      {stale?<p className="warning" role="alert">This report or destination changed in another session. Close and reopen the editor to review it.</p>:
        (error||invalid)&&<p className={error?"warning":"warn"} role="alert">{error||invalid}</p>}
      <div className="dest-actions">
        <button type="button" className={interactive?"primary":""} disabled={!ready} onClick={()=>run("report")}>
          {interactive?"Generate report":"Preview report"}</button>
        {interactive?!fixed&&<button type="button" disabled={!ready} onClick={()=>create(draft)}>Create schedule</button>:<>
          <button type="button" disabled={!ready} onClick={()=>run("schedule")}>Preview schedule</button>
          <button type="submit" className="primary" disabled={!ready||!dirty}>Save</button>
          <button type="button" onClick={close}>{dirty||!draft.id?"Cancel":"Close"}</button>
        </>}
      </div>
    </fieldset>
    <div role="status">{busy?"Working…":notice}</div>
    {preview&&!stale&&<>
      <Result data={preview} standalone={interactive} scheduleOnly={scheduleOnly} view={compare}/>
      {!interactive&&!scheduleOnly&&<div className="dest-actions">
        <button type="button" disabled={!ready||!dest?.enabled} onClick={()=>run("test")}>Send test report</button>
        <small>Contacts the recipient after confirmation using the previewed summary. Preview again after ten minutes. The draft stays open.</small>
      </div>}
    </>}
  </form>;
}

function status(row:Schedule,dest:Row|undefined,d:Row){
  if(row.blocked===true||blocked(dest))return "Blocked";
  if(!dest!.enabled)return "Destination disabled";
  if(!row.enabled)return "Disabled";
  if(scope(row,dest).some(id=>!d.services.some((s:Row)=>s.id===id)))return "Removed service";
  if(allowed(dest).length&&row.services.some(id=>!allowed(dest).includes(id)))return "Outside scope";
  return "Enabled";
}

export function ScheduledReports({d,reload,view}:{d:Row;reload:()=>Promise<void>;view?:OpenComparison}) {
  const {locked}=useContext(ViewState);
  const [stamp,refresh]=useState(0);
  const [edit,setEdit]=useState<{draft:Draft;preview?:boolean}>();
  const [open,expand]=useState<number>();
  const [busy,work]=useState(false);
  const [schedule,showSchedule]=useState(false);
  const [message,setMessage]=useState("");
  const [error,setError]=useState("");
  const add=useRef<HTMLButtonElement>(null);
  const section=useRef<HTMLElement>(null);
  const prev=useRef(false);
  const savedRow=useRef<number|undefined>(undefined);
  const [clock,tick]=useState(0);
  useEffect(()=>{
    // Refresh schedule revisions even while editing. Keep the initialized draft intact.
    const id=setInterval(()=>tick(x=>x+1),15000);
    return ()=>clearInterval(id);
  },[]);
  const routes=d.destinations.map((x:Row)=>[x.id,x.revision,x.reportCount].join("-")).join(",");
  const previousRoutes=useRef(routes);
  useEffect(()=>{
    if(previousRoutes.current!==routes){previousRoutes.current=routes;refresh(n=>n+1)}
  },[routes]);
  const listing=useHistory<Listing>("reports/schedules",stamp+clock);
  const [good,remember]=useState<Listing>();
  useEffect(()=>{if(listing?.data)remember(listing.data)},[listing?.data]);
  const data=listing?.data??good;
  useEffect(()=>{
    if(!edit&&(prev.current||savedRow.current!==undefined)){
      const target=section.current?.querySelector<HTMLButtonElement>('[data-report="'+open+'"]');
      if(savedRow.current!==undefined){
        if(target){
          target.focus({preventScroll:true});
          target.scrollIntoView({block:"start",inline:"nearest"});
          savedRow.current=undefined;
        }
      }else (target??add.current)?.focus();
    }
    prev.current=!!edit;
  },[edit,open,data]);
  function start(draft:Draft,preview=false){
    savedRow.current=undefined;
    setError("");setMessage("");setEdit({draft,preview});
  }
  function saved(message:string,id?:number){
    if(id!==undefined){
      savedRow.current=id;
      expand(id);
      showSchedule(false);
    }
    setEdit(undefined);setMessage(message);setError("");refresh(n=>n+1);
    void reload().catch(()=>setError("Refresh failed. Check the latest settings before editing."));
  }
  async function modify(row:Schedule,remove=false) {
    if(busy)return;
    if(remove?!confirm("Remove "+row.name+" and cancel its unsent reports?"):
      row.enabled&&!confirm("Disable "+row.name+" and cancel unsent reports? A delivery in progress may still arrive."))return;
    setError("");setMessage("");work(true);
    try{
      if(remove)await api("report-settings/remove",{id:row.id,revision:row.revision});
      else await api("report-settings/save",{...extract(row),enabled:!row.enabled});
      if(remove)expand(undefined);
      saved(remove?"Report removed":row.enabled?"Report disabled":"Report enabled");
    }catch(e:any){setError(e.message);refresh(n=>n+1)}
    finally{work(false)}
  }
  const rows=data?.rows??[];
  const row=rows.find(item=>item.id===open);
  const dest=row&&destination(d,row.destination);
  return <section ref={section} className="scheduled-reports" aria-label={view?"Reports":"Scheduled Reports"}>
    {view&&data&&!edit&&<Editor key={JSON.stringify(locked)} d={d} listing={data} source={initial(data.templates)}
      create={values=>start({...values,enabled:true})} close={()=>{}} saved={()=>{}} view={view}/>}
    {!edit&&<div className="split">
      <h2>Scheduled Reports</h2>
      <div className="dest-actions">
        <button ref={add} type="button" className="primary" disabled={!data||busy||!d.destinations.length}
          onClick={()=>data&&start(initial(data.templates))}><Plus aria-hidden="true"/> Add Report</button>
        <button type="button" disabled={!rows.length} aria-expanded={schedule} onClick={()=>showSchedule(!schedule)}>
          <CalendarDays aria-hidden="true"/> Preview schedule</button>
      </div>
    </div>}
    <div role="status">{!data&&!listing?.error?"Loading reports…":message}</div>
    {(error||listing?.error)&&<p className="warning" role="alert">{error||listing?.error}{" "}
      <button type="button" onClick={()=>{setError("");refresh(n=>n+1)}}>Retry</button></p>}
    {data&&(edit?<Editor key="schedule" d={d} listing={data} source={edit.draft} previewOnOpen={edit.preview}
      close={()=>{setEdit(undefined);refresh(n=>n+1)}} saved={id=>saved("Report saved",id)}/>:<>
        <p>{!d.destinations.length?"Add a destination in Settings → Notifications first.":!rows.length?
          "No reports scheduled. Choose Add Report to select a period, services and delivery time.":
          "Select a report to review its scope, preview the message or change delivery."} Times use {zone}.</p>
        {schedule&&<div className="report-slots">
          <h3>Next deliveries</h3>
          <Table heads={["Report","Scheduled","Delivery","Delay"]} empty="No active reports"
            rows={rows.filter(item=>item.next&&status(item,destination(d,item.destination),d)==="Enabled")
              .sort((a,b)=>a.delivery!-b.delivery!).map(item=>[
                item.name,dated(item.next).text,dated(item.delivery).text,item.next!==item.delivery?"Quiet hours":"—"])}/>
        </div>}
        {!!rows.length&&<div className="schedule-list">
          <DataTable name="Report schedules" heads={["Name","Destination","Frequency","Next delivery","Status"]}
            rows={rows.map(item=>{
              const recipient=destination(d,item.destination);
              const state=status(item,recipient,d);
              return [item.name,recipient?.name??"Removed destination",item.frequency+" · "+item.time,
                dated(state==="Enabled"?item.delivery:null),state];
            })}
            rowKeys={rows.map(item=>String(item.id))}
            cells={{Name:(i,name)=><button type="button" className="link" data-report={rows[i].id}
              aria-expanded={open===rows[i].id} onClick={()=>expand(open===rows[i].id?undefined:rows[i].id)}>
              {name} <ChevronDown aria-hidden="true"/></button>}}
            detail={row?{index:rows.indexOf(row),content:<div className="operator-detail">
              <h3>{row.name}</h3>
              <p>{row.template} · {periodLabel(row)} · {comparisons[row.comparison]}</p>
              <p>Services · {selection(d,row,dest)}<br/>Sections · {row.sections.map(k=>sections[k]).join(", ")}</p>
              <p>Message format · {row.format==="Default"?dest?.message_format:row.format}<br/>
                Maintenance · {row.excludeMaintenance?"Excluded":"Included"}<br/>
                {row.days.length>0&&<>{row.days.map(day=>weekdays[day]).join(", ")} · </>}{row.time} · {zone}<br/>
                Last delivery · {row.lastStatus||"—"} {row.lastAt&&localTime(row.lastAt)}</p>
              <div className="dest-actions">
                <button disabled={busy} onClick={()=>start(extract(row),true)}>Preview report</button>
                <button disabled={busy} onClick={()=>start(extract(row))}>Edit</button>
                <button disabled={busy} onClick={()=>start({...extract(row),name:("Copy of "+row.name).slice(0,64),
                  legacy:false,enabled:false,id:undefined,revision:undefined})}>Duplicate</button>
                <button disabled={busy} onClick={()=>modify(row)}>{row.enabled?"Disable":"Enable"}</button>
                <button disabled={busy} onClick={()=>modify(row,true)}>Remove</button>
              </div>
            </div>}:undefined}/>
        </div>}
        {!!data.history.length&&<>
          <h3>Report deliveries</h3>
          <p>Accepted means the destination accepted the request. Check the recipient before repeating a delivery with an unknown outcome.</p>
          <Table heads={["Report","Destination","Status","Updated","Start","End"]}
            rows={data.history.map(item=>[item.name,destination(d,item.destination)?.name??"Removed",
              item.status+(item.due&&["Retry due","Held until"].includes(item.status)?" "+localTime(item.due):""),
              dated(item.at).text,dated(item.start).text,dated(item.end).text])}/>
        </>}
      </>)}
  </section>;
}

// Personal reports use the scoped read endpoints. This component never requests
// the installation's destination list, report schedules or delivery history.
export function PersonalReports({d,generate}:{d:Row;generate:boolean}){
  const {locked}=useContext(ViewState);
  const {refresh}=useContext(HistoryView);
  const [hours,select]=useState(24);
  const [service,choose]=useState(0);
  const [comparison,compare]=useState(false);
  const [result,set]=useState<Preview>();
  const [pending,wait]=useState(false);
  const [error,warn]=useState("");
  const request=useRef<AbortController|null>(null);
  const services=JSON.stringify(d.services.map((s:Row)=>s.id));
  const missing=!!service&&!d.services.some((s:Row)=>s.id===service);
  async function run(){
    if(missing)return;
    request.current?.abort();
    const controller=new AbortController();
    request.current=controller;
    wait(true);warn("");set(undefined);
    try{
      const draft=initial({Overview:[]});
      if(generate&&service)draft.services=[service];
      if(generate&&comparison)draft.comparison="previous";
      const next=await fixedReport(draft,locked??{start:d.now-hours*3600,end:d.now},controller.signal);
      if(!controller.signal.aborted)set(next);
    }catch(e:any){if(!controller.signal.aborted)warn(e.message)}
    finally{if(!controller.signal.aborted)wait(false)}
  }
  useEffect(()=>{
    set(undefined);warn("");wait(false);
    if(!generate&&d.services.length)run();
    return ()=>request.current?.abort();
  },[generate,locked,services]);
  const previousRefresh=useRef(refresh);
  useEffect(()=>{
    if(previousRefresh.current===refresh)return;
    previousRefresh.current=refresh;
    if(d.services.length&&(!generate||result||error))run();
  },[refresh]);
  if(!d.services.length)return <p>No services are available for reports.</p>;
  return <section className="reports">
    <p>Reports include measurements within your access. Manage personal deliveries under My Account → Subscriptions.</p>
    {generate?<div className="stat-controls">
      <label>Service<select value={service} disabled={pending} onChange={e=>{choose(Number(e.target.value));set(undefined)}}>
        <option value={0}>All services</option>
        {missing&&<option disabled value={service}>Service removed · Choose again</option>}
        {d.services.map((s:Row)=><option key={s.id} value={s.id}>{s.name}</option>)}
      </select></label>
      {!locked&&<label>Period<select value={hours} disabled={pending} onChange={e=>{select(Number(e.target.value));set(undefined)}}>
        {[1,6,12,24,168,720].map(h=><option key={h} value={h}>{periods[h>=168?h/24+"d":h+"h"]||"Last 7 days"}</option>)}
      </select></label>}
      <label className="check"><input type="checkbox" checked={comparison} disabled={pending}
        onChange={e=>{compare(e.target.checked);set(undefined)}}/>Compare with previous period</label>
      <button className="primary" disabled={pending||missing} onClick={run}>Generate report</button>
    </div>:<h2>{locked?"Locked period":"Last 24 hours"}</h2>}
    {pending&&<p role="status">Loading report…</p>}
    {error&&<p role="alert" className="warning">{error} <button onClick={run}>Retry</button></p>}
    {result&&<Result data={result} scheduleOnly={false} standalone/>}
  </section>;
}
