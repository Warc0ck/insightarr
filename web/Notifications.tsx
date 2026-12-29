import {useEffect, useRef, useState} from "react";
import {Plus} from "lucide-react";
import {api} from "./api";
import {time, zone} from "./format";
import {Table} from "./Tables";
import {ScheduledReports} from "./Reports";
import {defaultRules, localTime, PausePolicy, RouteFields, RouteSummary, RulePreview, type Rules} from "./NotificationRules";
import {MaintenanceWindows} from "./IncidentActions";
import "./notifications.css";

type Row = Record<string,any>;
const unreadable=(row:Row)=>!!row.rulesInvalid||row.rules===null;
const rulesWarning="Routing rules are unreadable. Check this destination against a verified backup before enabling delivery.";
const optOutEffect="Turning off Anomaly alerts cancels pending anomaly alerts and recoveries, plus all daily reports and scheduled reports queued while it was on. Deliveries already in progress may still arrive.";

const formats = {
  Compact:"One line with the service, severity, issue, possible impact and suggested check. Recoveries include duration.",
  Standard:"Adds a description, category and local times.",
  Detailed:"Adds the check identifier, incident number, last observation and 24-hour count."
};
function MessagePreview({format,withLinks,telegram,hasDashboard,event,setEvent}:{
  format:keyof typeof formats;withLinks:boolean;telegram:boolean;hasDashboard:boolean;
  event:string;setEvent:(event:string)=>void
}){

  const [sample,show]=useState<Row>();
  const [error,setError]=useState(false);
  useEffect(()=>{
    let live=true;
    show(undefined);setError(false);
    api("notifications/preview?message_format="+format).then(result=>{
      if(live)show(result)
    }).catch(()=>{if(live)setError(true)});
    return ()=>{live=false};
  },[format]);
  const [title,...lines]=(sample?.[event]||"").split("\n");
  return <section className="message-preview" aria-label="Message preview">
    <div className="split">
      <strong>Preview</strong>
      <div className="preview-events">
        {["Alert","Recovery","Daily"].map(key=><button type="button" key={key}
          aria-pressed={event===key} onClick={()=>setEvent(key)}>{key}</button>)}
      </div>
    </div>
    <div className="sample-message" aria-live="polite">
      <b>{error?"Preview unavailable":sample?"Insightarr · "+title:"Loading preview…"}</b>
      {!!lines.length&&<div>{lines.join("\n").trim()}</div>}
      {withLinks&&<div className="preview-links">
        {event!=="Daily"&&<span>Open Radarr</span>}{hasDashboard&&<span>View in Insightarr</span>}
      </div>}
    </div>
    <small>Sample data only. No message is sent.{withLinks&&(telegram?" Telegram uses buttons.":" Links appear as text.")}</small>
  </section>
}


function snapshot(source:Row) {
  const {kind,id,revision,has_secret}=source;
  const rules:Rules={...defaultRules,...source.rules};
  return {
    id,revision,kind,has_secret,
    name:source.name??kind,target:source.target??"",user:source.user??"",recipient:source.recipient??"",secret:"",
    alerts:!!(source.alerts??true),recoveries:!!(source.recoveries??true),daily:!!source.daily,enabled:!!(source.enabled??true),
    message_format:source.message_format??"Standard",include_links:!!source.include_links,dashboard_url:source.dashboard_url??"",
    rules:{...rules,services:[...rules.services].sort((a,b)=>a-b)}
  };
}

