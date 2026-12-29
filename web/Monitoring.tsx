import {useAccess} from "./Access";
import {useContext, useEffect, useState, type ComponentType} from "react";
import {Bell, RefreshCw, Settings} from "lucide-react";
import {ViewState,useFilters} from "./ViewState";
import {HistoryView,interval,useRange,type Span} from "./HistoryRange";
import {HourlyResults} from "./HourlyResults";
import {api} from "./api";
import type {useTitles} from "./Titles";
import {speed, time} from "./format";
import {Mark,OpenService} from "./ServiceCard";
import {Investigate} from "./Investigation";
import {Trickplay} from "./Trickplay";
import {ServiceHealth,needsAttention,incidentState,QuickActions,type IncidentFocus} from "./ServiceHealth";
import {JourneyThresholds} from "./Journey";
import {SearchPanel,searchMetrics,searchViews} from "./SearchMonitoring";
import {DataTable, dateCell, displayValue, durationCell, rateCell, useTableOrder} from "./Tables";
import "./monitoring.css";

type Row = Record<string, any>;
type Feature = {id:string; label:string; status:string; detail:string; checked:number|null};
type SharedView = ComponentType<{d:Row; titles?:Row}>;
type Props = {
  s:Row; d:Row; refresh:()=>Promise<void>; edit:()=>void; alerts:(hours:number)=>void; schedule:()=>void;
  Queue:ComponentType<{d:Row;titles?:Row;reload:()=>Promise<void>;focus?:number;services?:Row[]}>; History:SharedView; Playback:SharedView;
  TaskTable:ComponentType<{tasks:Row[];hours:number}>;
  selection?:{view?:string;hours?:number;focus?:IncidentFocus};
  media?:ReturnType<typeof useTitles>;
  remember:(view:string,hours:number)=>void;
};

const checked = (at:number|null|undefined) => at ? time(at,true) : "Never checked";
const features = (service:Row):Feature[] => service.capabilities?.features ?? [];
const state = (s:Row) => !s.enabled ? "Disabled" : s.online ? (s.stats.partial ? "Partial collection" : "Connected") :
  s.error ? "Unavailable" : s.success ? "Stale" : "Pending";

// Test reports are transient. Display them independently of the collector's saved evidence.
export function Capabilities({service,report}:{service:Row;report?:Row}) {
  const data = report ?? service.capabilities;
  const entries:Feature[] = data?.features ?? [];
  return <section className="capability-report" aria-label={"Capabilities · "+service.name}>
    <div className="split">
      <strong><Mark kind={service.kind}/>{service.name}</strong>
      <span>{report ? "Connection test" : state(service)}</span>
    </div>
    <small>{service.kind} · Version {data?.version ?? "unknown"} · Last check · {checked(data?.checked)}</small>
    {!report && !service.online && <div className="warn">
      Current data unavailable. Use Test to check access.
    </div>}
    {entries.length ? <dl>
      {entries.map(f=><div key={f.id}>
        <dt>{f.label}</dt>
        <dd className={f.status==="Supported" ? "ok" : f.status==="Not configured" ? "muted" : "warn"}>
          {f.status}
        </dd>
        <dd>{f.detail}{f.checked!==data.checked && <small>{checked(f.checked)}</small>}</dd>
      </div>)}
    </dl> : <div>Feature checks are pending. Use Test to check this connection.</div>}
  </section>;
}

// Keep the table mounted during a refresh. Never show another instance's or period's rows.
function useRead(path:string, refreshKey:number|Row, at?:number) {
  const [result,setResult] = useState<{path:string;data?:Row}>();
  const visible=useContext(HistoryView).active;
  useEffect(()=>{
    if(!visible||!path)return;
    let active=true;
    api(path+(at==null ? "" : "&at="+at)).then(data=>{
      if(active)setResult({path,data});
    }).catch(()=>{if(active)setResult({path})});
    return ()=>{active=false};
  },[path,refreshKey,at,visible]);
  return result?.path===path ? result : undefined;
}

