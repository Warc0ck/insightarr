import {sessionRef} from "./api";
import type {Route} from "./Investigation";
import type {Period} from "./Review";

export const pages = [
  "Overview", "Service Map", "Queue", "History", "Now Playing", "Timeline", "Activity Tasks",
  "Advisor", "Schedule History", "Statistics", "Alerts", "Services",
  "General", "Users", "Authentication", "Audit Log", "Preferences", "Subscriptions", "My Account", "Change Password", "Active Sessions", "Notifications", "Scheduling",
  "Status", "Tasks", "Events", "Log Files", "Diagnostics", "API Access", "Backup",
];
export const statViews = {
  overlaps: "Overlaps", tasks: "Task Runs", transfers: "Transfers", events: "Events", alerts: "Alerts",
  compare:"Compare", performance:"Service Performance", reports:"Reports", configuration:"Configuration History", annotations:"Annotations",
};
export type StatView = keyof typeof statViews;
export const scheduleTabs = ["Schedule","Advisor","History"];
export type ServiceView = {view:string; hours:number;focus?:{incident:number;occurrence:string}};
export type PageRoute = Route & {timelineServices?:number[]};
export type Navigation = {
  options?:Selection; incident?:number; occurrence?:string; revision?:number;
  page:string; scheduleTab?:string; capabilities?:boolean; metric?:StatView; monitor?:ServiceView;
  period?:Period; detail?:PageRoute; service?:number; timelineServices?:number[];
};

export function safeTask(task:unknown):task is string {
  return typeof task==="string" && !!task.trim() && /^[\p{L}\p{N}_ .()+-]{1,160}$/u.test(task)
    && !/api.?key|password|token|secret|[0-9a-f]{32}/i.test(task);
}

const token=(value?:string)=>!!value&&/^[a-f0-9]{32}$/.test(value);
const id=(n:number)=>Number.isSafeInteger(n)&&n>0;
const validSelection=(ids?:number[])=>ids===undefined || (Array.isArray(ids) && ids.every(id));
const point=(p:Period["through"])=>Number.isSafeInteger(p?.seq)&&p.seq>=0&&Number.isSafeInteger(p.at)&&p.at>=0;

// Only save the open destination. Reports, free text, drafts and live titles never enter browser history.
function destination(state:Navigation):Navigation {
  const {page,monitor,period,detail}=state;
  if(detail?.kind==="Monitoring" && id(detail.service))
    return destination({page:"Monitoring/"+detail.service, monitor:detail.view ?
      {view:detail.view,hours:detail.hours??24,focus:detail.focus}:undefined});
  if(detail?.kind==="History")return {page:"History",service:detail.service,
    options:{period:"fixed",fixed:{start:detail.start,end:detail.end}}};
  if(detail?.kind==="Service Map")return {page:"Service Map"};
  const result:Navigation={page:"Overview"};
  if(pages.includes(page) && !["Advisor","Schedule History"].includes(page))result.page=page;
  if(typeof page==="string" && /^Monitoring\/[1-9]\d*$/.test(page) && id(Number(page.slice("Monitoring/".length)))){
    result.page=page;
    if(monitor && tabs.includes(monitor.view)){
      result.monitor={view:monitor.view,hours:monitor.hours===168?168:24};
      const focus=monitor.focus;
      if(focus&&id(focus.incident)&&token(focus.occurrence))
        result.monitor.focus={incident:focus.incident,occurrence:focus.occurrence};
    }
  }
  if(["Queue","History","Now Playing","Activity Tasks","Alerts"].includes(page) && state.service && id(state.service))
    result.service=state.service;
  if(page==="Alerts"&&id(state.incident!)&&token(state.occurrence)){
    result.incident=state.incident;result.occurrence=state.occurrence;
  }
  if(page==="Statistics"&&id(state.revision!))result.revision=state.revision;
  if(state.options)result.options=state.options;
  if(page==="Timeline"){
    if(!validSelection(state.timelineServices))return {page:"Overview"};
    if(state.timelineServices?.length)result.timelineServices=[...new Set(state.timelineServices)];
  }
  if(page==="Statistics" && state.metric && Object.hasOwn(statViews,state.metric))result.metric=state.metric;
  if(page==="Alerts"&&detail?.kind==="Service Performance"&&id(detail.service)&&id(detail.incident)
     &&typeof detail.occurrence==="string"&&/^[a-f0-9]{32}$/.test(detail.occurrence))
    result.detail={kind:detail.kind,service:detail.service,incident:detail.incident,occurrence:detail.occurrence};
  if(page==="Scheduling" && state.scheduleTab && scheduleTabs.includes(state.scheduleTab))result.scheduleTab=state.scheduleTab;
  if(page==="Services")result.capabilities=state.capabilities===true;
  if(page==="Review" && period && point(period.through) && (period.from===null||point(period.from))){
    const copy=({seq,at}:Period["through"])=>({seq,at});
    result.page=page;
    result.period={scope:period.scope==="local"?"local":"shared",
      from:period.from&&copy(period.from),through:copy(period.through)};
  }
  if(detail?.kind==="Timeline" && /^(run|play|gap|job)-\d+$/.test(detail.id)
      && Number.isFinite(detail.start) && Number.isFinite(detail.end) && detail.end>=detail.start){
    if(!validSelection(detail.timelineServices))return {page:"Overview"};
    result.detail={kind:"Timeline",id:detail.id,start:detail.start,end:detail.end};
    if(detail.timelineServices?.length)result.detail.timelineServices=[...new Set(detail.timelineServices)];
  }
  if(detail?.kind==="Investigate" && detail.source){
    const s=detail.source;
    const {service,hours}=s;
    if(id(service) && [1,6,12,24,168].includes(hours)){
      if("incident" in s && id(s.incident)&&token(s.occurrence))
        result.detail={kind:"Investigate",source:{service,hours,incident:s.incident,occurrence:s.occurrence}};
      else if("task" in s && safeTask(s.task) && Number.isFinite(s.start))
        result.detail={kind:"Investigate",source:{service,hours,task:s.task,start:s.start}};
    }
  }
  return result;
}