function DestinationEditor({d,source,close,saved}:{
  d:Row; source:Row; close:()=>void; saved:()=>Promise<void>
}) {
  const [original]=useState(()=>snapshot(source));
  const [edit,setEdit]=useState(original);
  const [event,setEvent]=useState("Alert");
  const [limited,limit]=useState(!!original.rules.services.length);
  const [quiet,toggleQuiet]=useState(!!original.rules.quietStart);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const [msg,message]=useState("");
  const {id,kind,enabled,alerts,recoveries,daily}=edit;
  const smtp=kind==="SMTP", telegram=kind==="Telegram";
  const types=["Telegram","Discord","ntfy","Gotify","Webhook","SMTP"];
  const rules={...edit.rules,services:limited?edit.rules.services:[],
    quietStart:quiet?edit.rules.quietStart:"",quietEnd:quiet?edit.rules.quietEnd:""};
  const draft={enabled,alerts,recoveries,daily,rules};
  const {has_secret,...fields}=edit;
  const data={...fields,...draft,dashboard_url:edit.include_links?edit.dashboard_url:""};
  const current=d.destinations.find((dest:Row)=>dest.id===id);
  const invalidRules=!!current&&unreadable(current);
  const stale=id!=null&&(!current||current.revision>edit.revision||invalidRules);
  const invalid=limited&&!rules.services.length?"Choose at least one service or use All services.":
    limited&&rules.services.some(sid=>!d.services.some((s:Row)=>s.id===sid))?
    "A selected service was removed. Review your selection.":
    quiet&&(!rules.quietStart||!rules.quietEnd||rules.quietStart===rules.quietEnd)?
    "Choose different start and end times for quiet hours.":"";
  const dirty=limited!==!!original.rules.services.length||quiet!==!!original.rules.quietStart||
    Object.entries(data).some(([key,value])=>key==="rules"?
      JSON.stringify(rules)!==JSON.stringify(original.rules):original[key as keyof typeof original]!==value);
  function patch(changes:Partial<typeof edit>){
    setEdit({...edit,...changes});message("");setError("");
  }
  async function submit(save:boolean){
    if (busy||stale||invalid||save&&!dirty) return;
    if(!save&&!confirm("Send the "+event+" sample to this destination? This contacts the recipient even when delivery is disabled."))return;
    message("");setBusy(true);setError("");
    try {
      await api("destination/"+(save?"save":"test"),{...data,test_event:event});
      if(save)await saved();
      else message("Test accepted by destination"+(dirty?" · Save to keep your changes":""));
    } catch(e:any) {setError(e.message)}
    finally {setBusy(false)}
  }
  return <form className="panel destination" autoComplete="off" onSubmit={e=>{e.preventDefault();submit(true)}}>
    <h3>{id?"Edit Destination":"New Destination"}</h3>
    <fieldset disabled={busy}>
      <label>Channel<select value={kind} autoFocus={!id} disabled={!!id} onChange={e=>{
        const next=e.target.value;
        patch({kind:next,name:edit.name===kind?next:edit.name,target:"",secret:"",user:"",recipient:""});
      }}>
        {types.map(k=><option key={k}>{k}</option>)}
      </select></label>
      <label>Name<input name="name" maxLength={64} autoFocus={!!id} value={edit.name} required onChange={e=>patch({name:e.target.value})}/></label>
      <label>{telegram?"Chat ID":smtp?"SMTP host (TLS port 465)":"Endpoint URL"}
        <input name="target" value={edit.target} type={telegram||smtp?"text":"password"}
          placeholder={id&&!telegram&&!smtp?"Saved · leave blank to keep":""}
          required={!id||telegram||smtp} autoComplete="off" onChange={e=>patch({target:e.target.value})}/></label>
      {smtp&&<>
        <label>Login email<input name="user" type="email" value={edit.user} required onChange={e=>patch({user:e.target.value})}/></label>
        <label>Recipient<input name="recipient" type="email" value={edit.recipient} required onChange={e=>patch({recipient:e.target.value})}/></label>
      </>}
      {kind!=="Discord"&&<label>{telegram?"Bot token":smtp?"Password":"API token"}
        <input name="secret" type="password" autoComplete="new-password" value={edit.secret}
          placeholder={has_secret?"Saved · leave blank to keep":""} required={(telegram||smtp)&&!has_secret}
          onChange={e=>patch({secret:e.target.value})}/></label>}
      <label>Message format<select name="message_format" value={edit.message_format}
        onChange={e=>patch({message_format:e.target.value})}>
        {Object.keys(formats).map(f=><option key={f}>{f}</option>)}
      </select></label>
      <p className="format-hint">{formats[edit.message_format as keyof typeof formats]}</p>
      <label className="check"><input name="include_links" type="checkbox" checked={edit.include_links}
        onChange={e=>patch({include_links:e.target.checked})}/>Include service links</label>
      {edit.include_links&&<>
        <p className="format-hint">This shares service addresses with this destination. Use a URL the recipient can reach.</p>
        <label>Insightarr URL<input type="url" name="dashboard_url" maxLength={512}
          value={edit.dashboard_url} placeholder="Optional · link to Alerts"
          onChange={e=>patch({dashboard_url:e.target.value})}/></label>
      </>}
      <MessagePreview format={edit.message_format} telegram={telegram}
        event={event} setEvent={key=>{setEvent(key);message("")}}
        withLinks={edit.include_links} hasDashboard={!!edit.dashboard_url}/>
      <label className="check"><input name="enabled" type="checkbox" checked={enabled}
        onChange={e=>patch({enabled:e.target.checked})}/>Enabled</label>
      <div className="routes">
        <label className="check"><input name="alerts" type="checkbox" checked={alerts}
          onChange={e=>patch({alerts:e.target.checked})}/>Alerts</label>
        <label className="check"><input name="recoveries" type="checkbox" checked={recoveries}
          onChange={e=>patch({recoveries:e.target.checked})}/>Recoveries</label>
        <label className="check"><input name="daily" type="checkbox" checked={daily}
          onChange={e=>patch({daily:e.target.checked})}/>Daily report at 08:00 · {d.tz}</label>
      </div>
      <RouteFields services={d.services} rules={edit.rules} patch={change=>patch({rules:{...edit.rules,...change}})}
        limited={limited} limit={v=>{limit(v);patch({})}} quiet={quiet} toggleQuiet={v=>{toggleQuiet(v);patch({})}}/>
      <RulePreview d={d} draft={draft} blocked={invalid}/>
      <p className="notify-effects">{enabled?"Save applies these subscriptions to future events for this destination.":
          "Save pauses pending deliveries and stops new messages for this destination."}
        {" "}Send Test contacts the recipient and bypasses routing rules.</p>
      {id&&dirty&&<p className="notify-effects">Changing the recipient clears personal subscriptions.
        Users must choose them again under My Account → Subscriptions.
        Changing the recipient or restricting services can cancel pending reports.
        A delivery in progress may still arrive.</p>}
      {original.rules.anomalies&&!rules.anomalies&&<p className="warning" role="alert">{optOutEffect}</p>}
      {!(alerts||recoveries||daily)&&<p className="notify-effects">Reports only. Use Scheduled Reports to configure delivery after saving.</p>}
      {(stale||error||invalid)&&<p role="alert" className="warning">{invalidRules?rulesWarning:stale?
        "This destination changed in another session. Close and reopen it to review the saved settings.":error||invalid}</p>}
      <div className="dest-actions">
        <button type="submit" className="primary" value="save"
          disabled={!dirty||stale||!!invalid}>Save</button>
        <button type="button" disabled={stale||!!invalid} onClick={e=>{
          if(e.currentTarget.form?.reportValidity())submit(false);
        }}>Send Test</button>
        <button type="button" onClick={close}>{dirty?"Cancel":"Close"}</button>
      </div>
    </fieldset>
    <div role="status">{busy?"Working…":msg}</div>
  </form>;
}

