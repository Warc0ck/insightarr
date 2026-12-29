import {createContext,useContext} from "react";
import type {StatView} from "./navigation";

export const roles=["Administrator","Operator","Viewer","Custom"] as const;
export type Role=typeof roles[number];
export const grants={
  overview:"View Overview",
  monitoring:"View Monitoring",
  map:"View Service Map",
  activity:"View activity",
  statistics:"View statistics",
  alerts:"View alerts",
  reports:"View reports",
  generate:"Generate reports",
  titles:"Show media titles",
  acknowledge:"Acknowledge alerts",
  scheduling:"Manage schedules"
};
export type Grant=keyof typeof grants;
export type Identity={
  id:number;username:string;display:string;role:Role;permissions:string[];
  services:number[]|null;temporary:boolean;local:boolean;revision:number;
};

export function access(user:Identity,demo:boolean) {
  const admin=user.role==="Administrator";
  const can=(grant:Grant)=>admin||user.permissions.includes(grant);
  const metric=(key:StatView)=>{
    if(key==="configuration"||key==="annotations")return admin;
    if(key==="reports")return can("reports");
    if(key==="events")return can("statistics")&&(can("activity")||can("monitoring"));
    return can("statistics")&&(key!=="alerts"||can("alerts"));
  };
  const page=(name:string,key?:StatView)=>{
    if(demo&&["Users","Authentication","API Access","Notifications","Services","Subscriptions"].includes(name))return false;
    if(name==="Change Password")return user.local;
    if(name==="Overview")return can("overview");
    if(name==="Service Map")return can("map");
    if(name.startsWith("Monitoring/"))return can("monitoring");
    if(["My Account","Preferences","Subscriptions","Active Sessions"].includes(name))return true;
    if(name==="Statistics")return key?metric(key):can("statistics")||can("reports");
    if(["Scheduling","Advisor","Schedule History"].includes(name))return can("scheduling");
    if(name==="Alerts")return can("alerts");
    if(name==="Investigate")return can("alerts")&&can("activity");
    if(name==="Service Performance")return can("statistics")&&can("alerts");
    if(["Review","Queue","History","Now Playing","Activity Tasks","Timeline"].includes(name))
      return can("activity");
    return admin;
  };
  return {user,admin,can,metric,page,demo};
}

export const CurrentUser=createContext<ReturnType<typeof access>|null>(null);
export function useAccess(){
  const value=useContext(CurrentUser);
  if(!value)throw Error("Account unavailable");
  return value;
}