export type Bounds={start:number;end:number;beforeStart?:number;beforeEnd?:number};
export type Filters={status?:string;severity?:string;sort?:string;order?:"ascending"|"descending";
  direction?:string;rss?:boolean;exclude?:boolean;alert?:string};
export type Selection={filters?:Filters;service?:number;period?:string;fixed?:Bounds};
export const periods=["15m","1h","6h","12h","24h","7d","14d","30d","today","yesterday","night","week","fixed"];
const tabs=["Queue","Health","RSS Sync","Tasks","History","Transfers","Observed Torrents","Playback",
  "Library Scans","Trickplay","Indexers","Queries","Capacity","Requests","Timeouts"];
export const statuses=["Open","Closed","Dismissed","Acknowledged","Handled","Split","Unknown","unknown","queued","paused",
  "downloading","downloaded","completed","failed","warning","delay","importPending","importing",
  "imported","failedPending","failedDownload","ignored","removed","pending","missing"];
const columns=["Service","Item","Status","Progress","Download","Time Left","Client","Check / Incident",
  "First seen","Duration","Severity","Last seen","Dismissed","Closed"];
export const supported=["Overview","Service Map","Queue","History","Now Playing","Activity Tasks","Timeline","Alerts","Statistics"];
export function validBounds(b?:Bounds):b is Bounds {
  return !!b&&id(b.start)&&id(b.end)&&b.end>b.start&&b.end-b.start<=31*86400&&b.end<1e11;
}
export function safeFilters(f:Filters={},codes:string[]=[]):Filters {
  return {
    status:statuses.includes(f.status!)?f.status:undefined,
    severity:["Warning","Notice","Error","Unknown"].includes(f.severity!)?f.severity:undefined,
    direction:["up","down"].includes(f.direction!)?f.direction:undefined,
    sort:columns.includes(f.sort!)?f.sort:undefined,
    order:["ascending","descending"].includes(f.order!)?f.order:undefined,
    rss:f.rss===true||undefined,exclude:f.exclude===true||undefined,
    alert:codes.includes(f.alert!)?f.alert:undefined
  };
}

