import {useEffect, useRef, useState} from "react";
import {ArrowLeft, ArrowRight, Check, Copy, KeyRound, Plus, ShieldCheck} from "lucide-react";
import {api} from "./api";
import {GrantReview} from "./GrantReview";
import "./oidc.css";

type Grant = {role:string, services:number[]|null};
type Mapping = Grant & {group:string};
type Config = {provider:string, base:string, issuer:string, client:string, secret:string,
  creation:string, access:Grant, mappings:Mapping[], primary:boolean, allowAdmin:boolean};
type Service = {id:number,name:string};
type Settings = {config:Config|null, enabled:boolean, revision:string, configRevision:string, services:Service[]};
type Result = {status:string, error:string, expiresIn:number};
const path="/api/auth/oidc/";
const freshGrant=():Grant=>({role:"Viewer",services:[]});
function fresh(provider:string):Config {
  return {provider,base:location.origin,issuer:"",client:"",secret:"",creation:"Approval",
    access:freshGrant(),mappings:[],primary:false,allowAdmin:false};
}
const messages:Record<string,string>={
  "#oidc-pending":"Your account is awaiting administrator approval.",
  "#oidc-denied":"Access denied. Ask your administrator to check group assignments.",
  "#oidc-failed":"External sign-in failed or expired. Try again or use a local account."
};

export function OidcLogin(){
  const [data,setData]=useState<{provider?:string,primary?:boolean}>({});
  const [error,setError]=useState(messages[location.hash]||"");
  const [busy,setBusy]=useState(false);
  useEffect(()=>{
    if(messages[location.hash]) history.replaceState(null,"",location.pathname);
    api("auth/oidc").then(setData).catch(()=>{});
  },[]);
  async function login(){
    setBusy(true);
    try {location.assign((await api("auth/oidc/start",{})).url)}
    catch(e:any){setError(e.message);setBusy(false)}
  }
  return <>{error&&<p role="alert" className="warning">{error}</p>}
    {data.provider&&<div className="oidc-login">
      <button type="button" className={data.primary?"primary":""} disabled={busy} onClick={login}>
        <KeyRound/> Sign in with {data.provider}</button>
      <small>or use a local account</small>
    </div>}</>;
}

// Open during the user gesture. The provider cannot control or inspect the original tab.
async function popup(url:string, body:object, active:()=>boolean, onDeadline?:(end:number)=>void){
  const child=window.open("about:blank","_blank");
  if(!child)throw Error("Allow pop-ups for Insightarr, then try again.");
  child.opener=null;
  let attempt;
  try{attempt=await api(url,body)}
  catch(e){child.close();throw e}
  if(!active()){child.close();throw Error("Cancelled")}
  const end=Date.now()+attempt.expiresIn*1000;
  onDeadline?.(end);
  child.location.replace(attempt.url);
  const proof={state:attempt.state,revision:""};
  while(active()){
    await new Promise(resolve=>setTimeout(resolve,1300));
    if(!active())break;
    const r:Result=await api("account/oidc/result",proof);
    if(!active())break;
    if(r.status==="verified"){
      onDeadline?.(Math.min(end,Date.now()+r.expiresIn*1000));
      return attempt.state as string;
    }
    if(r.status==="failed")throw Error(r.error);
    // A provider's Cross-Origin-Opener-Policy can report a live window as
    // closed. Only accept completion from the session-bound server result.
  }
  throw Error("Cancelled");
}

export function OidcAccount(){
  const [info,setInfo]=useState<{linked:boolean,local:boolean,provider:string|null}>();
  const [password,setPassword]=useState("");
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const active=useRef(false);
  useEffect(()=>{
    active.current=true;
    api("account/oidc").then(setInfo).catch(e=>setError(e.message));
    return ()=>{active.current=false};
  },[]);
  async function connect(){
    setBusy(true);setError("");setPassword("");
    try{
      if(info?.linked)await api("account/oidc/unlink",{password});
      else await popup("account/oidc/link",{password},()=>active.current);
      setInfo(await api("account/oidc"));
    }catch(e:any){setError(e.message)}finally{setBusy(false)}
  }
  if(!error&&!info?.provider&&!info?.linked)return null;
  return <section className="panel oidc">
    <h3>Authentication Methods</h3>
    {error&&<p className="warning" role="alert">{error}</p>}
    {info&&<>
      <p>{info.provider||"External sign-in"} · {info.linked?"Connected":"Not connected"}</p>
      {info.local?<><p>Sign in locally and confirm your current password. Connecting keeps your existing account and its permissions.
        Use your own identity in the new tab. Disconnecting ends your external sessions.</p>
        <label>Current local password<input type="password" autoComplete="current-password" maxLength={256}
          disabled={busy} value={password} onChange={e=>setPassword(e.target.value)}/></label>
        <button type="button" disabled={!password||busy} onClick={connect}>
          {busy?"Verifying…":info.linked?"Disconnect":"Connect "+info.provider}</button></>:
        <p>Manage your password with your identity provider.</p>}
    </>}
  </section>;
}

