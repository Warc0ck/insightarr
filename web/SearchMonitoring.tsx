import {DataTable, dateCell, displayValue} from "./Tables";
import {time} from "./format";

type Row = Record<string, any>;
type Reading = number | null | undefined;
type Indexer = {
  id:number; name:string; state:"Available"|"Blocked"|"Disabled"|"Unknown"; blockedUntil:number|null;
};
type Queries = {
  indexerId:number; indexer:string; source:string; type:string; category:string;
  success:number; failed:number; unknown:number; averageMs:number|null;
};
type Byparr = {
  active?:number; capacity?:number; queue?:number; queueLimit?:number;
  waitSeconds?:number; durationSeconds?:number; requests?:Record<string,number>;
  successRate?:number; memoryBytes?:number; memoryLimit?:number; stops?:number;
  timeouts?:number; complete?:boolean;
};
type Metric = [string, string|Reading, string?];

export const searchViews:Partial<Record<string,string[]>> = {
  Prowlarr:["Indexers","Queries"],
  Byparr:["Capacity","Requests","Timeouts"],
};

export function missingMetrics(kind:string, report?:Row) {
  return kind==="Byparr" && report?.features?.some((f:Row)=>f.id!=="status" && f.status!=="Supported");
}

const format = new Intl.NumberFormat("en-GB",{maximumFractionDigits:2});
function unit(value:Reading, suffix:string) {
  if(value==null)return null;
  if(suffix==="%" && value<100 && value>99.99)return ">99.99%";
  return (value>0 && value<0.01?"<0.01":format.format(value))+suffix;
}
const memory = (bytes:Reading) => bytes==null ? null : unit(bytes/1048576," MiB");
const elapsed = (n:Reading) => n!=null && n<1 ? unit(n*1000," ms") : unit(n," s");
function timeouts(b:Byparr) {
  if(b.timeouts==null)return null;
  return b.complete ? b.timeouts : "At least "+b.timeouts;
}

function indexerCounts(s:Row) {
  const rows:Indexer[]|undefined=s.stats.prowlarr?.indexers;
  const count = (state:Indexer["state"]) => rows?.filter(i=>i.state===state).length;
  const unknown=count("Unknown");
  return {total:rows?.length, unknown, disabled:count("Disabled"),
    available:unknown ? null : count("Available"), blocked:unknown ? null : count("Blocked")};
}

export function SearchSummary({s}:{s:Row}) {
  if(s.kind==="Prowlarr"){
    const c=indexerCounts(s);
    return <>
      <h2>{c.total==null ? "Indexers unavailable" : c.total+" indexer"+(c.total===1?"":"s")}</h2>
      <small>{c.total==null ? "Check capabilities" : c.unknown ? c.unknown+" with unknown status" :
        c.available+" available · "+c.blocked+" blocked"}</small>
    </>;
  }
  const b:Byparr=s.stats.byparr ?? {};
  return <>
    <h2>{b.active??"—"} / {b.capacity??"—"} browsers</h2>
    <small>Queue · {b.queue??"—"} · HTTP 408 (15 min) · {timeouts(b)??"Unavailable"}</small>
  </>;
}

export function searchMetrics(s:Row):Metric[] {
  if(s.kind==="Prowlarr"){
    const c=indexerCounts(s);
    return [["Indexers",c.total,"Indexers"],["Available",c.available],["Blocked",c.blocked],
      ["Disabled",c.disabled],["Unknown",c.unknown]];
  }
  const b:Byparr=s.stats.byparr ?? {};
  return [["Active browsers",b.active,"Capacity"],["Capacity",b.capacity],["Queue depth",b.queue],
    ["Success rate",unit(b.successRate,"%"),"Requests"],["HTTP 408 · 15 min",timeouts(b),"Timeouts"],
    ["Memory usage",memory(b.memoryBytes)]];
}

function Readings({items}:{items:Metric[]}) {
  return <dl className="search-readings">
    {items.map(([name,value])=><div key={name}><dt>{name}</dt><dd>{value??"—"}</dd></div>)}
  </dl>;
}

function Indexers({s}:{s:Row}) {
  const rows:Indexer[]|undefined=s.stats.prowlarr?.indexers;
  if(!rows)return <p className="warning">Indexers unavailable. Check access in Settings → Services → Capabilities.</p>;
  if(!rows.length)return <p>No indexers configured in Prowlarr.</p>;
  return <>
    <p>Indexer status at {time(s.checked,true)}. Available means enabled with no reported block.
      Check the next collection after a temporary block expires.</p>
    {rows.some(r=>r.state==="Unknown")&&<p className="warning">
      Some indexer states are unknown. Available and blocked totals need a complete reading.
    </p>}
    <DataTable name="Indexers" heads={["Indexer","Status","Blocked until"]}
      rows={rows.map(r=>[r.name,r.state,dateCell(r.blockedUntil)])}/>
  </>;
}

