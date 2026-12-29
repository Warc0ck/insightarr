import {useCallback,useEffect,useLayoutEffect,useRef,useState} from "react";
import {ChevronDown,Plus,RefreshCw,Save} from "lucide-react";
import {api} from "./api";
import {DataTable,dateCell} from "./Tables";
import {time} from "./format";
import {grants,roles,useAccess,type Grant,type Identity,type Role} from "./Access";
import "./users.css";

type Session={ref:string;started:number;last:number;expires:number;current?:boolean};
type User=Identity&{enabled:boolean;lastLogin:number|null;sessions:Session[];destinations:number[]};
type Item={id:number;name:string};
type Listing={users:User[];services:Item[];destinations:Item[]};
type Change={id?:number;revision?:number;username:string;display:string;role:Role;permissions:string[];
  services:number[]|null;destinations:number[]};
type Action="disable"|"enable"|"reset"|"delete"|"revoke";
const required:Record<Role,Grant[]>={
  Administrator:Object.keys(grants) as Grant[],
  Operator:["overview","monitoring","map","activity","alerts","statistics","reports","generate","acknowledge"],
  Viewer:["overview","monitoring","map","activity","alerts","statistics","reports"],
  Custom:[]
};
const optional:Record<Role,Grant[]>={
  Administrator:[],Operator:["titles","scheduling"],Viewer:["titles"],Custom:Object.keys(grants) as Grant[]
};
function initial(source?:User):Change{
  if(!source)return {username:"",display:"",role:"Viewer",permissions:[],services:[],destinations:[]};
  const {id,revision,username,display,role,permissions,services,destinations}=source;
  return {id,revision,username,display,role,services,destinations,
    permissions:optional[role].filter(key=>permissions.includes(key))};
}
function toggle<T>(values:T[],key:T){
  return values.includes(key)?values.filter(v=>v!==key):[...values,key];
}
function items(list:Item[],selected:number[]|null){
  if(selected===null)return "All current and future services";
  return selected.map(id=>list.find(item=>item.id===id)?.name??"Unavailable").join(", ")||"None";
}
function Choices({list,selected,change}:{list:Item[];selected:number[];change:(ids:number[])=>void}){
  return <div className="grant-grid">{list.map(item=><label key={item.id} className="check">
    <input type="checkbox" checked={selected.includes(item.id)} onChange={()=>change(toggle(selected,item.id))}/>
    {item.name}</label>)}</div>;
}