function Latest({s,tasks,select}:{s:Row;tasks:Row[];select:(view:string)=>void}) {
  const {can}=useAccess();
  const m=s.stats;
  const scan=tasks.find(t=>t.key==="RefreshLibrary");
  const qb=s.kind==="qBittorrent", jelly=s.kind==="Jellyfin";
  const search=searchViews[s.kind];
  const metrics:[string,string|number|null|undefined,string?][] = search ? searchMetrics(s) : qb ? [
    ["Connection",m.connection],["Active downloads",m.active,"Observed Torrents"],
    ["Download",speed(m.down)],["Upload",speed(m.up)],
  ] : jelly ? [
    ["Active playback",m.playing,"Playback"],["Transcodes",m.transcoding],["Paused",m.paused],
    ["Library scan",scan?.state ?? scan?.result,"Library Scans"],
  ] : [
    [s.kind==="Sonarr"?"Missing episodes":"Missing",m.missing],["Cutoff unmet",m.cutoff],
    [s.kind==="Radarr"?"Queued movies":"Queue",m.total,"Queue"],["Health issues",m.health,can("alerts")?"Health":undefined],
  ];
  return <>
    <small>Live · Latest observations</small>
    <dl className="service-metrics" aria-label="Latest observations">
      {metrics.map(([label,value,view])=><div key={label}>
        <dt>{label}</dt>
        <dd>{value==null || value==="—" ? "—" : view ?
          <button type="button" className="link" aria-label={label+" · "+value} onClick={()=>select(view)}>
            {value}
          </button> : value}</dd>
      </div>)}
    </dl>
    <small>{s.kind==="Prowlarr" ? "Period applies to Queries. Indexer status is the latest reading." :
      s.kind==="Byparr" ? "Period applies to timeout history. The warning always uses 15 minutes." :
      "Period applies to history and charts."} A dash means no reading.
      {s.online && !qb && !jelly && m.countsAt && <> Wanted counts checked · {time(m.countsAt,true)}</>}
    </small>
    {s.online && qb && m.truncated && <div className="warn">Torrent list limit reached. Counts may be incomplete.</div>}
    {!s.online ? <p className="warning">
      {s.error || (!s.enabled ? "Collection is disabled." : s.success ? "Collection is stale." : "Waiting for collection.")}
      {" "}Current readings are unavailable. Check Settings or review retained history.
    </p> : features(s).some(f=>f.status!=="Supported") && <details className="timer-checks">
      <summary>Some readings are unavailable · View capabilities</summary>
      <Capabilities service={s}/>
    </details>}
  </>;
}

function Missing({s,id}:{s:Row;id:string}) {
  const feature=features(s).find(f=>f.id===id);
  return <p className="warning">{feature && feature.status!=="Supported" ?
    <>{feature.label} · {feature.status}. {feature.detail}</> :
    "No current reading. Check the connection in Settings → Services."}</p>;
}

function StatisticsPanel({s,stamp,hours,metric,span}:{
  span?:Span;
  s:Row;stamp:number;hours:number;metric:string;
}) {
  const [filters,patch]=useFilters();
  const direction=filters.direction??"down";
  const order=useTableOrder();
  const source="statistics?metric="+metric+"&service="+s.id+"&";
  const path=source+(span?interval(span):"hours="+hours)+"&heatmap=true";
  const result=useRead(path,stamp,span?undefined:stamp);
  if(!result)return <p role="status">Loading statistics…</p>;
  if(!result.data || result.data.service!==s.id)
    return <p className="warning" role="alert">Statistics unavailable. Try Refresh.</p>;
  return <section className="hourly-statistics">
    {metric==="transfers" && <div className="stat-controls">
      <label>Heatmap<select value={direction} onChange={e=>patch({direction:e.target.value})}>
        <option value="down">Download</option><option value="up">Upload</option>
      </select></label>
    </div>}
    <HourlyResults key={path} full={result.data} span={span??{start:stamp-hours*3600,end:stamp}}
      metric={metric} service={String(s.id)} source={source} direction={direction} alertOrder={order} services={[s]}/>
  </section>;
}

