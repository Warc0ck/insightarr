import {useEffect, useState} from "react";
import {ArrowDown, ArrowUp, Download, RefreshCw, RotateCcw, Settings} from "lucide-react";
import {api,sessionHeader} from "./api";
import {time, zone} from "./format";
import "./logfiles.css";

type Preferences = {days:number; mib:number; debugUntil:number; revision:number};
type LogPage = {
  files:{name:string; size:number; start:number; end:number}[];
  rows:{at:number; level:string; component:string; ref:string; message:string}[];
  settings:Preferences; event?:string; more:boolean; components:string[]; unavailable:boolean; now:number;
};

function useSnapshot<T>(path:string) {
  const [stamp,reload]=useState(0);
  const [response,set]=useState<{path:string; result?:T; error?:string}>();
  useEffect(()=>{
    if(!path)return;
    const controller=new AbortController();
    api(path,undefined,"GET",controller.signal).then(result=>{
      if(!controller.signal.aborted)set({path,result});
    }).catch(error=>{
      if(!controller.signal.aborted)set({path,error:error.message});
    });
    return ()=>controller.abort();
  },[path,stamp]);
  return {...(response?.path===path&&path?response:{}),refresh:()=>{set(undefined);reload(n=>n+1)}};
}

function LogSettings({current,close}:{current:Preferences; close:()=>void}) {
  const [days,changeDays]=useState(current.days);
  const [mib,changeSize]=useState(current.mib);
  const [minutes,changeDebug]=useState("");
  const [saving,setSaving]=useState(false);
  const [error,setError]=useState("");
  const changed=days!==current.days||mib!==current.mib||minutes!=="";
  async function save(){
    setSaving(true);
    try {
      await api("system/logs/settings",{revision:current.revision,days,mib,debugMinutes:minutes===""?null:Number(minutes)});
      close();
    } catch(e:any) {setError(e.message);setSaving(false)}
  }
  return <section className="panel" aria-label="Log settings">
    <h3>Log settings</h3>
    <div className="log-tools">
      <label>Keep files<select disabled={saving} value={days} onChange={e=>changeDays(Number(e.target.value))}>
        {[7,14,30].map(n=><option key={n} value={n}>{n} days</option>)}</select></label>
      <label>Maximum space<select disabled={saving} value={mib} onChange={e=>changeSize(Number(e.target.value))}>
        {[25,50,100,150,200,250].map(n=><option key={n} value={n}>{n} MiB</option>)}</select></label>
      <label>Debug logging<select disabled={saving} value={minutes} onChange={e=>changeDebug(e.target.value)}>
        <option value="">Keep current setting</option>
        <option value="0">Stop debug logging</option><option value="15">15 minutes</option>
        <option value="60">1 hour</option><option value="240">4 hours</option>
      </select></label>
    </div>
    <p>Save applies both limits immediately and deletes the oldest files outside them. Event history stays available.
      Debug adds heartbeat checks until the timer ends.</p>
    {error&&<p role="alert" className="warning">{error}</p>}
    <div className="log-tools">
      <button disabled={saving||!changed} onClick={save}>Save</button>
      <button disabled={saving} onClick={close}>{changed?"Cancel":"Close"}</button>
    </div>
  </section>;
}

const defaults={file:"",ref:"",hours:"0",level:"",component:"",desc:"true",offset:"0"};

