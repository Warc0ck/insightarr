import {useEffect,useLayoutEffect,useRef,useState} from "react";
import {ArrowDown,ArrowUp,Bookmark,ChevronDown,Star} from "lucide-react";
import {api} from "./api";
import {time} from "./format";
import {type Bounds,type Filters,type StatView,statViews} from "./navigation";

type Service={id:number;name:string};
export type View={page:string;service?:number;services?:number[];tab?:string;metric?:StatView;incident?:number;occurrence?:string;
  period?:string;filters?:Filters} & Partial<Bounds>;
type Saved=View & {id?:number;name:string;pinned:boolean;unavailable?:boolean};
type Collection={revision:number;views:Saved[]};
type Open=(view:View)=>void;
const choices:Record<string,string>={"15m":"Last 15 minutes","1h":"Last hour","6h":"Last 6 hours","12h":"Last 12 hours",
  "24h":"Last 24 hours","7d":"Last 7 days","14d":"Last 14 days","30d":"Last 30 days",today:"Today",
  yesterday:"Yesterday",night:"Last night · 00:00–08:00",week:"Last full week",fixed:"Fixed window"};

function describe(v:View,services:Service[]){
  const ids=v.services??(v.service?[v.service]:[]);
  return [v.page,v.tab,v.metric&&statViews[v.metric],v.incident&&"Incident #"+v.incident,
    ...ids.map(id=>services.find(s=>s.id===id)?.name??"Removed service #"+id),
    v.period==="fixed"?time(v.start,true)+" – "+time(v.end,true):choices[v.period??""]].filter(Boolean).join(" · ");
}

export function useViews(stamp?:number){
  const [list,set]=useState<Collection>();
  const [offline,warn]=useState(false);
  useEffect(()=>{
    if(!stamp)return;
    const controller=new AbortController();
    api("views",undefined,"GET",controller.signal).then(result=>{
      if(!controller.signal.aborted){set(current=>current&&current.revision>result.revision?current:result);warn(false)}
    }).catch(()=>{if(!controller.signal.aborted)warn(true)});
    return ()=>controller.abort();
  },[stamp]);
  return {list,set,offline};
}

export function Favorites({list,open}:{list?:Collection;open:Open}){
  const [shown,toggle]=useState(false);
  const items=list?.views.filter(v=>v.pinned)??[];
  return <>
    <button className="section" aria-expanded={shown} aria-controls="nav-favorites" onClick={()=>toggle(!shown)}>
      <Star/> Favorites <ChevronDown className="disclosure" aria-hidden="true"/>
    </button>
    <div id="nav-favorites" hidden={!shown}>
      {items.map(view=><button key={view.id} className="sub favorite" onClick={()=>open(view)}
        disabled={view.unavailable}>{view.name}{view.unavailable&&" · Alert unavailable"}</button>)}
      {!items.length&&<p>Pin a view in Saved Views.</p>}
    </div>
  </>;
}