function UserForm({listing,source,close,saved}:{listing:Listing;source?:User;close:()=>void;saved:(password?:string)=>void}){
  const [before]=useState(()=>initial(source));
  const [draft,set]=useState(before);
  const [busy,wait]=useState(false);
  const [error,warn]=useState("");
  const box=useRef<HTMLDialogElement>(null);
  const {user}=useAccess();
  const {role,services,destinations,permissions}=draft;
  const admin=role==="Administrator";
  const self=draft.id===user.id;
  const activeAdmin=listing.users.filter(row=>row.role==="Administrator"&&row.enabled&&row.local&&!row.temporary);
  const protectedAdmin=source?.role==="Administrator"&&activeAdmin.length===1&&activeAdmin[0].id===draft.id;
  const summary=[...required[role],...optional[role].filter(key=>permissions.includes(key))];
  const prerequisites=summary.includes("titles")&&!summary.includes("activity")?"Enable View activity to show media titles.":
    summary.includes("generate")&&!summary.includes("reports")?"Enable View reports to generate reports.":
    summary.includes("acknowledge")&&!summary.includes("alerts")?"Enable View alerts to acknowledge alerts.":"";
  function comparable(values:Change){
    return JSON.stringify({...values,permissions:[...values.permissions].sort(),
      services:values.services&&[...values.services].sort(),destinations:[...values.destinations].sort()});
  }
  const changed=comparable(before)!==comparable(draft);
  const invalid=!/^[A-Za-z0-9._-]{1,48}$/.test(draft.username)||!!prerequisites;
  useLayoutEffect(()=>{
    const dialog=box.current!;
    dialog.showModal();
    return ()=>dialog.close();
  },[]);
  function patch(values:Partial<Change>){
    warn("");
    set({...draft,...values});
  }
  async function submit(){
    if(!changed||busy||invalid)return;
    wait(true);warn("");
    try{
      const response=await api("users",{action:"save",...draft});
      saved(response.password);
    }catch(e:any){warn(e.message);wait(false)}
  }
  return <dialog className="customize-box user-editor" ref={box} aria-labelledby="edit-user-title"
    onCancel={e=>{e.preventDefault();if(!busy)close()}}>
    <h2 id="edit-user-title">{source?"Edit User":"Add User"}</h2>
    <form autoComplete="off" onSubmit={e=>{e.preventDefault();submit()}}>
      <fieldset disabled={busy}>
        <div className="grant-grid">
          <label>Username<input autoFocus autoComplete="off" required maxLength={48} autoCapitalize="none" spellCheck={false}
            value={draft.username} onChange={e=>patch({username:e.target.value})}/></label>
          <label>Display Name<input maxLength={80} value={draft.display} onChange={e=>patch({display:e.target.value})}/></label>
        </div>
        <p>Use letters A–Z, numbers, periods, underscores or hyphens for the username. Display name is optional.</p>
        <label>Role<select value={role} disabled={protectedAdmin} onChange={e=>{
          const next=e.target.value as Role;
          patch({role:next,permissions:[],services:next==="Administrator"?null:admin?[]:services});
        }}>{roles.map(r=><option key={r}>{r}</option>)}</select></label>
        {protectedAdmin&&<p>The last active local administrator must keep this role.</p>}
        <fieldset><legend>Service Access</legend>
          <label className="check"><input type="radio" name="scope" checked={services===null}
            disabled={admin} onChange={()=>patch({services:null})}/>All current and future services</label>
          <label className="check"><input type="radio" name="scope" checked={services!==null}
            disabled={admin} onChange={()=>patch({services:[]})}/>Selected services</label>
          {services&&<Choices list={listing.services} selected={services} change={ids=>patch({services:ids})}/>}
          {!services?.length&&services!==null&&<p>No services selected. This account cannot see any service data.</p>}
        </fieldset>
        <fieldset><legend>Permissions</legend>
          <div className="grant-grid">{(Object.keys(grants) as Grant[]).map(key=>
            <label key={key} className="check">
              <input type="checkbox" checked={summary.includes(key)} disabled={!optional[role].includes(key)}
                onChange={()=>patch({permissions:toggle(permissions,key)})}/>{grants[key]}
            </label>)}</div>
          <p>Fixed permissions follow the role. Only administrators can change installation settings.</p>
          {summary.includes("scheduling")&&<p className="warn">Schedule changes affect the installation.
            They require scheduling mode and access to all affected instances.</p>}
          {prerequisites&&<p role="alert" className="warning">{prerequisites}</p>}
        </fieldset>
        <fieldset><legend>Subscription destinations</legend>
          <Choices list={listing.destinations} selected={destinations} change={ids=>patch({destinations:ids})}/>
          <p>Grant only destinations intended for this user. The user chooses subscriptions under My Account.</p>
        </fieldset>
        <section className="grant-summary" aria-label="Access summary">
          <strong>{role} · {source?source.enabled?"Enabled":"Disabled":"Enabled"}</strong>
          <div>Services · {items(listing.services,services)}</div>
          <div>Destinations · {items(listing.destinations,destinations)}</div>
          {!source&&<p>Save creates a one-time password valid for 24 hours. The user must change it at first sign-in.</p>}
          {source&&<p>Changes apply to active sessions. Removed permissions can stop pending deliveries.
            {self&&" You are editing your own account."}</p>}
        </section>
        {error&&<p className="warning" role="alert">{error}</p>}
        <div className="user-actions">
          <button type="button" onClick={close}>{changed?"Cancel":"Close"}</button>
          <button type="submit" className="primary" disabled={!changed||invalid}><Save/> Save</button>
        </div>
      </fieldset>
    </form>
  </dialog>;
}

function TemporaryPassword({value,close}:{value:string;close:()=>void}){
  const box=useRef<HTMLDialogElement>(null);
  useLayoutEffect(()=>{
    const dialog=box.current!;
    dialog.showModal();
    return ()=>dialog.close();
  },[]);
  return <dialog ref={box} className="customize-box user-editor" aria-labelledby="temporary-heading"
    onCancel={e=>{e.preventDefault();close()}}>
    <h2 id="temporary-heading">Temporary Password</h2>
    <p>Share this password privately. It appears only once and expires in 24 hours.
      The user must choose a new password at first sign-in.</p>
    <label>One-time password<input type="text" readOnly autoComplete="off" spellCheck={false}
      value={value} onFocus={e=>e.target.select()}/></label>
    <div className="user-actions"><button className="primary" onClick={close}>Close</button></div>
  </dialog>;
}