export function LogFiles({initialRef}:{initialRef?:string|null}={}) {
  const [query,setQuery]=useState({...defaults,ref:initialRef??""});
  const [editing,edit]=useState<Preferences>();
  const {result:data,error,refresh}=useSnapshot<LogPage>("system/logs?"+new URLSearchParams(query));
  const [failure,setFailure]=useState("");
  const [pending,setPending]=useState("");
  function change(patch:Partial<typeof defaults>) {
    setQuery(q=>({...q,offset:"0",...patch}));setFailure("");
  }
  async function download(file:string){
    setFailure("");setPending(file);
    try {
      const res=await fetch("/api/system/logs/download?"+new URLSearchParams({file}),{headers:sessionHeader()});
      if(!res.ok)throw new Error();
      saveLocal(file,await res.blob());
    } catch {setFailure("Download unavailable. Refresh to check for expired files or sign in again.")}
    finally {setPending("")}
  }
  const offset=Number(query.offset);
  const desc=query.desc==="true";
  return <section className="logs080" aria-label="Insightarr log files">
    <div className="log-tools">
      <button onClick={refresh}><RefreshCw/>Refresh</button>
      <button disabled={!data||!!editing} onClick={()=>edit(data?.settings)}><Settings/>Settings</button>
      <button onClick={()=>change(defaults)}><RotateCcw/>Reset</button>
    </div>
    {editing&&<LogSettings current={editing} close={()=>{edit(undefined);refresh()}}/>}
    {error&&<p role="alert" className="warning">{error}</p>}
    {failure&&<p role="alert" className="warning">{failure}</p>}
    {!data&&!error&&<p role="status">Loading log files…</p>}
    {data&&<>
      {data.unavailable&&<p role="alert" className="warning">Logging interrupted. Check free disk space and permissions before relying on these files.</p>}
      <p>Insightarr only · {data.settings.days} days · {data.settings.mib} MiB maximum · {
        data.settings.debugUntil>data.now?"Debug until "+time(data.settings.debugUntil,true):"Info and above"} · {zone}</p>
      <details open={!query.ref&&!query.file}>
        <summary>Log files ({data.files.length})</summary>
        {data.files.length===0&&<p>No log files yet. Refresh after the next system check.</p>}
        {data.files.map((file,i)=><div className="log-file" key={file.name}>
          <div><strong>{i===0?"Latest":"Archive"}</strong> · {(file.size/1024).toFixed(1)} KiB
            <div>{time(file.start,true)} – {time(file.end,true)}</div><code>{file.name}</code>
          </div>
          <div className="log-tools">
            <button onClick={()=>change({...defaults,file:file.name})}>View</button>
            <button disabled={!!pending} onClick={()=>download(file.name)}><Download/>{pending===file.name?"Preparing…":"Download"}</button>
          </div>
        </div>)}
      </details>
      <h3>Log entries</h3>
      {query.ref&&<div className="log-ref"><code>{query.ref}</code> · {data.event??"Event no longer available"}
        <button onClick={()=>change({ref:""})}>Show all events</button></div>}
      {query.file&&<div className="log-ref"><code>{query.file}</code>
        <button onClick={()=>change({file:""})}>All files</button></div>}
      <div className="log-tools" role="group" aria-label="Log filters">
        <label>Period<select value={query.hours} onChange={e=>change({hours:e.target.value})}>
          <option value="0">All retained</option><option value="1">Last hour</option>
          <option value="24">Last 24 hours</option><option value="168">Last 7 days</option><option value="720">Last 30 days</option>
        </select></label>
        <label>Level<select value={query.level} onChange={e=>change({level:e.target.value})}>
          <option value="">All</option>{["Debug","Info","Warning","Error"].map(s=><option key={s}>{s}</option>)}
        </select></label>
        <label>Component<select value={query.component} onChange={e=>change({component:e.target.value})}>
          <option value="">All</option>{data.components.map(s=><option key={s}>{s}</option>)}
        </select></label>
        <button onClick={()=>change({desc:String(!desc)})}>{desc?<ArrowDown/>:<ArrowUp/>}Time {desc?"DESC":"ASC"}</button>
      </div>
      {!data.rows.length?<p role="status">{query.ref&&!query.level&&!query.component&&!offset&&query.hours==="0"?
        "No retained log for this event. It may have expired or may still be pending.":"No entries match these filters."}</p>:
      <div className="log-list">
        {data.rows.map((r,i)=><div key={i} className="log-entry">
          <time>{time(r.at,true)}</time><strong data-level={r.level}>{r.level}</strong>
          <span>{r.component}</span><code>{r.ref}</code><span>{r.message}</span>
        </div>)}
      </div>}
      {(offset>0||data.more)&&<div className="log-tools">
        <button disabled={!offset} onClick={()=>change({offset:String(offset-100)})}>Previous</button>
        <span>Page {1+offset/100}</span>
        <button disabled={!data.more} onClick={()=>change({offset:String(offset+100)})}>Next</button>
      </div>}
    </>}
  </section>;
}

function saveLocal(name:string,file:Blob) {
  const url=URL.createObjectURL(file);
  const link=document.createElement("a");
  link.href=url;link.download=name;
  document.body.append(link);link.click();link.remove();
  setTimeout(()=>URL.revokeObjectURL(url),60_000);
}

const fields:Record<string,string>={application:"Application and database",services:"Service types and versions",
  collection:"Collection status",coverage:"24-hour coverage",scheduler:"RSS scheduler",errors:"Error codes",
  compatibility:"Compatibility checks"};

export function Diagnostics(){
  const [selected,select]=useState(Object.keys(fields));
  const [tab,setTab]=useState<"text"|"json">("text");
  const {result,error,refresh}=useSnapshot<{text:string;json:string;zip:string}>(
    selected.length?"system/diagnostics?groups="+selected.join(","):"");
  function download(){
    if(!result)return;
    const bytes=Uint8Array.from(atob(result.zip),c=>c.charCodeAt(0));
    saveLocal("insightarr-diagnostics.zip",new Blob([bytes],{type:"application/zip"}));
  }
  return <section className="logs080" aria-label="Diagnostics preview">
    <div className="log-tools">
      <button onClick={refresh} disabled={!selected.length}><RefreshCw/>Refresh</button>
      <button disabled={!result} onClick={download}><Download/>Download diagnostics</button>
    </div>
    <p>Review both files before sharing. The ZIP stays local and contains only the two previews.
      No names, addresses, credentials, titles, notes, notifications or raw logs are included.</p>
    <fieldset className="log-groups">
      <legend>Include in diagnostics</legend>
      {Object.entries(fields).map(([key,title])=><label key={key}>
        <input type="checkbox" checked={selected.includes(key)} onChange={e=>select(e.target.checked?
          [...selected,key]:selected.filter(s=>s!==key))}/>{title}
      </label>)}
    </fieldset>
    {error?<p role="alert" className="warning">{error}</p>:!result?
      <p role="status">{selected.length?"Generating preview…":"Select at least one group to generate a preview."}</p>:
      <>
        <h3>Preview</h3>
        <div className="log-tools">
          <button aria-pressed={tab==="text"} onClick={()=>setTab("text")}>summary.txt</button>
          <button aria-pressed={tab==="json"} onClick={()=>setTab("json")}>diagnostics.json</button>
        </div>
        <pre tabIndex={0} aria-label="File contents">{result[tab]}</pre>
      </>}
  </section>;
}
