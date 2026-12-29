import {useEffect,useState} from "react";
import {Eye,EyeOff,Save} from "lucide-react";
import {api} from "./api";
import {mediaManagers} from "./ServiceCard";

type Row=Record<string,any>;
type Source="queue"|"history"|"playing"|"torrents"|"events";
type Target={key:string;source:Source;service?:number};
export type EventScope={key:string;services:number[]};
type Choices={session:string;pages:Record<string,boolean>};
const storageKey="insightarr.titleChoices";

export function clearTitleChoices(){
  try{sessionStorage.removeItem(storageKey)}catch{/* Storage may be disabled. */}
}

function readChoices():Choices|undefined{
  try {
    // A window opened by another tab can inherit a copy of its session storage.
    const navigation=performance.getEntriesByType("navigation")[0] as PerformanceNavigationTiming|undefined;
    if(window.opener && navigation?.type==="navigate"){clearTitleChoices();return}
    const value=JSON.parse(sessionStorage.getItem(storageKey)??"null");
    if(typeof value?.session==="string" && value.pages && typeof value.pages==="object")return value;
  } catch {/* Fall back to the shared default. */}
}

export function titleTarget(page:string,instance?:Row,view?:string,service?:number):Target|undefined{
  if(instance && view){
    const key="Monitoring/"+instance.id+"/"+view;
    const service=instance.id;
    if(mediaManagers.includes(instance.kind)){
      if(view==="Queue")return {key,service,source:"queue"};
      if(view==="History")return {key,service,source:"history"};
    }
    if(instance.kind==="Jellyfin" && view==="Playback")return {key,service,source:"playing"};
    if(instance.kind==="Jellyfin" && view==="Trickplay")return {key,source:"events"};
    if(instance.kind==="qBittorrent" && view==="Observed Torrents")return {key,service,source:"torrents"};
    return;
  }
  if(page==="Queue")return {key:page,service,source:"queue"};
  if(page==="History")return {key:page,service,source:"history"};
  if(page==="Now Playing")return {key:page,service,source:"playing"};
  if(page==="Review" || page==="Timeline")return {key:page,source:"events"};
}

// Drop late responses and never render labels from an earlier page, scope or session.
function useLookup(scope:string|undefined,paths:string[],items?:number[]){
  const key=scope && JSON.stringify([scope,paths,items]);
  const [result,setResult]=useState<{key:string;labels:Row}>();
  useEffect(()=>{
    setResult(undefined);
    if(!key || !paths.length)return;
    let request:AbortController|undefined;
    let timer:number|undefined;
    const lookup=async()=>{
      if(document.hidden||request)return;
      const controller=request=new AbortController();
      const results=await Promise.all(paths.map(path=>
        api(path,items?{items}:undefined,items?"POST":"GET",controller.signal).catch(()=>({}))));
      if(request!==controller)return;
      request=undefined;
      if(!document.hidden)setResult({key,labels:Object.assign({},...results)});
    };
    function stop(){
      window.clearInterval(timer);
      request?.abort();
      request=undefined;
    }
    function visibility(){
      stop();
      if(document.hidden){setResult(undefined);return}
      lookup();
      timer=window.setInterval(lookup,30000);
    }
    visibility();
    document.addEventListener("visibilitychange",visibility);
    return ()=>{stop();document.removeEventListener("visibilitychange",visibility)};
  },[key]);
  return key ? (result?.key===key?result.labels:{}) : undefined;
}

// Reports can include unrelated work. Only query the *arr instances with actual events in view.
export function useEventTitles(scope:EventScope|undefined,events:Row[]){
  const used=scope && new Set(events.filter(e=>e.remote!=null).map(e=>e.service));
  const paths=scope?.services.filter(id=>used?.has(id)).map(id=>"titles/history?service="+id)??[];
  return useLookup(scope?.key,paths);
}

// Submit only the internal item IDs of the visible page. A job without a verified
// Jellyfin item never participates in a title lookup.
export function useVideoTitles(scope:EventScope|undefined,service:Row,rows:{item:number|null}[]){
  const items=Array.from(new Set(rows.flatMap(r=>r.item==null?[]:[r.item]))).sort((a,b)=>a-b);
  const key=scope&&service.enabled?JSON.stringify([scope.key,service.id,service.editVersion]):undefined;
  const result=useLookup(key,items.length?["titles/videos?service="+service.id]:[],items);
  return result ? result[service.id]??{} : undefined;
}