function deliveryStatus(row:Row, now:number) {
  if(row.reportStatus==="Skipped")return "Skipped";
  if(row.cancelled)return ["Report","Daily"].includes(row.category)?"Cancelled":"Superseded";
  if(row.reportStatus&&["Delivery unknown","Sending","Failed"].includes(row.reportStatus))return row.reportStatus;
  if(row.sent)return "Accepted";
  if(row.attempts>=5)return "Failed";
  if(!row.enabled)return "Paused";
  if(row.due>now){
    if(row.held)return "Held until "+localTime(row.due);
    if(row.attempts)return "Retry due "+localTime(row.due);
    if(row.grouped)return "Grouping until "+localTime(row.due);
  }
  return "Pending";
}

export function Notifications({d,reload}:{d:Row;reload:()=>Promise<void>}) {
  const [edit,setEdit]=useState<Row|null>(null);
  const [msg,message]=useState("");
  const [busy,setBusy]=useState(false);
  const add=useRef<HTMLButtonElement>(null);
  const cards=useRef<HTMLDivElement>(null);
  const returnTo=useRef<number|"add"|null>(null);
  useEffect(()=>{
    if(busy||edit||returnTo.current==null)return;
    const target=cards.current?.querySelector<HTMLButtonElement>('[data-edit="'+returnTo.current+'"]:enabled');
    (target??add.current)?.focus();
    returnTo.current=null;
  },[edit,busy]);
  function open(source:Row){
    if(unreadable(source)){message(rulesWarning);return}
    returnTo.current=source.id??"add";
    message("");
    setEdit(source);
  }
  async function run(action:()=>Promise<void>){
    message("");setBusy(true);
    try {await action()} catch(e:any){message(e.message)}
    finally {setBusy(false)}
  }
  return <>
    <div className="split">
      <h3>Notification destinations</h3>
      {!edit && <button ref={add} className="primary" disabled={busy} onClick={()=>open({kind:"Telegram"})}>
        <Plus/> Add Destination</button>}
    </div>
    <p>Choose alerts and recoveries per destination. Add timed summaries under Scheduled Reports, or use the 08:00 daily shortcut.</p>
    {!edit && <div ref={cards} className="dest-grid">
      {!d.destinations.length && <p>No destinations configured.</p>}
      {d.destinations.map((x:Row)=>{
        const url="destinations/"+x.id;
        const rev="?revision="+x.revision;
        const blocked=unreadable(x);
        return <section className="panel dest-card" key={x.id}>
          <div className="split"><strong>{x.name}</strong><small className={blocked?"warn":x.enabled?"ok":"muted"}>
            {blocked?"Blocked":x.enabled?"● Enabled":"Disabled"}
          </small></div>
          <div className="dest-kind">{x.kind} · {x.message_format}{!!x.include_links&&" · Links enabled"}</div>
          <div className="routes">
            {!!x.alerts && <span>Alerts</span>}{!!x.recoveries && <span>Recoveries</span>}
            {!!x.daily && <span>Daily report · 08:00</span>}
            {!!x.reportCount&&<span>Scheduled reports · {x.reportCount}</span>}
          </div>
          {blocked?<p className="warning" role="alert">{rulesWarning}</p>:
            <RouteSummary rules={x.rules} services={d.services} alerts={!!x.alerts} recoveries={!!x.recoveries}/>}
          <small>Last accepted · {time(x.last_sent,true)}<br/>{x.queued} queued · {x.failed} failed</small>
          <div className="dest-actions">
            <button data-edit={x.id} disabled={busy||blocked} onClick={()=>run(async()=>open(await api(url)))}>Edit</button>
            <button disabled={busy||(blocked&&!x.enabled)} onClick={()=>run(async()=>{await api(url+"/toggle"+rev,{});await reload()})}>{x.enabled?"Disable":"Enable"}</button>
            <button disabled={busy} onClick={()=>{
              if(confirm("Remove "+x.name+" and its schedules and unsent messages?"))run(async()=>{await api(url+rev,null,"DELETE");await reload()})
            }}>Remove</button>
          </div>
        </section>
      })}
    </div>}
    {edit?<DestinationEditor d={d} source={edit} close={()=>{setEdit(null);message("")}}
      saved={async()=>{setEdit(null);message("Destination saved");await reload()}}/>:<RulePreview d={d}/>}
    <p role="status">{busy?"Working…":msg}</p>
    <div hidden={!!edit}><ScheduledReports d={d} reload={reload}/></div>
    {!edit&&<MaintenanceWindows d={d} reload={reload}/>}
    <h2>Recent deliveries</h2>
    <Table heads={["Destination","Event","Format","Status","Attempts","Sent"]} rows={d.delivery.map((r:Row)=>[
      r.name||"Removed",r.category+(r.grouped?" · Grouped":""),r.message_format||"Legacy",deliveryStatus(r,d.now),
      r.attempts+Number(!!r.sent),r.sent?localTime(r.sent):"—"
    ])}/>
  </>;
}

