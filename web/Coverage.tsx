import {interval, type Span, useHistory} from "./HistoryRange";
import {time} from "./format";

const labels = {
  tasks: "Task runs", events: "History entries", transfers: "Speed samples",
  counters: "Counter readings", alerts: "Alerts (all types)",
};
type Metric = keyof typeof labels;
type Instance = {
  service: number; name: string; kind: string; state: string; last: number|null;
  minutes: number; total: number; partial: boolean; limits: string[];
  active: boolean; activeSince: number|null; recovered: number;
  lastGap: {start:number; end:number}|null;
  counts: Record<Metric, number|null>;
};
type Report = {hours:number; start:number; end:number; rows:Instance[]};

function activity(row:Instance, metric:Metric) {
  const count = row.counts[metric];
  if (count === null) return "Unsupported";
  if (count > 0) return count.toLocaleString("en-GB");
  if (metric === "transfers") return "Missing samples";
  if (metric === "counters") return row.counts.transfers ? "No counter readings" : "Missing samples";
  if (row.partial || (metric === "events" && row.limits.some(l => l.includes("history"))))
    return "None recorded · incomplete";
  return "0 observed";
}

export function Coverage({hours, service, metric, stamp, span}:{
  hours:number; service?:string|number; metric?:string; stamp?:number; span?:Pick<Span,"start"|"end">;
}) {
  const result=useHistory<Report>("coverage?"+(span?interval(span):"hours="+hours),stamp);
  const report=result?.data;
  if (result?.error) return <p className="warning" role="status">Coverage unavailable. Try Refresh.</p>;
  if (!report) return <p role="status">Loading coverage…</p>;
  const rows = report.rows.filter(r => !service || String(r.service) === String(service));
  if (!rows.length) return <p>No services in this selection.</p>;
  const keys:Metric[] = metric === "transfers" ? ["transfers", "counters"] :
    metric === "overlaps" ? ["tasks"] : metric && metric in labels ? [metric as Metric] :
    Object.keys(labels) as Metric[];
  const partial = rows.filter(r => r.partial || r.limits.length).length;
  return <details className="timer-checks">
    <summary>Collection coverage · {span ? "Selected period" : hours === 168 ? "7 days" : "24 hours"} · {" "}
      {partial ? <span className="warn">{partial} of {rows.length} partial or limited</span> : "All minutes sampled"}
    </summary>
    <p>{time(report.start, true)} – {time(report.end, true)}. Each full minute counts once if a poll succeeded.
      Short activity between polls can be missed. Display limits do not reduce Statistics totals.</p>
    <div className="timer-grid">
      {rows.map(r => <div key={r.service}>
        <strong>{r.name}</strong> · Live · {r.state}
        <small>Live · Last success · {time(r.last, true)}</small>
        <div>{r.minutes.toLocaleString("en-GB")} of {r.total.toLocaleString("en-GB")} minutes sampled</div>
        {r.active && <div className="warn">Live · Active gap · {r.activeSince ? "since " + time(r.activeSince, true) : "start unknown"}</div>}
        {r.lastGap && <div>Recovered gaps · {r.recovered}
          <small>Latest · {time(r.lastGap.start, true)} – {time(r.lastGap.end, true)}</small>
        </div>}
        {r.limits.map(note => <div key={note} className="warn">{note}</div>)}
        {keys.map(k => <div key={k}>{labels[k]} · {activity(r, k)}</div>)}
      </div>)}
    </div>
  </details>;
}