export function Sessions({list,own=false,busy=false,revoke}:{list:Session[];own?:boolean;busy?:boolean;revoke:(ref:string)=>void}){
  return <section className="user-sessions" aria-label="Active Sessions">
    <DataTable phoneCards name="Sessions" heads={["Session","Signed In","Last Activity","Expires"]}
      rows={list.map((s,i)=>[own&&s.current?"This session":"Session "+(i+1),dateCell(s.started),dateCell(s.last),dateCell(s.expires)])}
      action={{column:"Session",render:i=>own&&list[i].current?null:
        <button disabled={busy} onClick={()=>revoke(list[i].ref)}>Revoke</button>}}/>
  </section>;
}

export function Users({reload}:{reload:()=>Promise<void>}){
  const {user}=useAccess();
  const [data,set]=useState<Listing>();
  const [open,expand]=useState<number>();
  const [edit,show]=useState<User|"new">();
  const [error,warn]=useState("");
  const [notice,announce]=useState("");
  const [busy,wait]=useState(false);
  const [password,reveal]=useState("");
  const refresh=useCallback(async()=>{
    try{set(await api("users"));warn("")}catch(e:any){warn(e.message)}
  },[]);
  useEffect(()=>{refresh()},[refresh]);
  const index=data?.users.findIndex(row=>row.id===open)??-1;
  const selected=data?.users[index];
  const self=selected?.id===user.id;
  const last=selected?.role==="Administrator"&&selected.local&&selected.enabled&&!selected.temporary&&
    data?.users.filter(row=>row.enabled&&row.local&&!row.temporary&&row.role==="Administrator").length===1;
  async function act(action:Action,ref?:string){
    if(!selected||busy)return;
    const prompt={
      reset:"Create a temporary password and sign out all sessions for this account?",
      delete:"Delete this account, personal settings and subscriptions? Service history stays in place. This cannot be undone.",
      disable:"Disable this account, end its sessions and suspend its subscriptions?",
      enable:"Enable this account and allow sign-in with its assigned permissions?",
      revoke:ref?"Sign out this session?":"Sign out all sessions for this account?"
    };
    if(!confirm(selected.username+" · "+prompt[action]))return;
    wait(true);warn("");announce("");
    try{
      const result=await api("users",{action,id:selected.id,revision:selected.revision,ref});
      if(result.password)reveal(result.password);
      if(action==="delete")expand(undefined);
      announce(action==="delete"?"User deleted.":action==="revoke"?"Signed out.":"Account updated.");
      await refresh();
    }catch(e:any){warn(e.message)}
    finally{wait(false)}
  }
  return <section className="account-admin">
    <div className="toolbar">
      <button disabled={busy} onClick={refresh}><RefreshCw/> Refresh</button>
      <button disabled={busy||!data} onClick={()=>show("new")}><Plus/> Add User</button>
    </div>
    <p>Manage local and linked accounts. Permissions apply to all selected instances.
      Keep at least one active local administrator for recovery.</p>
    {error&&<p className="warning" role="alert">{error}</p>}
    <div role="status">{busy?"Saving…":notice}</div>
    {data&&<DataTable phoneCards name="Users" heads={["Username","Display Name","Role","Services","Status","Last Login","Sessions"]}
      rowKeys={data.users.map(row=>String(row.id))}
      rows={data.users.map(row=>[row.username,row.display||"—",row.role,row.services?.length??"All",
        row.enabled?"Enabled":"Disabled",dateCell(row.lastLogin),row.sessions.length])}
      cells={{Username:(i,name)=><button className="link" aria-expanded={index===i}
        onClick={()=>expand(index===i?undefined:data.users[i].id)}>{name} <ChevronDown/></button>}}
      detail={selected?{index,content:<section className="user-detail">
        <h3>{selected.username} · {selected.role}{self?" · Your account":""}</h3>
        <div>{selected.local?"Local account":"External account"}{selected.temporary?" · Password change required":""}</div>
        <div>Services · {items(data.services,selected.services)}</div>
        <div>Destinations · {items(data.destinations,selected.destinations)}</div>
        <div className="user-actions">
          <button disabled={busy} onClick={()=>show(selected)}>Edit</button>
          {selected.local&&!self&&<button disabled={busy||last} onClick={()=>act("reset")}>Reset Password</button>}
          {!self&&<button disabled={busy||last} onClick={()=>act(selected.enabled?"disable":"enable")}>
            {selected.enabled?"Disable":"Enable"}</button>}
          {!self&&<button disabled={busy||!selected.sessions.length} onClick={()=>act("revoke")}>Sign Out All Sessions</button>}
          {!self&&<button disabled={busy||last} onClick={()=>act("delete")}>Delete User</button>}
        </div>
        {last&&<p>The last active local administrator is protected.</p>}
        {self?<p>Manage your sessions from My Account.</p>:!!selected.sessions.length&&
          <Sessions busy={busy} list={selected.sessions} revoke={ref=>act("revoke",ref)}/>}
      </section>}:undefined}/>}
    {edit&&data&&<UserForm listing={data} source={edit==="new"?undefined:edit} close={()=>show(undefined)}
      saved={value=>{
        show(undefined);if(value)reveal(value);
        announce(value?"User created.":"User saved.");
        refresh();reload();
      }}/>}
    {password&&<TemporaryPassword value={password} close={()=>reveal("")}/>}
  </section>;
}

