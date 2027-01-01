import React, { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import {
  Activity,
  House,
  ChartNoAxesColumn,
  Settings,
  Wrench,
  Bell,
  RefreshCw,
  Plus,
  Search,
  AlertTriangle,
  LogOut,
  ChevronDown,
  Menu,
  Clock,
  HardDrive,
  Server,
  Film,
  Download,
  ArrowUp,
  ArrowDown,
  RotateCcw,
  Save,
  Check,
  X,
  Play,
  CalendarDays,
  Eye,
  EyeOff, ExternalLink,
  UserRound, KeyRound, Monitor,
  Network,
} from "lucide-react";
import "./style.css";
import {api,bindSession} from "./api";
import {access,CurrentUser,useAccess,type Identity} from "./Access";
import {AuditLog,Sessions,Subscriptions,Users} from "./Users";
import {OidcSetup,OidcAccount,OidcLogin} from "./Oidc";
import {time,dur,speed,gigabytes,setZone} from "./format";
import {
  type ColumnSort, SortControls, countLabel, ChoiceFilter, Severity, useTableOrder, ordered, Table, DataTable,
  displayValue, dateCell, durationCell, rateCell
} from "./Tables";
import {Review,type Period} from "./Review";
import {needsAttention,incidentState,MonitorIncident,dismissOccurrence,QuickActions} from "./ServiceHealth";
import {Monitoring,Capabilities,serviceTabs} from "./Monitoring";
import {PrivacySettings,clearTitleChoices,eventTitle,isImportEvent,titleTarget,useEventTitles,useTitles,type EventScope} from "./Titles";
import {BackupWindows,validWindows} from "./Trickplay";
import {AlertJourney,CurrentStage,ItemActions,type Control,JourneyButton,JourneyStages,JourneyWarnings} from "./Journey";
import {missingMetrics} from "./SearchMonitoring";
import {SchedulerHealth} from "./SchedulerHealth";
import {Maintenance} from "./System";
import {OperatingMode,ChooseMode} from "./OperatingMode";
import {ApiAccess} from "./ApiAccess";
import {Demo} from "./Demo";
import {LogFiles,Diagnostics} from "./LogFiles";
import {services,serviceGroups,mediaManagers,taskSources,searchServices,colors,OverviewCard,SettingsCard,Mark} from "./ServiceCard";
import {HourlyResults} from "./HourlyResults";
import {Timeline} from "./Charts";
import {Recovery} from "./Recovery";
import {Status,Events,type Warning} from "./System";
import {TimeLock,HistoryView,interval,PeriodChoice,RangeDetails,useHistory,useRange} from "./HistoryRange";
import {HistoryHelp} from "./HistoryHelp";
import {DraftPreview,ScheduleWarnings} from "./DraftPreview";
import {ScheduleReplay} from "./ScheduleReplay";
import {Annotations,AnnotationTrack} from "./Annotations";
import {Compare,Configuration,Performance} from "./Analytics";
import {Notifications} from "./Notifications";
import {ScheduledReports,PersonalReports} from "./Reports";
import {IncidentDetails,IncidentSummary} from "./IncidentActions";
import {Analysis, Investigate, Investigations, type Route} from "./Investigation";

import {ViewState,useFilters,useTimeLock,clearLock} from "./ViewState";
import {Favorites,SavedViews,useViews,type View} from "./SavedViews";
import "./dashboard.css";
import {type Selection,type Bounds,type Navigation,supported,safeFilters,pages,statViews,scheduleTabs,restorePage,rememberPage,type PageRoute,type ServiceView,type StatView} from "./navigation";

type Row = Record<string, any>;
type Go = (name: string, metric?:StatView) => void;

function Brand() {
  return (
    <b className="brand">
      <Activity size={34} /> Insightarr
    </b>
  );
}
function SecretField({
  name, label, setup, onCount,
}: {
  name: string; label: string; setup: boolean; onCount?: (n: number) => void;
}) {
  const [visible, setVisible] = useState(false);
  const isCode = name === "code";
  const title = (visible ? "Hide " : "Show ") + label.toLowerCase();
  return (
    <div className="secret-field">
      <label htmlFor={"auth-" + name}>{label}</label>
      <div className="secret-entry">
        <input
          id={"auth-" + name}
          type={visible ? "text" : "password"}
          name={name}
          spellCheck={false}
          autoCorrect="off"
          autoCapitalize="none"
          autoComplete={isCode ? "one-time-code" : setup ? "new-password" : "current-password"}
          data-1p-ignore={isCode ? "true" : undefined}
          data-lpignore={isCode ? "true" : undefined}
          aria-describedby={isCode ? "code-length" : setup && name === "password" ? "pw-length" : undefined}
          onInput={isCode ? (e) => {
            const field = e.currentTarget;
            const cleaned = field.value.replace(/\s/g,"");
            if (cleaned !== field.value) field.value = cleaned;
            onCount?.(cleaned.length);
          } : undefined}
          required
        />
        <button type="button" className="reveal" aria-label={title} title={title}
          aria-pressed={visible} onClick={() => setVisible(!visible)}>
          {visible ? <EyeOff/> : <Eye/>}
        </button>
      </div>
    </div>
  );
}

function Login({ done }: { done: (me?:Identity) => Promise<void> }) {
  const [allowDemo,setAllowDemo]=useState(false);
  const [demoOnly, forceDemo] = useState(false);
  const [setup, setSetup] = useState<boolean | null>(null);
  const [error, setError] = useState("");
  const [count, setCount] = useState(0);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    api("setup").then((r) => {setAllowDemo(!!r.allowDemo);forceDemo(!!r.demoOnly);setSetup(r.setup)}).catch(() =>
      setError("Cannot load setup status. Refresh this page."));
  }, []);
  async function submit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (busy || setup === null) return;
    const values = new FormData(e.currentTarget);
    const password = String(values.get("password") ?? "");
    const code = String(values.get("code") ?? "").replace(/\s/g,"");
    if (setup) {
      setCount(code.length);
      if (code.length !== 32) return setError("Enter all 32 characters of the setup code.");
      if (!/^[A-Za-z0-9_-]+$/.test(code)) return setError("The setup code contains invalid characters.");
      if (Array.from(password).length < 12) return setError("Use at least 12 characters for the password.");
      if (Array.from(password).length > 256) return setError("Use at most 256 characters for the password.");
      if (password !== values.get("confirm")) return setError("Passwords do not match.");
    }
    setBusy(true);
    setError("");
    try {
      const username=String(values.get("username")??"");
      const result=await api("auth", setup ? { create: true, code, username,password, mode:values.get("mode") } : {username,password});
      await done(result.me);
    } catch (err: any) {
      setError(err.message || "Cannot reach Insightarr.");
    } finally { setBusy(false); }
  }
  return (
    <div className="landing">
      <form className="panel" onSubmit={submit} key={String(setup)}
        autoComplete={setup ? "off" : "on"} onInput={() => setError("")}>
        <Brand/>
        <h2>{setup === null ? "Connecting…" : setup ? "Create administrator" : "Sign in"}</h2>
        {setup && <>
          <p>Use the one-time code from <code>/config/setup-code</code> inside the container.</p>
          <SecretField name="code" label="Setup code" setup onCount={setCount}/>
          <small id="code-length" aria-live="polite" className={count === 32 ? "ok" : count > 32 ? "warn" : ""}>
            {count} / 32 characters
          </small>
        </>}
        {setup===false&&!demoOnly&&<OidcLogin/>}
        {setup!==null&&<label className="username">Username
          <input name="username" defaultValue="admin" required autoComplete="username" autoCapitalize="none"
            autoCorrect="off" spellCheck={false} maxLength={48}/>
        </label>}
        {setup !== null && <SecretField name="password" label="Password" setup={setup}/>}
        {setup && <>
          <small id="pw-length">Use 12 to 256 characters.</small>
          <SecretField name="confirm" label="Confirm password" setup/>
          <ChooseMode forced={demoOnly} allowDemo={allowDemo}/>
        </>}
        {error && <p className="warn" role="alert">{error}</p>}
        {setup !== null && <button className="primary" disabled={busy}>
          {busy ? "Please wait…" : setup ? "Create account" : "Sign in"}
        </button>}
        <small className="auth-version">Insightarr 1.0.1</small>
      </form>
    </div>
  );
}
function TaskTable({ tasks,plain=false,hours=24 }: { tasks: Row[];plain?:boolean;hours?:number }) {
  const managed = tasks.some(t=>t.mode==="Managed"||t.mode==="Recovery");
  return (
    <DataTable name="Scheduled Tasks" phoneCards plain={plain}
      action={{column:"Last Start",render:i=><Investigate item={tasks[i]} hours={hours}/>}}
      heads={[
        "Service",
        "Task",
        ...(managed ? ["Mode"] : []),
        managed ? "Native interval" : "Interval",
        "Last Start",
        "Duration",
        "Next Run",
        ...(managed ? ["Backup due"] : []),
        "Status",
      ]}
      rows={tasks.map((t) => [
        t.name,
        t.key,
        ...(managed ? [t.mode||"Native"] : []),
        t.interval ? durationCell(t.interval * 60) : "—",
        dateCell(t.start),
        t.end && t.start ? durationCell(t.end - t.start) : "—",
        t.mode==="Recovery"?"Uncertain":dateCell(t.next),
        ...(managed ? [t.mode==="Managed"?dateCell(t.nativeNext):null] : []),
        t.state === "Running"
          ? "Running " +
            (t.progress == null ? "" : Math.round(t.progress) + "%")
          : t.result,
      ])}
    />
  );
}
function Transfer({ d }: { d: Row }) {
  const qb = d.services.filter(
    (s: Row) => s.kind === "qBittorrent" && s.enabled,
  );
  const max = Math.max(1024, ...d.samples.flatMap((r: Row) => [r.up, r.down]));
  const windowEnd = Math.floor(d.now / 300) * 300;
  return (
    <section className="panel">
      <div className="split">
        <h3>Transfer Speeds</h3>
        <span>
          <i className="down">● Download</i>　<i className="ok">● Upload</i>
        </span>
      </div>
      {!d.samples.length ? (
        <p className="empty">Waiting for qBittorrent samples</p>
      ) : (
        <>
          <small>{speed(max)} · 5 min averages</small>
          <svg
            className="plot"
            viewBox="0 0 600 140"
            preserveAspectRatio="none"
          >
            {[10, 50, 90, 130].map((y) => (
              <path
                key={y}
                stroke="#46494f"
                strokeDasharray="3,5"
                d={"M0 " + y + "H600"}
              />
            ))}
            {qb.map((s: Row) =>
              ["down", "up"].map((k) => {
                const points = d.samples.filter((v: Row) => v.service === s.id);
                const pt = (v: Row) => [
                  595 - ((windowEnd - v.at) / 28800) * 590,
                  130 - (v[k] / max) * 120,
                ];
                return (
                  <g key={s.id + k}>
                    <title>{s.name}</title>
                    <path
                      stroke={k === "down" ? colors[0] : colors[3]}
                      strokeWidth="2.5"
                      fill="none"
                      d={points
                        .map(
                          (v: Row, i: number) =>
                            (!i || v.at - points[i - 1].at > 300 ? "M" : "L") +
                            pt(v).join(" "),
                        )
                        .join(" ")}
                    />
                    {points.map((r: Row) => (
                      <circle
                        key={r.at}
                        cx={pt(r)[0]}
                        cy={pt(r)[1]}
                        r="2.6"
                        fill={k === "down" ? colors[0] : colors[3]}
                      >
                        <title>
                          {s.name} {time(r.at)} · {speed(r[k])}
                        </title>
                      </circle>
                    ))}
                  </g>
                );
              }),
            )}
          </svg>
          <div className="split muted">
            <span>8 hours ago</span>
            <span>4 hours ago</span>
            <span>Now</span>
          </div>
        </>
      )}
    </section>
  );
}
type Visibility = (item: Row) => Promise<void>;
function levelName(r: Row) {
  const level = r.severity || (r.code === "Service health warning" ? "warning" : "");
  return level ? level[0].toUpperCase()+level.slice(1) : "";
}
function incidentName(r: Row) {
  return r.code.replace(/^Health · /, "");
}

// A retained SQLite row number can be reused after pruning. Keep drafts and
// expanded content tied to a single occurrence even through a live update.
function occurrenceKey(r:Row) {
  return [r.service,r.id,r.occurrence??r.opened].join("/");
}

function elapsed(r: Row, ts: number) {
  const seconds = Math.max(0, (r.closed ?? ts) - r.opened);
  return seconds < 86400 ? dur(seconds) : Math.floor(seconds/86400)+"d "+Math.floor(seconds%86400/3600)+"h";
}

const alertFilters=["Service","Status","Severity","Check / Incident"] as const;
const clearAlerts={"Service":"","Status":"","Severity":"","Check / Incident":""};
const alertColumns=["Status","Service","Check / Incident","First seen","Duration"];
const alertSortFields=[...alertColumns,"Severity","Last seen","Dismissed","Closed"];

function IncidentList({d, change, incidentId, showAll, initial, hours, reload}: {
  d:Row; change:Visibility; incidentId?:number; showAll:()=>void;initial?:number;hours:number;reload:()=>Promise<void>
}) {
  const {can}=useAccess();
  const navigate=React.useContext(Investigations);
  const {options,update,locked}=React.useContext(ViewState);
  const [current,patch]=useFilters();
  const filters={...clearAlerts,Status:current.status??"",Severity:current.severity??"",
    "Check / Incident":(current.alert??"").replace(/^Health · /,"")};
  const [expanded,expand]=useState<{key:string; view:"journey"|"manage"}>();
  function showing(r:Row,view:"journey"|"manage"){
    return expanded?.view===view&&expanded.key===occurrenceKey(r);
  }
  function toggle(r:Row,view:"journey"|"manage"){
    expand(showing(r,view)?undefined:{key:occurrenceKey(r),view});
  }
  const service=options.service??initial;
  const choose=(id?:number)=>update({service:id??0});
  const selected=d.services.find((s:Row)=>s.id===service)?.name??(service?"Removed service":"");
  const sorting=useViewOrder();
  const source=(d.incidents as Row[]).map(r=>({
    r, Service:r.name as string, "Check / Incident":incidentName(r) as string,
    Severity:levelName(r)||"Unknown",
    Status:incidentState(r),
    "First seen":r.opened,"Last seen":r.last_seen,Dismissed:r.dismissed,Closed:r.closed,
    Duration:Math.max(0,(r.closed??d.now)-r.opened)
  }));
  const filtered=source.filter(entry=>(incidentId==null||entry.r.id===incidentId)&&
    (!service||entry.r.service===service)&&alertFilters.every(k=>!filters[k]||entry[k]===filters[k]));
  const rows=ordered(filtered,sorting.active,entry=>({...entry,
    Severity:({Notice:1,Warning:2,Error:3} as Row)[entry.Severity]??null}));
  const hasFilters=!!service||incidentId!=null||alertFilters.some(k=>filters[k]);
  const index=rows.findIndex(({r})=>occurrenceKey(r)===expanded?.key&&(expanded?.view==="manage"||r.journeyItems?.length));
  const incident=rows[index]?.r;
  return <section className="alert-list">
    {incidentId!=null&&<div className="event-reference">Incident #{incidentId}
      <button onClick={showAll}>Show all alerts</button>
    </div>}
    <div className="alert-filters" role="group" aria-label="Alert filters">
      {alertFilters.map(field=><ChoiceFilter key={field} label={field}
        options={source.map(row=>row[field])} value={field==="Service"?selected:filters[field]}
        onChange={value=>field==="Service"?choose(d.services.find((s:Row)=>s.name===value)?.id):
          field==="Status"?patch({status:value}):field==="Severity"?patch({severity:value}):
          patch({alert:source.find(item=>item["Check / Incident"]===value)?.r.code})}/>)}
      <button disabled={!hasFilters&&!sorting.active} onClick={()=>{choose(undefined);patch({status:undefined,severity:undefined,alert:undefined,sort:undefined,order:undefined});showAll()}}>
        <RotateCcw/> Reset
      </button>
    </div>
    <div className="alert-order">
      <SortControls columns={alertSortFields} sorting={sorting}/>
      <span role="status">{rows.length} of {countLabel(source.length,"alert")}</span>
    </div>
    {service&&!d.services.some((s:Row)=>s.id===service)&&<p className="warning">Removed service. Reset to include all services.</p>}
    <p className="muted">{locked||options.period?"Incidents overlapping the selection. Status and actions are live.":"All ongoing incidents and up to 100 recent closures."} Open means attention is needed. Acknowledge clears attention for everyone. Dismiss hides it for you.
      For grouped warnings, use View Journey to handle one item. Handled means all items are acknowledged or dismissed.</p>
    <Table
      heads={[...alertColumns,"Action"]}
      detail={incident?{index,content:expanded?.view==="manage"?
        <IncidentDetails key={occurrenceKey(incident)} incident={incident} d={d} reload={reload}/>:
        <AlertJourney key={occurrenceKey(incident)} incident={incident.id} service={incident.service}
        items={incident.journeyItems} stamp={d.now} reload={reload}/>} : undefined}
      sorting={{...sorting,skip:"Action"}}
      rowKeys={rows.map(({r})=>occurrenceKey(r))}
      rows={rows.map(({r,Status}) => [
        <div className="incident-status">
          <strong className={r.split ? "muted" : r.closed != null ? "ok" : needsAttention(r) ? "warn" : "muted"}>
            {Status}
          </strong>
          <Severity level={levelName(r)}/>
        </div>,
        <IncidentLink item={r} d={d}/>,
        <div className="incident-reason">
          <strong>{incidentName(r)}</strong>
          {r.reason && <small>{r.reason}</small>}
          <IncidentSummary incident={r} now={d.now}/>
        </div>,
        <div className="incident-times">
          <small>First seen <time>{time(r.opened,true)}</time></small>
          <small>Last seen <time>{time(r.last_seen,true)}</time></small>
          {r.dismissed != null && <small>Dismissed <time>{time(r.dismissed,true)}</time></small>}
          {r.closed != null && <small>{r.split ? "Split" : "Closed"} <time>{time(r.closed,true)}</time></small>}
        </div>,
        <span className="incident-duration">{elapsed(r,d.now)}</span>,
        <div className="incident-actions">
          {can("statistics")&&navigate&&r.code.startsWith("Anomaly: ")&&<button type="button" className="investigate"
            onClick={()=>navigate({kind:"Service Performance",service:r.service,incident:r.id,occurrence:r.occurrence})}>
            <ChartNoAxesColumn aria-hidden="true"/> Compare performance
          </button>}
          {can("activity")&&!!r.journeyItems?.length&&<JourneyButton open={showing(r,"journey")} toggle={()=>toggle(r,"journey")}/>}
          {can("acknowledge")&&<button type="button" className="journey-toggle" aria-expanded={showing(r,"manage")}
            onClick={()=>toggle(r,"manage")}>
            <ChevronDown aria-hidden="true"/> Manage
          </button>}
          <MonitorIncident item={r}/>
          <Investigate item={r} hours={hours} alert/>
          <IncidentAction key={r.id} item={r} change={change}/>
        </div>,
      ])}
      empty={hasFilters?"No alerts match these filters":"No alerts recorded"}
    />
  </section>;
}

