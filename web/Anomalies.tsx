import {useState} from "react";
import {ChevronDown} from "lucide-react";
import {useHistory} from "./HistoryRange";
import {instanceName, localTime} from "./NotificationRules";
import {Mark} from "./ServiceCard";
import {countLabel, DataTable, displayValue} from "./Tables";

type Service=Record<string,any>;
export type AnomalySource={service:number; incident:number; occurrence:string};
type Reading=number|null;
type Comparison={
  service:number; metric:string; label:string; unit:string; at:Reading;
  status:"Insufficient history"|"Missing observation"|"Deviation"|"Normal";
  observed:Reading; low:Reading; high:Reading; samples:number; days:number; window:7|30;
  segments:string[]; deviations:number; normal:number; incident:Reading; closed?:Reading;
  affected:{at:number;value:number}[]; related:string[]; since:Reading; rule:string;
};
type Report={at:number;rows:Comparison[]};
const rowKey=(row:Comparison)=>row.service+"/"+row.metric;
const number=(n:number)=>n.toLocaleString("en-GB",{maximumSignificantDigits:7});
const value=(n:Reading,unit:string)=>n==null?"—":number(n)+(unit==="%"?"%":" "+unit);
const typical=(row:Comparison)=>row.low==null||row.high==null?"—":
  number(row.low)+" – "+value(row.high,row.unit);

function Evidence({row,incident}:{row:Comparison;incident:boolean}) {
  const {status,normal,deviations,affected,related}=row;
  return <div className="anomaly-detail">
    <h4>Comparison rule</h4>
    <p>{row.rule} {row.rule.includes("MAD")&&<>MAD measures typical distance from the median. See Help for examples.</>}</p>
    <p>{countLabel(row.samples,"sample")} across {countLabel(row.days,"day")} in a {row.window}-day window.
      {" "}Same service and metric{row.segments.length?" · "+row.segments.join(" · "):""}.
      {row.since!=null&&<> Baseline restarted <time>{localTime(row.since)}</time>.</>}</p>
    {status==="Insufficient history"&&<p>Wait for at least 20 comparable observations on at least 3 days.
      A change to this task’s schedule may have restarted the comparison.</p>}
    {status==="Missing observation"&&<p>No usable reading. Check collection coverage and sample counts.
      A missing observation interrupts the sequence and cannot close a warning.</p>}
    {row.closed==null&&<p>Consecutive deviations · {deviations} &nbsp; Consecutive normal observations · {normal}
      {row.incident!=null?" · Three normal observations confirm recovery.":" · Three deviations open one warning."}</p>}
    {incident&&row.closed!=null&&<p>Incident closed <time>{localTime(row.closed)}</time>.</p>}
    <div className="anomaly-evidence">
      <div>
        <h4>Affected observations</h4>
        {affected.length?<><small>Up to 10 recent deviations · {row.unit==="s"?"Run starts":"Five-minute interval starts"}</small>
        <ul>{affected.map((r,i)=><li key={i}>
          <time>{localTime(r.at)}</time> · <strong>{value(r.value,row.unit)}</strong>
        </li>)}</ul></>:<p>No deviations recorded for this comparison.</p>}
      </div>
      <div>
        <h4>Related activity</h4>
        {related.length?<><ul>{related.map((item,i)=><li key={i}>{item}</li>)}</ul>
          <small>Timing alone cannot establish cause.</small></>:<p>No related activity recorded.</p>}
      </div>
    </div>
  </div>;
}

function Comparisons({rows,services,incident}:{rows:Comparison[];services:Service[];incident:boolean}) {
  const [open,expand]=useState(()=>incident?rowKey(rows[0]):"");
  const index=rows.findIndex(row=>rowKey(row)===open);
  return <DataTable phoneCards name="Anomaly comparisons"
    heads={["Service","Metric","Status","Observed","Typical range","Samples","Days","Incident","Observation time"]}
    rowKeys={rows.map(rowKey)}
    rows={rows.map(r=>[
      instanceName(services,r.service),r.label,r.status,displayValue(r.observed,value(r.observed,r.unit)),
      displayValue(r.low,typical(r)),r.samples,r.days,
      displayValue(r.incident,r.incident==null?"—":(r.closed==null?"Open":"Closed")+" #"+r.incident),
      displayValue(r.at,r.at==null?"—":localTime(r.at))
    ])}
    cells={{
      Service:(i,text)=>{
        const service=services.find(s=>s.id===rows[i].service);
        return <span>{service&&<Mark kind={service.kind}/>} {text}</span>;
      },
      Metric:(i,text)=><button type="button" className="link" aria-expanded={index===i}
        onClick={()=>expand(i===index?"":rowKey(rows[i]))}>{text}<ChevronDown aria-hidden="true"/></button>,
      Status:(_,text)=><span className={text==="Deviation"?"warn":text==="Normal"?"ok":"muted"}>{text}</span>
    }}
    detail={index<0?undefined:{index,content:<Evidence row={rows[index]} incident={incident}/>}}/>;
}

// Keep the incident snapshot separate from the latest comparison and the
// user-selected historical trend. Only an explicit refresh replaces evidence.
export function Anomalies({services,source}:{services:Service[];source?:AnomalySource}) {
  const query=source?"?"+new URLSearchParams({incident:String(source.incident),occurrence:source.occurrence}):"";
  const result=useHistory<Report>("anomalies"+query);
  const report=result?.data;
  const rows=(report?.rows??[]).filter(row=>!source||row.service===source.service&&row.incident===source.incident);
  return <section className="anomaly-detection" aria-label="Anomaly detection">
    <h3>Anomaly detection</h3>
    {source?<p>Incident #{source.incident} · Last recorded deviation for this occurrence.
      Check the incident status for recovery. The observation can predate the latest service check.</p>:
      <p>Latest comparison per instance and metric, independent of the selected history period.
        Choose a metric to inspect the rule and affected observations.</p>}
    {result?.error?<p role="alert" className="warning">{result.error} Try Refresh.</p>:
      report?<>
        <small>Snapshot · {localTime(report.at)} · Use Refresh to update. A dash means no value is available.</small>
        {rows.length?<Comparisons services={services} rows={rows} incident={!!source}/>:
          <p role="status">{source?"No comparison is available for this incident. Return to Alerts to check its history.":
            "No comparisons yet. Check that the services are enabled and collecting observations."}</p>}
      </>:<p role="status">Loading comparisons…</p>}
  </section>;
}
