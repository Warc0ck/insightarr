import {ViewState,useFilters} from "./ViewState";
import {useContext,useState} from "react";
import {ChevronDown} from "lucide-react";
import {AnnotationTrack} from "./Annotations";
import {Anomalies} from "./Anomalies";
import {elapsed, interval, PeriodChoice, RangeDetails, type Span, useHistory, useRange} from "./HistoryRange";
import {localTime} from "./NotificationRules";
import {Mark,mediaManagers} from "./ServiceCard";
import {DataTable, displayValue, durationCell, Table} from "./Tables";
import {dur, zone} from "./format";

type Row=Record<string,any>;
type Reading=number|null;
const quantity=(n:Reading,unit="",signed=false)=>n==null?"—":
  (signed&&n>0?"+":"")+n.toLocaleString("en-GB",{maximumSignificantDigits:7})+(unit==="%"?"%":unit?" "+unit:"");
const amount=(n:Reading,unit="")=>displayValue(n,quantity(n,unit));
const dated=(at:number)=>displayValue(at,localTime(at));

type Side=Span & {samples:number;excludedSamples:number;excludedSeconds:number;coverage:Reading;
  originalCoverage:Reading;resets:number;partial:boolean};
type Result={current:Side;baseline:Side;unequalCoverage:boolean;
  metrics:{label:string;unit:string;current:Reading;baseline:Reading;delta:Reading;percent:Reading}[]};

function Summary({title,side,exclude,services,selected}:{
  title:string;side:Side;exclude:boolean;services:Row[];selected:number[]
}) {
  return <section className="panel" aria-label={title}>
    <h3>{title}</h3>
    <dl>
      <div><dt>Samples</dt><dd>{quantity(side.samples)}</dd></div>
      <div><dt>Coverage</dt><dd>{quantity(side.coverage,"%")}</dd></div>
      <div><dt>Time included</dt><dd>{elapsed(side.seconds-side.excludedSeconds)}</dd></div>
    </dl>
    {exclude&&<p>Excluded {elapsed(side.excludedSeconds)} · {quantity(side.excludedSamples)} samples.
      Coverage before exclusion · {quantity(side.originalCoverage,"%")}</p>}
    {side.partial&&<div className="warn">Partial coverage</div>}
    {!!side.resets&&<div className="warn">Counter resets · {side.resets}. Totals may be incomplete.</div>}
    <AnnotationTrack start={side.start} end={side.end} services={services} selected={selected}/>
  </section>;
}

export function Compare({d,revision}:{d:Row;revision?:number}) {
  const range=useRange(revision!=null?"revision":"today",true,revision);
  const {options,update,events}=useContext(ViewState);
  const [filters,change]=useFilters();
  const exclude=!!filters.exclude;
  const service=String(options.service??"");
  const {span,data}=range;
  const before=data?.baseline;
  const url=span?.seconds&&before?.seconds?"compare?"+interval(span)+"&beforeStart="+before.start+"&beforeEnd="+before.end+
    "&exclude="+exclude+(service?"&service="+service:""):undefined;
  const result=useHistory<Result>(url);
  const report=result?.data;
  const hasEvents=!service||d.services.some((s:Row)=>s.id===Number(service)&&mediaManagers.includes(s.kind));
  const scope={exclude,services:d.services,selected:service?[Number(service)]:[]};
  return <section className="comparison">
    <h2>Compare</h2>
    <div className="stat-controls">
      <PeriodChoice range={range}/>
      <label>Service<select value={service} onChange={event=>update({service:Number(event.target.value)||undefined})}>
        <option value="">All services</option>
        {d.services.map((s:Row)=><option key={s.id} value={s.id}>{s.name}</option>)}
        {service&&!d.services.some((s:Row)=>String(s.id)===service)&&<option value={service}>Removed service</option>}
      </select></label>
      <label className="check"><input type="checkbox" checked={exclude} onChange={event=>change({exclude:event.target.checked})}/>
        Exclude maintenance windows</label>
      {events&&!hasEvents&&<small>History events are available for media managers only.</small>}
      {events&&hasEvents&&span&&<button disabled={span.end>(data?.now??d.now)}
        onClick={()=>events({start:span.start,end:span.end},options.service)}>View events</button>}
    </div>
    <RangeDetails range={range} retention="31 days of minute coverage and transfers · 90 days of tasks and events"/>
    {range.period==="revision"&&<p>The recorded change is the boundary between two 24-hour periods.</p>}
    <p>{exclude?"Maintenance and corresponding intervals are excluded on both sides. Original samples are preserved.":
      "Includes maintenance. Compare rates as well as totals when the workload or elapsed time differs."}</p>
    {result?.error?<p className="warning" role="alert">{result.error}</p>:report?<>
      <div className="comparison-cards">
        <Summary title="Baseline" side={report.baseline} {...scope}/>
        <Summary title="Current" side={report.current} {...scope}/>
      </div>
      {report.current.end>(data?.now??d.now)&&<p className="warning">This period extends into the future. Check again after it ends for a full comparison.</p>}
      {report.unequalCoverage&&<p className="warning">Unequal coverage. Differences may reflect missing observations.</p>}
      <h3>Measured changes</h3>
      <p>Current minus baseline. A dash means insufficient evidence. A zero baseline only shows the absolute change. Percentage point changes use pp.</p>
      <DataTable name="Measured changes" heads={["Metric","Baseline","Current","Change","Relative change"]}
        rows={report.metrics.map(m=>[m.label,amount(m.baseline,m.unit),amount(m.current,m.unit),
          displayValue(m.delta,quantity(m.delta,m.unit==="%"?"pp":m.unit,true)),
          displayValue(m.percent,m.baseline===0?"—":quantity(m.percent,"%",true))])}/>
    </>:url?<p role="status">Comparing periods…</p>:data&&<p role="status">No elapsed time yet. Choose two non-empty periods to compare.</p>}
  </section>;
}