function IncidentLink({item,d}:{item: Row; d: Row}) {
  const service = d.services.find((s:Row) => s.id === item.service);
  let link: URL | undefined;
  try {
    const url = new URL(service?.url);
    if (["http:", "https:"].includes(url.protocol) && !url.username &&
        !url.password && !url.search && !url.hash) link = url;
  } catch {
    // Older entries without a usable service URL still have a readable label.
  }
  if (!link) return <span>{item.name}</span>;
  return <a className="incident-link" href={link.href} target="_blank"
    rel="noopener noreferrer" referrerPolicy="no-referrer"
    title={"Open " + item.name + " in a new tab"}>
    {item.name} <ExternalLink size={14} aria-hidden="true"/>
  </a>;
}

function IncidentAction({item,change}:{item:Row; change:Visibility}) {
  const [busy,setBusy] = useState(false);
  if (item.closed != null) return null;
  const label = item.dismissed == null ? "Dismiss" : "Restore";
  return <button type="button" className="incident-action" disabled={busy}
    title={label === "Dismiss" ? "Hide this occurrence until recovery" : "Show this incident on Overview again"}
    onClick={async () => {
      setBusy(true);
      try { await change(item); } finally { setBusy(false); }
    }}>{label}</button>;
}

const sidebarGroups = {
  Monitoring: [] as string[],
  Statistics: ["Statistics"],
  Activity: ["Queue","History","Now Playing","Timeline","Activity Tasks"],
  Settings: ["General","Users","Authentication","My Account","Services","Scheduling","Notifications","API Access"],
  System: ["Status","Tasks","Events","Audit Log","Log Files","Diagnostics","Backup"],
};
type Section = keyof typeof sidebarGroups;

function groupFor(page: string): Section | undefined {
  if(page==="Review")return "Activity";
  if(page.startsWith("Monitoring/"))return "Monitoring";
  if (["My Account","Preferences","Subscriptions","Change Password","Active Sessions"].includes(page)) return "Settings";
  return (Object.keys(sidebarGroups) as Section[]).find(k => sidebarGroups[k].includes(page));
}

const panelNames:Record<string,string>={
  speeds:"Transfer Speeds",attention:"Needs Attention",upcoming:"Upcoming Activity",rss:"RSS Sync",review:"Since Last Visit",
  queue:"Download Queue",volume:"Transfer Volume",tasks:"Task Runs",events:"Recent Events",
  health:"System Health",search:"Search",library:"Library Work",incidents:"Recent Incidents",
  coverage:"Collection Coverage",daily:"Daily Comparison"
};
const defaultPanels=["speeds","attention","upcoming"];
function panelAllowed(id:string,can:ReturnType<typeof useAccess>["can"],admin:boolean){
  if(id==="health")return admin;
  if(["attention","incidents"].includes(id))return can("alerts");
  if(["volume","tasks","coverage","daily"].includes(id))return can("statistics");
  return can("activity");
}

function CustomizeOverview({panels,reload,services}:{panels:string[];services:Row[];reload:()=>Promise<void>}) {
  const box=React.useRef<HTMLDialogElement>(null);
  const [selected,setSelected]=useState<string[]>([]);
  const [previous,setPrevious]=useState<string[]>([]);
  const [saving,setSaving]=useState(false);
  const [error,setError]=useState("");
  const [preview,show]=useState(false);
  const changed=JSON.stringify(previous)!==JSON.stringify(selected);
  const integrations:Record<string,string[]>={search:searchServices,library:["Jellyfin"],rss:mediaManagers,queue:mediaManagers,
    volume:["qBittorrent"],events:mediaManagers,tasks:taskSources,daily:taskSources};
  const {can,admin}=useAccess();
  const choices=[...selected,...Object.keys(panelNames).filter(id=>!selected.includes(id)&&
    panelAllowed(id,can,admin)&&(previous.includes(id)||!integrations[id]||services.some(s=>integrations[id].includes(s.kind))))];
  function move(i:number,by:number){
    const copy=selected.slice();
    [copy[i],copy[i+by]]=[copy[i+by],copy[i]];
    setSelected(copy);
  }
  function open(){
    show(false);
    setSelected(panels);
    setPrevious(panels);
    setError("");
    box.current?.showModal();
  }
  async function save(){
    setSaving(true);
    try {
      await api("overview",{previous,panels:selected});
      await reload();
      box.current?.close();
    } catch(e:any) {
      setError(e.message);
      await reload();
    } finally {setSaving(false);}
  }
  return <>
    <button className="customize-button" onClick={open} aria-haspopup="dialog"><Settings/> Customize</button>
    <dialog ref={box} aria-labelledby="customize-title" className="customize-box"
      onCancel={e=>{if(saving)e.preventDefault()}}>
      <h2 id="customize-title">Customize Overview</h2>
      <p>Service cards always appear first. Choose what to show below them on all your devices.</p>
      <fieldset disabled={saving}>
        <legend>Panels</legend>
        {choices.map((id,i)=><div className="panel-option" key={id}>
          <label><input type="checkbox" checked={selected.includes(id)}
            onChange={e=>setSelected(e.target.checked?[...selected,id]:selected.filter(k=>k!==id))}/>
            {panelNames[id]}
          </label>
          {selected.includes(id)&&<>
            <button disabled={i===0} aria-label={"Move "+panelNames[id]+" up"} onClick={()=>move(i,-1)}><ArrowUp/></button>
            <button disabled={i===selected.length-1} aria-label={"Move "+panelNames[id]+" down"} onClick={()=>move(i,1)}><ArrowDown/></button>
          </>}
        </div>)}
      </fieldset>
      <div className="custom-actions">
        <button disabled={saving} aria-expanded={preview} onClick={()=>show(!preview)}>Preview</button>
        <button disabled={saving} onClick={()=>setSelected([])}>Cards only</button>
        <button disabled={saving} onClick={()=>setSelected(defaultPanels.filter(id=>panelAllowed(id,can,admin)))}>Restore defaults</button>
      </div>
      {preview&&<div className="layout-preview" aria-label="Layout preview">
        <strong>Service cards</strong>
        {!selected.length&&<small>Cards only</small>}
        {selected.map(k=><span data-panel={k} className={panelClass(k)} key={k}>{panelNames[k]}</span>)}
      </div>}
      {error&&<p role="alert" className="warning">{error}</p>}
      <div className="custom-actions save-layout">
        <button disabled={saving} onClick={()=>box.current?.close()}>{changed?"Cancel":"Close"}</button>
        <button disabled={saving||!changed} className="primary" onClick={save}><Save/> Save</button>
      </div>
    </dialog>
  </>;
}

function panelClass(id:string){
  return ["review","rss","upcoming"].includes(id)?"wide":["speeds","attention"].includes(id)?"half":"compact";
}
function useSummaries({d,go}:{d:Row;go:(page:string,metric?:StatView)=>void}) {
  const panels:string[]=d.overview;
  const {can,admin}=useAccess();
  const reportKey=panels.filter(key=>panelAllowed(key,can,admin)&&!["speeds","attention","rss","review","upcoming","queue"].includes(key)).join(",");
  const [report,setReport]=useState<Row>();
  useEffect(()=>{
    if(!reportKey) return;
    let live=true;
    api("overview/summary").then(data=>{if(live)setReport({...data,reportKey})})
      .catch(()=>{if(live)setReport({reportKey,error:true})});
    return ()=>{live=false};
  },[reportKey,d.now]);

  const data=report?.reportKey===reportKey?report:undefined;
  const unavailable=data?.error?"Summary unavailable":"Loading…";
  const {volume,tasks,events,health,search,library,incidents,coverage,daily}=data||{};
  const sources=d.services.filter((s:Row)=>s.online&&s.stats.total!=null);
  const queued=sources.reduce((sum:number,s:Row)=>sum+s.stats.total,0);
  const warnings=d.queue.filter((q:Row)=>q.warning).length;
  function summary(id:string,primary:string,detail:string,action:()=>void) {
    if(!panels.includes(id))return null;
    return <button className="panel overview-summary" onClick={action}>
      <span>{panelNames[id]}<small>{id==="queue"||id==="health"?"Now":id==="daily"?"Today":"24 h"}</small></span>
      <strong>{primary}</strong><small>{detail}</small>
    </button>;
  }
  const first=(kind:string[])=>d.services.find((s:Row)=>kind.includes(s.kind));
  return {
    queue:summary("queue",sources.length?queued+" queued":"No online sources",
      sources.length?countLabel(warnings,"warning")+" in "+countLabel(d.queue.length,"visible item"):"Waiting for queue data",()=>go("Queue")),
    volume:summary("volume",!volume?unavailable:volume.downloaded==null?"Awaiting counters":gigabytes(volume.downloaded)+" down",
      volume?.uploaded!=null?gigabytes(volume.uploaded)+" up"+(volume.partial?" · Partial totals":""):"qBittorrent",()=>go("Statistics","transfers")),
    tasks:summary("tasks",tasks?countLabel(tasks.n,"run"):unavailable,tasks?.n?"Avg "+dur(tasks.mean)+" · Longest "+dur(tasks.peak):"Completed tasks",()=>go("Statistics","tasks")),
    events:summary("events",events?countLabel(events.n,"event"):unavailable,events?.n?countLabel(events.types,"type")+" · Latest "+time(events.latest,true):"Recorded *arr activity",()=>go("History")),
    health:summary("health",health?health.online+" / "+health.enabled+" online":unavailable,
      d.collectorDelayed?"Collector delayed":(health?.partial??0)+" partial · System status",()=>go("Status")),
    search:summary("search",search?search.queries==null?"No query data":search.queries+(search.queries===1?" query":" queries"):unavailable,
      search?((search.failed??"—")+" failed · "+(search.timeouts??"—")+" timeouts"):"Search activity",
      ()=>go(first(searchServices)?"Monitoring/"+first(searchServices).id:"Services")),
    library:summary("library",library?library.scans==null?"No scan data":countLabel(library.scans,"scan"):unavailable,
      library?(library.trickplay??"—")+" Trickplay runs":"Jellyfin",
      ()=>go(first(["Jellyfin"])?"Monitoring/"+first(["Jellyfin"]).id:"Services")),
    incidents:summary("incidents",incidents?incidents.opened+" opened":unavailable,
      incidents?incidents.closed+" closed":"Incident history",()=>go("Alerts")),
    coverage:summary("coverage",coverage?.expected?(100*coverage.sampled/coverage.expected).toFixed(1)+"%":coverage?"No coverage":unavailable,
      coverage?coverage.sampled+" / "+coverage.expected+" service-minutes · Enabled services":"Successful collections",()=>go("Statistics","performance")),
    daily:summary("daily",daily?(daily.today??"—")+" runs":unavailable,
      daily?"Yesterday · "+(daily.yesterday??"—")+(daily.partial?" · Partial":""):"Same local cutoff",()=>go("Statistics","compare"))
  };
}

function DismissedAlerts({items,open}:{items:Row[];open:(item:Row)=>void}){
  const {locked,lock}=React.useContext(ViewState);
  if(!items.length)return null;
  const single=items.length===1;
  function link(item:Row){
    const outside=locked && item.opened>=locked.end;
    return <button type="button" className={single?undefined:"link"} onClick={()=>{
      if(outside)lock();
      open(item);
    }}>
      {outside?"Return to Live and view alert":single?"View alert":null}
      {!single&&<>{outside&&" · "}{item.name} · {incidentName(item)}</>}
    </button>;
  }
  return <div className="dismissed-alerts">
    <strong>{single?"1 dismissed alert still needs acknowledgement":
      items.length+" dismissed alerts still need acknowledgement"}</strong>
    <p>Dismiss hides alerts for you. Shared dashboards still count them.</p>
    {single?link(items[0]):
      <details>
        <summary>View alerts</summary>
        <ul>{items.map(item=><li key={occurrenceKey(item)}>{link(item)}</li>)}</ul>
      </details>}
  </div>;
}

function Overview({d, go, add, change, review, reload, openAlert}: {openAlert:(item:Row)=>void; d: Row; reload:()=>Promise<void>; go: Go; add: () => void; change: Visibility;review:(period:Period)=>void}) {
  const [expanded,expand]=useState<string>();
  const {admin,can,demo}=useAccess();
  const incidents:Row[] = can("alerts")?d.incidents:[];
  const issues = incidents.filter(needsAttention);
  // A group can mix shared acknowledgements and personal dismissals.
  const hidden = incidents.filter(r=>r.closed==null && r.acknowledged==null && !needsAttention(r));
  const summaries=useSummaries({d,go});
  const panels:string[]=d.overview.filter((name:string)=>panelAllowed(name,can,admin));
  if(!d.services.length&&(!admin||demo))return <section className="panel welcome">
    <Server/><h2>No services available</h2>
    <p>Ask an administrator to review your service access.</p>
  </section>;
  if (!d.services.length)
    return (
      <section className="panel welcome">
        <Server size={42} />
        <h2>Connect your first service</h2>
        <p>
          Start with any supported service. Insightarr collects read-only
          observations, even when your browser is closed.
        </p>
        <button className="primary" onClick={add}>
          <Plus /> Add Service
        </button>
      </section>
    );
  return (
    <>
      <div className="grid service-cards">
        {d.services
          .filter((s: Row) => s.enabled)
          .map((s: Row) => {
            return <OverviewCard key={s.id} s={s} go={go} alerts={issues.filter((i:Row)=>i.service===s.id).length}/>;
          })}
      </div>
      {panels.includes("attention")&&issues.length>0&&<button className="phone-alerts" onClick={()=>go("Alerts")}>
        <AlertTriangle aria-hidden="true"/>{countLabel(issues.length,"active alert")} · View alerts
      </button>}
      {!!panels.length&&<div className="overview-layout">
        {panels.map(id=><div key={id} data-panel={id} className={panelClass(id)}>
          {id==="review"?<Review instance={d.reviewNamespace} open={review}/>:
           id==="speeds"?<Transfer d={d}/>:
           id==="attention"?<section className="panel">
          <h3>Needs Attention</h3>
          <DismissedAlerts items={hidden} open={openAlert}/>
          {issues.slice(0, 3).map((e: Row) => (
            <React.Fragment key={occurrenceKey(e)}>
            <div className="notice incident-row">
              <AlertTriangle aria-hidden="true"/>
              <div><IncidentLink item={e} d={d}/> <Severity level={levelName(e)}/>
                <div className="summary-check">{incidentName(e)}</div>
                {e.reason && <small>{e.reason}</small>}
                <IncidentSummary incident={e} now={d.now}/>
              </div>
              <div className="incident-actions">
                {can("activity")&&!!e.journeyItems?.length&&<JourneyButton open={occurrenceKey(e)===expanded}
                  toggle={()=>expand(occurrenceKey(e)===expanded?undefined:occurrenceKey(e))}/>}
                <MonitorIncident item={e}/>
                <QuickActions item={e} reload={reload} ackOnly/>
                <Investigate item={e} alert/>
                <IncidentAction item={e} change={change}/>
              </div>
            </div>
            {occurrenceKey(e)===expanded&&!!e.journeyItems?.length&&
              <AlertJourney incident={e.id} service={e.service} items={e.journeyItems} stamp={d.now} reload={reload}/>}
            </React.Fragment>
          ))}
          {issues.length > 3 && <button className="notice" onClick={()=>go("Alerts")}>View all {issues.length} alerts</button>}
          {can("scheduling")&&!!d.estimates.length && (
            <button className="notice" onClick={() => go("Advisor")}>
              <Clock />
              {countLabel(d.estimates.length,"upcoming RSS pair")} under 5 min apart
            </button>
          )}
          {can("statistics")&&!!d.pairCount && (
            <button className="notice" onClick={() => go("Statistics","overlaps")}>
              <Activity />
              {countLabel(d.pairCount,"RSS overlap")} · last 7 days
            </button>
          )}
          {!issues.length && !hidden.length && !d.estimates.length && !d.pairCount && (
            <p>No alerts need attention.</p>
          )}
          {admin&&!!d.pending && (
            <button className="notice" onClick={() => go("Notifications")}>
              {d.pending} notifications undelivered
            </button>
          )}
        </section>:
           id==="upcoming"?<Upcoming d={d} go={go}/>:
           id==="rss"?<>
             <h2>RSS Sync</h2>
             <TaskTable plain tasks={d.tasks.filter((t: Row) => t.key === "RssSync")} />
           </>:summaries[id as keyof typeof summaries]}
        </div>)}
      </div>}
    </>
  );
}
function Upcoming({d,go}:{d:Row;go:Go}){
  const {can}=useAccess();
  const next=(d.tasks as Row[]).filter(t=>t.next>=d.now&&t.mode!=="Recovery"&&t.interval>0)
    .sort((a,b)=>a.next-b.next).slice(0,5);
  return <section className="panel upcoming">
    <div className="split"><h3>Upcoming Activity</h3>
      <button className="link" onClick={()=>go("Activity Tasks")}>Scheduled Tasks</button>
    </div>
    {!next.length&&<p>No upcoming starts reported.</p>}
    {next.map(t=><button key={t.service+"-"+t.key} disabled={!can("monitoring")} onClick={()=>go("Monitoring/"+t.service)}>
      <time>{time(t.next,true)}</time><strong>{t.name}</strong><span>{t.key}</span>
      <small>{t.mode==="Managed"?"Managed plan":"Native estimate"}</small>
    </button>)}
  </section>;
}
function useViewOrder(){
  const [filters,patch]=useFilters();
  const active=filters.sort&&filters.order?{column:filters.sort,direction:filters.order}:null;
  return {active,select:(column:string)=>patch({sort:column,
    order:active?.column===column&&active.direction==="ascending"?"descending":"ascending"}),
    reset:()=>patch({sort:undefined,order:undefined})};
}
const queueKey=(q:Row)=>q.service+"-"+q.id;
const queueFilters=["Service","Status","Client"] as const;
const allQueueItems={Service:"",Status:"",Client:""};

