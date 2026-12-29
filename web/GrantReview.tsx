import {useEffect,useRef,useState,type ReactNode} from "react";
import {api} from "./api";

type Settings={services:{id:number;name:string}[]};
type Selection={label:string;services:number[]|null};

// Keep identifiers, including missing ones, until the administrator changes the draft.
// Refresh reads the current revision. Only an explicit review can adopt it.
export function GrantReview<T extends Settings>({endpoint,original,choices,accept,details,consent}:{
  endpoint:"access"|"oidc";original:T;choices:Selection[];accept:(current:T)=>void;
  details:(current:T)=>ReactNode;consent?:(current:T)=>boolean
}){
  const [current,setCurrent]=useState<T>();
  const [busy,wait]=useState(false);
  const [error,warn]=useState("");
  const [checked,check]=useState(false);
  const heading=useRef<HTMLHeadingElement>(null);
  const request=useRef<AbortController|null>(null);
  useEffect(()=>()=>request.current?.abort(),[]);
  useEffect(()=>{heading.current?.focus()},[current]);
  async function review(){
    const controller=request.current=new AbortController();
    wait(true);warn("");check(false);
    try{
      const next=await api(endpoint,undefined,"GET",controller.signal);
      if(!controller.signal.aborted)setCurrent(next);
    }catch{
      setCurrent(undefined);
      warn("Could not load current settings. Your draft is unchanged. Try Review changes again.");
    }finally{wait(false)}
  }
  const before=new Map(original.services.map(s=>[s.id,s.name]));
  const after=new Map(current?.services.map(s=>[s.id,s.name]));
  const ids=new Set([...before.keys(),...after.keys(),...choices.flatMap(c=>c.services??[])]);
  const confirm=current&&consent?.(current);
  return <section className="grant-review" aria-label="Review access">
    <h4 tabIndex={-1} ref={heading}>Review access before continuing</h4>
    <p>Nothing was saved. Your draft is still here.</p>
    {current&&<>
      {details(current)}
      <p>Check each service by ID. Continuing updates the form without saving or changing your selections.</p>
      <ul>{[...ids].map(id=>{
        const selected=choices.filter(c=>c.services===null||c.services.includes(id)).map(c=>c.label);
        return <li key={id}>#{id} · {before.get(id)??"Unavailable"} → {after.get(id)??"Removed"}
          <div>{selected.length?"Selected · "+selected.join(", "):"Not selected"}</div></li>;
      })}</ul>
      {choices.some(c=>c.services===null)&&<p className="warning">All current and future services includes new instances.</p>}
      {confirm&&<label className="check"><input type="checkbox" checked={checked} disabled={busy}
        onChange={e=>check(e.target.checked)}/>I reviewed the saved provider settings. I want to keep editing my draft.</label>}
    </>}
    {error&&<p role="alert" className="warning">{error}</p>}
    <div className="inline">
      <button type="button" disabled={busy} onClick={review}>{current?"Refresh saved values":"Review changes"}</button>
      {current&&<button type="button" disabled={busy||!!confirm&&!checked} onClick={()=>accept(current)}>Continue editing</button>}
    </div>
  </section>;
}