type Observation={start:number;end:number;samples:number;failures:number;availability:Reading;
  medianMs:Reading;p95Ms:Reading;taskRuns:number;taskFailures:Reading;medianSeconds:Reading;p95Seconds:Reading;
  disconnects:number;minutes:number;totalMinutes:number};
type Instance=Observation & {service:number;name:string;kind:string;enabled:boolean;successes:number;partial:number;
  latencySamples:number;downloads:number;trend:Observation[]};
type PerformanceReport={start:number;end:number;rows:Instance[];resolution:"detail"|"hour"|"day"};
const resolutions={detail:"Detailed observations",hour:"Hourly summaries (UTC)",day:"Daily summaries (UTC)"};

function Trend({row,services,span}:{row:Instance;services:Row[];span:Span}) {
  const [metric,choose]=useState<"medianMs"|"p95Ms"|"availability"|"medianSeconds"|"failures">("medianMs");
  const values=row.trend.map(point=>metric==="failures"&&!point.samples?null:point[metric]);
  const peak=metric==="availability"?100:Math.max(1,...values.map(v=>v??0));
  return <div className="performance-trend">
    <h3>{row.name} · Trends</h3>
    <p>{quantity(row.successes)} successful checks · {quantity(row.partial)} partial · {quantity(row.failures)} failed
      {" · "}{quantity(row.latencySamples)} latency measurements
      {row.kind==="qBittorrent"&&<> · {quantity(row.downloads)} download progress observations</>}</p>
    <div className="stat-controls">
      <label>Trend<select value={metric} onChange={event=>choose(event.target.value as typeof metric)}>
        <option value="medianMs">Median API latency</option><option value="p95Ms">95th percentile API latency</option>
        <option value="availability">Availability</option><option value="medianSeconds">Median task duration</option>
        <option value="failures">Failed checks</option>
      </select></label>
    </div>
    {values.some(n=>n!=null)?<>
      <small>Scale · 0 to {metric==="medianSeconds"?dur(peak):quantity(peak,metric==="availability"?"%":metric.endsWith("Ms")?"ms":"")}
        {" · "}Striped columns have no reading. Exact values appear below.</small>
      <div className="trend-bars" aria-hidden="true">
        {row.trend.map((r,i)=><div key={r.start} className={values[i]==null?"unmeasured":""}>
          {values[i]!=null&&<div style={{height:Math.max(1,100*values[i]!/peak)+"%"}}/>}
        </div>)}
      </div>
      <div className="split"><small>{localTime(span.start)}</small><small>{localTime(span.end)}</small></div>
    </>:<p>No measurements for this trend.</p>}
    <AnnotationTrack start={span.start} end={span.end} services={services} selected={[row.service]}/>
    <DataTable phoneCards name="Trend measurements" heads={["Start","End","Covered minutes","Checks","Availability","Failed checks",
      "Disconnects","API median","API p95","Task runs","Reported failures","Task median","Task p95"]}
      rows={row.trend.map(point=>[dated(point.start),dated(point.end),point.minutes+" / "+point.totalMinutes,
        point.samples,amount(point.availability,"%"),point.samples?point.failures:null,point.samples?point.disconnects:null,amount(point.medianMs,"ms"),
        amount(point.p95Ms,"ms"),point.taskRuns,point.taskRuns?point.taskFailures:null,durationCell(point.medianSeconds),durationCell(point.p95Seconds)])}/>
  </div>;
}

