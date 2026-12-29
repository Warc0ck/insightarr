import {useRef,useState} from "react";
import {Hourly,OverlapHeatmap} from "./Charts";
import {AnnotationTrack} from "./Annotations";
import {Coverage} from "./Coverage";
import {interval,useHistory,type Span} from "./HistoryRange";
import {localTime} from "./NotificationRules";
import {time,dur,speed,gigabytes,zone} from "./format";
import {SortControls,useTableOrder,ordered,Table,DataTable,dateCell,durationCell,rateCell,volumeCell} from "./Tables";

type Row=Record<string,any>;
type SortState=ReturnType<typeof useTableOrder>;
export function HourlyResults({full,span,metric,service,direction,source,alertOrder,services}:{
  full:Row;span:Pick<Span,"start"|"end">;metric:string;service:string;direction:string;source:string;alertOrder:SortState;services:Row[];
}) {
  const grid=useRef<HTMLDivElement>(null);
  const [choice,select]=useState<string>();
  const selected=choice&&full.hourWindows[choice]?choice:undefined;
  const bounds=selected&&full.hourWindows[selected];
  const window=bounds?{start:bounds[0],end:bounds[1]}:span;
  const overlaps=metric==="overlaps";
  const request=selected&&bounds?source+(overlaps?
    interval(span)+"&overlapHour="+encodeURIComponent(selected):interval(window)):undefined;
  const result=useHistory<Row>(request);
  const data=request?result?.data:full;
  const filter={selected,select};
  function clear() {
    grid.current?.querySelector<HTMLButtonElement>('[aria-pressed="true"]')?.focus();
    select(undefined);
  }
  const chart=<div ref={grid}>
    {overlaps?<OverlapHeatmap data={full} filter={filter}/>:
      <Hourly data={full} direction={direction} filter={filter}/>}
    {bounds&&<div className="hour-selection">
      <div role="status"><strong>Selected hour</strong> {localTime(window.start)} – {localTime(window.end)}
        {window.end-window.start>3600&&<small> · Includes both occurrences of the repeated hour</small>}</div>
      <button type="button" onClick={clear}>Clear selection</button>
    </div>}
    {!data&&(result?.error?<p className="warning" role="alert">{result.error} Clear the selection or try Refresh.</p>:
      <p role="status">Loading selected hour…</p>)}
  </div>;
  return <>
    {overlaps?<Overlaps d={data} chart={chart} selected={!!selected}/>:
      <Observations data={data} period={bounds?time(window.start,true)+" – "+time(window.end,true):"Full period"} metric={metric} chart={chart} direction={direction} alertOrder={alertOrder} selected={!!selected}/>}
    <AnnotationTrack start={window.start} end={window.end} services={services} selected={service?[Number(service)]:[]}/>
    <Coverage hours={(window.end-window.start)/3600} span={window} metric={metric} service={service}/>
  </>;
}

function CounterCoverage({rows}:{rows:Row[]}) {
  const pending=rows.filter(r=>r.volume.downloaded==null);
  const incomplete=rows.filter(r=>r.volume.partial && r.volume.downloaded!=null);
  if(!pending.length&&!incomplete.length) return null;
  return <div className="counter-coverage" role="status">
    {pending.map(r=><p key={r.service}><strong>{r.name}</strong> · Waiting for two comparable counter readings in this period.</p>)}
    {incomplete.map(({service,name,volume:v})=><p key={service}>
      <strong>{name} · Partial totals</strong> · {time(v.first,true)} – {time(v.last,true)}
      {v.resets>0 && " · Counter resets: "+v.resets}
      {v.gaps>0 && " · Collection gaps: "+v.gaps}
    </p>)}
  </div>;
}

