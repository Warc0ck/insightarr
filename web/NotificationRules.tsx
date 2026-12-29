import {useEffect, useState} from "react";
import {ChevronDown} from "lucide-react";
import {api} from "./api";
import {zone} from "./format";

type Row=Record<string,any>;
export type Rules={
  services:number[]; severity:string; quietStart:string; quietEnd:string; groupRecoveries:boolean; anomalies:boolean;
};
type Subscription={enabled:boolean; alerts:boolean; recoveries:boolean; daily:boolean; rules:Rules};
type Match={id:number|null; name:string; match:boolean; reasons:string[]; until:number|null};
type Preview={at:number; results:Match[]};
const levels={notice:"Notice",warning:"Warning",error:"Error"};
const options=Object.entries(levels).map(([key,label])=><option key={key} value={key}>{label}</option>);
export const defaultRules:Rules={services:[],severity:"notice",quietStart:"",quietEnd:"",groupRecoveries:false,anomalies:false};

export function localTime(stamp:number) {
  return new Date(stamp*1000).toLocaleString("en-GB",{
    timeZone:zone,day:"2-digit",month:"short",year:"numeric",hour:"2-digit",minute:"2-digit",second:"2-digit",
    timeZoneName:"shortOffset"
  });
}

export function instanceName(services:Row[],id:number) {
  return services.find(s=>s.id===id)?.name??"Removed service #"+id;
}

export function ServiceSelection({services,selected,change}:{
  services:Row[]; selected:number[]; change:(ids:number[])=>void
}) {
  const ids=new Set<number>([...services.map(s=>s.id),...selected]);
  return <fieldset className="notify-checks">
    <legend>Selected services</legend>
    {[...ids].map(id=><label key={id} className="check">
      <input type="checkbox" checked={selected.includes(id)} onChange={e=>
        change(e.target.checked?[...selected,id].sort((a,b)=>a-b):selected.filter(n=>n!==id))
      }/>{instanceName(services,id)}
    </label>)}
    {!ids.size&&<small>Connect a service in Settings → Services first.</small>}
  </fieldset>;
}

export function PausePolicy() {
  return <>After the pause, each destination can receive one alert for an ongoing issue or a recovery for an
    issue it heard about earlier. Issues that start and end during the pause stay in history.</>;
}

export function RouteSummary({rules,services,alerts,recoveries}:{
  rules:Rules; services:Row[]; alerts:boolean; recoveries:boolean
}) {
  if(!rules)return null;
  return <div className="rule-summary">
    <div>{rules.services.length?rules.services.map(id=>instanceName(services,id)).join(", "):"All services"}
      {(alerts||recoveries)&&<> · {levels[rules.severity as keyof typeof levels]}{rules.severity==="error"?" only":" and above"}</>}</div>
    <div>Anomaly alerts · {rules.anomalies?"On":"Off"}</div>
    {!!rules.quietStart&&<div>Quiet hours · {rules.quietStart}–{rules.quietEnd} {zone}</div>}
    {recoveries&&rules.groupRecoveries&&<div>Grouped recoveries · 5 minutes</div>}
  </div>;
}

export function RouteFields({services,rules,patch,limited,limit,quiet,toggleQuiet}:{
  services:Row[]; rules:Rules; patch:(next:Partial<Rules>)=>void;
  limited:boolean; limit:(value:boolean)=>void; quiet:boolean; toggleQuiet:(value:boolean)=>void
}) {
  return <section className="route-fields" aria-label="Routing rules">
    <h3>Routing rules</h3>
    <label>Service scope<select value={limited?"selected":"all"} onChange={e=>limit(e.target.value==="selected")}>
      <option value="all">All services</option>
      <option value="selected">Selected services</option>
    </select></label>
    {limited&&<ServiceSelection services={services} selected={rules.services} change={ids=>patch({services:ids})}/>}
    <p>Service scope applies to alerts, recoveries and all reports. Reports can narrow this selection.
      {limited?" New connections stay excluded until selected.":" All services includes future connections."}</p>
    <label>Minimum severity<select value={rules.severity} onChange={e=>patch({severity:e.target.value})}>
      {options}
    </select></label>
    <p>Applies to alerts and recoveries only. Recovery uses the highest severity observed during the incident.</p>
    <label className="check"><input name="anomalies" type="checkbox" checked={rules.anomalies}
      onChange={e=>patch({anomalies:e.target.checked})}/>Anomaly alerts</label>
    <p>{rules.anomalies?"Include performance anomalies in the selected alerts, recoveries and reports.":
      "Exclude performance anomalies from alerts, recoveries and reports for this destination."}
      {" "}Fixed thresholds stay active. You can always review anomalies in Alerts.</p>
    {rules.anomalies&&rules.severity==="error"&&<p className="warn">Anomalies are warnings.
      Error blocks individual anomaly alerts and recoveries. A subscribed daily report still includes them.</p>}
    <label className="check"><input type="checkbox" checked={quiet} onChange={e=>toggleQuiet(e.target.checked)}/>Quiet hours</label>
    {quiet&&<>
      <div className="notify-fields">
        <label>Quiet from<input type="time" required value={rules.quietStart} onChange={e=>patch({quietStart:e.target.value})}/></label>
        <label>Quiet until<input type="time" required value={rules.quietEnd} onChange={e=>patch({quietEnd:e.target.value})}/></label>
      </div>
      <p>Every day in {zone}. An earlier end time means the following day.
        Reports due during quiet hours wait until the end of the quiet period.</p>
      <p><PausePolicy/></p>
    </>}
    <label className="check"><input type="checkbox" checked={rules.groupRecoveries}
      onChange={e=>patch({groupRecoveries:e.target.checked})}/>Group recovery messages</label>
    <p>Wait five minutes after the first recovery to combine eligible recoveries for this destination.</p>
  </section>;
}

