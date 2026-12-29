import {useAccess} from "./Access";
import { AlertTriangle, CircleCheck, ExternalLink, Settings } from "lucide-react";
import { speed, time } from "./format";
import { SearchSummary, missingMetrics } from "./SearchMonitoring";

type Row = Record<string, any>;
export const mediaManagers = ["Sonarr", "Radarr", "Whisparr"];
export const taskSources = [...mediaManagers, "Jellyfin"];
export const searchServices = ["Prowlarr", "Byparr"];
export const serviceGroups = {
  "Media Management": mediaManagers,
  "Download Clients": ["qBittorrent"],
  "Media Servers": ["Jellyfin"],
  "Search Monitoring": searchServices,
};
export const services = Object.values(serviceGroups).flat();
export const colors = ["#55b6e4", "#f8c35a", "#c8a7ea", "#60d6ab", "#a19cff", "#ff9460", "#6adbe0"];

export function Mark({ kind }: { kind: string }) {
  const c = colors[services.indexOf(kind)] || colors[0];
  return (
    <b aria-hidden="true" className="mark" style={{ color: c, background: c + "20" }}>
      {kind == "qBittorrent" ? "qb" : kind.slice(0, 1)}
    </b>
  );
}
export function OverviewCard({s,go,alerts}:{s:Row;go:(page:string)=>void;alerts:number}) {
  const {can}=useAccess();
  const m=s.stats, q=s.kind==="qBittorrent", j=s.kind==="Jellyfin";
  return <section className="panel card" style={{borderTop:"3px solid "+colors[services.indexOf(s.kind)]}}>
    <div className="split">
      <button className="service-name" disabled={!can("monitoring")} onClick={()=>go("Monitoring/"+s.id)}>
        <Mark kind={s.kind}/><strong>{s.name}</strong>
      </button>
      {alerts>0 ? <button className="card-alert warn" aria-label={s.name+" · "+alerts+" active alerts"}
        onClick={()=>go("Alerts/"+s.id)}><AlertTriangle/>{alerts}</button> :
        s.online&&!m.partial ? <CircleCheck className="ok" aria-label="Connected"/> :
        <AlertTriangle className="warn" aria-label="Check connection"/>}
    </div>
    {!can("activity")||s.limited ? <><h2>{s.online?"Connected":"Unavailable"}</h2>
      <small>Detailed readings are unavailable for this account.</small></> : !s.online ? <><h2>Unavailable</h2><small>{s.error||"Waiting for data"}</small></> :
      searchServices.includes(s.kind) ? <SearchSummary s={s}/> : <>
    <h2>{q?speed(m.down):j?(m.playing??"—")+" playing":(m.missing??"—")+" missing"}</h2>
    <small>{q?"Upload · "+speed(m.up):
      j?(m.transcoding??"—")+" transcoding":<>
        {m.cutoff??"—"} cutoff unmet · {m.total==null||!can("activity")?"Queue unavailable":
          <button className="link" onClick={()=>go("Queue/"+s.id)}>{m.total} queued</button>}
      </>}</small>
    </>}
    <OpenService url={s.url} name={s.name}/>
    {m.partial&&<small className="warn">Partial collection</small>}
    {can("activity")&&!s.limited&&s.online&&missingMetrics(s.kind,s.capabilities)&&<small className="warn">Some metrics unavailable</small>}
  </section>;
}

export function SettingsCard({s,edit}:{s:Row;edit:()=>void}) {
  return (
    <button
      className="panel card"
      onClick={edit}
    >
      <div className="split">
        <strong>
          <Mark kind={s.kind} />
          {s.name}
        </strong>
        <Settings />
      </div>
      <p>{s.url}</p>
      <hr />
      <div className="split">
        <span className={s.online&&!s.stats.partial ? "ok" : "warn"}>
          {!s.enabled
            ? "Disabled"
            : s.stats.partial ? "Partial collection" : s.online
              ? "● Connected"
              : s.error || (s.success?"Collection delayed":"Pending")}
        </span>
        <small>{s.capabilities?.version??s.stats.version}</small>
      </div>
      <small>Last connection check · {time(s.checked,true)}</small>
      <small>Last successful collection · {time(s.success,true)}</small>
      {s.online&&missingMetrics(s.kind,s.capabilities)&&<small className="warn">Some metrics unavailable</small>}
    </button>
  );
}

export function OpenService({url,name}:{url:string;name?:string}) {
  if(!url)return null;
  try {
    const destination=new URL(url);
    if(["http:","https:"].includes(destination.protocol) && !destination.username &&
        !destination.password && !destination.search && !destination.hash)
      return <a href={destination.href} target="_blank" rel="noopener noreferrer" referrerPolicy="no-referrer"
        title="Open in a new tab">Open {name??"Service"} <ExternalLink aria-hidden="true"/></a>;
  } catch {
    // Historic settings may lack a usable web address.
  }
  return <span className="warn">Service URL unavailable</span>;
}