export function eventTitle(titles:Row,event:Row):string{
  return event.remote!=null && titles[event.service]?.[event.remote] || "—";
}

export function isImportEvent(row:Row){
  return row.source==="History" && row.task==="File import";
}

// One lookup owner for the visible page, even while the analysis stack keeps its origin mounted.
export function useTitles(data:Row|undefined,target:Target|undefined){
  const [choices,setChoices]=useState(readChoices);
  const session=data?.privacySession;
  const pages=choices?.session===session ? choices?.pages : undefined;
  const override=target && pages?.[target.key];
  const shared=data?.showTitles===true;
  const visible=!!data && !!target && (typeof override==="boolean"?override:shared);
  const source=target?.source;
  const services:Row[]=visible ? data.services.filter((s:Row)=>source==="events"
    ? s.enabled && mediaManagers.includes(s.kind) : !target.service || s.id===target.service) : [];
  const key=visible ? JSON.stringify([session,target.key,services.map(s=>[s.id,s.editVersion])]) : undefined;
  const events:EventScope|undefined=key && source==="events" ? {key,services:services.map(s=>s.id)} : undefined;
  const path=visible && !events ? "titles/"+source+(target.service?"?service="+target.service:"") : undefined;
  const labels=useLookup(path ? key : undefined,path?[path]:[]);
  useEffect(()=>{
    if(data && choices && choices.session!==session){
      setChoices(undefined);
      clearTitleChoices();
    }
  },[data,choices,session]);
  function toggle(){
    if(!target)return;
    const next={...pages};
    if(visible!==shared)delete next[target.key];
    else next[target.key]=!visible;
    const updated={session,pages:next};
    setChoices(updated);
    try {
      if(session && Object.keys(next).length)sessionStorage.setItem(storageKey,JSON.stringify(updated));
      else clearTitleChoices();
    } catch {clearTitleChoices()}
  }
  const button=target && data && <button type="button" className="title-toggle" aria-pressed={visible}
    onClick={toggle} title="Change title visibility for this page in this tab">
    {visible ? <EyeOff aria-hidden="true"/> : <Eye aria-hidden="true"/>}
    {visible ? "Hide titles" : "Show titles"}
  </button>;
  const info=visible && <p className="title-info">Live titles · A dash means the title is unavailable.
    {(source==="history" || events) && " Import and history titles use the latest 100 events per service."}</p>;
  return {button,info,labels,events};
}

type Privacy={showTitles:boolean;privacyVersion:number};
export function PrivacySettings({enabled,version,saved,reload}:{
  enabled:boolean; version:number; saved:(value:Privacy)=>void; reload:()=>Promise<void>;
}){
  const [draft,setDraft]=useState<Privacy>();
  const [pending,setPending]=useState(false);
  const [error,setError]=useState("");
  const [notice,setNotice]=useState("");
  const stale=draft && draft.privacyVersion!==version;
  function reset(){
    setDraft(undefined);
    setError("");
    setNotice("");
  }
  async function save(){
    if(!draft||stale||pending)return;
    setPending(true);
    setError("");
    try {
      const updated=await api("privacy",{showTitles:draft.showTitles,version:draft.privacyVersion});
      saved(updated);
      setDraft(undefined);
      setNotice("Privacy saved.");
    } catch(e:any){
      setError(e.message);
      await reload();
    } finally {setPending(false)}
  }
  return <section className="panel title-setting" aria-label="Privacy">
    <h3>Privacy</h3>
    <label className="check"><input type="checkbox" checked={draft?.showTitles??enabled} disabled={pending||!!stale}
      onChange={e=>{
        reset();
        if(e.target.checked!==enabled)setDraft({showTitles:e.target.checked,privacyVersion:version});
      }}/> Show media titles by default</label>
    <p>Applies to all browsers, including after sign-in. On pages with titles, use Show titles or Hide titles
      to change just that page in this tab. The choice survives a reload until you close the tab or sign out.</p>
    <p>Title lookups pause while this tab is hidden. Insightarr never saves media or torrent names.</p>
    <div className="inline">
      <button type="button" className="primary" disabled={!draft||pending||!!stale} onClick={save}><Save/> Save</button>
      {draft && <button type="button" disabled={pending} onClick={reset}>{stale?"Use current setting":"Cancel"}</button>}
      {notice && <span role="status">{notice}</span>}
    </div>
    {(stale||error) && <p className="warning" role="alert">{stale?
      "Privacy changed in another session. Use the current setting before editing again.":error}</p>}
  </section>;
}