type ServiceFilter={service?:number;choose:(id?:number)=>void};
function Queue({d,titles,scope,reload,focus,services=d.services}:{
  d:Row;titles?:Row;scope?:ServiceFilter;reload:()=>Promise<void>;focus?:number;services?:Row[];
}) {
  const [open, O] = useState("");
  // Open active warnings in their panel. Handled alerts point to the queue
  // row for restoration without expanding it again on every refresh.
  const [focusRow]=useState(()=>{
    if(!focus||d.journeyWarnings?.some((w:Row)=>w.journey.controls?.some((c:Control)=>
      c.incident===focus&&c.dismissed==null&&c.acknowledged==null)))return;
    return d.queue.find((q:Row)=>q.journey?.controls?.some((c:Control)=>c.incident===focus))
      ?.journey.controls.find((c:Control)=>c.incident===focus)?.evidence;
  });
  const [view,patch]=useFilters();
  const [client,setClient]=useState("");
  const [showFilters,setShowFilters]=useState(false);
  const filters={...allQueueItems,Status:view.status??"",Client:client};
  const [local,setLocal]=useState<number>();
  const {service,choose}=scope??{service:local,choose:setLocal};
  const selection=d.services.find((s:Row)=>s.id===service)?.name??(service?"Removed service":"");
  const {active:order}=useViewOrder();
  const setOrder=(value:ColumnSort|null)=>patch({sort:value?.column,order:value?.direction});
  const active=order?.column==="Title"&&!titles?null:order;
  useEffect(()=>{
    if(!titles&&order?.column==="Title")setOrder(null);
  },[titles,order]);
  function select(column:string){
    setOrder({column,direction:active?.column===column&&active.direction==="ascending"?"descending":"ascending"});
  }
  // Sorting and display share the same source values, before unit conversion or rounding.
  const source=(d.queue as Row[]).map(q=>{
    const t=q.transfer;
    const values={
      Service:q.name,Item:Number(q.id),Title:titles?.[q.service]?.[q.id]||null,
      Status:q.status,Progress:t?.progress??q.progress??null,Download:t?.speed??null,
      "Time Left":t?.eta>=0&&t.eta<8640000?t.eta:null,Client:q.client||null
    };
    return {q,values,key:queueKey(q)};
  });
  const filterValue=(value:string|number|null)=>String(value??"Unmatched");
  const filtered=!!service||queueFilters.some(field=>!!filters[field]);
  const filteredRows=source.filter(({q,values})=>(!service||q.service===service)&&queueFilters.every(field=>
    !filters[field]||filters[field]===filterValue(values[field])));
  const rows=ordered(filteredRows,active,row=>row.values);
  const index=rows.findIndex(row=>row.key===open);
  const selected=rows[index]?.q;
  useEffect(() => { if (index < 0 && open) O(""); }, [index, open]);
  return (
    <>
      {service&&!d.services.some((s:Row)=>s.id===service)&&<p className="warning">Removed service. Reset to include all services.</p>}
      <button className="filter-toggle" aria-expanded={showFilters} onClick={()=>setShowFilters(!showFilters)}>Filters</button>
      <div className={"queue-filters"+(showFilters?" expanded":"")} role="group" aria-label="Queue filters">
        {queueFilters.map(field=><ChoiceFilter key={field} label={field}
          options={source.map(row=>filterValue(row.values[field]))} value={field==="Service"?selection:filters[field]}
          onChange={value=>field==="Service"?choose(d.services.find((s:Row)=>s.name===value)?.id):
            field==="Client"?setClient(value):patch({status:value})}/>)}
        <button type="button" disabled={!filtered&&!active} onClick={()=>{choose(undefined);setClient("");patch({status:undefined,sort:undefined,order:undefined})}}
          title="Clear filters and restore the original order"><RotateCcw/> Reset</button>
        <span role="status">{rows.length} of {countLabel(source.length,"item")}</span>
      </div>
      <p>Only exact, unique download IDs are linked.</p>
      <JourneyWarnings warnings={d.journeyWarnings} services={services} stamp={d.now}
        service={service} titles={titles} queue={d.queue} reload={reload} focus={focus}/>
      {d.services.some((s: Row) => s.stats.truncated) && (
        <p className="warning">
          Results limited by the collection window. Some items may be unmatched.
        </p>
      )}
      <div className="queue-table">
      <Table
        heads={["Service","Item",...(titles?["Title"]:[]),"Status","Progress","Download","Time Left","Client"]}
        sorting={{active,select}}
        compact={{kind:"queue",fold:["Download","Client","Title"]}}
        rowKeys={rows.map(row=>row.key)}
        rows={rows.map(({q,values,key:k}) => {
          const p=values.Progress;
          return [
            values.Service,
            "#"+q.id,
            ...(titles ? [values.Title??"—"] : []),
            <div className={q.warning ? "warn" : ""}>
              {q.warning ? "⚠ " : ""}
              {(!q.journey||q.journey.stage.toLowerCase()!==String(values.Status).toLowerCase())&&values.Status}
              <CurrentStage summary={q.journey} focus={focusRow!=null&&q.journey?.controls?.some((c:Control)=>c.evidence===focusRow)} open={open===k} toggle={()=>O(k===open?"":k)}/>
            </div>,
            p == null ? (
              "—"
            ) : (
              <>
                <progress max="1" value={p} /> {Math.round(p * 100)}%
              </>
            ),
            speed(values.Download),
            dur(values["Time Left"]),
            filterValue(values.Client),
          ];
        })}
        empty={filtered?"No items match these filters":"No items in connected *arr queues"}
        detail={selected ? {index, content: (
        <section className="panel journey" id="queue-journey" aria-label="Download Journey">
          <h3>Download Journey · #{selected.id} {titles?.[selected.service]?.[selected.id]}</h3>
          <p>
            {selected.client
              ? "Matched to " +
                selected.client +
                " · " +
                selected.transfer.status
              : "No unique torrent match"}
          </p>
          {selected.journey?.controls?.map((c:Control)=>
            <ItemActions key={c.evidence} control={c} reload={reload}/>)}
          {selected.journey&&<JourneyStages service={selected.service} target={{item:selected.id}} stamp={d.now} row={selected} services={services}/>}
          <DataTable name="Download Journey" key={open}
            heads={["Time", "Event"]}
            rows={[
              ...(selected.steps || []),
              ...(selected.transfer?.finished > 0
                ? [
                    {
                      at: selected.transfer.finished,
                      action: "Download complete",
                    },
                  ]
                : []),
            ]
              .sort((a, b) => a.at - b.at)
              .map((e) => [dateCell(e.at), e.action])}
          />
        </section>
        )} : undefined}
      />
      </div>
      {d.services.some((s:Row)=>s.kind==="qBittorrent")&&<><h2>Download Clients</h2>
      <DataTable name="Download Clients"
        heads={["Service", "Connection", "Downloading", "Upload", "Download"]}
        rows={d.services
          .filter((s: Row) => s.kind === "qBittorrent" && s.online)
          .map((s: Row) => [
            s.name,
            s.stats.connection,
            s.stats.active,
            rateCell(s.stats.up),
            rateCell(s.stats.down),
          ])}
      /></>}
    </>
  );
}
const statisticsKeys=Object.keys(statViews) as StatView[];
const statisticsDescriptions:Record<StatView,string>={
  overlaps:"See when RSS syncs ran at the same time and how long they overlapped.",
  tasks:"Review task counts, average durations and the longest runs by service.",
  transfers:"Track download and upload speeds and the amount of data transferred.",
  events:"Explore activity by event type, service and hour.",
  alerts:"Review alert counts, unresolved issues and recovery times.",
  compare:"Compare two periods and check how much of each period was observed.",
  performance:"Review response times, task durations, failures and unusual changes.",
  reports:"Generate a report, schedule deliveries and edit saved reports.",
  configuration:"Review when settings changed and compare revisions.",
  annotations:"Mark events and time ranges to explain changes in your charts.",
};

function StatisticsIndex({open}:{open:(key:StatView)=>void}) {
  const {metric,admin,can}=useAccess();
  return <nav className="statistics-index" aria-label="Statistics pages">
    {statisticsKeys.filter(metric).map(key=><div key={key}>
      <a href={"#view?page=Statistics&metric="+key} aria-describedby={"about-"+key}
        onClick={event=>{
          if(event.metaKey||event.ctrlKey||event.shiftKey||event.altKey||event.button!==0)return;
          event.preventDefault();open(key);
        }}>{statViews[key]}</a>
      <p id={"about-"+key}>{key==="reports"&&!admin?(can("generate")?"Generate a summary for your selected services.":"Review measurements for your services."):statisticsDescriptions[key]}</p>
    </div>)}
  </nav>;
}

function Statistics({d,view,setView,revision,reload}:{d:Row;reload:()=>Promise<void>;view:StatView;setView:(view:StatView,revision?:number)=>void;revision?:number}) {
  const {admin,can}=useAccess();
  const {options,update}=React.useContext(ViewState);
  const [filters,patch]=useFilters();
  const service=String(options.service||"");
  const setService=(value:string)=>update({service:Number(value)||undefined});
  const direction=filters.direction??"down";
  const alertType=filters.alert??"";
  const alertOrder=useTableOrder();
  const classic=["tasks","events","alerts","transfers","overlaps"].includes(view);
  const overlaps=view==="overlaps";
  const overlapRange=useRange("7d",false,undefined,overlaps);
  const observations=useRange("24h",false,undefined,classic&&!overlaps);
  const range=overlaps?overlapRange:observations;
  const span=range.span;
  const source="statistics?metric="+view+"&"+(service?"service="+service+"&":"")
      +(view==="alerts"&&alertType?"alert="+encodeURIComponent(alertType)+"&":"");
  const url=classic&&span?source+interval(span)+"&heatmap=true":undefined;
  const result=useHistory<Row>(url);
  const data=result?.data;
  const types=new Set<string>(data?.alertTypes||[]);
  if(alertType)types.add(alertType);
  const eligibleServices = d.services.filter((s:Row) => {
    if (view==="alerts"||overlaps) return true;
    if (view==="events") return mediaManagers.includes(s.kind);
    return view==="transfers" ? s.kind==="qBittorrent" : taskSources.includes(s.kind);
  });
  return <>
    {view==="compare"&&<Compare d={d} revision={revision}/>}
    {view==="performance"&&<Performance d={d}/>}
    {view==="reports"&&!admin&&<PersonalReports d={d} generate={can("generate")}/>}
    {view==="reports"&&admin&&<ScheduledReports d={d} reload={reload} view={selection=>{setView("compare");update(selection)}}/>}
    {view==="configuration"&&<Configuration d={d} compare={at=>setView("compare",at)}/>}
    {view==="annotations"&&<Annotations d={d}/>}
    {classic&&<section className="hourly-statistics">
      <div className="stat-controls">
        <PeriodChoice range={range}/>
        <label>Service<select value={service} onChange={e=>setService(e.target.value)}>
          <option value="">All services</option>
          {eligibleServices.map((s:Row)=><option key={s.id} value={s.id}>{s.name}</option>)}
          {service&&!eligibleServices.some((s:Row)=>String(s.id)===service)&&<option value={service}>Removed service</option>}
        </select></label>
        {view==="alerts" && <>
          <label>Alert type<select value={alertType} onChange={e=>patch({alert:e.target.value})}>
            <option value="">All types</option>
            {Array.from(types).map(type=><option key={type}>{type}</option>)}
          </select></label>
          <button className="reset-stats" disabled={!alertType&&!service&&!alertOrder.active}
            onClick={()=>{setService("");patch({alert:undefined});alertOrder.reset()}}><RotateCcw/> Reset</button>
        </>}
        {view==="transfers" && <label>Heatmap<select value={direction} onChange={e=>patch({direction:e.target.value})}>
          <option value="down">Download</option><option value="up">Upload</option>
        </select></label>}
      </div>
      <RangeDetails range={range} retention="31 days of minute coverage and transfers · 90 days of tasks, events and closed alerts"/>
      {span&&<>
        {result?.error?<p role="alert" className="warning">{result.error} Try Refresh.</p>:
          data?<HourlyResults key={url} full={data} span={span} metric={view} service={service}
            direction={direction} source={source} alertOrder={alertOrder} services={d.services}/>:
            <p role="status">Loading statistics…</p>}
      </>}
    </section>}
  </>;
}

