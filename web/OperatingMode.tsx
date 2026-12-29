import {useEffect, useState} from "react";
import {api} from "./api";

type Mode = "monitoring" | "scheduling" | "demo";
type Status = {mode:Mode, revision:string, version:string, rss:string,
  timers:{name:string, minutes:number, restored:boolean}[]};
const names = {monitoring:"Monitoring only", scheduling:"Monitoring and scheduling", demo:"Demo Mode"};

export function ChooseMode({forced,allowDemo}:{forced:boolean;allowDemo:boolean}) {
  const [selected,select] = useState(forced ? "demo" : "");
  return <label className="mode-choice">Operating mode
    <select name="mode" required value={selected} onChange={e=>select(e.target.value)}>
      {!forced&&<option value="">Choose a mode…</option>}
      {!forced&&<option value="monitoring">{names.monitoring} (recommended)</option>}
      {!forced&&<option value="scheduling">{names.scheduling}</option>}
      {allowDemo&&<option value="demo">{names.demo}</option>}
    </select>
    <small>{selected==="demo"?"Synthetic data only. Use a separate volume for a live installation.":
      selected==="scheduling"?"Allows RSS control after rehearsal and explicit activation.":
      "Monitor services, receive notifications and simulate schedules without changing service timers."}</small>
  </label>;
}

export function OperatingMode({reload}:{reload:()=>Promise<void>}) {
  const [data,setData] = useState<Status>();
  const [review,setReview] = useState(false);
  const [busy,setBusy] = useState(false);
  const [message,notify] = useState("");
  useEffect(()=>{
    let live=true;
    api("mode").then(status=>{if(live)setData(status)}).catch(e=>{if(live)notify(e.message)});
    return ()=>{live=false};
  },[]);
  async function save(){
    if(!data || busy) return;
    setBusy(true);
    const {revision,version,rss}=data;
    const mode=data.mode==="scheduling"?"monitoring":"scheduling";
    try {
      setData(await api("mode",{revision,version,rss,mode,confirm:true}));
      notify("Operating mode saved. RSS control is off.");
    } catch(e:any) {
      notify(e.message);
      try {setData(await api("mode"))}catch{setData(undefined)}
    } finally {setReview(false); setBusy(false); await reload()}
  }
  return <section className="panel mode-settings">
    <h3>Operating Mode</h3>
    {message&&<p role="status">{message}</p>}
    {data&&<>
      <strong>{names[data.mode]} · RSS {data.rss}</strong>
      <p>{data.mode==="monitoring"?"Collection, notifications and Schedule Replay are available. Service timers stay under native control.":
        "You can rehearse a schedule and activate Managed control after verification."}</p>
      {!review?<button onClick={()=>{notify("");setReview(true)}}>Change mode</button>:<>
        <h4>Switch to {data.mode==="scheduling"?names.monitoring:names.scheduling}?</h4>
        {!!data.timers.length&&<>
          <p>Dispatch will stop. Each original interval must be restored and verified. If verification fails, use Settings → Scheduling to complete Recovery.</p>
          <ul>{data.timers.map(t=><li key={t.name}>{t.name} · {t.minutes} min {t.restored?"· Verified":""}</li>)}</ul>
        </>}
        <p>RSS will be Off. Saved start minutes and history remain available. Future activation requires a new rehearsal.</p>
        <button disabled={busy} onClick={()=>setReview(false)}>Cancel</button>{" "}
        <button className="primary" disabled={busy} onClick={save}>{busy?"Checking…":data.timers.length?"Restore timers and save":"Save"}</button>
      </>}
    </>}
  </section>;
}