// Keep credentials, names, private notes and endpoints out of this request.
// The server evaluates the same rules as delivery using a hypothetical event.
export function RulePreview({d,draft,blocked,incident}:{
  d:Row; draft?:Subscription; blocked?:string; incident?:Row
}) {
  const [open,expand]=useState(false);
  const [event,selectEvent]=useState(incident?.closed?"Recovery":"Alert");
  const [service,selectService]=useState<number>();
  const [severity,selectSeverity]=useState(incident?.severity||"warning");
  const [previewAnomaly,setAnomaly]=useState(false);
  const [at,setAt]=useState("");
  const [preview,setPreview]=useState<{key:string; data?:Preview; error?:string}>();
  const services=d.services as Row[];
  const daily=event==="Daily";
  const anomaly=!daily&&(incident?incident.code.startsWith("Anomaly: "):previewAnomaly);
  const sid=daily?undefined:(incident?.service??service??services[0]?.id);
  const reason=blocked||(!daily&&!services.some(s=>s.id===sid)?"Select an available service or preview a daily report.":"");
  const request=JSON.stringify({event,service:sid,severity:anomaly?"warning":severity,
    anomaly,at:at||undefined,draft,incident:incident?.id});
  // Keep the result in place during a clock refresh, but never show an older
  // answer for changed routing inputs, destinations or suppression settings.
  const key=JSON.stringify([request,reason,incident?.revision,d.maintenance,
    d.destinations.map((x:Row)=>[x.id,x.revision,x.rulesInvalid])]);
  useEffect(()=>{
    if(!open||reason)return;
    const controller=new AbortController();
    const timer=setTimeout(()=>{
      api("notifications/match",JSON.parse(request),"POST",controller.signal).then(data=>{
        if(!controller.signal.aborted)setPreview({key,data});
      }).catch(e=>{
        if(!controller.signal.aborted)setPreview({key,error:e.message});
      });
    },175);
    return ()=>{clearTimeout(timer);controller.abort()};
  },[key,open,reason,request,d.now]);
  const result=preview?.key===key?preview:undefined;
  return <section className="route-preview" aria-label="Rule preview">
    <button type="button" className="journey-toggle" aria-expanded={open} onClick={()=>expand(!open)}>
      <ChevronDown aria-hidden="true"/> Preview rules
    </button>
    {open&&<>
      <p>Compare {draft?"this draft with ":""}saved destinations. This preview sends and saves nothing. Times use {zone}.</p>
      <div className="notify-fields">
        <label>Preview event<select value={event} onChange={e=>selectEvent(e.target.value)}>
          <option>Alert</option><option>Recovery</option>{!incident&&<option>Daily</option>}
        </select></label>
        {!daily&&!incident&&<>
          <label>Preview service<select value={sid??""} onChange={e=>selectService(Number(e.target.value))}>
            {!services.some(s=>s.id===sid)&&<option value={sid??""}>Choose a service</option>}
            {services.map(s=><option value={s.id} key={s.id}>{s.name}</option>)}
          </select></label>
          <label>Preview severity<select disabled={anomaly} value={anomaly?"warning":severity}
            onChange={e=>selectSeverity(e.target.value)}>{options}</select></label>
        </>}
        <label>Preview time<input type="datetime-local" form="" value={at} onChange={e=>setAt(e.target.value)}/></label>
      </div>
      <small>Leave the time empty to use the current time.</small>
      {!daily&&!incident&&<label className="check"><input type="checkbox" checked={previewAnomaly}
        onChange={event=>setAnomaly(event.target.checked)}/>Preview anomaly</label>}
      {result?.data&&<div><small>Evaluated at {localTime(result.data.at)}</small></div>}
      <div className="rule-results" aria-live="polite">
        {reason||result?.error?<p role="alert" className="warning">{reason||result?.error}</p>:
          result?.data?<>
            {!result.data.results.length&&<p>No destinations configured.</p>}
            {result.data.results.map(match=><section key={match.id??"draft"}>
              <strong>{match.name}</strong>
              <span className={match.until?"warn":match.match?"ok":"muted"}>
                {match.until?"Deferred until "+localTime(match.until):match.match?"Matches":"Does not match"}
              </span>
              <div>{match.reasons.join(" · ")}</div>
            </section>)}
          </>:<small>Checking rules…</small>}
      </div>
    </>}
  </section>;
}