const timelineRanges=[1,6,12,24,168];
function ActivityTasks({d,advisor=false,focus,events,selected=[],choose}:{
  d:Row;advisor?:boolean;focus?:Extract<Route,{kind:"Timeline"}>;events?:EventScope;
  selected?:number[];choose?:(ids:number[])=>void;
}) {
  const sources=d.services.filter((s:Row)=>taskSources.includes(s.kind));
  const missing=selected.filter(id=>!sources.some((s:Row)=>s.id===id));
  const selection=selected.filter(id=>!missing.includes(id)).join(",");
  // An empty services parameter means all services. Never widen a saved filter after removal.
  const unavailable=!!selected.length && !selection;
  const {locked,lock}=React.useContext(ViewState);
  const [flags,patch]=useFilters();
  const [filter,edit]=useState(flags.rss?"RssSync":"");
  function F(value:string){edit(value);patch({rss:value==="RssSync"})}
  const [pinned,pin]=useState(focus);
  const [hours,H]=useState(()=>focus?timelineRanges.find(h=>h*3600>=focus.end-focus.start)??168:1);
  const [stamp]=useState(d.now);
  const until=pinned?Math.min(stamp,Math.ceil((pinned.start+pinned.end+hours*3600)/2)):null;
  const [step,S]=useState("5");
  const [planned,setPlanned]=React.useContext(BackupWindows);
  const [windows,W]=useState(planned);
  const [invalid,warn]=useState(false);
  const [scenario,apply]=useState({step:"5",windows:planned});
  const range=useRange("1h",false,undefined,!advisor&&(!pinned||!!locked));
  const span=range.span;
  const timeline=span?interval(span):!locked&&until!=null?"hours="+hours+"&until="+until:undefined;
  const url=unavailable?undefined:advisor?"schedule?"+new URLSearchParams({hours:String(hours),...scenario}):
    timeline?"timeline?"+timeline+"&"+new URLSearchParams({services:selection,windows:planned}):undefined;
  const response=useHistory<Row>(url,advisor?d.now:0);
  const evidenceHours=span?timelineRanges.find(n=>n*3600>=span.seconds)??168:hours;
  const data=response?.data;
  const error=response?.error;
  const show=(t:Row)=>(t.key??t.task).toLowerCase().includes(filter.toLowerCase()) ||
    t.name.toLowerCase().includes(filter.toLowerCase());
  const matching=!unavailable&&!!data;
  const runs:Row[]=matching?data!.runs.filter(show):[];
  const matches=pinned&&runs.some(r=>r.id===pinned.id&&r.start===pinned.start&&r.end===pinned.end);
  const titles=useEventTitles(events,runs.filter(isImportEvent));
  const eligible:Row[]=data?.coverage?.filter((t:Row)=>t.eligible)||[];
  const mins=(v:number)=>displayValue(v,(v/60).toFixed(2)+" min");
  return <>
    <div className="split task-tools">
      <h2>{advisor?"Schedule Advisor":"Task Timeline"}</h2>
      <div className="inline">
        {!advisor&&<>{pinned&&<button onClick={()=>pin(undefined)}>Clear run selection</button>}
        <button onClick={()=>{F("");choose?.([])}}>All Tasks</button>
        <button onClick={()=>F("RssSync")}>RSS</button>
        <input aria-label="Task filter" placeholder="Filter by service or task" value={filter} onChange={e=>F(e.target.value)}/></>}
        {advisor||pinned&&!locked?<select aria-label="History window" value={hours} onChange={e=>H(Number(e.target.value))}>
          {(advisor?[1,6,12,24]:timelineRanges).map(h=><option key={h} value={h}>{h} h</option>)}
        </select>:<PeriodChoice range={range} history/>}
      </div>
    </div>
    {error&&<p role="alert" className="warning">{error}</p>}
    {!advisor&&<>
      {(!pinned||locked)&&<RangeDetails range={range} retention="90 days of tasks and events · 31 days of minute coverage"/>}
      <fieldset className="service-picker"><legend>Services · Leave unchecked for all</legend>
        {sources.map((s:Row)=><label className="check" key={s.id}>
          <input type="checkbox" checked={selected.includes(s.id)}
            onChange={e=>choose?.(e.target.checked?[...selected,s.id]:selected.filter(id=>id!==s.id))}/>
          {s.name}</label>)}
        {missing.map(id=><label className="check" key={id}>
          <input type="checkbox" checked onChange={()=>choose?.(selected.filter(value=>value!==id))}/>
          Removed service #{id}</label>)}
      </fieldset>
      {missing.length>0&&<p role="status" className="warning">
        A selected service is no longer available. Choose another service or select All Tasks to include all services.
      </p>}
    {data && matching && <>
      {pinned && <p>Selected interval · {time(pinned.start,true)} – {time(pinned.end,true)} · {data.tz}.
        {!matches&&" Outside the current filters or retained history."}</p>}
      {planned && <p>Planned backup windows · {planned} · {data.tz}. These windows cannot confirm a backup ran.</p>}
      {(data.limited||data.gaps>0) && <p className="warning">
        {data.limited&&"Limited history. "}{data.gaps>0&&<>Collection gaps · {data.gaps}. </>}Coverage may be incomplete.</p>}
      <Timeline key={JSON.stringify([hours,filter,selection,until,range.period])} data={{...data,hours:evidenceHours,forecasts:data.forecasts?.filter(show)}}
        runs={runs} initial={matches?pinned?.id:undefined} titles={titles} onWindow={(start,end)=>lock({start,end})}/>
      <AnnotationTrack start={data.start} end={data.end} services={d.services} selected={selected}/>
    </>}
    <h2>Recent runs · latest 25 in view</h2>
    <DataTable name="Recent runs" key={"recent-"+!!titles}
      compact={{kind:"runs",fold:["Finished","Duration","Import title"],toggle:"Result"}}
      rowKeys={runs.slice(0,25).map(r=>r.service+":"+r.id+":"+r.start)}
      heads={["Service","Task","Started","Finished","Duration","Result",...(titles?["Import title"]:[])]}
      action={{column:"Task",render:i=>runs[i].source?<small>{runs[i].source}</small>:<Investigate item={runs[i]} hours={evidenceHours}/>}}
      rows={runs.slice(0,25).map((r:Row)=>[r.name,r.task,dateCell(r.start),dateCell(r.end),
        r.source&&r.start===r.end?"Point":durationCell(r.end-r.start),r.result,
        ...(titles?[isImportEvent(r)?eventTitle(titles,r):null]:[])])}/>
    </>}
    {advisor&&<>
    {d.estimates.map((o:Row,i:number)=><p key={i} className="warning">
      {o.a} and {o.b} are expected to start {dur(o.secs)} apart.
    </p>)}
    <section className="panel advisor">
      <h3>Simulate RSS staggering</h3>
      <p>All services · {d.tz}. Each successive RSS service in name order gets one additional delay.
        Managed starts follow saved minutes and skip blackouts. Other RSS tasks use native timers.
        Simulated delays skip managed starts that land in a blackout. This preview never changes schedules.</p>
      <form className="scenario" onSubmit={e=>{
        e.preventDefault();
        if(!validWindows(windows)){warn(true);return}
        warn(false);
        setPlanned(windows.trim());
        apply({step,windows:windows.trim()});
      }}>
        <label>Step in minutes<input type="number" min="0" max="60" required value={step} onChange={e=>S(e.target.value)}/></label>
        <label>Daily backup windows<input placeholder="01:00-03:00, 13:00-13:30" maxLength={128}
          value={windows} aria-invalid={invalid} onChange={e=>{W(e.target.value);warn(false)}}/></label>
        <button className="primary">Simulate</button>
      </form>
      {invalid&&<p role="alert" className="warning">Enter daily windows as HH:MM-HH:MM, separated by commas.
        Choose different start and end times. The last valid preview still applies.</p>}
      <small>Simulated backup windows also appear in Trickplay and Timeline in this tab.</small>
      {data && <>
        {data.earliest && <p>Earliest sample · {time(data.earliest,true)} · {data.tz}</p>}
        <p>Preview · {data.step} min step · {data.windows||"No backup windows"} · {eligible.length}/{data.coverage.length} tasks projected</p>
        <DataTable name="Schedule comparison" heads={["Period","Service overlap","During backup"]} rows={[
          ["Observed · last "+data.hours+" h",mins(data.observed.concurrent),data.windows?mins(data.observed.backup):"—"],
          ...[["Active · next 24 h",data.baseline,eligible.length],
              ["Native only · simulated",data.native,data.coverage.some((r:Row)=>r.native)],
              ["Staggered · simulated",data.scenario,data.coverage.some((r:Row)=>r.proposed)]].map(([label,v,known])=>
            [label,known?mins(v.concurrent):"—",known&&data.windows?mins(v.backup):"—"])
        ]}/>
        <p>Minutes with at least two services running, or at least one during a backup. Each second counts once.
          Recent duration estimates use the median of up to seven days of observations. Unknown schedules are excluded.</p>
        <details><summary>Projection details · {data.coverage.length} tasks</summary>
          <DataTable name="Projection details" heads={["Service","Task","Samples","Median","Basis","Next","Native only","Offset","Proposed"]} rows={data.coverage.map((t:Row)=>[
            t.name,t.task,t.samples,durationCell(t.seconds),t.source,dateCell(t.next),dateCell(t.native),t.next?displayValue(t.offset,"+"+t.offset/60+" min"):"—",dateCell(t.proposed)
          ])}/>
        </details>
      </>}
    </section>
    </>}
  </>;
}

type CheckResult = { ok: boolean; message: string; capabilities?:Row };

function testStatus(kind:string,response:Row) {
  return response.partial ? " · Partial collection" :
    missingMetrics(kind,response.capabilities) ? " · Some metrics unavailable" : "";
}

function ServiceTests({ instances,show }: { instances: Row[];show:boolean }) {
  const enabled = instances.filter(s => s.enabled);
  const [results, setResults] = useState<Record<number, CheckResult>>({});
  const [running, setRunning] = useState(false);
  const [finished, setFinished] = useState("");
  const active = React.useRef(true);
  useEffect(() => {
    active.current = true;
    return () => { active.current = false; };
  }, []);

  async function testAll() {
    if (running || !enabled.length) return;
    setRunning(true);
    setFinished("");
    setResults({});
    const queue = [...enabled];
    async function worker() {
      while (active.current && queue.length) {
        const { id, kind, name, url } = queue.shift()!;
        let result: CheckResult;
        try {
          // Omitting the key uses the saved credential on the server.
          const response = await api("services/test", { id, kind, name, url });
          if (!response.version && !(kind==="Byparr" && response.capabilities?.features?.length))
            throw Error("Unexpected API response");
          result = { ok: true, message: "Connected"+testStatus(kind,response), capabilities:response.capabilities };
        } catch (e) {
          result = { ok: false, message: e instanceof Error ? e.message : "Test failed" };
        }
        if (active.current) setResults(old => ({ ...old, [id]: result }));
      }
    }
    await Promise.all(Array.from({ length: Math.min(3, enabled.length) }, worker));
    if (active.current) {
      setFinished(time(Math.floor(Date.now() / 1000)));
      setRunning(false);
    }
  }

  const done = Object.values(results);
  const passed = done.filter(r => r.ok).length;
  return (
    <>
    <section className="service-tests" aria-label="Connection tests">
      <div className="split">
        <button type="button" className="primary inline" disabled={running || !enabled.length}
          onClick={testAll}><Activity size={17} aria-hidden="true" /> Test All</button>
        <span role="status">
          {!enabled.length ? "No enabled services to test."
            : running ? `Testing… ${done.length} of ${enabled.length}`
            : finished ? `Tested ${finished} · ${passed} connected · ${done.length - passed} failed`
            : "Check all enabled services without saving changes."}
        </span>
      </div>
      {(running || finished) && (
        <>
          <ul>
            {enabled.map(s => {
              const result = results[s.id];
              return <li key={s.id}>
                {s.name} · <span className={!result ? "" : result.ok ? "ok" : "warn"}>
                  {result?.message ?? "Pending"}
                </span>
              </li>;
            })}
          </ul>
          <small>Service cards update separately when the collector runs.</small>
        </>
      )}
    </section>
    {show&&<>
      <p>Feature checks use the same read-only requests as collection. Test All shows temporary results until you leave Services.</p>
      {instances.map(s=><React.Fragment key={s.id}>
        {results[s.id]&&!results[s.id].ok&&<p className="warning">{s.name} · Test failed. Showing the collector’s last check.</p>}
        <Capabilities service={s} report={results[s.id]?.capabilities}/>
      </React.Fragment>)}
      {!instances.length&&<p>Add a connection to check its capabilities.</p>}
    </>}
    </>
  );
}

function connectionHint(kind:string, error:string) {
  if (error==="Authentication failed" || error==="Invalid Jellyfin API key") {
    const location=kind==="qBittorrent"?"Preferences → WebUI → API Key":
      kind==="Jellyfin"?"Dashboard → Advanced → API Keys":"Settings → General → Security → API Key";
    const key=kind==="Byparr"?"":` Check the API Key in ${kind} under ${location}.`;
    return " Check the URL, base path and access permissions."+key+" Retry Test.";
  }
  if (/^(Connection |Invalid address|HTTP \d+ from service|Unexpected API response)/.test(error))
    return " Check the URL, port, base path, network and certificate from the Insightarr container. Retry Test.";
  return "";
}

function ServiceDialog({
  s:initial,
  close,
  update,
}: {
  s: Row;
  close: () => void;
  update: () => Promise<Row | undefined>;
}) {
  const [s,setBase]=useState(initial);
  const [conflict,setConflict]=useState<{current?:Row;removed?:boolean}>();
  const [keep,setKeep]=useState({name:false,enabled:false,key:false});
  const comparison=React.useRef<HTMLHeadingElement>(null);
  const nameInput=React.useRef<HTMLInputElement>(null);
  const [kind, K] = useState(s.kind || services[0]),
    [name, N] = useState(s.name || kind),
    [url, U] = useState(s.url || "");
  const [key, A] = useState(""),
    [enabled, E] = useState(s.enabled !== 0),
    [msg, M] = useState(""),
    [busy, B] = useState(false);
  const [report,setReport]=useState<Row>();
  const modal=React.useRef<HTMLDialogElement>(null);
  React.useLayoutEffect(()=>{
    const box=modal.current!;
    box.showModal();
    return ()=>box.close();
  },[]);
  const keyless = kind === "Byparr";
  const locked = s.scheduled && ["Managed","Recovery"].includes(s.scheduleMode);
  const credentialsChanged = !!key.trim() || enabled !== (s.enabled !== 0);
  const dirty = !s.id || name.trim() !== s.name || credentialsChanged;
  const affectsDry = s.scheduled && s.scheduleMode==="Dry Run";
  const current=conflict?.current;
  const blocked=current?.scheduled&&["Managed","Recovery"].includes(current.scheduleMode);
  const frozen=locked||busy||!!conflict;
  const changes=[
    {id:"name",label:"Name",saved:current?.name,draft:name.trim(),edited:name.trim()!==s.name},
    {id:"enabled",label:"Collection",saved:current?.enabled?"Enabled":"Disabled",
      draft:enabled?"Enabled":"Disabled",edited:enabled!==(s.enabled!==0)},
    ...(!keyless&&key.trim()?[{id:"key",label:"API Key",saved:"Stored key",draft:"New key (hidden)",edited:true} as const]:[])
  ] as const;
  React.useLayoutEffect(()=>{
    if(conflict&&!busy)comparison.current?.focus();
  },[conflict,busy]);
  async function review(){
    B(true);
    setReport(undefined);
    try{
      const data=await update();
      const latest=data?.services.find((item:Row)=>item.id===s.id);
      setKeep({name:false,enabled:false,key:false});
      setConflict({current:latest,removed:!!data&&!latest});
      M(!data?"Could not refresh the service. Your draft is still open.":
        latest?"Service changed. Compare the saved values with your draft.":
        "This service was removed. Your draft is still open. Cancel to leave.");
    }finally{B(false)}
  }
  function reconcile(){
    if(!current||blocked||busy)return;
    const discard=changes.some(row=>row.edited&&row.draft!==row.saved&&!keep[row.id]);
    if(discard&&!confirm("Discard the unselected draft changes and continue with the selected values?"))return;
    if(!keep.name)N(current.name);
    if(!keep.enabled)E(current.enabled!==0);
    if(!keep.key)A("");
    setBase(current);
    setConflict(undefined);
    M("Review the form. No changes have been saved.");
    requestAnimationFrame(()=>nameInput.current?.focus());
  }
  const act = async (action: string) => {
    if (busy || conflict || (action!=="test" && (locked || (action==="save"&&!dirty)))) return;
    if (action === "delete" && !confirm("Remove service and its history?"+(affectsDry?" A new RSS rehearsal will be required.":"")))
      return;
    B(true);
    M("");
    setReport(undefined);
    try {
      const r =
        action === "delete"
          ? await api("service/" + s.id + "?editVersion=" + encodeURIComponent(s.editVersion), null, "DELETE")
          : await api("services/" + action, {
              kind,
              name,
              url,
              key: keyless ? "" : key,
              enabled,
              id: s.id,
              editVersion: s.editVersion,
            });
      if (action === "test") {
        setReport(r.capabilities);
        M("Connected · " + kind + (r.version?" "+r.version:" · Version unknown")+
          testStatus(kind,r)+" · Tested "+time(Date.now()/1000,true));
      }
      else {
        close();
        update();
      }
    } catch (e: any) {
      if (s.id && (e.status===404 || (e.status===409 && e.message.startsWith("Service changed.")))) {
        await review();
        return;
      }
      M(e.message + connectionHint(kind,e.message) + (action==="test"?" · Tested "+time(Date.now()/1000,true):""));
    } finally {
      B(false);
    }
  };
  return (
    <dialog ref={modal} className="service-dialog" aria-labelledby="service-title"
      onCancel={e=>{e.preventDefault();if(!busy)close()}}>
      <form
        className="modal panel"
        onChange={() => {if(!conflict)M("");setReport(undefined)}}
        onSubmit={(e) => {
          e.preventDefault();
          act("save");
        }}
      >
        <div className="split">
          <h2 id="service-title">{s.id ? "Edit" : "Add"} Service</h2>
          <button type="button" disabled={busy} onClick={close} aria-label="Close dialog">
            <X />
          </button>
        </div>
        <label>
          Service
          <select
            disabled={!!s.id||busy}
            value={kind}
            onChange={(e) => {
              K(e.target.value);
              N(e.target.value);
              A(""); // Never carry a draft credential into another integration.
            }}
          >
            {services.map((v) => (
              <option key={v}>{v}</option>
            ))}
          </select>
        </label>
        <label>
          Name
          <input ref={nameInput} required disabled={frozen} value={name} onChange={(e) => N(e.target.value)} />
        </label>
        <label>
          URL
          <input
            type="url"
            disabled={!!s.id||busy}
            placeholder="https://service.example"
            required
            value={url}
            onChange={(e) => U(e.target.value)}
          />
        </label>
        {!keyless && <label>
          API Key
          <input
            type="password"
            autoComplete="new-password"
            required={!s.id}
            disabled={frozen} placeholder={s.id ? "Leave empty to keep current key" : "Required"}
            value={key}
            onChange={(e) => A(e.target.value)}
          />
        </label>}
        <p>
          Use a trusted service URL. Include the port and base path.{" "}
          {keyless ? <>Insightarr adds <code>/metrics</code>. No API key is needed.</> :
            "Keys are encrypted on the server."}
        </p>
        <label className="check">
          <input
            type="checkbox"
            disabled={frozen} checked={enabled}
            onChange={(e) => E(e.target.checked)}
          />{" "}
          Enable collection
        </label>
        {searchServices.includes(kind)&&<p>
          {kind} monitoring is read-only. Saving leaves RSS schedules unchanged.
          {!enabled && " Collection will be disabled. Existing history is kept."}
        </p>}
        {s.id&&!locked&&<small>Service type and URL are fixed. Use Add Service for a different endpoint.</small>}
        {locked&&<p className="warning">RSS control is locked. Restore native timers under Settings → Scheduling before editing this service. You can still test the saved connection.</p>}
        {affectsDry&&credentialsChanged&&<p className="warning">Changing the key or collection state invalidates this rehearsal. Start a new Dry Run after saving.</p>}
        <p
          role="status"
          className={msg.startsWith("Connected") ? "ok" : "warn"}
        >
          {busy ? "Checking…" : msg}
        </p>
        {conflict&&<section className="service-conflict" aria-labelledby="conflict-heading">
          <h3 id="conflict-heading" ref={comparison} tabIndex={-1}>Review changes</h3>
          {current?<><p>Keep the saved values unless you select a draft change. Continue editing updates this form only.</p>
            <div className="comparison-grid">
              <strong>Field</strong><strong>Saved</strong><strong>Your draft</strong>
              {changes.map(row=><React.Fragment key={row.id}>
                <span>{row.label}</span><span>{row.saved}</span>
                <div>{row.draft}
                  {row.edited&&row.draft!==row.saved&&!blocked&&<label className="check">
                    <input type="checkbox" checked={keep[row.id]} aria-label={"Keep my "+row.label}
                      onChange={event=>setKeep({...keep,[row.id]:event.target.checked})}/> Keep mine
                  </label>}
                </div>
              </React.Fragment>)}
            </div>
            {blocked?<p className="warning">RSS control now locks this service. Cancel and review Scheduling.</p>:
              <button type="button" disabled={busy} onClick={reconcile}>Continue editing</button>}
          </>:<p>{conflict.removed?"The removed connection cannot be updated.":"Check the connection and retry the refresh."}</p>}
          <button type="button" disabled={busy} onClick={review}>Refresh saved values</button>
        </section>}
        {report&&<details><summary>Test capabilities</summary>
          <Capabilities service={{kind,name}} report={report}/>
        </details>}
        <div className="split">
          <div>
            <button type="button" disabled={busy||!!conflict} onClick={() => act("test")}>
              Test
            </button>{" "}
            {s.id && (
              <button
                type="button"
                className="warn"
                disabled={frozen}
                onClick={() => act("delete")}
              >
                Remove
              </button>
            )}
          </div>
          <div>
            <button type="button" disabled={busy} onClick={close}>
              {s.id&&!dirty?"Close":"Cancel"}
            </button>{" "}
            <button className="primary" disabled={frozen||!dirty}>
              Save
            </button>
          </div>
        </div>
      </form>
    </dialog>
  );
}
type Blackout = {start:string; duration:number; custom?:boolean};
const durationChoices=[5,10,15,20,25,30,45,60,90,120,180,240,360,480,720];
function clockMinute(value:string){
  const [h,m]=value.split(":").map(Number);
  return h*60+m;
}
function clockLabel(value:number){
  const n=value%1440;
  return [Math.floor(n/60),n%60].map(v=>String(v).padStart(2,"0")).join(":");
}
function scheduleIdentity(data:Row){
  return JSON.stringify([data.version,data.mode,data.tz,data.planTz,data.rows.map((r:Row)=>[r.service,r.name])]);
}
function timerIdentity(data:Row){
  return JSON.stringify([scheduleIdentity(data),data.rows.filter((r:Row)=>r.selected)
    .map((r:Row)=>[r.service,r.native,r.fallback,data.original?.[r.service]])]);
}
function scheduleDraft(data:Row):Row{
  const blackouts:Blackout[]=data.windows.trim()?data.windows.split(",").map((part:string)=>{
    const [start,end]=part.trim().split("-");
    const duration=(clockMinute(end)-clockMinute(start)+1440)%1440;
    return {start,duration,custom:!durationChoices.includes(duration)};
  }):[];
  return {...data,blackouts,identity:scheduleIdentity(data)};
}
function blackoutSpec(rows:Blackout[]){
  return rows.map(({start,duration})=>start+"-"+clockLabel(clockMinute(start)+duration)).join(",");
}
function BlackoutEditor({rows,disabled,change}:{
  rows:Blackout[];disabled:boolean;change:(rows:Blackout[])=>void
}){
  const modify=(index:number,patch:Partial<Blackout>)=>
    change(rows.map((item,i)=>i===index?{...item,...patch}:item));
  return <section className="blackouts" aria-label="Daily blackouts">
    <div className="split">
      <h3>Daily blackouts</h3>
      {!disabled&&<button type="button" disabled={rows.length>=16}
        onClick={()=>change([...rows,{start:"",duration:20}])}><Plus/> Add blackout</button>}
    </div>
    {!rows.length&&<p>No daily blackouts.</p>}
    {rows.map(({start,duration,custom},i)=>{
      const end=clockMinute(start)+duration;
      const hours=Math.floor(duration/60);
      const minutes=duration%60;
      return <fieldset key={i} disabled={disabled} aria-label={"Blackout "+(i+1)}>
        <div className="blackout-controls">
          <label>Start time
            <input type="time" required step={60} value={start}
              onChange={e=>modify(i,{start:e.target.value})}/>
          </label>
          <label>Duration
            <select value={custom?"custom":String(duration)} onChange={e=>
              modify(i,e.target.value==="custom"?{custom:true}:{duration:Number(e.target.value),custom:false})}>
              {durationChoices.map(m=><option key={m} value={m}>{m%60===0?m/60+" h":m+" min"}</option>)}
              <option value="custom">Custom…</option>
            </select>
          </label>
          {!disabled&&<button type="button" title="Remove blackout" aria-label={"Remove blackout "+(i+1)}
            onClick={()=>change(rows.filter((_,pos)=>pos!==i))}><X/></button>}
        </div>
        {custom&&<div className="blackout-custom">
          <label>Hours<select value={hours} onChange={e=>modify(i,{duration:Number(e.target.value)*60+minutes})}>
            {Array.from({length:24},(_,n)=><option key={n}>{n}</option>)}
          </select></label>
          <label>Minutes<select value={minutes} onChange={e=>modify(i,{duration:hours*60+Number(e.target.value)})}>
            {Array.from({length:60},(_,n)=><option key={n}>{n}</option>)}
          </select></label>
        </div>}
        <div className="blackout-end" aria-live="polite">
          {!start?"Choose a start time":!duration?<span className="warning">Choose at least 1 minute</span>:
            <>Resumes at <strong>{clockLabel(end)}</strong>{end>=1440?" next day":""}</>}
        </div>
      </fieldset>
    })}
    {!!rows.length&&<p>Slots at the start time are skipped. The end time is included in the schedule.</p>}
  </section>
}

const scheduleHelp: Record<string,string> = {
  Off: "Keep RSS Sync enabled and leave native intervals unchanged. Select services, choose start minutes, enable Dry Run and save to rehearse.",
  "Dry Run": "Insightarr records decisions without sending RSS commands or changing timers. Applications keep running their own searches. Backup intervals are proposals.",
  Managed: "Insightarr saved the original intervals and automatically set and checked the backups. Manual timer changes can block dispatch. Use Edit Schedule to remove selected minutes. Pause Scheduling restores originals and starts a fresh Dry Run for changes to services, blackouts or new minutes.",
  Recovery: "Dispatch stopped during a change or an incomplete restore. Check each timer below. Replace any invalid API keys, test the connections, then select Restore Native Timers. A successful restore starts a fresh Dry Run."
};
const intervalText=(minutes:number)=>minutes==null?"—":minutes+" min";

function ScheduleStatus({data,stale}:{data:Row;stale:boolean}){
  const summary=data.summary||{};
  const progress=data.mode==="Dry Run"&&summary.rehearsal;
  const rows=data.rows.filter((r:Row)=>r.selected);
  return <>
    <p>{scheduleHelp[data.mode]}</p>
    {data.mode!=="Off"&&<>
      <section className="plan-summary" aria-label="Schedule summary">
        <div><small>Last confirmed success</small>{summary.lastName} {time(summary.lastSuccess,true)}</div>
        <div><small>{data.mode==="Dry Run"?"Next simulated start":"Next planned start"}</small>{summary.nextName} {time(summary.nextStart,true)}</div>
        <div><small>Daily blackouts</small>{data.windows||"None"}</div>
        <div><small>{stale?"Last recorded checks":progress?"Fresh native readings":"Verified timers"}</small>{summary.verified}/{summary.total}</div>
      </section>
      {progress&&<section className="panel rehearsal">
        <div className="split"><strong>Dry Run · {Math.min(100,Math.floor(progress.elapsed*100/progress.minimum))}%</strong>
          <span className={progress.eligible&&!stale&&!data.blocked?"ok":"warn"}>{stale?"Status unavailable":data.blocked?"Activation blocked":progress.remaining?"Rehearsal in progress":progress.eligible?"Ready for live checks":"Activation pending"}</span></div>
        <progress value={Math.min(progress.minimum,progress.elapsed)} max={progress.minimum} aria-label="Rehearsal progress"/>
        <div>{dur(progress.elapsed)} elapsed · {dur(progress.remaining)} remaining · {progress.recorded} of {progress.expected??"?"} decisions</div>
        <p>{Object.entries(progress.counts).map(([outcome,n])=>outcome+" · "+n).join("  /  ")||"Waiting for the first decision"}</p>
        {progress.reasons.map((reason:string)=><div className="warn" key={reason}>{reason}</div>)}
        <small>Activation checks live intervals and requires idle RSS tasks. Wait at least a minute after completion and avoid imminent starts.</small>
      </section>}
      <details className="timer-checks" open={rows.some((r:Row)=>r.issue||!["Observed","Verified"].includes(r.state))}>
        <summary>Native timer checks · {data.mode==="Recovery"?"Restoration":"Collection results"}</summary>
        <div className="timer-grid">
          {rows.map((r:Row)=><div key={r.service}>
            <strong>{r.name}</strong> · <span className={!stale&&["Verified","Restored","Observed"].includes(r.state)?"ok":"warn"}>{stale?"Last reading · ":""}{r.state}</span>
            <div>{progress?"Candidate original":"Original"} {intervalText(progress?r.native:r.original)} · Observed {intervalText(r.native)}</div>
            <div>{progress?"Proposed backup":"Backup"} {intervalText(r.fallback)}</div>
            <small>Last observed start · {time(r.lastStart,true)}</small>
            {r.origin==="Managed"&&<small>Next planned start · {time(r.next,true)}</small>}
            <small>{r.origin==="Managed"?"Backup due":"Native due"} · {r.origin==="Recovery"?"Uncertain":time(r.nativeDue,true)}</small>
            <small>{progress?"Last observed":"Last verified"} · {time(r.verifiedAt,true)}</small>
            {r.issue&&<div className="warn">{r.issue}</div>}
          </div>)}
        </div>
        {progress&&<small>Dry Run uses the latest reading as the candidate original. Activation requires an original of at least 10 min, below the calculated backup, and a backup of at most 120 min.</small>}
      </details>
      <small>Last confirmed success uses completed RSS commands matching an observed run, regardless of trigger. Every selected service must be ready. If one is unavailable the slot is skipped without retrying.</small>
    </>}
  </>
}

function SchedulePreview({result,rows}:{result:Row;rows:Row[]}){
  const minutes=(list:number[])=>list.map(m=>String(m).padStart(2,"0")).join(", ");
  return <section className="rss-preview" aria-label="Schedule preview">
    <h3>Schedule preview</h3>
    <ScheduleWarnings {...result}/>
    <div className="plan-compare">
      {[result.current,result].map((item,i)=><div key={i}>
        <strong>{i?"Proposed":"Current"}</strong>
        <p>{item.hourly} slots per hour · {item.spacing} min minimum spacing</p>
        <p>{item.daily} runs per normal day · {item.skipped} skipped</p>
        {result.rows.map((r:Row)=><p key={r.service}>
          <b>{rows.find(s=>s.service===r.service)?.name}</b><br/>
          {minutes(i?r.minutes:r.current)}<br/>Backup {i?r.after:r.before} min
        </p>)}
      </div>)}
    </div>
    <p className="ok">Spacing, services and timers verified. Availability is checked again on apply.</p>
  </section>
}

function Scheduling({d:dashboard,tab,setTab,compare,configuration}:{
  d:Row;tab:string;setTab:(tab:string)=>void;compare:(at:number)=>void;configuration:()=>void
}){
  const sequence=React.useRef(0);
  const [editing,setEditing]=useState(false);
  const [preview,setPreview]=useState<Row>();
  const [confirm,setConfirm]=useState("");
  const [reviewed,setReviewed]=useState("");
  const [data,setData]=useState<Row>();
  const [edit,setEdit]=useState<Row>();
  const [status,message]=useState("");
  const [busy,setBusy]=useState(false);
  const [failure,setFailure]=useState("");
  const [received,stamp]=useState<number>();
  const {refresh}=React.useContext(HistoryView);
  const read=React.useRef<AbortController|null>(null);
  function receivedSchedule(d:Row){
    setData(d);stamp(Date.now()/1000);setFailure("");
  }
  async function load(){
    read.current?.abort();
    const request=read.current=new AbortController();
    const current=++sequence.current;
    const timeout=window.setTimeout(()=>request.abort(),12000);
    try {
      const d=await api("rss",undefined,"GET",request.signal);
      if(current!==sequence.current)return;
      receivedSchedule(d);
      if(d.blocked){
        setConfirm(action=>action==="pause"?action:"");
        setPreview(undefined);
      }
    }catch{
      if(current!==sequence.current)return;
      setFailure("Schedule refresh failed. Saved values and timer checks may be out of date.");
      setConfirm(action=>action==="pause"?action:"");
      setPreview(undefined);
    }finally{window.clearTimeout(timeout)}
  }
  useEffect(()=>{
    if(busy)return;
    load();
    const timer=setInterval(load,15000);
    return ()=>{++sequence.current;read.current?.abort();clearInterval(timer)}
  },[refresh,busy]);
  // A second operator may change even a blocked plan while a restore prompt is open.
  const invalidated=!!confirm&&!!data&&reviewed!==timerIdentity(data);
  useEffect(()=>{
    if(!invalidated)return;
    setConfirm("");setPreview(undefined);
    message("The schedule or timer readings changed. Review the current values before confirming again.");
  },[invalidated]);
  const problem=failure&&<div className="warning" role="alert">{failure} <button disabled={busy} onClick={load}>Retry schedule</button></div>;
  if(!data)return problem||<p role="status">Loading schedule…</p>;
  // An untouched form always reflects the latest saved plan and current instances.
  const draft=edit??scheduleDraft(data);
  const managed=data.mode==="Managed";
  const recovery=data.mode==="Recovery";
  const locked=managed||recovery;
  const stale=draft.identity!==scheduleIdentity(data);
  const blocked=!!data.blocked||!!failure;
  const checking=busy||stale;
  const canEdit=managed&&editing&&!checking&&!blocked&&!confirm;
  const incomplete=draft.blackouts.some((r:Blackout)=>!r.start||!r.duration);
  const windows=incomplete?"":blackoutSpec(draft.blackouts);
  const config=(rows:Row[])=>rows.filter(r=>r.selected).map(({service,minutes})=>({service,minutes}));
  const changed=incomplete||windows!==data.windows.replace(/\s/g,"")||draft.mode!==data.mode||
    JSON.stringify(config(draft.rows))!==JSON.stringify(config(data.rows));
  const projection=changed&&!incomplete&&!stale&&!confirm&&(!locked||canEdit)?
    JSON.stringify({version:draft.version,enabled:managed||draft.mode==="Dry Run",
      windows:managed?draft.windows:windows,rules:config(draft.rows)}):"";
  const reset=()=>{
    setEdit(undefined);setEditing(false);setConfirm("");setPreview(undefined);message("");
  };
  const update=(patch:Row)=>{
    setPreview(undefined);setConfirm("");message("");
    const next={...draft,...patch};
    const clean=next.mode===data.mode&&blackoutSpec(next.blackouts)===data.windows.replace(/\s/g,"")&&
      next.rows.every((row:Row,i:number)=>row.minutes===data.rows[i]?.minutes&&row.selected===data.rows[i]?.selected);
    setEdit(clean?undefined:next);
  };
  const originals=Object.fromEntries(data.rows.filter((r:Row)=>r.selected).map((r:Row)=>[r.service,r.native]));
  const review=(action:string)=>{setReviewed(timerIdentity(data));setConfirm(action);message("")};
  async function control(action:string){
    if(busy||invalidated||!data||(action!=="pause"&&(stale||blocked))||(action==="activate"&&!data.summary?.rehearsal?.eligible))return;
    setBusy(true);message("");
    try{
      const payload:Row={action,version:action==="pause"?data.version:draft.version};
      if(action==="test"||action==="apply")payload.draft={version:draft.version,enabled:true,
        windows:draft.windows,rules:config(draft.rows)};
      if(action==="activate")payload.original=originals;
      const result=await api("rss/control",payload);
      if(action==="test"||action==="previous"){
        setEdit(draft);setPreview(result);review(action==="test"?"apply":"restore");
      }else{
        receivedSchedule(result);reset();
        message(action==="pause"?"Native intervals restored. Dry Run started.":"Managed schedule active.");
      }
    }catch(e:any){
      setPreview(undefined);setConfirm("");message(e.message);
    }finally{setBusy(false)}
  }
  const change=(row:Row,patch:Row)=>update({rows:draft.rows.map((r:Row)=>r===row?{...r,...patch}:r)});
  async function save(){
    if(incomplete||!changed||checking||locked||failure)return;
    setBusy(true);
    try{
      const d=await api("rss",{version:draft.version,enabled:draft.mode==="Dry Run",windows,
        rules:config(draft.rows)});
      receivedSchedule(d);reset();message("Schedule saved");
    }catch(e:any){message(e.message)}
    finally{setBusy(false)}
  }
  return <>
    <div className="stat-tabs" role="group" aria-label="Scheduling views">
      {scheduleTabs.map(t=>
        <button key={t} aria-pressed={tab===t} disabled={busy} onClick={()=>setTab(t)}>{t}</button>)}
    </div>
    {problem}
    <small>Schedule received · {time(received,true)}</small>
    <ScheduleWarnings {...data}/>
    {tab==="Advisor"&&<><ActivityTasks d={dashboard} advisor/><ScheduleReplay d={dashboard} schedule={data}/></>}
    {tab==="Schedule"&&dashboard.operatingMode&&dashboard.operatingMode!=="scheduling"?
      <section className="panel mode-settings">
        <h3>{dashboard.operatingMode==="demo"?"Demo Mode":"Monitoring only"}</h3>
        <p>RSS control is unavailable. Use Advisor to compare schedules or replay recorded activity.</p>
        {data.rows.map((r:Row)=><p key={r.service}>{r.name} · Native interval {r.native==null?"unknown":r.native+" min"}
          {r.selected&&" · Saved minutes "+r.minutes}</p>)}
      </section>:tab==="Schedule"&&<div className="rss">
    <div className="split"><h3>Fixed RSS schedule</h3>
      <strong className="rss-mode">{data.mode} · {data.tz}</strong></div>
    <ScheduleStatus data={data} stale={!!failure}/>
    {recovery&&dashboard.me.role==="Administrator"&&<Recovery onRefresh={load}/>}
    {data.rows.some((r:Row)=>r.selected&&!r.ready)&&<p className="warning">A scheduled service has changed or lacks recent RSS task data. Check Services before proceeding.</p>}
    {!!data.missing && <p className="warning">A scheduled service is disabled or missing. Check Services.</p>}
    <div className="rss-grid">
      <section className="panel">
        <h3>Hourly start minutes</h3>
        <p>Allow at least 5 minutes between services and 10 minutes per service.</p>
        {!draft.rows.length && <p>Connect an RSS service under Settings / Services.</p>}
        {draft.rows.map((r:Row)=><div className="rss-rule" key={r.service}>
          <label className="check"><input type="checkbox" checked={r.selected} disabled={locked||checking||!!confirm}
            onChange={e=>change(r,{selected:e.target.checked})}/>{r.name}</label>
          <input aria-label={r.name+" minutes"} value={r.minutes} disabled={(locked&&!canEdit)||checking||!!confirm||!r.selected}
            onChange={e=>change(r,{minutes:e.target.value})}/>
        </div>)}
        <BlackoutEditor rows={draft.blackouts} disabled={locked||checking||!!confirm} change={blackouts=>update({blackouts})}/>
        {changed&&!locked&&!stale&&<p role="status" className="warning">
          Unsaved changes. {incomplete?"Complete the blackout or cancel the draft.":
            draft.mode==="Dry Run"?data.mode==="Dry Run"?
              "Saving restarts the 12-hour Dry Run review.":"Saving starts a 12-hour Dry Run review.":
              data.mode==="Dry Run"?"Saving stops Dry Run.":"Scheduling stays off after saving."}
          {" "}Native timers stay unchanged.
        </p>}
        {projection&&<DraftPreview key={projection} minute={Math.floor(dashboard.now/60)} request={projection}/>}
        {!locked && <div className="split">
          <label className="check"><input type="checkbox" checked={draft.mode==="Dry Run"} disabled={busy||stale||!!confirm}
            onChange={e=>update({mode:e.target.checked?"Dry Run":"Off"})}/>Enable Dry Run</label>
          <div className="rss-actions">
            {edit&&!stale&&!confirm&&<button disabled={busy} onClick={reset}>Cancel</button>}
            <button className="primary" disabled={checking||!!failure||incomplete||!changed}
              onClick={save}><Save/> Save Schedule</button>
          </div>
        </div>}
        {stale?<div className="rss-actions"><div className="warning" role="alert">
          The schedule or available services changed. Your draft is still shown above.
          Reload Schedule discards it and loads the saved plan.
          <div>Current services · {data.rows.map((r:Row)=>r.name).join(", ")||"None"}</div></div>
          <button disabled={busy||!!failure} onClick={reset}>Reload Schedule</button></div>:<>
          {managed&&!editing&&!confirm&&<div className="rss-actions">
            <button disabled={busy||blocked} className="primary" onClick={()=>{setEditing(true);message("")}}>Edit Schedule</button>
            {data.previous&&<button disabled={busy||blocked} onClick={()=>control("previous")}>Restore Previous Schedule</button>}
          </div>}
          {data.mode==="Dry Run"&&!changed&&!confirm&&<>
            <p>Activation requires 12 hours of verified decisions and healthy services. Earliest review {time(data.since+43200,true)}.</p>
            <button disabled={busy||blocked||!data.summary?.rehearsal?.eligible||!!data.missing}
              onClick={()=>review("activate")}>Activate Managed</button>
          </>}
          {preview&&<SchedulePreview result={preview} rows={data.rows}/>}
        </>}
          {(managed||(recovery&&dashboard.me.role==="Administrator"))&&confirm!=="pause"&&(!confirm||stale)&&
            <div className="rss-actions"><button disabled={busy} onClick={()=>{setPreview(undefined);review("pause")}}>
              {managed?"Pause Scheduling":"Restore Native Timers"}</button></div>}
          {(confirm==="pause"||(!stale&&confirm==="activate"))&&<div className="rss-preview">
            <strong>{confirm==="pause"?"Restore native intervals and start a new Dry Run?":"Activate this verified schedule?"}</strong>
            {confirm==="pause"&&!!edit&&<p>Restoring timers discards this draft.</p>}
            {data.rows.filter((r:Row)=>r.selected).map((r:Row)=><div key={r.service} className="split">
              <span>{r.name}</span><span>{r.native??"?"} → {confirm==="pause"?data.original?.[r.service]:r.fallback} min</span>
            </div>)}
          </div>}
          {(confirm==="pause"||(!stale&&(editing||confirm)))&&<div className="rss-actions">
            <button disabled={busy} onClick={()=>confirm==="pause"?setConfirm(""):reset()}>Cancel</button>
            {!confirm&&editing&&<button disabled={busy||blocked||!changed} onClick={()=>control("test")}>Test Schedule</button>}
            {confirm&&<button className="primary" disabled={busy||invalidated||(confirm!=="pause"&&blocked)||(confirm==="activate"&&!data.summary?.rehearsal?.eligible)} onClick={()=>control(confirm)}>
              {confirm==="apply"?"Apply Changes":confirm==="restore"?"Confirm Restore":confirm==="activate"?"Confirm Activation":"Confirm Pause"}
            </button>}
          </div>}
        {status&&<p role="status" className={/^(Schedule saved|Native intervals restored|Managed schedule active)/.test(status)?"ok":"warning"}>{status}</p>}
      </section>
      <section className="panel">
        <h3>Upcoming slots · Saved schedule</h3>
        <p>{data.mode} · {data.since?"Saved "+time(data.since,true):"No saved schedule"}</p>
        {data.upcoming.map((r:Row)=><div key={r.due} className="rss-slot">
          <time>{time(r.due,true)}</time><strong>{r.name}</strong>
          <span className={r.excluded?"warning":""}>{r.excluded?"Blackout":recovery?"Suspended":data.mode}</span>
        </div>)}
        {!data.upcoming.length&&<p>No scheduled runs.</p>}
        <div className="rss-help">
          <h3>Native RSS timers are your backup</h3>
          <p>Keep RSS Sync enabled. A native timer is the built-in scheduler in Radarr, Sonarr or Whisparr. Insightarr calculates backup intervals automatically.</p>
          <p>Longest gap on a normal local day + 15 min. A 30 min gap gives 45 min. One skipped start can extend the gap to 60 min and the backup to 75 min.</p>
          <p>Clock changes can extend a gap. A service may run its own RSS search before the next planned start. Backup intervals stay unchanged.</p>
          <p>Blackouts only suppress Insightarr starts. Independent timers and manual searches can still run.</p>
          {data.rows.some((r:Row)=>r.selected)&&<>
            <strong>Saved schedule · {recovery?"Suspended backup":managed?"Backup":"Proposed backup"} intervals</strong>
            {data.rows.filter((r:Row)=>r.selected).map((r:Row)=><div className="split" key={r.service}>
              <span>{r.name}</span><span>{r.fallback-15} min gap → {r.fallback} min backup</span>
            </div>)}
          </>}
        </div>
      </section>
    </div>
    </div>}
    {tab==="History"&&<div className="rss">
    {dashboard.me.role==="Administrator"&&<div><button onClick={configuration}>Configuration History</button></div>}
    <details className="rss-history">
      <summary>Schedule History</summary>
      {!data.history?.length&&<p>New schedule changes will appear here.</p>}
      {data.history?.map((h:Row,i:number)=><div key={i}>
        <strong>{time(h.at,true)} · {h.action} · {h.mode}</strong>
        <p>{h.rows.map((r:Row)=>(data.rows.find((s:Row)=>s.service===r.service)?.name??r.kind)+" "+
          r.minutes.map((m:number)=>String(m).padStart(2,"0")).join(",")+(r.interval?" ("+r.interval+" min)":"")).join(" · ")}</p>
        <p>Blackouts · {h.windows||"None"}</p>
        {h.at>=dashboard.now-365*86400&&<button onClick={()=>compare(h.at)}>Compare 24 hours before and after</button>}
      </div>)}
    </details>
    <h3>Decision history</h3>
    <p>Up to 200 recent decisions. Decision delay measures how late Insightarr checked a slot.
      Submitted means the command was accepted. See System → Status for execution evidence.</p>
    <div className="decision-table">
      <Table heads={["Scheduled","Service","Decision","Decision delay"]}
        compact={{kind:"decisions",fold:["Decision delay"],toggle:"Decision"}}
        empty="No decisions recorded yet."
        rowKeys={data.recent.map((r:Row)=>r.service+":"+r.due)}
        rows={data.recent.map((r:Row)=>[time(r.due,true),r.name,
          <span className={["Would run","Submitted","Blackout"].includes(r.outcome)?"muted":"warn"}>
            {r.outcome}{r.observed?" · Matching run observed":""}
          </span>,dur(r.seen-r.due)])}/>
    </div>
    {dashboard.me.role==="Administrator"&&<SchedulerHealth stamp={dashboard.now}/> }
  </div>}
  </>
}

function AdministratorMenu({go, logout}:{go:Go; logout:()=>void}) {
  const {user}=useAccess();
  const label=user.display||(user.role==="Administrator"&&user.username==="admin"?"Administrator":user.username);
  const [open, setOpen] = useState(false);
  const container = React.useRef<HTMLDivElement>(null);
  useEffect(() => {
    function close(e: PointerEvent) {
      if (!container.current?.contains(e.target as Node)) setOpen(false);
    }
    function key(e: KeyboardEvent) {
      if (e.key === "Escape") setOpen(false);
    }
    document.addEventListener("pointerdown", close);
    document.addEventListener("keydown", key);
    return () => {
      document.removeEventListener("pointerdown", close);
      document.removeEventListener("keydown", key);
    };
  }, []);
  const select = (page:string) => { setOpen(false); go(page); };
  return <div ref={container} className="account-menu">
    <button aria-label={label} aria-expanded={open} onClick={()=>setOpen(!open)}>
      <UserRound/> <span>{label}</span> <ChevronDown/>
    </button>
    {open && <div className="options">
      <small>{user.username} · {user.role}</small>
      <button onClick={()=>select("My Account")}><UserRound/> My Account</button>
      <button onClick={()=>select("Preferences")}><Settings/> Preferences</button>
      {user.local&&<button onClick={()=>select("Change Password")}><KeyRound/> Change Password</button>}
      <button onClick={()=>select("Active Sessions")}><Monitor/> Active Sessions</button>
      <hr/>
      <button onClick={logout}><LogOut/> Sign Out</button>
    </div>}
  </div>;
}

function PasswordForm({updated,temporary=false}:{updated:()=>void;temporary?:boolean}) {
  const [error,setError] = useState("");
  const [success,setSuccess] = useState("");
  const [busy,setBusy] = useState(false);
  const [score,setScore] = useState(0);
  const [generation,reset] = useState(0);
  function assess(e:React.FormEvent<HTMLFormElement>) {
    setError(""); setSuccess("");
    const input=e.target as HTMLInputElement;
    if(input.name!=="password") return;
    const value=input.value, n=Array.from(value).length;
    const repeated=/(.)\1{3}/u.test(value) || /^(.{1,8})\1+$/u.test(value);
    const simple=repeated || new Set(value).size < 6 || /password|qwerty|123456|insightarr/i.test(value);
    setScore(n===0?0:n<12||simple?1:n<16?2:n<22?3:4);
  }
  async function submit(e:React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (busy) return;
    const values=new FormData(e.currentTarget);
    const current=String(values.get("current")),password=String(values.get("password"));
    const confirm=String(values.get("confirm")), revoke_others=values.has("revoke_others");
    if (Array.from(password).length<12 || Array.from(password).length>256)
      return setError("Use 12 to 256 characters.");
    if (confirm!==password) return setError("Passwords do not match.");
    if (password===current) return setError("Choose a different password.");
    setBusy(true);setError("");setSuccess("");
    try {
      const response=await api("account/password",{current,password,confirm,revoke_others:temporary||revoke_others});
      bindSession(response.privacySession);
      clearTitleChoices();
      reset(n=>n+1);setScore(0);
      setSuccess(revoke_others?"Password changed. Other sessions signed out.":"Password changed. Other sessions remain signed in.");
      updated();
    } catch (err:any) {setError(err.message);}
    finally {setBusy(false);}
  }
  return <form key={generation} className="panel security-form" onInput={assess} onSubmit={submit}>
    <h3>Change Password</h3>
    <SecretField name="current" label="Current password" setup={false}/>
    <SecretField name="password" label="New password" setup/>
    <div className="strength" data-score={score} aria-live="polite">
      <meter min={0} max={4} low={2} high={3} optimum={4} value={score}/>
      <small>{["Strength estimate","Weak","Fair","Good","Strong"][score]}</small>
    </div>
    <small id="pw-length">Use 12 to 256 characters. Choose a long, unique password.</small>
    <SecretField name="confirm" label="Confirm new password" setup/>
    {!temporary&&<label className="check"><input type="checkbox" name="revoke_others" defaultChecked/>Sign out all other sessions</label>}
    {error && <p className="warn" role="alert">{error}</p>}
    {success && <p className="ok" role="status">{success}</p>}
    <button className="primary" disabled={busy}><KeyRound/> {busy?"Saving…":"Change Password"}</button>
  </form>;
}

function Account({page,go,preferences}:{page:string;go:Go;preferences:React.ReactNode}) {
  const {user,demo,page:allowed}=useAccess();
  const [data,setData] = useState<Row>();
  const [error,setError] = useState("");
  async function refresh() {
    try { setData(await api("account"));setError(""); }
    catch (e:any) {setError(e.message);}
  }
  useEffect(()=>{
    refresh();
    const timer=setInterval(refresh,15000);
    return ()=>clearInterval(timer);
  },[]);
  async function revoke(ref:string) {
    if(!confirm(ref==="others"?"Sign out every other session?":"Sign out this session?")) return;
    try {
      await api("account/sessions/"+ref,null,"DELETE");
      await refresh();
    } catch(e:any) {setError(e.message);}
  }
  const tab=page==="General"?(user.local?"Change Password":"My Account"):page;
  return <section className="account">
    {page==="General"&&<>{preferences}<h2>Security</h2></>}
    <nav aria-label="Account settings">
      {["My Account","Preferences","Subscriptions","Change Password","Active Sessions"].filter(t=>allowed(t)).map(t=>
        <button key={t} aria-current={tab===t?"page":undefined} onClick={()=>go(t)}>{t}</button>)}
    </nav>
    {error && <p className="warning">{error}</p>}
    {tab==="My Account" && data && <section className="panel profile">
      <h3><UserRound/> {user.display||user.username}</h3>
      <dl>
        <dt>Username</dt><dd>{user.username}</dd>
        <dt>Role</dt><dd>{user.role}</dd>
        <dt>Authentication method</dt><dd>{user.local?"Local account":"OpenID Connect"}</dd>
        <dt>Last password change</dt><dd>{data.changed?time(data.changed,true):"No change recorded"}</dd>
        <dt>Active sessions</dt><dd>{data.sessions.length}</dd>
        <dt>Session lifetime</dt><dd>12 hours</dd>
      </dl>
    </section>}
    {tab==="My Account"&&!demo&&<OidcAccount/>}
    {tab==="Subscriptions"&&<Subscriptions/>}
    {tab==="Preferences"&&<>{preferences}
      <p>Overview layout, saved views, favorites, supported filters and review checkpoints follow your account.
        Use Customize on Overview to arrange your panels. Search text stays in this tab.</p>
      {allowed("Overview")&&<button onClick={()=>go("Overview")}>Overview</button>}
    </>}
    {tab==="Change Password"&&user.local&&<PasswordForm updated={refresh}/>}
    {tab==="Active Sessions" && data && <>
      <div className="split session-summary">
        <p>Sessions expire after 12 hours. Activity includes automatic dashboard refreshes.</p>
        <button disabled={data.sessions.length<2} onClick={()=>revoke("others")}>Sign Out Other Sessions</button>
      </div>
      <Sessions own list={data.sessions} revoke={revoke}/>
    </>}
  </section>;
}

function History({d,titles}:{d:Row;titles?:Row}){
  return (
    <DataTable name="History" key={"history-"+!!titles}
      heads={["Time", "Service", "Event", ...(titles ? ["Title"] : [])]}
      rows={d.events.map((r: Row) => [
        dateCell(r.at),
        r.name,
        r.action,
        ...(titles ? [titles[r.service]?.[r.remote] || "—"] : []),
      ])}
    />
  );
}
function Playback({d,titles}:{d:Row;titles?:Row}){
  return (
    <>
      <p>
        Jellyfin sessions · paused sessions excluded. Viewer
        identities and titles are never stored.
      </p>
      <DataTable name="Now Playing" key={"playing-"+!!titles}
        heads={["Server", "Playing", "Transcoding", "Last checked", ...(titles ? ["Titles"] : [])]}
        rows={d.services
          .filter((s: Row) => s.kind === "Jellyfin")
          .map((s: Row) => [
            s.name,
            s.stats.playing ?? "—",
            s.stats.transcoding ?? "—",
            dateCell(s.checked),
            ...(titles ? [titles[s.id]?.join(" · ") || "—"] : []),
          ])}
      />
    </>
  );
}

function SharedActivity({page,d,titles,scope}:{page:string;d:Row;titles?:Row;scope:ServiceFilter}){
  const service=String(scope.service??"");
  const history=page==="History", playback=page==="Now Playing";
  const options=d.services.filter((s:Row)=>playback?s.kind==="Jellyfin":
    (history?mediaManagers:taskSources).includes(s.kind));
  const rows=d.services.filter((s:Row)=>!service||String(s.id)===service);
  const range=useRange("7d",false,undefined,history);
  const span=range.span;
  const result=useHistory<Row>(history&&span?"view?"+interval(span)+(service?"&service="+service:""):undefined);
  return <>
    <div className="stat-controls">
      {history&&<PeriodChoice range={range}/>}
      <label>Service<select value={service} onChange={e=>scope.choose(Number(e.target.value)||undefined)}>
        <option value="">All services</option>
        {options.map((s:Row)=><option key={s.id} value={s.id}>{s.name}</option>)}
        {service&&!rows.length&&<option value={service}>Removed service</option>}
      </select></label>
    </div>
    {history?<>
      <RangeDetails range={range} retention="90 days of events · Latest 150 entries in this selection"/>
      {span&&<>
        {result?.error?<p role="alert" className="warning">{result.error}</p>:
          result?.data?<History d={result.data} titles={titles}/>:<p>Loading history…</p>}
        <AnnotationTrack start={span.start} end={span.end} services={d.services} selected={service?[Number(service)]:[]}/>
      </>}
    </>:playback?<Playback d={{services:rows}} titles={titles}/>:<>
      <h2>Scheduled Tasks</h2>
        <p>Current schedules reported by connected applications. See Settings → Scheduling for RSS controls.</p>
        <TaskTable tasks={d.tasks.filter((t:Row)=>!service||String(t.service)===service)}/>
      </>}
  </>;
}

function AlertsPage(props:React.ComponentProps<typeof IncidentList>&{occurrence?:string}){
  const {locked,options,lock}=React.useContext(ViewState);
  const range=useRange("24h",false,undefined,!!locked||!!options.period);
  const span=range.span;
  const focus=props.incidentId&&props.occurrence?"incident="+props.incidentId+"&occurrence="+props.occurrence:"";
  const scoped=!!locked||!!options.period;
  const query=span?[interval(span),focus].filter(Boolean).join("&"):scoped?"":focus;
  const result=useHistory<Row>(query?"view?"+query:undefined,props.d.now);
  return <>
    {!scoped&&<button className="customize-button" onClick={()=>lock({start:props.d.now-86400,end:props.d.now})}>Lock time range</button>}
    {scoped&&<RangeDetails range={range} retention="Incidents active in the selected window · 90 days of closed history"/>}
    {(scoped||focus)&&!result?.data?(result?.error?<p role="alert">{result.error} <button onClick={props.showAll}>Show all alerts</button></p>:<p>Loading incidents…</p>):
      <IncidentList {...props} d={scoped||focus?result!.data!:props.d}/>}
  </>;
}

function Backup({stamp}:{stamp:number}){
  const [busy,setBusy]=useState(false);
  const [status,setStatus]=useState("");
  const [error,setError]=useState("");
  async function create(){
    if(busy)return;
    setBusy(true);setError("");setStatus("");
    try {setStatus("Created "+(await api("backup",{})).file)}
    catch(e:any){setError("Could not confirm the backup. Check /config/backups before retrying. "+e.message)}
    finally{setBusy(false)}
  }
  return <>
    <p>Last automatic backup · {time(stamp,true)}</p>
    <button className="primary" disabled={busy} onClick={create}><HardDrive/> Back Up Now</button>
    {(busy||status)&&<p role="status">{busy?"Creating snapshot…":status}</p>}
    {error&&<p role="alert" className="warning">{error}</p>}
    <p>Seven database snapshots are retained in /config/backups. A snapshot contains encrypted fields,
      but the SQLite file itself is not encrypted. Store the complete snapshot and matching /config/secret.key
      in an encrypted archive. See the restore guide before replacing live data.</p>
  </>;
}

function Dashboard({logout,codes,initial,onChange}:{
  logout:()=>void;codes:string[];initial:Row;onChange:(data:Row)=>void
}) {
  const {user,admin,can,page:allowed,metric:allowedMetric}=useAccess();
  const filters=React.useRef(initial.preferences?.filters??{});
  const savingFilters=React.useRef(Promise.resolve());
  const [filterError,filterWarning]=useState(false);
  const [start]=useState(()=>{
    const restored=restorePage(codes);
    return restored.page==="Overview"&&!allowed("Overview")?{...restored,page:"My Account",detail:undefined}:restored;
  });
  const [options,setOptions]=useState<Selection>(start.options??{});
  const [nested,nest]=useState<Selection>({});
  function update(patch:Selection){
    setOptions(previous=>({...previous,...patch}));
    const key=page==="Statistics"?metric:page;
    if(!patch.filters||!key||!["Queue","Alerts","Timeline","transfers","alerts","compare"].includes(key))return;
    // Keep service labels, free text, client names and media references out of preferences.
    const values=safeFilters(patch.filters,alertCodes);
    filters.current={...filters.current,[key]:values};
    const body={filters:filters.current};
    const ref=initial.me.id;
    savingFilters.current=savingFilters.current.then(async()=>{
      if(ref!==user.id||!mounted.current)return;
      try{await api("preferences",body);filterWarning(false)}
      catch{filterWarning(true)}
    });
  }
  const mounted=React.useRef(true);
  useEffect(()=>()=>{mounted.current=false},[]);
  const {locked,lock:setLock,warning}=useTimeLock();
  const [snapshot,sample]=useState<Bounds>();
  const [entry,reset]=useState(0);
  const stack=React.useRef(new Map<number,{trail:PageRoute[];base:number;parent:Navigation;nested:Selection;scroll?:number}>());
  const serial=React.useRef(Date.now());
  const pending=React.useRef<{entry:number;detail:boolean;replace?:boolean}|undefined>(undefined);
  const [delayed,setDelayed]=useState(false);
  const [retry,retryHistory]=useState(0);
  const base=React.useRef(0);
  function push(detail=false){
    // Keep scroll position in this tab. Commit the new URL and state together
    // once the destination and its initial selectors are available.
    const from=stack.current.get(history.state?.entry??0);
    if(from&&!pending.current)from.scroll=window.scrollY;
    const id=++serial.current;
    pending.current={entry:id,detail};
    if(!detail){base.current=id;reset(n=>n+1);sample(undefined)}
  }
  function lock(value?:Bounds){
    setLock(value);
    if(!value){
      setOptions(prev=>({...prev,period:undefined,fixed:undefined}));
      sample(undefined);reset(n=>n+1);refreshHistory(n=>n+1);
    }
  }
  const [metric,setMetric]=useState<StatView|undefined>(start.metric);
  const [page, G] = useState(start.page),
    [d, D] = useState<Row|undefined>(initial),
    [error, E] = useState(""),
    [dialog, A] = useState<Row | null>(null),
    [menu, T] = useState(false),
    [filter, F] = useState(""),
    [note, N] = useState("");
  const hamburger=React.useRef<HTMLButtonElement>(null);
  const navigation=React.useRef<HTMLElement>(null);
  useEffect(()=>{
    const narrow=window.matchMedia("(max-width: 760px)");
    function resize(){
      if(!narrow.matches)T(false);
      else if(navigation.current?.contains(document.activeElement))hamburger.current?.focus();
    }
    narrow.addEventListener("change",resize);
    return ()=>narrow.removeEventListener("change",resize);
  },[]);
  React.useLayoutEffect(()=>{
    if(!menu)return;
    const items=Array.from(navigation.current?.querySelectorAll<HTMLButtonElement>("button:enabled")??[])
      .filter(item=>item.getClientRects().length);
    (items.find(item=>item.hasAttribute("aria-current"))??items[0])?.focus();
  },[menu]);
  const [groups,setGroups] = useState<Partial<Record<Section,boolean>>>(() => {
    const group=groupFor(start.page);
    return group?{[group]:true}:{};
  });
  const monitoring=page==="Status"||page==="Events";
  const [capabilities,showCapabilities]=useState(!!start.capabilities);
  const [serviceView,setServiceView]=useState<ServiceView|undefined>(start.monitor);
  const [scheduleTab,setScheduleTab]=useState(start.scheduleTab??"Schedule");
  const backupWindows=useState("");
  const [period,setPeriod]=useState<Period|undefined>(start.period);
  const [initialService,setInitialService]=useState<number|undefined>(start.service);
  const [timelineServices,setTimelineServices]=useState<number[]>(start.timelineServices??[]);
  const scope={service:initialService,choose:setInitialService};
  const [alertHours,setAlertHours]=useState(24);
  // Keep the originating view mounted so Back preserves the filters, sort and selected range.
  const [trail,setTrail]=useState<PageRoute[]>(start.detail?[start.detail]:[]);
  const route=trail.at(-1)??(page==="Service Map"?{kind:"Service Map" as const}:undefined);
  const visiblePage=route?.kind==="Monitoring"?"Monitoring/"+route.service:
    route?.kind==="Service Performance"?"Statistics":route?.kind??page;
  const origin=React.useRef<{element:HTMLElement|null;scroll:number}|null>(null);
  function navigate(next:Route) {
    push(true);nest({});
    if(!trail.length)origin.current={element:document.activeElement as HTMLElement,scroll:window.scrollY};
    if(next.kind==="Monitoring")setGroups(old=>({...old,Monitoring:true}));
    if(next.kind==="Timeline"||next.kind==="History")setGroups(old=>({...old,Activity:true}));
    setTrail(previous=>[...previous,next]);
    T(false);
  }
  const isService=page.startsWith("Monitoring/");
  const heading=React.useRef<HTMLHeadingElement>(null);
  const focusPage=React.useRef(false);
  React.useLayoutEffect(()=>{
    if(trail.length)return;
    if(origin.current){
      const {element,scroll}=origin.current;
      origin.current=null;
      if(element?.isConnected && element!==document.body)element.focus({preventScroll:true});
      else heading.current?.focus({preventScroll:true});
      window.scrollTo(0,scroll);
      return;
    }
    if(!focusPage.current)return;
    focusPage.current=false;
    window.scrollTo(0,0);
    heading.current?.focus({preventScroll:true});
  },[page,trail,metric]);
  const [logRef,setLogRef]=useState<string>();
  const isDemo=d?.operatingMode==="demo";
  const accessible=allowed(page,metric)&&(!route||allowed(route.kind==="Monitoring"?"Monitoring/"+route.service:route.kind));
  const [eventFilter,setEventFilter] = useState<Warning>();
  const [incidentId,setIncidentId] = useState(start.incident);
  const [occurrence,identify]=useState(start.occurrence);
  const [incidentError,setIncidentError] = useState("");
  const requestId = React.useRef(0);
  function section(name:Section, Icon:typeof Activity) {
    if(name==="Monitoring"&&!can("monitoring"))return null;
    if(name==="Statistics"&&!allowed("Statistics"))return null;
    if(name!=="Monitoring"&&!sidebarGroups[name].some(child=>allowed(child)))return null;
    const expanded = !!groups[name];
    const current = groupFor(visiblePage) === name;
    if(name==="Statistics")return <div className={"statistics-menu"+(current?" active":"")}>
      <div className="statistics-heading">
        <button className={"section"+(current?" current-section":"")} aria-current={current&&!metric?"page":undefined}
          onClick={()=>go("Statistics")}><Icon/>{name}</button>
        <button className="section" aria-label="Statistics menu" aria-controls="nav-Statistics" aria-expanded={expanded}
          onClick={()=>setGroups(old=>({...old,Statistics:!old.Statistics}))}>
          <ChevronDown className="disclosure" aria-hidden="true"/>
        </button>
      </div>
      <div id="nav-Statistics" hidden={!expanded}>
        {statisticsKeys.filter(allowedMetric).map(key=><button key={key} className={"sub"+(current&&metric===key?" selected":"")}
          aria-current={current&&metric===key?"page":undefined} aria-label={"Statistics / "+statViews[key]}
          onClick={()=>go("Statistics",key)}>{statViews[key]}</button>)}
      </div>
    </div>;
    return <>
      <button className={"section" + (current ? " current-section" : "")}
        aria-controls={"nav-"+name} aria-expanded={expanded}
        onClick={() => setGroups(old=>({...old,[name]:!old[name]}))}>
        <Icon/>{name}
        {name==="Activity" && !expanded && !!d?.queue.length && <b className="count" aria-hidden="true">{d.queue.length}</b>}
        <ChevronDown className="disclosure" aria-hidden="true"/>
      </button>
      <div id={"nav-"+name} hidden={!expanded}>
        {name==="Monitoring"&&d?.services.map((s:Row)=>{
          const id="Monitoring/"+s.id;
          return <button key={id} className={"sub instance-nav"+(visiblePage===id?" selected":"")}
            aria-current={visiblePage===id?"page":undefined} aria-label={s.name} onClick={()=>go(id)}>
            <Mark kind={s.kind}/><span>{s.name}
              {(!s.enabled||!s.online||s.stats.partial)&&<small>{!s.enabled?"Disabled":s.stats.partial?"Partial":"Unavailable"}</small>}
            </span>
          </button>;
        })}
        {name==="Monitoring"&&admin&&d&&!d.services.length&&<button className="sub" onClick={()=>go("Services")}>Connect a service</button>}
        {sidebarGroups[name].filter(child=>allowed(child)&&(child!=="My Account"||!admin)).map(child => nav(child, null, child==="Queue" ? d?.queue.length : undefined))}
      </div>
    </>;
  }
  async function changeIncident(item:Row) {
    setIncidentError("");
    try {
      await dismissOccurrence(item);
      N(item.dismissed == null ? "Alert dismissed · Restore in Alerts" : "Alert restored");
    } catch (e:any) {
      setIncidentError(e.message);
    }
    await reload();
  }
  const [revision,setRevision]=useState<number|undefined>(start.revision);
  const [historyRefresh,refreshHistory]=useState(0);
  const saved=useViews(d?.now);
  const alertCodes=d?.alertCodes??codes;
  const scopedService=page==="Alerts"?(options.service??initialService)||undefined:initialService;
  React.useLayoutEffect(()=>{
    // Reports and search strings never leave memory. Only the current public
    // destination is serialized, even when the previous page remains mounted.
    const parent={page,metric,scheduleTab,capabilities,monitor:serviceView,period,service:scopedService,
      timelineServices,options,incident:incidentId,occurrence,revision};
    const committed=rememberPage({...parent,detail:trail.at(-1)},alertCodes,pending.current);
    setDelayed(!committed);
    if(!committed){
      const timer=window.setTimeout(()=>retryHistory(n=>n+1),1500);
      return ()=>clearTimeout(timer);
    }
    pending.current=undefined;
    const id=history.state?.entry??0;
    const scroll=stack.current.get(id)?.scroll;
    stack.current.set(id,{trail,base:base.current,parent,nested,scroll});
    if(stack.current.size>100)stack.current.delete(stack.current.keys().next().value!);
  },[page,metric,scheduleTab,capabilities,serviceView,period,scopedService,timelineServices,trail,options,nested,incidentId,occurrence,revision,retry]);
  useEffect(()=>{
    history.scrollRestoration="manual";
    let observer:ResizeObserver|undefined;
    let timer:number|undefined;
    function follow(){
      observer?.disconnect();clearTimeout(timer);
      const destination=restorePage(alertCodes);
      pending.current=history.state?.insightarr?undefined:{entry:++serial.current,detail:false,replace:true};
      const frame=pending.current?undefined:stack.current.get(history.state?.entry??0);
      const n=frame?.parent??destination;
      const path=frame?.trail??(destination.detail?[destination.detail]:[]);
      nest(frame?.nested??{});
      const same=frame&&frame.base===base.current;
      if(!same){
        base.current=frame?.base??pending.current?.entry??history.state?.entry??0;
        origin.current=null;
        reset(i=>i+1);sample(undefined);setOptions(n.options??{});
        G(n.page);setMetric(n.metric);setPeriod(n.period);
        setRevision(n.revision);setInitialService(n.service);setIncidentId(n.incident);identify(n.occurrence);
        setTimelineServices(n.timelineServices??[]);setServiceView(n.monitor);
        setScheduleTab(n.scheduleTab??"Schedule");showCapabilities(!!n.capabilities);
        setIncidentError("");setEventFilter(undefined);setAlertHours(24);
        focusPage.current=true;
      }
      if(same&&path.length&&!trail.length)origin.current={element:document.activeElement as HTMLElement,scroll:window.scrollY};
      setTrail(path);T(false);A(null);F("");N("");
      const group=groupFor(n.page);
      if(group)setGroups(old=>({...old,[group]:true}));
      const y=frame?.scroll??0;
      if(!same&&y>0){
        observer=new ResizeObserver(()=>{
          if(document.documentElement.scrollHeight>=y+innerHeight-1){
            window.scrollTo(0,y);observer?.disconnect();
          }
        });
        observer.observe(document.body);
        timer=window.setTimeout(()=>observer?.disconnect(),2500);
      }
    }
    function key(e:KeyboardEvent){
      if(!menu)return;
      if(e.key==="Escape"){T(false);hamburger.current?.focus()}
      if(e.key==="Tab"){
        const items=Array.from(navigation.current?.querySelectorAll<HTMLButtonElement>("button:enabled")??[])
          .filter(item=>item.getClientRects().length);
        const last=items.at(-1);
        if(e.shiftKey&&document.activeElement===hamburger.current){e.preventDefault();last?.focus()}
        else if(!e.shiftKey&&document.activeElement===last){e.preventDefault();hamburger.current?.focus()}
      }
    }
    window.addEventListener("popstate",follow);
    window.addEventListener("keydown",key);
    return ()=>{window.removeEventListener("popstate",follow);window.removeEventListener("keydown",key);
      observer?.disconnect();clearTimeout(timer)};
  },[menu,trail,codes]);
  function back(){
    if(pending.current?.detail){
      pending.current=undefined;
      setTrail(previous=>previous.slice(0,-1));
    }else if(history.state?.detail)history.back();
    else setTrail(previous=>previous.slice(0,-1));
  }
  function go(p: string, initial?:StatView,at?:number) {
    if(p!=="Log Files")setLogRef(undefined);
    push();setOptions({});nest({});
    origin.current=null;
    setTrail([]);
    setAlertHours(24);
    const scoped=/^(Alerts|Queue)\/(\d+)$/.exec(p);
    setInitialService(scoped?Number(scoped[2]):undefined);
    if(scoped)p=scoped[1];
    if(p==="Advisor"||p==="Schedule History"||p==="Scheduling"){
      setScheduleTab(p==="Advisor"?"Advisor":p==="Schedule History"?"History":"Schedule");
      p="Scheduling";
    }
    if(p==="Services")showCapabilities(false);
    setEventFilter(undefined);
    setIncidentId(undefined);identify(undefined);
    if(p==="Statistics"){setMetric(initial);setRevision(at)}
    const preset=filters.current[p==="Statistics"?initial??"":p];
    if(preset&&!scoped)setOptions({filters:safeFilters(preset,alertCodes)});
    if(p!==page)setTimelineServices([]);
    if(p!==page)setServiceView(undefined);
    const group = groupFor(p);
    if (group) setGroups(old=>({...old,[group]:true}));
    setIncidentError("");
    focusPage.current=menu||p!==visiblePage||(p==="Statistics"&&initial!==metric);
    G(p);
    T(false);
    F("");
    N("");
  }
  function openView(value:View){
    const {page:target,service,services,filters,period:window,metric,incident,tab,start,end,beforeStart,beforeEnd}=value;
    go(target==="Monitoring"?"Monitoring/"+service:target,metric);
    setInitialService(target==="Monitoring"||target==="Statistics"?undefined:service);
    setIncidentId(incident);identify(value.occurrence);setTimelineServices(services??[]);
    const preset=target==="Monitoring"&&(window==="24h"||window==="7d");
    setServiceView(target==="Monitoring"?{view:tab??"",hours:window==="7d"?168:24}:undefined);
    setOptions({service:target==="Statistics"?service:undefined,filters,
      period:preset?undefined:window,fixed:start&&end?{start,end,beforeStart,beforeEnd}:undefined});
    if(locked&&window)N("The locked range takes priority. Return to Live to release it.");
  }
  function historyEvents(span:Bounds,service?:number){
    navigate({kind:"History",service,...span});
  }
  const heavy=!route&&["Overview","Events","Queue","Alerts"].includes(page);
  async function reload(){await refreshDashboard(false)}
  async function refreshDashboard(light:boolean) {
    const seq = ++requestId.current;
    try {
      const data = await api(light?"view?light=true":"view");
      if (requestId.current !== seq) return;
      if(!mounted.current)return;
      if(data.me?.id!==user.id||data.me?.revision!==user.revision||data.me?.role!==user.role||
         JSON.stringify(data.me?.permissions)!==JSON.stringify(user.permissions)||
         JSON.stringify(data.me?.services)!==JSON.stringify(user.services)){
        onChange(data);return;
      }
      setZone(data.tz);
      D(data);
      E("");
      return data as Row;
    } catch (e: any) {
      if(requestId.current === seq) E(e.message);
    }
  }
  useEffect(() => {
    refreshDashboard(!heavy&&!!d);
    const i=setInterval(()=>refreshDashboard(!heavy),10000);
    return ()=>clearInterval(i);
  },[heavy]);
  function nav(n: string, I?: any, badge?: number) {
    return (
      <button
        key={n}
        aria-current={visiblePage===n?"page":undefined}
        className={(visiblePage === n ? "selected " : "") + (I ? "" : "sub")}
        onClick={() => go(n)}
      >
        {I && <I />}
        {n==="Activity Tasks"?"Tasks":n}
        {!!badge && <b className="count">{badge}</b>}
      </button>
    );
  }
  const count = d?.services.filter((s: Row) => s.online&&!s.stats.partial).length||0;
  const total = d?.services.filter((s: Row) => s.enabled).length||0;
  useEffect(()=>{
    if(!note)return;
    const id=setTimeout(()=>N(""),5000);
    return ()=>clearTimeout(id);
  },[note]);
  const open = d?.incidents.filter(needsAttention).length;
  const instance=isService?d?.services.find((s:Row)=>"Monitoring/"+s.id===page):undefined;
  const selectedService=route?.kind==="Monitoring" ? d?.services.find((s:Row)=>s.id===route.service)
    : !route ? instance : undefined;
  const selectedView=route?.kind==="Monitoring" ? route.view : serviceView?.view;
  const media=useTitles(d,can("titles")&&can("activity")&&!selectedService?.limited&&accessible&&!isDemo?titleTarget(visiblePage,selectedService,
    selectedService && serviceTabs(selectedService.kind,selectedView).view,route?.kind==="History"?route.service:initialService):undefined);
  const titles=!route&&!isService?media.labels:undefined;
  const events=!route&&!isService?media.events:undefined;
  const savable=isService||(supported.includes(page)&&(page!=="Statistics"||!!metric));
  const liveOnly=["Overview","Queue","Now Playing","Activity Tasks","Service Map"].includes(page);
  const view:View={
    page:isService?"Monitoring":page,
    service:isService?Number(page.split("/")[1]):page==="Statistics"?options.service:scopedService,
    services:page==="Timeline"?timelineServices:undefined,incident:page==="Alerts"?incidentId:undefined,
    occurrence:page==="Alerts"&&incidentId?occurrence:undefined,
    metric:page==="Statistics"?metric:undefined,tab:instance?serviceTabs(instance.kind,serviceView?.view).view:undefined,
    filters:safeFilters(options.filters,alertCodes),
    period:liveOnly?undefined:locked?"fixed":options.period??(page==="Alerts"?undefined:isService&&serviceView?.hours===168?"7d":
      page==="Statistics"&&metric==="compare"?"today":page==="Timeline"?"1h":page==="History"?"7d":"24h")
  };
  const viewsButton=d&&savable&&!(page==="Statistics"&&metric==="reports")&&<SavedViews view={view} snapshot={locked??snapshot??options.fixed??
      (isService||page==="Alerts"?{start:d.now-(serviceView?.hours??24)*3600,end:d.now}:undefined)}
    open={openView} state={saved} services={d.services}/>;
  function monitor(id:number,nested=false) {
    const selected=d?.services.find((s:Row)=>s.id===id);
    const saved=nested&&route?.kind==="Monitoring"&&route.service===id?route:undefined;
    if(selected?.limited)return <section className="panel"><h2>{selected.name}</h2>Detailed readings are unavailable for this account.</section>;
    return selected && d ? <Monitoring key={id} s={selected} d={d} refresh={reload}
      media={!route||nested?media:undefined} selection={saved??serviceView} remember={saved?(view,hours)=>setTrail(previous=>
        previous.at(-1)===saved?[...previous.slice(0,-1),{...saved,view,hours,focus:view===saved.view?saved.focus:undefined}]:previous):(view,hours)=>setServiceView({view,hours})}
      edit={()=>A(selected)} alerts={hours=>{go("Alerts/"+id);setAlertHours(hours)}} schedule={()=>go("Scheduling")}
      Queue={Queue} History={History} Playback={Playback} TaskTable={TaskTable}/>:
      <p className="warning">This connection was removed. {admin&&<button onClick={()=>go("Services")}>Services</button>}</p>;
  }
  return (
    <>
      <header>
        <button ref={hamburger} aria-label="Menu" aria-expanded={menu} aria-controls="navigation" className="hamb" onClick={() => T(!menu)}>
          <Menu />
        </button>
        <Brand />
        <div className="finder">
          <Search />
          <input
            placeholder="Find a page or service"
            value={filter}
            onChange={(e) => F(e.target.value)}
          />
          {filter && (
            <div className="options">
              {pages
                .filter(p=>allowed(p))
                .filter((p) => p.toLowerCase().includes(filter.toLowerCase()))
                .map((p) => (
                  <button key={p} onClick={() => go(p)}>
                    {p==="Tasks"?"System / Tasks":p==="Activity Tasks"?"Activity / Tasks":p}
                  </button>
                ))}
              {statisticsKeys
                .filter(allowedMetric).filter(key=>statViews[key].toLowerCase().includes(filter.toLowerCase()))
                .map(key=><button key={key} onClick={()=>go("Statistics",key)}>Statistics / {statViews[key]}</button>)}
              {d?.services
                .filter((s: Row) =>
                  can("monitoring")&&s.name.toLowerCase().includes(filter.toLowerCase()),
                )
                .map((s: Row) => (
                  <button
                    key={s.id}
                    onClick={() => go("Monitoring/"+s.id)}
                  >
                    {s.name}
                  </button>
                ))}
            </div>
          )}
        </div>
        <div inert={menu}><AdministratorMenu go={go} logout={logout}/></div>
      </header>
      <aside ref={navigation} id="navigation" aria-label="Navigation" className={menu ? "open" : ""}>
        {allowed("Overview")&&nav("Overview", House)}
        <Favorites list={saved.list&&{...saved.list,views:saved.list.views.filter(v=>allowed(v.page==="Monitoring"?"Monitoring/"+v.service:v.page,v.metric))}} open={openView}/>
        {section("Monitoring", Monitor)}
        {allowed("Service Map")&&nav("Service Map", Network)}
        <hr />
        {section("Activity", Activity)}
        {section("Statistics", ChartNoAxesColumn)}
        {can("alerts")&&nav("Alerts", Bell, open)}
        <hr />
        {section("Settings", Settings)}
        {section("System", Wrench)}
        <footer>
          <span className={!error&&count&&count===total?"ok":"warn"}>●</span> {error?"Dashboard offline":count+"/"+total+" services connected"}
          <br />
          {!error&&d?.collectorDelayed&&<div className="warn">Collector delayed</div>}
          {d?.tz}
          <br />
          Insightarr 1.0.1
        </footer>
      </aside>
      <Investigations.Provider value={navigate}>
      <BackupWindows.Provider value={backupWindows}>
      <main inert={menu}>
        {isDemo&&admin&&<Demo onChange={reload}/>}
        {filterError&&<p className="warning" role="status">Unable to save personal filters. Your selection remains in this tab.</p>}
        {!accessible?<section className="panel">
          <h1>Page unavailable</h1>
          <p>Choose an available page or ask your administrator to review your access.</p>
          <button onClick={()=>go("My Account")}>My Account</button>
        </section>:<>
        <ViewState.Provider value={{options:route?.kind==="History"?{period:"fixed",fixed:route}:nested,
          update:changes=>nest(prev=>({...prev,...changes})),lock,locked}}>
        {d&&(savable||route)&&<TimeLock now={d.now} warning={warning}/>}
        {delayed&&<p role="status">Browser history is temporarily unavailable. Wait before copying this address.</p>}
        {route && error && <p role="alert" className="warning">Refresh failed. Displayed data may be stale.</p>}
        <HistoryView.Provider value={{active:!!route,refresh:historyRefresh}}>
        {route && d && <Analysis key={page+"-"+trail.length} route={route} d={d}
          reload={async()=>{refreshHistory(n=>n+1);await reload()}} navigate={navigate} monitor={id=>monitor(id,true)}
          timelineButton={media.button}
          timeline={route.kind==="History"?<>{media.info}
            <SharedActivity page="History" d={d} titles={media.labels}
              scope={{service:route.service,choose:service=>setTrail(old=>[...old.slice(0,-1),{...route,service}])}}/>
          </>:route.kind==="Timeline"&&<>{media.info}
            <ActivityTasks d={d} focus={route} events={media.events} selected={route.timelineServices}
              choose={ids=>setTrail(previous=>previous.at(-1)===route
                ? [...previous.slice(0,-1),{...route,timelineServices:ids}] : previous)}/>
          </>}
          back={trail.length?back:undefined}/>}
        </HistoryView.Provider>
        </ViewState.Provider>
        <ViewState.Provider value={{options,update,sample:savable?sample:undefined,lock,locked:savable?locked:undefined,events:can("activity")?historyEvents:undefined}}>
        {!route&&!isService&&!["Log Files","Diagnostics","API Access","Authentication","Users","Audit Log","Preferences","My Account","Change Password","Active Sessions","Subscriptions"].includes(page)&&<div className="toolbar">
          <button
            onClick={async () => {
              try {
                if(page==="Statistics"&&metric==="reports"){
                  if(await refreshDashboard(true))refreshHistory(n=>n+1);
                  return;
                }
                if(page==="Statistics"||page==="Timeline"||page==="History"||page==="Scheduling"){
                  refreshHistory(n=>n+1);await refreshDashboard(true);return;
                }
                if(!admin||monitoring||page==="Review"||page==="Tasks"){await reload();return}
                await api("refresh", {});
                N("Refresh requested");
                setTimeout(reload, 1200);
              } catch (e: any) {
                E(e.message);
              }
            }}
          >
            <RefreshCw />
            Refresh
          </button>
          {monitoring?<button onClick={()=>go(page==="Status"?"Events":"Status")}>
            <Activity/>{page==="Status"?"Events":"Status"}
          </button>:admin&&!isDemo&&<button onClick={() => A({})}>
            <Plus />
            Add Service
          </button>}
          {can("activity")&&<button onClick={() => go("Timeline")}><Clock/> Timeline</button>}
          {can("alerts")&&<button onClick={() => go("Alerts")}><Bell/> Alerts</button>}
          {media.button}
        </div>}
        <HistoryView.Provider value={{active:!route,refresh:historyRefresh}}>
        <article key={entry} hidden={!!route}>
          {!route && <div className="split title">
            <h1 ref={heading} tabIndex={-1}>
              {groupFor(page)&&(page!=="Statistics"||metric)?groupFor(page)+" / ":""}
              {page==="Statistics"&&metric?statViews[metric]:isService?instance?.name??"Removed service":page==="Activity Tasks"?"Tasks":page}
            </h1>
            <div className="page-tools">
              {viewsButton}
              <HistoryHelp page={page} metric={metric} tab={scheduleTab}/>
              {page==="Overview"&&d&&<CustomizeOverview services={d.services} panels={d.overview} reload={reload}/>}
              <small>{error?"Dashboard offline · Last update":"Dashboard · Updated"} {time(d?.now)}</small>
            </div>
          </div>}
          {note&&<p role="status">{note}</p>}
          {saved.offline&&savable&&<p className="warning">Saved Views unavailable. Try Refresh.</p>}
          {savable&&options.period==="fixed"&&!locked&&<button onClick={()=>lock()}>Return to Live</button>}
          {error && (
            <p className="warning" role="alert">
              Dashboard refresh failed. Displayed data may be stale. {error}
            </p>
          )}
          {incidentError && <p className="warning" role="alert">{incidentError}</p>}
          {d && (
            <>
              {page === "Overview" && (
                <Overview d={d} openAlert={item=>openView({page:"Alerts",incident:item.id,occurrence:item.occurrence})}
                  go={go} reload={reload} change={changeIncident} add={() => A({})}
                  review={range=>{setPeriod(range);go("Review")}}/>
              )}
              {isDemo&&["API Access","Services","Notifications"].includes(page)&&
                <p>External connections are unavailable in Demo Mode.</p>}
              {page==="Log Files"&&<LogFiles initialRef={logRef}/>}
              {page==="Diagnostics"&&<Diagnostics/>}
              {page==="API Access"&&!isDemo&&<ApiAccess/>}
              {page==="General"&&!isDemo&&<OperatingMode reload={reload}/>}
              {page==="Users"&&<Users reload={reload}/>}
              {page==="Authentication"&&<OidcSetup/>}
              {page==="Audit Log"&&<AuditLog/>}
              {!route&&!isService&&media.info}
              {["General","My Account","Preferences","Subscriptions","Change Password","Active Sessions"].includes(page) &&
                <Account page={page} go={go} preferences={!isDemo&&can("titles")&&<PrivacySettings enabled={d.showTitles===true} version={d.privacyVersion}
                reload={reload} saved={updated=>{
                  // An earlier dashboard read must not undo the just-confirmed setting.
                  requestId.current++;
                  D(current=>current && current.privacyVersion<=updated.privacyVersion ? {...current,...updated} : current);
                }}/>}/>}
              {page === "Queue" && <Queue d={d} titles={titles} scope={scope} reload={reload}/>}
              {page==="Review"&&period&&<Review instance={d.reviewNamespace} period={period} events={events} services={d.services} back={()=>go("Overview")}/>}
              {isService&&monitor(Number(page.slice("Monitoring/".length)))}
              {page === "Status" && <Status stamp={d.now} events={filter=>{
                go("Events");setEventFilter(filter);
              }}/>}
              {page === "Events" && <Events openLogs={ref=>{setLogRef(ref);go("Log Files")}} stamp={d.now} initial={eventFilter} incidents={d.incidents}
                openIncident={id=>{go("Alerts");setIncidentId(id);identify(d.incidents.find((r:Row)=>r.id===id)?.occurrence)}}/>}
              {page === "Tasks" && <Maintenance stamp={d.now}/>}
              {page === "Timeline" && <ActivityTasks d={d} events={events}
                selected={timelineServices} choose={setTimelineServices}/>}
              {page==="Statistics"&&!metric&&<StatisticsIndex open={key=>go("Statistics",key)}/>}
              {page === "Statistics" && metric && <Statistics key={metric} d={d} reload={reload} view={metric} revision={revision} setView={(view,at)=>{
                go("Statistics",view,at)
              }}/>}
              {["History","Now Playing","Activity Tasks"].includes(page)&&
                <SharedActivity key={page} page={page} d={d} titles={titles} scope={scope}/>}
              {page === "Alerts" && <AlertsPage occurrence={occurrence} key={initialService} d={d} initial={initialService} change={changeIncident} hours={alertHours}
                reload={reload} incidentId={incidentId} showAll={()=>setIncidentId(undefined)}/>}
              {page === "Scheduling" && <Scheduling d={d} tab={scheduleTab} setTab={setScheduleTab}
                compare={at=>go("Statistics","compare",at)} configuration={()=>go("Statistics","configuration")}/>}
              {!isDemo && page === "Notifications" && (
                <Notifications d={d} reload={reload} />
              )}
              {page==="Backup"&&<Backup stamp={Number(d.backup)}/>}
              {!isDemo && page === "Services" && (
                <>
                  <p>
                    Add each instance separately with its base URL. All services except Byparr require an API key.
                  </p>
                  <div className="stat-tabs" role="group" aria-label="Services views">
                    <button aria-pressed={!capabilities} onClick={()=>showCapabilities(false)}>Connections</button>
                    <button aria-pressed={capabilities} onClick={()=>showCapabilities(true)}>Capabilities</button>
                  </div>
                  <ServiceTests instances={d.services} show={capabilities}
                    key={JSON.stringify(d.services.map((s: Row) => [s.id, s.name, s.enabled, s.editVersion]))} />
                  {!capabilities&&Object.entries(serviceGroups).map(([head,kinds]) => (
                    <div key={head}>
                      <h3>{head}</h3>
                      <div className="grid svc">
                        {d.services
                          .filter((s: Row) => kinds.includes(s.kind))
                          .map((s: Row) => (
                            <SettingsCard key={s.id} s={s} edit={()=>A(s)}/>
                          ))}
                        <button
                          className="add"
                          aria-label={`Add Service · ${head} (default ${kinds[0]})`}
                          onClick={() => A({ kind: kinds[0] })}
                        >
                          <Plus />
                          Add Service
                        </button>
                      </div>
                    </div>
                  ))}
                </>
              )}
            </>
          )}
        </article>
        </HistoryView.Provider>
        </ViewState.Provider>
      </>}
      </main>
      </BackupWindows.Provider>
      </Investigations.Provider>
      {dialog && (
        <ServiceDialog s={dialog} close={() => A(null)} update={()=>refreshDashboard(false)} />
      )}
    </>
  );
}
function App() {
  const [data,set]=useState<Row>();
  const [pending,wait]=useState(true);
  const [problem,warn]=useState("");
  const generation=React.useRef(0);
  function clear(){
    generation.current++;
    bindSession();clearLock();clearTitleChoices();rememberPage();set(undefined);wait(false);
  }
  function load(value:Row,reset=false){
    if(!value.me||!value.privacySession)throw Error("Account unavailable. Refresh to try again.");
    if(reset){clearLock();clearTitleChoices();rememberPage()}
    bindSession(value.privacySession);
    if(value.tz)setZone(value.tz);
    set(value);warn("");
  }
  async function connect(me?:Identity){
    const stamp=++generation.current;
    try{
      const data=await api(me?.temporary?"me":"view");
      if(stamp!==generation.current)return;
      load(me?.temporary?{me:data,privacySession:data.privacySession}:data);
    }catch(error:any){
      if(stamp!==generation.current)return;
      if(error.status===403){
        try{
          const info=await api("me");
          if(info.temporary&&stamp===generation.current){
            load({me:info,privacySession:info.privacySession});return;
          }
        }catch{/* The session was revoked. */}
      }
      clearLock();clearTitleChoices();set(undefined);
      if(error.status!==401)warn("Unable to load your account. Refresh to try again.");
    }finally{if(stamp===generation.current)wait(false)}
  }
  useEffect(() => {
    const channel=typeof BroadcastChannel==="function" ? new BroadcastChannel("insightarr.logout") : null;
    if(channel)channel.onmessage=clear;
    window.addEventListener("signedout",clear);
    // A public deep link must survive the initial authentication challenge.
    connect();
    const restore=(event:PageTransitionEvent)=>{if(event.persisted)location.reload()};
    window.addEventListener("pageshow",restore);
    return ()=>{channel?.close();window.removeEventListener("signedout",clear);window.removeEventListener("pageshow",restore)};
  }, []);
  async function logout(){
    try{
      await api("logout", {});
      clear();
      if(typeof BroadcastChannel==="function"){
        const channel=new BroadcastChannel("insightarr.logout");
        channel.postMessage("signedout");
        channel.close();
      }
    }catch{warn("Sign-out could not be confirmed. Refresh and try again.")}
  }
  if(pending)return <div className="landing"><Brand/></div>;
  if(!data)return <>{problem&&<p role="alert" className="warning">{problem}</p>}<Login done={connect}/></>;
  if(data.me.temporary)return <div className="landing"><section className="temporary">
    <Brand/><p>Change your temporary password to continue. Enter it as the current password below.</p>
    <PasswordForm temporary updated={connect}/>
    <button onClick={logout}>Sign Out</button>
  </section></div>;
  return <CurrentUser.Provider value={access(data.me,data.operatingMode==="demo")}>
    {problem&&<p role="alert" className="warning">{problem}</p>}
    <Dashboard key={data.privacySession+"/"+data.me.revision} codes={data.alertCodes??[]}
      initial={data} onChange={value=>load(value,true)} logout={logout}/>
  </CurrentUser.Provider>;
}
createRoot(document.getElementById("root")!).render(<App />);