function RssSchedule({s,stamp,schedule}:{s:Row;stamp:number;schedule:()=>void}) {
  const result=useRead("rss",stamp);
  const plan=result?.data;
  const row=plan?.rows.find((r:Row)=>r.service===s.id);
  const mode=row?.selected ? plan?.mode : "Off";
  const managed=mode==="Managed", recovery=mode==="Recovery";
  const current=row && !["Stale","Unavailable","Service changed"].includes(row.state);
  const interval=(n:number|null)=>n==null ? "—" : n+" min";
  return <>
    <div className="split">
      <h2>RSS Sync</h2>
      <button type="button" onClick={schedule}>Scheduling</button>
    </div>
    {!result ? <p role="status">Loading schedule…</p> :
      !plan ? <p role="alert" className="warning">Schedule unavailable. Try Refresh.</p> :
      !row ? <p>No enabled RSS connection for this service.</p> : <>
        <div className="plan-summary" aria-label="RSS timer">
          <div><small>Mode</small>{mode} · {row.state}</div>
          {mode!=="Off" && <>
            <div><small>Minutes · {plan.tz}</small>{row.minutes}</div>
            <div><small>Daily blackouts</small>{plan.windows || "None"}</div>
          </>}
          <div><small>Native interval</small>{current ? interval(row.native) : "Unavailable"}</div>
          {managed && <div><small>Next planned start</small>{time(row.next,true)}</div>}
          <div><small>{managed?"Backup due":"Native due"}</small>
            {recovery ? "Uncertain" : current ? time(row.nativeDue,true) : "Unavailable"}</div>
          <div><small>{mode==="Dry Run"?"Proposed backup":"Backup interval"}</small>
            {mode==="Off" ? "Inactive" : interval(row.fallback)}</div>
          {(managed||recovery) && <div><small>Original interval</small>{interval(row.original)}</div>}
          <div><small>Last verified</small>{time(row.verifiedAt,true)}</div>
        </div>
        {row.issue && <p className="warn">{row.issue}</p>}
        <p>{managed ? "Planned starts follow saved minutes. Backup due is the native deadline observed at the last collection." :
          recovery ? "Dispatch is paused. Verify the original timers in Scheduling." :
          mode==="Dry Run" ? "Dry Run simulates starts. The native timer still controls RSS." :
          "The service controls its own RSS schedule."}</p>
        {!current && <Missing s={s} id="rss"/>}
      </>}
  </>;
}

function Torrents({s,titles}:{s:Row;titles?:Row}) {
  const rows:Row[]|undefined=s.stats.transfers;
  if(!rows)return <Missing s={s} id="downloads"/>;
  return <>
    {features(s).filter(f=>["downloads","completed"].includes(f.id) && f.status!=="Supported")
      .map(f=><Missing key={f.id} s={s} id={f.id}/>)}
    <p>Latest sample · Up to 250 downloading and 100 recently completed torrents. Hashes stay hidden.</p>
    <DataTable name="Observed Torrents" key={"torrents-"+!!titles}
      heads={["Source",...(titles?["Title"]:[]),"Status","Progress","Download","Time Left","Completed"]}
      rows={rows.map(t=>[t.source,...(titles?[titles[s.id]?.[t.titleRef]??"—"]:[]),t.status,
        t.progress==null ? null : displayValue(t.progress,Math.round(t.progress*100)+"%"),
        rateCell(t.speed),durationCell(t.eta!=null && t.eta>=0 && t.eta<8640000 ? t.eta : null),
        dateCell(t.finished>0 ? t.finished : null)])}/>
  </>;
}

function RunHistory({runs,hours}:{runs:Row[];hours:number}) {
  return <DataTable name="Observed runs" heads={["Task","Started","Finished","Duration","Result"]}
    action={{column:"Task",render:i=><Investigate item={runs[i]} hours={hours}/>}}
    rows={runs.map(r=>[r.task,dateCell(r.start),dateCell(r.end),durationCell(r.end-r.start),r.result])}/>;
}

const arrViews=["Queue","RSS Sync","Tasks","History","Health"];
const torrentViews=["Transfers","Observed Torrents","History"];
const jellyViews=["Playback","Library Scans","Trickplay","Tasks","History"];

export function serviceTabs(kind:string,requested?:string){
  const views=searchViews[kind] ?? (kind==="qBittorrent" ? torrentViews : kind==="Jellyfin" ? jellyViews : arrViews);
  return {views,view:requested && views.includes(requested) ? requested : views[0]};
}

