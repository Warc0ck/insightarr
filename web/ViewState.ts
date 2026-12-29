import {sessionRef} from "./api";
import {createContext,useContext,useLayoutEffect,useState} from "react";
import type {Bounds,Filters,Selection} from "./navigation";
import {validBounds} from "./navigation";

export const ViewState=createContext<{
  options:Selection;update:(values:Selection)=>void;locked?:Bounds;
  lock:(bounds?:Bounds)=>void;sample?:(value?:Bounds)=>void;events?:(span:Bounds,service?:number)=>void;
}>({options:{},update:()=>{},lock:()=>{}});
export function useFilters(){
  const {options,update}=useContext(ViewState);
  const filters=options.filters??{};
  return [filters,(values:Filters)=>update({filters:{...filters,...values}})] as const;
}

const key="insightarr.range";
export function clearLock(){
  try{sessionStorage.removeItem(key)}catch{/* Storage is disabled. */}
}
export function useTimeLock(){
  const [locked,set]=useState<Bounds|undefined>(()=>{
    try{
      // Opening a link in another tab can clone the opener's session storage.
      const nav=performance.getEntriesByType("navigation")[0] as PerformanceNavigationTiming;
      if(nav?.type!=="reload")return;
      const saved=JSON.parse(sessionStorage.getItem(key)??"null");
      if(saved?.scope===sessionRef()&&validBounds(saved.range))return saved.range;
    }catch{/* Remain usable without storage. */}
  });
  const [warning,warn]=useState(false);
  useLayoutEffect(()=>{
    try{
      if(locked)sessionStorage.setItem(key,JSON.stringify({scope:sessionRef(),range:locked}));
      else clearLock();
      warn(false);
    }catch{warn(true)}
  },[locked]);
  return {locked,lock:set,warning};
}
