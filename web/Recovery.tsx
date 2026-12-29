import {useEffect, useState} from "react";
import {api} from "./api";

type Entry = {service:number; name:string; kind:string; editVersion:string; known:boolean; original:number; restored:boolean};
type Options = {version:string; rows:Entry[]};

export function Recovery({onRefresh}:{onRefresh:()=>Promise<void>}) {
  const [data,setData] = useState<Options>();
  const [entry,select] = useState<Entry>();
  const [key,setKey] = useState("");
  const [tested,approve] = useState(false);
  const [busy,working] = useState(false);
  const [error,fail] = useState("");
  const [notice,inform] = useState("");
  useEffect(()=>{
    let active=true;
    api("rss/recovery").then(d=>{if(active)setData(d)})
      .catch(()=>{if(active)fail("Could not check recovery. Reopen Scheduling.")});
    return ()=>{active=false};
  },[]);
  function reset(next?:Entry) {
    select(next); setKey(""); approve(false); fail(""); inform("");
  }
  async function submit(action:"test"|"save") {
    if(!entry||busy||!key||(!tested&&action==="save")) return;
    working(true); fail(""); inform("");
    try {
      const result=await api("rss/recovery",{action,service:entry.service,version:data?.version,
        editVersion:entry.editVersion,key});
      if(!result.saved) {
        approve(true);
        inform("Connection and instance verified · Current timer "+result.interval+" min. Save replaces only this key.");
      } else {
        reset();
        inform("Key saved. Use Restore Native Timers to verify all original intervals.");
        setData(await api("rss/recovery"));
        await onRefresh();
      }
    } catch(e:any) {approve(false);fail(e.message)}
    finally {working(false)}
  }
  return <section className="panel" aria-label="Recovery checklist">
    <h3>Recover service connections</h3>
    <p>Dispatch is paused. If a service rejected its saved key, test the replacement at the saved address.
      Restore Native Timers checks every instance again. A failed check keeps Recovery active.</p>
    <div className="timer-grid">
      {data?.rows.map(r=><div key={r.service}>
        <strong>{r.name}</strong> · {r.kind}
        <small>Original · {r.original} min · {r.restored?"Verified at last restore":"Verification needed"}</small>
        {r.known?<button disabled={busy||!!entry} onClick={()=>reset(r)}>Replace API Key</button>:
          <small>Missing prior instance check. Restore access with the original key before retrying.</small>}
      </div>)}
    </div>
    {entry&&<form onSubmit={e=>{e.preventDefault();submit("test")}}>
      <label>New API key for {entry.name}
        <input type="password" autoComplete="new-password" value={key} maxLength={512} required
          disabled={busy} onChange={e=>{setKey(e.target.value);approve(false);fail("");inform("")}}/>
      </label>
      <div className="rss-actions">
        <button disabled={busy||!key}>Test</button>
        <button type="button" className="primary" disabled={!tested||busy} onClick={()=>submit("save")}>Save</button>
        <button type="button" disabled={busy} onClick={()=>reset()}>{key?"Cancel":"Close"}</button>
      </div>
    </form>}
    {error&&<p role="alert" className="warning">{error}</p>}
    {notice&&<p role="status" className="ok">{notice}</p>}
  </section>;
}
