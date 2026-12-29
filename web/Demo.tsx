import {useRef, useState} from "react";
import {FlaskConical, RotateCcw, X} from "lucide-react";
import {api} from "./api";
import "./demo.css";

const examples = [
  ["offline", "Service offline", "Whisparr will be unavailable for two minutes. Check Alerts."],
  ["stalled", "Download stalled", "One Sonarr download stops for two minutes. Open Activity → Queue."],
  ["timeout", "Byparr timeout", "Adds three HTTP 408 responses. Check Monitoring → Byparr."],
  ["conflict", "RSS scheduling conflict", "Sonarr and Radarr overlap. Open Statistics → Overlaps."],
  ["scan", "Jellyfin scan", "Starts a library scan. Check Activity → Tasks."],
  ["trickplay", "Trickplay generation", "Starts a preview job. Inspect Jellyfin → Trickplay after it finishes."],
  ["recover", "Service recovered", "Restores the service, download and timers. Earlier timeouts stay in their 15-minute window."],
] as const;
type Controls = {revision:string; now:number};
type Metric = {id:string; label:string; current:number|null};
const preview = ["downloads.imports", "incidents.opened", "rss.starts", "library.scans"];

export function Demo({onChange}:{onChange?:()=>void}) {
  const panel = useRef<HTMLDialogElement>(null);
  const [controls,setControls] = useState<Controls>();
  const [busy,setBusy] = useState(false);
  const [message,setMessage] = useState("");
  const [error,setError] = useState("");
  const [confirm,setConfirm] = useState(false);
  const [report,setReport] = useState<Metric[]>([]);

  async function open() {
    setConfirm(false);
    setControls(undefined);
    setMessage("");
    setError("");
    setReport([]);
    setBusy(true);
    panel.current?.showModal();
    try {
      const current:Controls=await api("demo/state");
      setControls(current);
      const params = new URLSearchParams({start:String(current.now-86400), end:String(current.now)});
      for(const section of ["downloads","incidents","rss","library"])params.append("section",section);
      const response = await api("reports/summary?"+params);
      setReport(response.metrics.filter((m:Metric)=>preview.includes(m.id)));
    } catch (e:any) {setError(e.message)}
    finally {setBusy(false)}
  }
  async function run(action:string, feedback:string) {
    if(!controls || busy)return;
    setBusy(true);
    setError("");
    setMessage("");
    try {
      setControls(await api("demo/scenario",{action,confirm,revision:controls.revision}));
      setConfirm(false);
      setReport([]);
      setMessage(feedback);
      onChange?.();
    } catch(e:any) {setError(e.message)}
    finally {setBusy(false)}
  }
  return <>
    <div className="demo-strip">
      <strong><FlaskConical aria-hidden/> Demo Mode</strong>
      <span>Simulated activity · No external connections or deliveries</span>
      <button disabled={busy} onClick={open} aria-haspopup="dialog">Demo controls</button>
    </div>
    <dialog aria-labelledby="demo-heading" className="demo-dialog" ref={panel}>
      <div className="split">
        <h2 id="demo-heading">Demo controls</h2>
        <button aria-label="Close demo controls" onClick={()=>panel.current?.close()}><X aria-hidden/></button>
      </div>
      <p>These seven services and their 30 days of history are simulated. No messages or commands leave this demo.</p>
      {report.length>0&&<>
        <h3>Sample report · Last 24 hours</h3>
        <dl>{report.map(m=><div key={m.id}><dt>{m.label}</dt><dd>{m.current??"—"}</dd></div>)}</dl>
        <small>Snapshot at opening. See Statistics → Reports for coverage, gaps and custom dates.</small>
      </>}
      <h3>Try a scenario</h3>
      <div className="demo-examples">
        {examples.map(([action,title,detail])=><button type="button" key={action}
          disabled={!controls||busy||confirm} onClick={()=>run(action,detail)}>
          <strong>{title}</strong><small>{detail}</small>
        </button>)}
      </div>
      <div role="status">{busy?"Updating demo…":message}</div>
      {error&&<p role="alert" className="warning">{error}</p>}
      {confirm&&<p>Replace all simulated service history, alerts and notes on those alerts? Your administrator account stays in place. This cannot be undone.</p>}
      <div className="demo-actions">
        {confirm?<><button disabled={busy} onClick={()=>setConfirm(false)}>Cancel</button>
          <button disabled={busy} className="primary" onClick={()=>run("reset","Demo data reset. Fresh examples are ready.")}>Confirm reset</button></>:
          <><button disabled={!controls||busy} onClick={()=>setConfirm(true)}><RotateCcw aria-hidden/> Reset demo data</button>
          <button className="primary" onClick={()=>panel.current?.close()}>Close</button></>}
      </div>
    </dialog>
  </>;
}