export function Performance({d}:{d:Row}) {
  const range=useRange("24h");
  const {options,update}=useContext(ViewState);
  const open=options.service;
  const expand=(service?:number)=>update({service});
  const span=range.span;
  const result=useHistory<PerformanceReport>(span?"performance?"+interval(span):undefined);
  const rows=result?.data?.rows??[];
  const index=rows.findIndex(r=>r.service===open);
  return <section className="performance">
    <h2>Service Performance</h2>
    {open&&result?.data&&index<0&&<p className="warning">Removed service or unavailable history. <button onClick={()=>expand()}>Clear selection</button></p>}
    <div className="stat-controls"><PeriodChoice range={range}/></div>
    <RangeDetails range={range} retention="Detail · 31 days. Hourly summaries · 90 days. Daily summaries · 365 days."/>
    {result?.error?<p className="warning" role="alert">{result.error}</p>:result?.data&&span?<>
      <h3>{resolutions[result.data.resolution]}</h3>
      <p>Choose an instance to inspect its trends. Availability counts successful and failed checks only.
        Missing checks do not count as downtime. A dash means no reading. Reported failures require a known task outcome. The 95th percentile (p95) shows slower results.</p>
      <DataTable phoneCards name="Service Performance" heads={["Service","Covered minutes","Checks","Availability","API median","API p95",
        "Failed checks","Disconnects","Task runs","Reported failures","Task median","Task p95"]}
        rowKeys={rows.map(row=>String(row.service))}
        cells={{Service:(i,name)=><button className="link" aria-expanded={rows[i].service===open}
          onClick={()=>expand(open===rows[i].service?undefined:rows[i].service)}>
          <Mark kind={rows[i].kind}/>{name}<ChevronDown aria-hidden="true"/>
        </button>}}
        rows={rows.map(row=>[row.name,row.minutes+" / "+row.totalMinutes,row.samples,
          row.samples?amount(row.availability,"%"):displayValue(null,"No checks"),
          amount(row.medianMs,"ms"),amount(row.p95Ms,"ms"),row.samples?row.failures:null,row.samples?row.disconnects:null,
          row.taskRuns,row.taskRuns?row.taskFailures:null,durationCell(row.medianSeconds),durationCell(row.p95Seconds)])}
        detail={index>=0?{index,content:<Trend key={open} row={rows[index]} services={d.services} span={span}/>} : undefined}/>
    </>:span&&<p role="status">Loading performance…</p>}
    <Anomalies services={d.services}/>
  </section>;
}

type Change={id:number;at:number;area:string;subject:string;previous:Row|null;current:Row|null;schedule:boolean};
function readable(value:unknown):string {
  if(value==null)return "—";
  if(Array.isArray(value))return value.map(readable).join(", ")||"None";
  if(typeof value==="object")return Object.entries(value).map(([field,item])=>field+" · "+readable(item)).join(" / ")||"None";
  if(typeof value==="boolean")return value?"On":"Off";
  return String(value)||"None";
}
function setting(field:string,value:unknown) {
  if(value==null)return "—";
  if(field==="minutes"&&typeof value==="object")
    return Object.entries(value).map(([id,list])=>"Service #"+id+" · "+readable(list)).join(" / ")||"None";
  if(field==="days"&&Array.isArray(value))
    return value.map(i=>["Mon","Tue","Wed","Thu","Fri","Sat","Sun"][i]).join(", ")||"Once";
  if(field==="services"&&Array.isArray(value))return value.map(n=>"#"+n).join(", ")||"All services";
  return readable(value);
}

function BeforeAfter({change,compare}:{change:Change;compare:(at:number)=>void}) {
  const fields=[...new Set([...Object.keys(change.previous??{}),...Object.keys(change.current??{})])];
  return <div className="configuration-values">
    <h3>{change.area} · {change.subject}</h3>
    <Table heads={["Setting","Previous","Current"]} rows={fields.map(field=>[
      field==="anomalies"?"Anomaly alerts":field.replace(/_/g," ").replace(/([a-z])([A-Z])/g,"$1 $2"),
      setting(field,change.previous?.[field]),setting(field,change.current?.[field])])} empty="No recorded values"/>
    {change.schedule&&<button onClick={()=>compare(change.at)}>Compare 24 hours before and after</button>}
  </div>;
}

export function Configuration({d,compare}:{d:Row;compare:(at:number)=>void}) {
  const range=useRange("7d");
  const [detail,expand]=useState<number>();
  const span=range.span;
  const result=useHistory<{rows:Change[]}>(span?"configuration?"+interval(span):undefined);
  const rows=result?.data?.rows??[];
  const index=rows.findIndex(r=>r.id===detail);
  return <section className="configuration-history">
    <h2>Configuration History</h2>
    <div className="stat-controls"><PeriodChoice range={range}/></div>
    <RangeDetails range={range} retention="Redacted changes · 365 days"/>
    <p>Times use {zone}. Choose a change to see previous and current settings.
      Credentials, addresses and free text are omitted.</p>
    {result?.error?<p className="warning" role="alert">{result.error}</p>:result?.data?
      <DataTable name="Configuration History" heads={["Changed","Area","Subject","Action"]}
        rowKeys={rows.map(r=>String(r.id))}
        rows={rows.map(row=>[dated(row.at),row.area,row.subject,row.previous==null?"Created":row.current==null?"Removed":"Updated"])}
        cells={{Subject:(i,subject)=><button className="link" aria-expanded={detail===rows[i].id}
          onClick={()=>expand(detail===rows[i].id?undefined:rows[i].id)}>{subject}<ChevronDown aria-hidden="true"/></button>}}
        detail={index>=0?{index,content:<BeforeAfter change={rows[index]} compare={compare}/>} : undefined}/>:
      span&&<p role="status">Loading configuration changes…</p>}
  </section>;
}