export function NotificationHelp({alerts}:{alerts:boolean}) {
  return <>
      {alerts?<>
        <p>Use <strong>Investigate</strong> to review the evidence without changing the incident.
          <strong> Monitor</strong> opens the relevant service view. Check Health for source warnings.
          <strong> Dismiss</strong> hides this occurrence for you on Overview, in the badge and in Journey warnings.
          <strong> Restore</strong> undoes dismissal. A new occurrence will appear again.
          For a grouped warning, use View Journey to handle an individual item.</p>
        <h3>Anomaly detection</h3>
        <p>Choose <strong>Compare performance</strong> on an anomaly to inspect its latest deviation,
          typical range and related activity. Three consecutive deviations open one warning.
          Three consecutive normal readings confirm recovery. A gap interrupts either sequence and leaves an open warning unresolved.
          Choose <strong>Back to Alerts</strong> to return to your filters.</p>
        <h3>Manage</h3>
        <p><strong>Acknowledge</strong> clears attention for everyone. Notifications continue.
          <strong> Add note</strong> saves an encrypted note with this occurrence. Notes stay in protected backups
          and never appear in notifications.</p>
        <p><strong>Snooze</strong> pauses this occurrence across all destinations for 15 minutes, one hour,
          four hours, until the next 08:00 in {zone} or until a custom time.
          <strong> Resume notifications</strong> ends the snooze early.</p>
        <h3>Unstable connection</h3>
        <p>The first interruption raises an alert immediately. Two interruptions within 15 minutes
          on the same connection form one unstable incident. Recovery requires 10 minutes of stable observations.
          Expand <strong>Connection history</strong> to review each outage. Total downtime excludes gaps without measurements.</p>
        <h3>Maintenance windows</h3>
        <p>Choose <strong>Create maintenance window</strong>, select services, then choose Once or Weekly.
          A weekly window starts on the selected weekdays. Review or remove windows in Settings → Notifications.
          Choose <strong>Add annotation</strong> to mark the first occurrence. Collection, RSS plans and rehearsal checks continue.</p>
      </>:<>
        <p>Open <strong>Add Destination</strong> or edit an existing channel.
          Subscribe each recipient to alerts, recoveries and the daily report independently.
          After a recipient change, users must renew personal subscriptions under My Account → Subscriptions.
          Message formats and links belong to that destination.</p>
        <h3>Scheduled Reports</h3>
        <p>Save a destination with all three subscriptions clear for scheduled reports only.
          Choose <strong>Add Report</strong> below the destinations. In this guide, select <strong>Scheduled Reports</strong>
          for periods, comparisons, tests and delivery history.</p>
        <h3>Which events match?</h3>
        <p>Select specific instances and a minimum severity. Choose one Radarr instance and Error to
          receive only its errors. Recovery uses the highest severity seen during the incident.
          The 08:00 report covers the selected services at every severity.
          Annotation times and counts follow service scope. Reports omit annotation text.</p>
        <h3>Anomaly alerts</h3>
        <p>This option starts off for new and existing destinations when you first install 0.5.1. Turn it on and choose Save
          to include performance anomalies in the subscribed event types. Alerts and recoveries require a minimum
          severity of Notice or Warning. Daily reports include anomalies at any severity only when the option is on.</p>
        <p>Under <strong>Preview rules</strong>, choose Alert or Recovery and select <strong>Preview anomaly</strong>
          to check a warning. Choose Daily to check report coverage. Fixed thresholds stay active.
          A matching fixed warning takes priority to avoid duplicate messages.</p>
        <p>{optOutEffect}</p>
        <h3>Delaying delivery</h3>
        <p>Quiet hours can cross midnight. For example, 22:00–07:00 starts at 22:00 and allows
          delivery from 07:00 the following day. Daily reports wait until quiet hours end. Times use {zone}.</p>
        <p><strong>Group recovery messages</strong> is off by default. Turn it on to collect recoveries for
          five minutes and send a summary to this destination.</p>
        <h3>Preview before sending</h3>
        <p><strong>Preview rules</strong> compares the draft with saved destinations without contacting anyone.
          Try the same sample event before and after the quiet period. The message preview uses sample data.</p>
        <p><strong>Send Test</strong> sends a sample to the recipient after confirmation, even when disabled.
          It leaves the draft open. Save to apply changes or Cancel to discard them.</p>
        <h3>Recent deliveries</h3>
        <p>Each channel retries independently. A superseded alert no longer needs a retry.
          Accepted means the destination accepted the request. The provider controls final delivery.</p>
      </>}
      <h3>When a pause ends</h3>
      <p><PausePolicy/> Other active pauses still apply.
        Use <strong>Preview rules</strong> to see which rules match an event and why.</p>

  </>;
}