type EventRow={at:number;actor:string;action:string;target:string;result:string};
export function AuditLog(){
  const [events,set]=useState<EventRow[]>();
  const [error,warn]=useState("");
  async function refresh(){
    try{set((await api("audit")).events);warn("")}catch(e:any){warn(e.message)}
  }
  useEffect(()=>{refresh()},[]);
  return <section className="account-admin">
    <div className="toolbar"><button onClick={refresh}><RefreshCw/> Refresh</button></div>
    <p>Recent account, administration and API activity. Events are retained for 90 days.</p>
    {error&&<p className="warning" role="alert">{error}</p>}
    {events&&<DataTable phoneCards name="Audit Log" heads={["Time","Actor","Action","Target","Result"]}
      rows={events.map(row=>[dateCell(row.at),row.actor,row.action,row.target,row.result])}/>}
  </section>;
}

type Subscription=Item&{alerts:boolean;reports:boolean;revision:number};
function SubscriptionForm({item}:{item:Subscription}){
  const {can}=useAccess();
  const [current,commit]=useState(item);
  const [draft,set]=useState(item);
  const [error,warn]=useState("");
  const [notice,announce]=useState("");
  const [busy,wait]=useState(false);
  const [stale,conflict]=useState(false);
  const [removed,unassign]=useState(false);
  const dirty=draft.alerts!==current.alerts||draft.reports!==current.reports;
  async function reload(){
    wait(true);warn("");
    try {
      const {destinations}=await api("subscriptions");
      const latest=destinations.find((d:Subscription)=>d.id===item.id);
      if(!latest){unassign(true);return}
      commit(latest);set(latest);conflict(false);
      announce("Current settings loaded. Review this destination and choose your subscriptions again.");
    }catch(e:any){warn(e.message)}
    finally{wait(false)}
  }
  async function save(){
    if(!dirty||busy||stale)return;
    wait(true);warn("");announce("");
    try{
      await api("subscriptions",{id:item.id,revision:current.revision,alerts:draft.alerts,reports:draft.reports});
      commit(draft);announce("Subscriptions saved.");
    }catch(e:any){conflict(e.status===409);warn(e.message)}
    finally{wait(false)}
  }
  if(removed)return <p role="status">This destination is no longer assigned to you.</p>;
  return <section className="panel personal-subscription">
    <h3>{current.name}</h3>
    <label className="check"><input type="checkbox" disabled={busy||stale||!can("alerts")} checked={draft.alerts}
      onChange={()=>{announce("");set({...draft,alerts:!draft.alerts})}}/>Alerts</label>
    <label className="check"><input type="checkbox" disabled={busy||stale||!can("reports")} checked={draft.reports}
      onChange={()=>{announce("");set({...draft,reports:!draft.reports})}}/>Daily report</label>
    <div className="user-actions">
      <button disabled={!dirty||busy||stale} className="primary" onClick={save}><Save/> Save</button>
      {stale?<button disabled={busy} onClick={reload}>Discard draft and reload</button>:
        dirty&&<button disabled={busy} onClick={()=>{set(current);warn("")}}>Cancel</button>}
    </div>
    {error&&<p className="warning" role="alert">{error}</p>}
    {notice&&<p role="status">{notice}</p>}
  </section>;
}
export function Subscriptions(){
  const [list,set]=useState<Subscription[]>();
  const [error,warn]=useState("");
  useEffect(()=>{
    api("subscriptions").then(data=>set(data.destinations)).catch(e=>warn(e.message));
  },[]);
  return <>
    <p>Choose what to send to each destination assigned to you. Only services allowed for both your account
      and the destination are included. Ask an administrator to change recipients.
      After a recipient change, confirm the new recipient with your administrator and choose subscriptions again.</p>
    {error&&<p className="warning" role="alert">{error}</p>}
    {list?.length===0&&<p>No destinations assigned.</p>}
    {list?.map(item=><SubscriptionForm key={item.id} item={item}/>)}
  </>;
}