// A fragment is never sent with the initial HTTP request. Build it from known
// selectors only. In particular no labels, queries, plugin task text or URLs.
function link(n:Navigation, codes:string[]) {
  const {page,monitor,detail,options}=n;
  const p=new URLSearchParams();
  if(page.startsWith("Monitoring/")) {
    p.set("page","Monitoring");
    p.set("service",page.split("/")[1]);
    if(monitor){
      p.set("tab",monitor.view);p.set("hours",String(monitor.hours));
      if(monitor.focus){
        p.set("incident",String(monitor.focus.incident));p.set("occurrence",monitor.focus.occurrence);
      }
    }
  } else if(supported.includes(page)&&page!=="Overview")p.set("page",page);
  if(n.metric)p.set("metric",n.metric);
  if(n.incident&&n.occurrence){p.set("incident",String(n.incident));p.set("occurrence",n.occurrence)}
  if(n.service)p.set("service",String(n.service));
  if(n.timelineServices)p.set("services",n.timelineServices.join(","));
  if(options&&p.size){
    if(id(options.service!)&&page==="Statistics")p.set("service",String(options.service));
    const {period,fixed}=options;
    if(period&&periods.includes(period)){
      p.set("period",period);
      if(period==="fixed"&&validBounds(fixed)){
        for(const k of ["start","end","beforeStart","beforeEnd"] as const)if(id(fixed[k]!))p.set(k,String(fixed[k]));
      }
    }
    for(const [k,v] of Object.entries(safeFilters(options.filters,codes)))if(v)p.set(k,String(v));
  }
  if(detail?.kind==="Timeline"){
    p.set("run",detail.id);p.set("from",String(detail.start));p.set("to",String(detail.end));
    if(detail.timelineServices)p.set("selected",detail.timelineServices.join(","));
  }
  if(detail?.kind==="Investigate"&&"incident" in detail.source){
    p.set("event",detail.source.occurrence);
    p.set("case",String(detail.source.incident));p.set("source",String(detail.source.service));
    p.set("hours",String(detail.source.hours));
  }
  return location.pathname+(p.size?"#view?"+p:"");
}
function fromLink(codes:string[]):Navigation {
  if(location.hash==="#alerts")return {page:"Alerts"};
  const p=new URLSearchParams(location.hash.slice(6));
  const get=(k:string)=>p.get(k)??"";
  const num=(k:string)=>id(+get(k))?+get(k):undefined;
  const ids=(k:string)=>get(k)?get(k).split(",").map(Number):undefined;
  const service=num("service"),tab=get("tab"),period=get("period");
  const page=get("page")==="Monitoring"&&service?"Monitoring/"+service:
    supported.includes(get("page"))?get("page"):"Overview";
  const fixed={start:+get("start"),end:+get("end"),beforeStart:num("beforeStart"),beforeEnd:num("beforeEnd")};
  const filters=safeFilters({status:get("status"),severity:get("severity"),alert:get("alert"),
    direction:get("direction"),sort:get("sort"),order:get("order") as Filters["order"],
    rss:get("rss")==="true",exclude:get("exclude")==="true"},codes);
  if((period==="fixed"&&!validBounds(fixed))||(p.has("service")&&!service))return {page:"Overview"};
  return destination({page,service,metric:get("metric") as StatView,incident:num("incident"),occurrence:get("occurrence"),
    monitor:tabs.includes(tab)?{view:tab,hours:+get("hours"),
      focus:num("incident")?{incident:num("incident")!,occurrence:get("occurrence")}:undefined}:undefined,timelineServices:ids("services"),
    options:{service:page==="Statistics"?service:undefined,filters,
      period:periods.includes(period)?period:undefined,fixed:period==="fixed"?fixed:undefined},
    detail:num("case")&&num("source")?{kind:"Investigate",source:{service:num("source")!,incident:num("case")!,occurrence:get("event"),hours:+get("hours")}}:
      get("run")&&+get("from")>0&&+get("to")<1e11?
      {kind:"Timeline",id:get("run"),start:+get("from"),end:+get("to"),timelineServices:ids("selected")}:undefined});
}

export function restorePage(codes:string[]=[]):Navigation {
  if(history.state?.insightarr)return history.state.scope===sessionRef()?destination(history.state.insightarr):{page:"Overview"};
  return location.hash==="#alerts"||location.hash.startsWith("#view?")?fromLink(codes):{page:"Overview"};
}
type Entry = {entry:number;detail:boolean;replace?:boolean};
export function rememberPage(state?:Navigation,codes:string[]=[],pending?:Entry) {
  try {
    if(!state){history.replaceState(null,"",location.pathname);return true}
    const n=destination(state);
    if(n.options)n.options={...n.options,filters:safeFilters(n.options.filters,codes)};
    const href=link(n,codes);
    if(pending&&!pending.replace){
      history.pushState({entry:pending.entry,detail:pending.detail,scope:sessionRef(),insightarr:n},"",href);
    }else if(pending||history.state?.scope!==sessionRef()||href!==location.pathname+location.search+location.hash||
        JSON.stringify(history.state?.insightarr)!==JSON.stringify(n)){
      const current=pending?{entry:pending.entry,detail:pending.detail}:history.state;
      history.replaceState({...current,scope:sessionRef(),insightarr:n},"",href);
    }
    return true;
  }catch(error){
    // Browsers can temporarily refuse history writes during rapid navigation.
    if(!(error instanceof DOMException && error.name==="SecurityError"))throw error;
    if(!state)location.replace(location.pathname);
    return false;
  }
}