export function Monitoring({s,d,refresh,edit,alerts,schedule,Queue,Playback,History,TaskTable,selection,remember,media}:Props) {
  const {admin,can,demo}=useAccess();
  const qb=s.kind==="qBittorrent", jelly=s.kind==="Jellyfin";
  const search=searchViews[s.kind];
  const tabs=serviceTabs(s.kind,selection?.view);
  const views=tabs.views.filter((name:string)=>(name!=="RSS Sync"||can("scheduling"))&&(name!=="Health"||can("alerts")));
  const view=views.includes(tabs.view)?tabs.view:views[0];
  const hours=selection?.hours??24;
  const select=(next:string)=>remember(next,hours);
  const changePeriod=(next:number)=>remember(view,next);
  const {locked,options,lock}=useContext(ViewState);
  const scoped=!!locked||!!options.period;
  const range=useRange("24h",false,undefined,scoped);
  const span=scoped?range.span:undefined;
  const result=useRead(scoped&&!span?"":"view?service="+s.id+"&"+(span?interval(span):"hours="+hours),d);
  const data=result?.data;
  const reading=data?.services.find((service:Row)=>service.id===s.id);
  const valid=!!reading && reading.editVersion===s.editVersion;
  const current=valid ? reading : s;
  const snapshot=valid && data ? data : d;
  const tasks:Row[]=snapshot.tasks.filter((t:Row)=>t.service===s.id);
  const scans=tasks.filter(t=>t.key==="RefreshLibrary");
  const active=d.incidents.filter((r:Row)=>r.service===s.id && needsAttention(r)).length;
  const focus=can("alerts")?selection?.focus:undefined;
  const incident=focus&&d.incidents.find((r:Row)=>r.service===s.id&&r.id===focus.incident&&r.occurrence===focus.occurrence&&r.closed==null);
  const period=span?"Selected period":hours===24 ? "Last 24 hours" : "Last 7 days";
  const thresholds=data?.journeyThresholds?.find((row:Row)=>row.service===s.id);
  return <section className="monitoring" aria-label="Service monitoring">
    <div className="service-heading">
      <div>
        <h2><Mark kind={s.kind}/>{s.name}</h2>
        <div><span className={state(current)==="Connected"?"ok":"warn"}>{state(current)}</span>
          {" · "}{s.kind} · Version {current.capabilities?.version ?? current.stats.version ?? "unknown"}</div>
        <small>Last successful collection · {current.success ? time(current.success,true) : "Never"}</small>
        {current.stats.partial && <small> · Partial readings · {time(current.checked,true)}</small>}
      </div>
      <div className="service-actions">
        {scoped?<small>{range.error??(span?time(span.start,true)+" – "+time(span.end,true):"Resolving time range…")}</small>:<label>Period<select value={hours} onChange={e=>changePeriod(Number(e.target.value))}>
          <option value="24">Last 24 hours</option><option value="168">Last 7 days</option>
        </select></label>}
        {!locked&&<button disabled={scoped&&!span} onClick={()=>lock(span?{start:span.start,end:span.end}:{start:d.now-hours*3600,end:d.now})}>Lock time range</button>}
        <button type="button" onClick={refresh}><RefreshCw aria-hidden="true"/> Refresh</button>
        {can("alerts")&&<button type="button" onClick={()=>alerts(hours)} className={active?"warn":""} title="Issues that need your attention. Open Alerts to see all occurrences."><Bell aria-hidden="true"/> Active alerts · {active}</button>}
        {admin&&!demo&&<button type="button" onClick={edit}><Settings aria-hidden="true"/> Settings</button>}
        {media?.button}
        <OpenService url={s.url} name={s.name}/>
      </div>
    </div>
    <Latest s={current} tasks={tasks} select={select}/>
    <div className="stat-tabs" role="group" aria-label="Service views">
      {views.map(v=><button type="button" key={v} aria-pressed={v===view} onClick={()=>select(v)}>{v}
        {v==="Health"&&current.stats.health>0&&<span aria-hidden="true"> · {current.stats.health}</span>}
      </button>)}
    </div>
    {scoped&&<p className="muted">History uses the selected window. Alerts show current status. Queue, tasks, timers, playback, indexers and library inventory are live only.</p>}
    {view==="Health"&&<ServiceHealth s={current} d={d} focus={focus} reload={refresh}/>}
    {view!=="Health"&&focus&&(incident?
      <div className={"monitor-incident split"+(needsAttention(incident)?" needs-action":"")}>
        <div><strong>{incident.code} · {incidentState(incident)}</strong><small>{incident.reason}</small></div>
        <Investigate item={incident} alert/>
        {view!=="Queue"&&<QuickActions item={incident} reload={refresh}/>}
      </div>:<p role="status">The selected alert is no longer open. Check Alerts for its history.</p>)}
    {media?.info}
    {!result ? <p role="status">Loading observations…</p> :
      !data || !valid ? <p role="alert" className="warning">Instance data unavailable. Try Refresh.</p> : <>
        {search && <SearchPanel s={current} view={view} period={period}/>}
        {admin&&view==="Queue"&&thresholds&&<JourneyThresholds key={s.id} settings={thresholds} refresh={refresh}/>}
        {view==="Queue" && (current.online && current.stats.total!=null ? <Queue d={data} titles={media?.labels} reload={refresh} focus={incident?.id} services={d.services}/> : <Missing s={current} id="queue"/>)}
        {view==="RSS Sync" && <RssSchedule s={current} stamp={data.now} schedule={schedule}/>}
        {view==="Playback" && (current.online && current.stats.playing!=null ?
          <Playback d={data} titles={media?.labels}/> : <Missing s={current} id="playback"/>)}
        {view==="Trickplay" && jelly &&
          <Trickplay span={span} service={current} services={d.services} hours={hours} stamp={data.now} tasks={tasks} events={media?.events}/>}
        {view==="Library Scans" && <>
          {scans.length ? <TaskTable hours={hours} tasks={scans}/> : <Missing s={current} id="scans"/>}
          <h3>Library scans · {period}</h3>
          <small>From the latest 200 observed task runs. Scans alone cannot verify individual library changes.</small>
          <RunHistory hours={hours} runs={data.runs.filter((r:Row)=>r.task==="RefreshLibrary")}/>
        </>}
        {view==="Tasks" && <>
          <h3>Scheduled Tasks</h3>
          {tasks.length || features(current).some(f=>f.id==="tasks" && f.status==="Supported") ?
            <TaskTable hours={hours} tasks={tasks}/> : <Missing s={current} id="tasks"/>}
          {!jelly && <>
            <h3>Observed runs · {period}</h3>
            <small>Latest 200 runs. An observed interval alone cannot confirm success.</small>
            <RunHistory hours={hours} runs={data.runs}/>
          </>}
        </>}
        {view==="Observed Torrents" && <Torrents s={current} titles={media?.labels}/>}
        {view==="History" && (qb ? <>
          <h3>Transfer history · {period}</h3>
          <p>Five-minute averages of observed speeds. Missing samples leave gaps.</p>
          <DataTable name="Transfer history" heads={["Window start","Download","Upload"]}
            rows={data.samples.map((r:Row)=>[dateCell(r.at),rateCell(r.down),rateCell(r.up)])}/>
        </> : jelly ? <>
          <h3>Observed runs · {period}</h3>
          <small>Latest 200 observed runs. The chart covers all retained runs in this period.</small>
          <RunHistory hours={hours} runs={data.runs}/>
        </> : <>
          <h3>{s.kind==="Sonarr"?"Episode activity":"Activity"} · {period}</h3>
          <p>Latest 150 events including grabs, imports and failures. The chart covers all retained events in this period.</p>
          <History d={data} titles={media?.labels}/>
        </>)}
        {can("statistics")&&(view==="Transfers" || (!qb && view==="History") || (!jelly && view==="Tasks")) && <>
          <h3>{period} · {time(span?.start??data.now-hours*3600,true)} – {time(span?.end??data.now,true)}</h3>
          <StatisticsPanel span={span} s={current} stamp={data.now} hours={hours}
            metric={qb ? "transfers" : jelly || view==="Tasks" ? "tasks" : "events"}/>
        </>}
      </>}
  </section>;
}