function CopyValue({title,value}:{title:string,value:string}){
  const [copied,status]=useState("");
  return <div className="oidc-copy"><div><strong>{title}</strong><code>{value}</code></div>
    <button aria-label={"Copy "+title} onClick={async()=>{
      try{await navigator.clipboard.writeText(value);status("Copied")}
      catch{status("Select the text to copy it manually.")}
    }}><Copy/> Copy</button>{copied&&<small role="status">{copied}</small>}</div>;
}

function Permissions({services,grant,change,mapping=false}:{
  services:Service[], grant:Grant, change:(grant:Grant)=>void, mapping?:boolean
}){
  const selected=grant.services;
  return <>
    <label>{mapping?"Role":"Default Role"}<select value={grant.role} onChange={e=>{
      const role=e.target.value;
      change({role,services:role==="Administrator"?null:grant.role==="Administrator"?[]:selected});
    }}>
      <option>Viewer</option><option>Operator</option><option>Custom</option>
      {mapping&&<option>Administrator</option>}
    </select></label>
    {grant.role==="Custom"&&<p>Custom starts without additional permissions.</p>}
    <label className="check"><input type="checkbox" checked={selected===null} disabled={grant.role==="Administrator"}
      onChange={e=>change({...grant,services:e.target.checked?null:[]})}/>All current and future services</label>
    {selected!==null&&<>
      <small>{selected.length?selected.length+" selected":"No services selected"}</small>
      <div className="oidc-choices">
        {services.map(s=><label key={s.id} className="check"><input type="checkbox" checked={selected.includes(s.id)}
          onChange={e=>change({...grant,services:e.target.checked?[...selected,s.id]:selected.filter(id=>id!==s.id)})}/>{s.name}</label>)}
        {selected.filter(id=>!services.some(s=>s.id===id)).map(id=><button key={id}
          onClick={()=>change({...grant,services:selected.filter(x=>x!==id)})}>Remove unavailable service #{id}</button>)}
      </div>
    </>}
  </>;
}

function providerSummary(config:Config|null){
  if(!config)return "Not configured";
  const describe=(access:Grant)=>access.role+" · "+(access.services===null?"All services":
    access.services.map(id=>"#"+id).join(", ")||"No services");
  return <>{config.provider} · {config.creation} · {config.primary?"Primary":"Secondary"}
    {config.mappings.length?config.mappings.map((mapping,i)=>
      <div key={i}>{mapping.group} · {describe(mapping)}</div>):
      config.creation!=="Linked only"&&<div>{describe(config.access)}</div>}</>;
}
const steps=["Create Application","Connect Provider","Configure Access","Test & Enable"];
export function OidcSetup(){
  const [data,setData]=useState<Settings>();
  const [draft,setDraft]=useState<Config>();
  const [step,setStep]=useState(0);
  const [address,setAddress]=useState("");
  const [slug,setSlug]=useState("insightarr");
  const [error,setError]=useState("");
  const [busy,setBusy]=useState(false);
  const [tested,setTested]=useState(false);
  const [proof,setProof]=useState("");
  const [deadline,setDeadline]=useState(0);
  const [seconds,setSeconds]=useState(0);
  const [confirm,setConfirm]=useState(false);
  const [status,setStatus]=useState("");
  const [stale,conflict]=useState(false);
  const running=useRef(0);
  const heading=useRef<HTMLHeadingElement>(null);
  const auth=draft?.provider==="Authentik";
  const dirty=!!draft&&JSON.stringify(draft)!==JSON.stringify(data?.config?.provider===draft.provider?
    {...data.config,secret:""}:fresh(draft.provider));
  function resetProof(){
    setProof("");setDeadline(0);setSeconds(0);
  }
  function close(){
    running.current++; setDraft(undefined);setError("");setBusy(false);setConfirm(false);
    resetProof();setTested(false);setStep(0);conflict(false);
  }
  async function load(){
    try{setData(await api("oidc"))}catch(e:any){setError(e.message)}
  }
  useEffect(()=>{load();return ()=>{running.current++}},[]);
  useEffect(()=>{
    if(!deadline)return;
    const generation=running.current;
    function tick(){
      if(generation!==running.current)return;
      // Recalculate after a suspended tab wakes. Polling and saving share one deadline.
      const left=Math.ceil((deadline-Date.now())/1000);
      if(left>0){setSeconds(left);return}
      running.current++;
      resetProof();setBusy(false);
      setError("Verification expired. Select Test Sign-In to try again. Your settings are still here.");
    }
    tick();
    const timer=window.setInterval(tick,1000);
    document.addEventListener("visibilitychange",tick);
    window.addEventListener("pageshow",tick);
    return ()=>{
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange",tick);
      window.removeEventListener("pageshow",tick);
    };
  },[deadline]);
  useEffect(()=>{heading.current?.focus()},[step,!!draft]);
  function edit(provider:string){
    close();setStatus("");
    const current=data?.config?.provider===provider?{...data.config,secret:""}:fresh(provider);
    const match=current.issuer.match(/^(https:\/\/[^/]+)\/application\/o\/([^/]+)\/$/);
    setAddress(match?.[1]||"");setSlug(match?.[2]||"insightarr");setDraft(current);
  }
  function update(patch:Partial<Config>,connection=false){
    if(!draft)return;
    if(connection)setTested(false);
    if(patch.mappings)patch.allowAdmin=false;
    if(patch.creation==="Linked only"||patch.mappings?.length)patch.access=freshGrant();
    resetProof();setError("");setDraft({...draft,...patch});
  }
  function connection(host:string,app:string){
    setAddress(host);setSlug(app);
    update({issuer:host?host.replace(/\/+$/,"")+"/application/o/"+app+"/":""},true);
  }
  async function run(action:string){
    if(!data||busy||stale)return;
    const generation=++running.current;
    const active=()=>generation===running.current;
    setError("");setBusy(true);
    const body={config:draft,revision:data.revision};
    try{
      if(action==="test"){
        setTested(false);
        await api("oidc/test",body);
        if(active())setTested(true);
      }else if(action==="signin"){
        resetProof();
        const state=await popup("oidc/test-signin",body,active,setDeadline);
        if(active())setProof(state);
      }else{
        await api("oidc/"+action,action==="enable"?{revision:data.revision,state:proof}:{revision:data.revision});
        close();setStatus(action==="enable"?"External sign-in enabled.":"External sign-in disabled.");
        await load();
      }
    }catch(e:any){
      if(active()){
        resetProof();
        if(draft&&(e.status===409||e.message.startsWith("Settings or services changed"))){
          conflict(true);setTested(false);
          setError("Sign-in verification or settings changed. Review changes and test the connection again.");
        }else setError(e.message);
      }
    }finally{if(active())setBusy(false)}
  }
  function mapping(index:number,patch:Partial<Mapping>){
    update({mappings:draft?.mappings.map((v,i)=>i===index?{...v,...patch}:v)});
  }
  const choices=draft?draft.mappings.length?draft.mappings.map((rule,i)=>({label:"Mapping "+(i+1),services:rule.services})):
    draft.creation==="Linked only"?[]:[{label:"New accounts",services:draft.access.services}]:[];
  const unavailable=choices.some(c=>c.services?.some(id=>!data?.services.some(s=>s.id===id)));
  return <section className="oidc" aria-label="Authentication">
    <details className="panel"><summary>Help · Set up external sign-in</summary>
      <ol>
        <li>Open Insightarr over HTTPS. Keep a working local administrator account.</li>
        <li>In Authentik, create an application and provider using the settings below. Use the same HTTPS address throughout.</li>
        <li>Limit access under Policy / Group / User Bindings. Without bindings every Authentik user can request access.</li>
        <li>Copy Client ID and Client Secret into this wizard. Check the connection, choose access and verify sign-in in a separate tab.</li>
        <li>After saving, sign in from a private window. Under Users, review and enable pending external accounts.</li>
      </ol>
      <p>Check the exact redirect address, HTTPS trust inside the container and signing key if sign-in fails.
        If your provider goes offline, sign in locally. A local administrator can disable external sign-in here.</p>
    </details>
    {status&&<p role="status">{status}</p>}
    {data&&!draft&&<>
      <section className="panel"><h3>Local Authentication</h3>
        <p><ShieldCheck/> Enabled · Keep at least one local administrator for recovery.</p>
      </section>
      <h2>External Authentication</h2>
      <p>Choose one provider. Saving a new configuration replaces the previous one and ends external sessions.</p>
      {["Authentik","OpenID Connect"].map(name=>{
        const current=data.config?.provider===name;
        return <section className="panel" key={name}>
          <h3>{name==="Authentik"?name:"Generic OpenID Connect"}</h3>
          <p>{current?(data.enabled?"Enabled":"Disabled · Settings retained"):"Not configured"}</p>
          <div className="oidc-actions">
            <button disabled={busy||confirm} onClick={()=>edit(name)}>{current?"Edit":"Setup"}</button>
            {current&&data.enabled&&!confirm&&<button onClick={()=>setConfirm(true)}>Disable</button>}
            {current&&confirm&&<><span>End all external sessions and keep the settings?</span>
              <button disabled={busy} onClick={()=>setConfirm(false)}>Cancel</button>
              <button disabled={busy} onClick={()=>run("disable")}>Confirm Disable</button></>}
          </div>
        </section>;
      })}
      <button disabled={busy} onClick={()=>{close();load()}}>Refresh</button>
    </>}
    {data&&draft&&<div className="panel">
      <small>Set up {draft.provider} · Step {step+1} of 4</small>
      <h3 tabIndex={-1} ref={heading}>{steps[step]}</h3>
      <fieldset disabled={busy||stale}>
        {step===0&&<>
          <p>Open Insightarr at the HTTPS address you use for sign-in. Copy the following values to your provider.</p>
          <label>Insightarr URL<input value={draft.base} onChange={e=>update({base:e.target.value.replace(/\/+$/,"")},true)}/></label>
          {draft.base!==location.origin||!draft.base.startsWith("https://")?
            <p className="warning">Reopen Insightarr at its HTTPS address before testing sign-in.</p>:null}
          {auth&&<ol>
            <li>Open the Authentik Admin interface. Go to Applications → Applications → New Application.</li>
            <li>Set Name to Insightarr and Slug to insightarr. Choose OAuth2/OIDC.</li>
            <li>Use a Confidential client with Authorization Code, a Strict redirect and an RSA or EC signing key.</li>
            <li>Use the default per-application issuer. Include openid and profile. Save the client credentials privately.</li>
            <li>Bind your allowed group under Policy / Group / User Bindings.</li>
          </ol>}
          {!auth&&<p>Create a confidential client for Authorization Code with PKCE S256, openid and profile.
            Use RS256 or ES256 signing. All endpoints must use the issuer’s HTTPS origin.</p>}
          <CopyValue title="Redirect URI" value={draft.base+path+"callback"}/>
          <CopyValue title="Back-channel Logout URI" value={draft.base+path+"logout"}/>
        </>}
        {step===1&&<>
          {auth?<><label>Authentik URL<input value={address} placeholder="https://auth.example.com"
            onChange={e=>connection(e.target.value,slug)}/></label>
            <label>Application Slug<input value={slug} onChange={e=>connection(address,e.target.value)}/></label>
            <small>Issuer URL · {draft.issuer||"Enter the Authentik URL"}</small></>:
            <label>Issuer URL<input value={draft.issuer} onChange={e=>update({issuer:e.target.value},true)}/></label>}
          <label>Client ID<input value={draft.client} autoComplete="off" spellCheck={false}
            onChange={e=>update({client:e.target.value},true)}/></label>
          <label>Client Secret<input type="password" autoComplete="new-password" value={draft.secret}
            onChange={e=>update({secret:e.target.value},true)}/></label>
          {data.config&&<small>Leave blank to reuse the saved secret for the same issuer, address and client.</small>}
          <div className="oidc-actions"><button onClick={()=>run("test")}>Test</button>
            {tested&&<p role="status"><Check/> Provider configuration and signing keys found.
              Test Sign-In checks your client credentials.</p>}</div>
        </>}
        {step===2&&<>
          <label>Account Creation<select value={draft.creation} onChange={e=>update({creation:e.target.value})}>
            <option value="Approval">Require administrator approval</option>
            <option value="Automatic">Automatically create users</option>
            <option value="Linked only">Existing linked accounts only</option>
          </select></label>
          <p>Local accounts must connect from My Account. Linking keeps their local permissions.</p>
          {draft.creation!=="Linked only"&&!draft.mappings.length&&<>
            <h4>New accounts</h4>
            <Permissions grant={draft.access} services={data.services} change={access=>update({access})}/>
          </>}
          <h4>Group Mapping</h4>
          <p>With mappings enabled, exactly one group must match at each sign-in. Groups set the role and services
            for external accounts. Role changes replace additional grants.</p>
          {draft.mappings.map((rule,i)=><fieldset key={i} className="oidc-group">
            <legend>Mapping {i+1}</legend>
            <label>Group name<input value={rule.group} onChange={e=>mapping(i,{group:e.target.value})}/></label>
            <Permissions mapping grant={rule} services={data.services} change={grant=>mapping(i,grant)}/>
            <button onClick={()=>update({mappings:draft.mappings.filter((_,index)=>i!==index)})}>Remove Mapping</button>
          </fieldset>)}
          <button onClick={()=>update({mappings:[...draft.mappings,{group:"",...freshGrant()}]})}><Plus/> Add Mapping</button>
          {draft.mappings.some(m=>m.role==="Administrator")&&
            <label className="check"><input type="checkbox" checked={draft.allowAdmin}
              onChange={e=>update({allowAdmin:e.target.checked})}/>Allow mapped administrators full access to all services and settings</label>}
          {!!data.config?.mappings.length&&!draft.mappings.length&&<p className="warning">
            Removing all mappings disables external accounts until a local administrator reviews and enables them.</p>}
          {unavailable&&<p className="warning" role="alert">Remove unavailable services and review access before continuing.</p>}
          <label className="check"><input type="checkbox" checked={draft.primary} onChange={e=>update({primary:e.target.checked})}/>
            Make external sign-in the primary button</label>
          <p>Local sign-in remains available.</p>
        </>}
        {step===3&&<>
          <p>{draft.provider} · {draft.creation} · {draft.mappings.length} group mappings</p>
          <p>Use the new tab to sign in, then return here to save. You have five minutes for both steps.
            Testing keeps your session and leaves accounts and permissions unchanged.</p>
          <button onClick={()=>run("signin")}>Test Sign-In</button>
          {deadline>0&&<div className="oidc-countdown">
            <span role="status">{proof?<><Check/> Identity verified</>:"Waiting for verification…"}</span>
            {seconds>0&&<span role="timer" aria-live="off">
              {Math.floor(seconds/60)}:{String(seconds%60).padStart(2,"0")} remaining
            </span>}
          </div>}
          {proof&&<p>Save before the timer expires. This ends any existing external sessions.</p>}
        </>}
      </fieldset>
      {stale&&<GrantReview endpoint="oidc" original={data} choices={choices}
        consent={current=>current.configRevision!==data.configRevision}
        details={current=><>
          {current.configRevision!==data.configRevision&&<p className="warning">Provider settings changed.
            Check the connection and access again. Save &amp; Enable would replace the current settings and end external sessions.</p>}
          <div>Saved · {current.enabled?"Enabled":"Disabled"} · {providerSummary(current.config)}</div>
          <div>Your draft · {providerSummary(draft)}</div>
          <p>Credentials stay hidden. Run Test and Test Sign-In again before saving.</p>
        </>}
        accept={current=>{
          setData(current);setError("");conflict(false);resetProof();setTested(false);setStep(1);
          heading.current?.focus();
        }}/>}
      {step===3&&error&&<p className="warning" role="alert">{error}</p>}
      {busy&&!deadline&&<p role="status">Working…</p>}
      <div className="oidc-actions">
        <button onClick={()=>{close();if(stale)load()}} disabled={busy&&step!==3}>{dirty?"Cancel":"Close"}</button>
        {step>0&&<button disabled={busy||stale} onClick={()=>{setStep(step-1);setError("");resetProof()}}><ArrowLeft/> Back</button>}
        {step<3?<button className="primary" disabled={busy||stale||(step===1&&!tested)||(step===2&&unavailable)}
          onClick={()=>{setError("");setStep(step+1)}}>Next <ArrowRight/></button>:
          <button className="primary" disabled={busy||stale||!proof||(!dirty&&data.enabled)}
            onClick={()=>run("enable")}>Save &amp; Enable</button>}
      </div>
    </div>}
    {step!==3&&error&&<p className="warning" role="alert">{error}</p>}
  </section>;
}