function Observations({data,period,metric,chart,direction,alertOrder,selected}:{
  data?:Row;period:string;metric:string;chart:React.ReactNode;direction:string;alertOrder:SortState;selected:boolean;
}) {
  const rows:Row[]=data?.rows??[];
  const total=rows.reduce((n,r)=>n+r.n,0);
  const average=(k:string)=>rows.reduce((n,r)=>n+r[k]*r.n,0)/(total||1);
  const max=(k:string)=>rows.reduce((n,r)=>Math.max(n,r[k]),0);
  let title:string, info:string, cards:[string,string|number][], heads:string[], body:any[][];
  switch(metric) {
    case "tasks":
      title="Completed runs by hour";
      info="Runs are counted when they end. Durations include the whole run, including failed attempts.";
      cards=[["Task runs",total],["Average duration",dur(average("mean"))],["Longest run",dur(max("peak"))]];
      heads=["Service","Task","Runs","Average","Longest","Last completion"];
      body=rows.map(r=>[r.name,r.label,r.n,durationCell(r.mean),durationCell(r.peak),dateCell(r.latest)]);
      break;
    case "transfers": {
      const measured=rows.filter(r=>r.volume.downloaded!=null);
      const sum=(field:string)=>measured.length?measured.reduce((n,r)=>n+r.volume[field],0):null;
      title="Average "+(direction==="down"?"download":"upload")+" speed · MiB/s";
      info="Totals use changes in qBittorrent counters within the selected period. Intervals spanning a detected reset are excluded. 1 GB = 1,000,000,000 bytes.";
      cards=[["Downloaded",gigabytes(sum("downloaded"))],["Uploaded",gigabytes(sum("uploaded"))],
        ["Average download",speed(average("down"))],["Average upload",speed(average("up"))]];
      heads=["Client","Downloaded","Uploaded","Samples","Avg download","Peak download","Avg upload","Peak upload"];
      body=rows.map(r=>[r.name,volumeCell(r.volume.downloaded),volumeCell(r.volume.uploaded),r.n,
        rateCell(r.down),rateCell(r.peakDown),rateCell(r.up),rateCell(r.peakUp)]);
      break;
    }
    case "events":
      title="Recorded *arr events by hour";
      info="Counts use the event time reported by each service. One download can generate several events.";
      cards=[["Events",total],["Event types",new Set(rows.map(r=>r.label)).size],["Services",new Set(rows.map(r=>r.name)).size]];
      heads=["Service","Event","Count","First event","Last event"];
      body=rows.map(r=>[r.name,r.label,r.n,dateCell(r.first),dateCell(r.latest)]);
      break;
    default:
      const resolved=rows.reduce((n,r)=>n+r.resolved,0);
      title="Alerts opened by hour";
      info="Includes dismissed alerts opened in this period. Average recovery time uses resolved alerts only.";
      cards=[["Opened",total],["Still open · Live",rows.reduce((n,r)=>n+r.open,0)],["Resolved",resolved]];
      heads=["Service","Alert","Opened","Still open","Resolved","Avg recovery"];
      body=ordered(rows,alertOrder.active,r=>({
        Service:r.name,Alert:r.label,Opened:r.n,"Still open":r.open,Resolved:r.resolved,"Avg recovery":r.mean
      })).map(r=>[r.name,r.label,r.n,r.open,r.resolved,dur(r.mean)]);
  }
  return <section className="observations">
    <h3>Summary · {period}</h3>
    {total>0||!data?<div aria-busy={!data} className={"stat-summary"+(metric==="transfers"?" transfer-summary":"")}>{cards.map(([label,value])=>
      <div key={label}><small>{label}</small><strong>{data?value:"…"}</strong></div>)}</div>
    :<p className="empty">{selected?"No observations for this hour":"No observations for this selection"}</p>}
    {metric==="transfers" && <CounterCoverage rows={rows}/>}
    <h3>{title}</h3>
    <p>{zone} · A dash means no recorded observation. Blank cells fall outside the selected period.</p>
    {chart}
    <div hidden={!data}>
      <h2>Breakdown{selected?" · Selected hour":""}</h2>
      <p>{info}</p>
      {metric==="alerts"?<div className="phone-cards">
        <div className="alert-order card-order"><SortControls columns={heads} sorting={alertOrder}/></div>
        <Table heads={heads} rows={body} sorting={alertOrder}/>
      </div>:
        <DataTable phoneCards key={metric} name={metric+" breakdown"} heads={heads} rows={body}/>}
    </div>
  </section>;
}

function Overlaps({d,chart,selected}:{d?:Row;chart:React.ReactNode;selected:boolean}) {
  return (
    <>
      <h3>RSS overlaps · selected period</h3>
      <p>
        Service pairs per hour · {zone}. A dash means no recorded overlap,
        including periods without observations.
      </p>
      {chart}
      <div hidden={!d}>
        {selected&&<p>Selected hour · Pairs are grouped by overlap start. Durations include the whole overlap within the original period.</p>}
        <h2>Observed Overlaps · {d?.pairCount}</h2>
        {d?.limited && <p>Limited to the last 20,000 runs.</p>}
        <DataTable phoneCards name="Observed Overlaps"
          heads={["Start", "Service", "Concurrent Service", "Overlap"]}
          rows={d?.overlaps.map((o: Row) => [
            dateCell(o.at),
            o.a,
            o.b,
            durationCell(o.duration),
          ])??[]}
        />
        <h2>Jellyfin and *arr · {d?.mediaCount} task overlaps</h2>
        <p>
          Completed time intervals across services, including failed runs.
          Concurrent work alone does not establish disk contention or access to
          the same file.
        </p>
        <DataTable phoneCards name="Jellyfin overlaps"
          heads={["Start", "Jellyfin task", "Concurrent task", "Overlap"]}
          rows={d?.media.map((o: Row) => [
            dateCell(o.at),
            o.jelly,
            o.arr,
            durationCell(o.duration),
          ])??[]}
        />
        <h2>Collection Gaps</h2>
        <DataTable phoneCards name="Collection Gaps"
          heads={["Service", "From", "Until"]}
          rows={d?.gaps.map((r: Row) => [
            r.name,
            dateCell(r.at),
            dateCell(r.until),
          ])??[]}
        />
      </div>
    </>
  );
}