export function SavedViews({view,open,services,state,snapshot}:{
  view:View;open:Open;services:Service[];state:ReturnType<typeof useViews>;snapshot?:Bounds;
}){
  const [shown,toggle]=useState(false);
  const trigger=useRef<HTMLButtonElement>(null);
  return <>
    <button ref={trigger} className="customize-button" aria-haspopup="dialog" onClick={()=>toggle(true)}>
      <Bookmark aria-hidden="true"/> Saved Views
    </button>
    {shown&&<Editor view={view} snapshot={snapshot} open={open} state={state} services={services}
      close={()=>{toggle(false);trigger.current?.focus()}}/>}
  </>;
}
function Editor({view,open,services,state,snapshot,close}:{
  view:View;open:Open;services:Service[];state:ReturnType<typeof useViews>;snapshot?:Bounds;close:()=>void;
}){
  const dialog=useRef<HTMLDialogElement>(null);
  // Capture the original selection, data boundaries and list revision once.
  const [original]=useState({view,snapshot});
  const [list,show]=useState<Collection>();
  const [error,warn]=useState("");
  const [busy,wait]=useState(false);
  const [name,edit]=useState("");
  const [pinned,pin]=useState(false);
  const [period,choose]=useState(view.period??"");
  const [removing,confirm]=useState<number>();
  const [renaming,rename]=useState<number>();
  const [label,changeLabel]=useState("");
  useLayoutEffect(()=>{
    const box=dialog.current!;
    box.showModal();
    const controller=new AbortController();
    api("views",undefined,"GET",controller.signal).then(value=>{if(!controller.signal.aborted)show(value)})
      .catch(()=>{if(!controller.signal.aborted)warn("Saved Views unavailable. Close and try again.")});
    return ()=>{controller.abort();box.close()};
  },[]);
  const items=list?.views??[];
  async function save(views:Saved[],done=false){
    if(!list||busy)return;
    wait(true);warn("");
    try{
      const data=await api("views",{revision:list.revision,views});
      state.set(data);show(data);confirm(undefined);rename(undefined);
      if(done)close();
    }catch(error:any){warn(error.message)}
    finally{wait(false)}
  }
  function create(){
    const next:Saved={...original.view,name:name.trim(),pinned,period:period||undefined};
    if(period==="fixed")Object.assign(next,original.snapshot);
    save([...items,next],true);
  }
  function move(i:number,by:number){
    const copy=items.slice();
    const indices=items.map((v,index)=>v.pinned?index:-1).filter(index=>index!==-1);
    const j=indices[indices.indexOf(i)+by];
    [copy[i],copy[j]]=[copy[j],copy[i]];
    save(copy);
  }
  const dirty=!!name||pinned||period!==(original.view.period??"")||renaming!=null||removing!=null;
  const comparison=view.metric==="compare";
  return <dialog ref={dialog} aria-labelledby="saved-title" className="customize-box saved-box"
    onCancel={event=>{event.preventDefault();if(!busy)close()}}>
    <h2 id="saved-title">Saved Views</h2>
    <p>Available on your devices and included in backups. Use a short label without titles, searches or credentials.
      Text filters, client names and title sorting stay out of saved views.</p>
    <strong>{describe({...original.view,period:undefined},services)}</strong>
    <fieldset disabled={busy||!list}>
      <label>View name<input value={name} onChange={event=>edit(event.target.value)} maxLength={64} autoComplete="off"/></label>
      {(original.view.period||original.view.page==="Alerts")&&<label>Time range<select value={period} onChange={event=>choose(event.target.value)}>
        {original.view.page==="Alerts"&&<option value="">All retained alerts in view</option>}
        {Object.entries(choices).filter(([id])=>comparison?["today","night","week","fixed"].includes(id):id!=="week")
          .map(([id,title])=><option key={id} value={id} disabled={id==="fixed"&&!original.snapshot}>{title}</option>)}
      </select></label>}
      {period==="fixed"&&original.snapshot&&<small>{time(original.snapshot.start,true)} – {time(original.snapshot.end,true)}</small>}
      <label><input type="checkbox" checked={pinned} onChange={event=>pin(event.target.checked)}/> Pin to Favorites</label>
      <button className="primary" disabled={!name.trim()||(period==="fixed"&&!original.snapshot)} onClick={create}>Save</button>
    </fieldset>
    {error&&<p className="warning" role="alert">{error}</p>}
    <h3>My saved views</h3>
    <small>Pin, rename and order changes apply immediately. Removing a shortcut leaves history intact.</small>
    {list&&!items.length&&<p>No saved views yet.</p>}
    {items.map((v,i)=><fieldset key={v.id} className="saved-item" disabled={busy}>
      <legend>{v.name}</legend>
      <small>{describe(v,services)}</small>
      {v.unavailable&&<p className="warn">The original alert is no longer available.</p>}
      <div className="custom-actions">
        <button aria-label={"Open "+v.name} disabled={v.unavailable} onClick={()=>{close();open(v)}}>Open</button>
        <button aria-label={(v.pinned?"Unpin ":"Pin ")+v.name} onClick={()=>save(items.map(x=>v===x?{...v,pinned:!v.pinned}:x))}>
          {v.pinned?"Unpin":"Pin"}</button>
        {v.pinned&&<>
          <button aria-label={"Move "+v.name+" up"} disabled={!items.slice(0,i).some(x=>x.pinned)} onClick={()=>move(i,-1)}><ArrowUp/></button>
          <button aria-label={"Move "+v.name+" down"} disabled={!items.slice(i+1).some(x=>x.pinned)} onClick={()=>move(i,1)}><ArrowDown/></button>
        </>}
        <button aria-label={"Rename "+v.name} onClick={()=>{rename(v.id);changeLabel(v.name);confirm(undefined)}}>Rename</button>
        <button aria-label={"Remove "+v.name} onClick={()=>{confirm(v.id);rename(undefined)}}>Remove</button>
        {removing===v.id&&<button onClick={()=>save(items.filter(x=>x!==v))}>Confirm removal</button>}
      </div>
      {renaming===v.id&&<><label>New name<input maxLength={64} value={label} onChange={e=>changeLabel(e.target.value)}/></label>
        <button disabled={!label.trim()||label.trim()===v.name} onClick={()=>save(items.map(x=>x===v?{...v,name:label.trim()}:x))}>Save name</button></>}
    </fieldset>)}
    <button onClick={close} disabled={busy}>{dirty?"Cancel":"Close"}</button>
  </dialog>;
}