function QueryBreakdown({s,period}:{s:Row;period:string}) {
  const rows:Queries[]|undefined=s.prowlarr?.queries;
  const current=s.online && s.capabilities?.features?.some((f:Row)=>f.id==="history" && f.status==="Supported");
  const limited=s.stats.prowlarr?.historyLimited;
  const total = (key:"success"|"failed"|"unknown") => rows?.reduce((sum,r)=>sum+r[key],0);
  return <>
    <h3>Observed queries · {period}</h3>
    {(!current||limited||!rows)&&<p className="warning">
      {limited ? "Limited history. Some queries may be missing." : "Current query history unavailable."}
      {" "}Only retained observations are shown.
    </p>}
    {!rows?.length ? <p>{current && !limited && rows ? "No queries observed in this period." :
      "No retained queries for this period. Check Prowlarr history access."}</p> : <>
      <Readings items={[["Successful",total("success")],["Failed",total("failed")],["Unknown outcome",total("unknown")]]}/>
      <p>Grouped by indexer, source, search type and error category. Unknown means the history did not
        identify that value. Average response excludes cached results and missing timings.</p>
      <DataTable name="Queries"
        heads={["Indexer","Source","Search type","Successful","Failed","Unknown","Avg. response","Error category"]}
        rows={rows.map(r=>[r.indexer,r.source,r.type,r.success,r.failed,r.unknown,
          displayValue(r.averageMs,unit(r.averageMs," ms")??"—"),r.category])}/>
    </>}
  </>;
}

function Capacity({b}:{b:Byparr}) {
  return <>
    <h3>Browsers and queue</h3>
    <Readings items={[["Queue limit",b.queueLimit],["Avg. queue wait",elapsed(b.waitSeconds)],
      ["Avg. request duration",elapsed(b.durationSeconds)]]}/>
    <h3>Memory protection</h3>
    <Readings items={[["Memory limit",memory(b.memoryLimit)],["Protection stops",b.stops]]}/>
    <p>Queue wait, request duration and protection stops cover the lifetime of the reported counters.</p>
  </>;
}

function Requests({b}:{b:Byparr}) {
  const rows=Object.entries(b.requests??{});
  if(!rows.length)return <p className="warning">Request counts unavailable. Check the Byparr metrics endpoint.</p>;
  return <>
    <h3>Requests by status</h3>
    <p>These counters accumulate until reset. Success rate is the share of reported requests with HTTP 200.
      A missing status has no reading.</p>
    {b.successRate==null&&<p className="warn">Success rate unavailable. Check the status counters and request volume.</p>}
    <DataTable name="Requests by status" heads={["HTTP status","Requests"]} rows={rows}/>
  </>;
}

function Timeouts({s,b,period}:{s:Row;b:Byparr;period:string}) {
  const summary=s.byparr;
  return <>
    <h3>Byparr timeouts</h3>
    <p>Three HTTP 408 responses in a rolling 15-minute window trigger a warning.
      Recovery requires enough measurements to confirm fewer than three.</p>
    {b.timeouts==null ? <p className="warning">Unavailable · No current HTTP 408 counter. Check Byparr metrics.</p> :
      !b.complete&&<p className="warning">Incomplete 15-minute window. The count is a lower bound.
        New collection, counter resets, gaps or an interval crossing the window boundary can limit the reading.</p>}
    <h3>{period}</h3>
    <Readings items={[["Observed timeouts",summary?.intervals ? summary.observedTimeouts : "Unavailable"],
      ["Valid intervals",summary?.intervals]]}/>
    <p>Only counter increases measured entirely within this period count. Gaps and resets can hide timeouts.</p>
  </>;
}

export function SearchPanel({s,view,period}:{s:Row;view:string;period:string}) {
  const b=s.stats.byparr??{};
  switch(view){
    case "Indexers": return <Indexers s={s}/>;
    case "Queries": return <QueryBreakdown s={s} period={period}/>;
    case "Capacity": return s.online ? <Capacity b={b}/> : null;
    case "Requests": return s.online ? <Requests b={b}/> : null;
    case "Timeouts": return <Timeouts s={s} b={b} period={period}/>;
    default: return null;
  }
}
