import React, {useContext, useLayoutEffect, useMemo, useRef, useState} from "react";
import {ChevronLeft, ChevronRight, RotateCcw, ZoomIn, ZoomOut} from "lucide-react";
import {colors} from "./ServiceCard";
import {speed} from "./format";
import {Investigate, Investigations} from "./Investigation";
import {eventTitle,isImportEvent} from "./Titles";
import "./charts.css";

type Row = Record<string, any>;
type Window = {start:number; end:number};

type HourFilter = {
  selected?:string;
  select:(key?:string)=>void;
};

export function Hourly({data,direction,filter}:{data:Row;direction:string;filter:HourFilter}) {
  const transfers=data.metric==="transfers";
  const values=Object.fromEntries(Object.entries<Row>(data.heat).map(([key,row])=>[key,row[transfers?direction:"n"]]));
  return <Heatmap values={values} start={data.start} end={data.end} windows={data.hourWindows}
    unit={transfers?direction:data.metric} zone={data.tz} filter={filter}/>;
}

export function OverlapHeatmap({data,filter}:{data:Row;filter:HourFilter}) {
  const keys=Object.keys(data.hourWindows);
  const start=keys[0],end=keys[keys.length-1];
  const values:Record<string,number>={};
  data.heat.forEach((row:number[],i:number)=>{
    const day=new Date(Date.parse(start.slice(0,10))+i*86400000).toISOString().slice(0,10);
    row.forEach((value,j)=>{if(value)values[day+"T"+String(j).padStart(2,"0")]=value});
  });
  return <Heatmap values={values} start={start} end={end} windows={data.hourWindows}
    unit="overlaps" zone={data.tz} filter={filter}/>;
}

const units:Record<string,[string,string]>={
  tasks:["completed run","completed runs"],alerts:["alert opened","alerts opened"],
  events:["event","events"],overlaps:["overlapping RSS pair","overlapping RSS pairs"],
};
function Heatmap({values,start,end,unit,zone,windows,filter}:{
  windows:Record<string,[number,number]>; filter:HourFilter;
  values:Record<string,number>;start:string;end:string;unit:string;zone:string;
}) {
  const scroll=useRef<HTMLDivElement>(null);
  const slots:string[]=[];
  for(let t=Date.parse(start+":00Z");t<=Date.parse(end+":00Z");t+=3600000)
    slots.push(new Date(t).toISOString().slice(0,13));
  const latest=Object.keys(values).sort().at(-1)??end;
  const [cursor,activate]=useState(latest);
  const active=windows[cursor]?cursor:latest;
  const {selected,select}=filter;
  const [preview,show]=useState<string>();
  const peak=Math.max(1,...Object.values(values));
  const rates=unit==="up"||unit==="down";
  function hint(key:string) {
    if(!windows[key])return key.replace("T"," ")+":00 · "+zone+" · Hour skipped by clock change";
    const n=values[key];
    const value=n==null?(unit==="overlaps"?"No recorded overlap":"No observation"):
      rates?(unit==="up"?"Upload":"Download")+" · "+speed(n):n+" "+units[unit][n===1?0:1];
    return key.replace("T"," ")+":00 · "+zone+" · "+value;
  }
  function reveal(target:HTMLElement|null|undefined) {
    const wrap=scroll.current;
    if(!wrap||!target)return;
    const rect=target.getBoundingClientRect(),box=wrap.getBoundingClientRect();
    if(wrap.scrollWidth>wrap.clientWidth) {
      if(rect.left<box.left+62)wrap.scrollLeft+=rect.left-box.left-62;
      if(rect.right>box.right-6)wrap.scrollLeft+=rect.right-box.right+6;
    }
    if(rect.top<box.top+40)wrap.scrollTop+=rect.top-box.top-40;
    if(rect.bottom>box.bottom-5)wrap.scrollTop+=rect.bottom-box.bottom+5;
  }
  useLayoutEffect(()=>{
    const wrap=scroll.current!;
    const position=()=>reveal(wrap.querySelector("[tabindex='0']"));
    const observer=new ResizeObserver(position);
    observer.observe(wrap);
    position();
    return ()=>observer.disconnect();
  },[start,end]);
  function move(event:React.KeyboardEvent<HTMLButtonElement>,i:number) {
    const next:Record<string,number>={ArrowLeft:i-1,ArrowRight:i+1,ArrowDown:i+24,ArrowUp:i-24,Home:0,End:slots.length-1};
    if(event.key==="Escape"){select();show(undefined)}
    if(!Object.hasOwn(next,event.key))return;
    event.preventDefault();
    let j=Math.max(0,Math.min(next[event.key],slots.length-1));
    while(slots[j]&&!windows[slots[j]])j+=j>i?1:-1;
    scroll.current?.querySelector<HTMLButtonElement>('[data-hour="'+j+'"]')?.focus();
  }
  const pad=Number(start.slice(-2));
  const readout=preview&&windows[preview]?preview:selected;
  return <section className="hourly-chart" aria-label="Hourly heatmap">
    <div className="heat-readout" role="status">{readout?hint(readout):
      "Select an hour to filter results. Select it again to clear."}</div>
    <div className="scroll" ref={scroll}>
      <div className="heat stat-heat">
        <span/>{Array.from({length:24},(_,i)=><small key={i}>{i}</small>)}
        {slots.map((slot,i)=>{
          const n=values[slot];
          const value=n==null?"–":rates?(n/1048576).toFixed(1):String(n);
          const shade=n==null?0:Math.sqrt(n/peak);
          const color=unit==="overlaps"?"234,160,52":"85,182,228";
          return <React.Fragment key={slot}>
            {(i===0||slot.endsWith("T00"))&&<small>{slot.slice(5,10)}</small>}
            {i===0&&Array.from({length:pad},(_,j)=><span key={j}/>)}
            <button type="button" className="hour-cell" disabled={!windows[slot]} data-hour={i} data-clock={slot.slice(-2)+":00"} tabIndex={active===slot?0:-1}
              aria-label={hint(slot)} aria-pressed={selected===slot} onKeyDown={e=>move(e,i)}
              onFocus={e=>{activate(slot);show(slot);reveal(e.currentTarget)}}
              onBlur={()=>show(undefined)}
              onClick={e=>{
                e.currentTarget.focus({preventScroll:true});
                activate(slot);
                const next=selected===slot?undefined:slot;
                show(next);select(next);
              }}
              style={{background:n==null?"#303338":"rgba("+color+","+(0.18+0.82*shade)+")",
                color:shade>.53?"#000":"#fff"}}>
              <span title={hint(slot)}>{value}</span>
            </button>
          </React.Fragment>;
        })}
      </div>
    </div>
  </section>;
}

const runKey=(r:Row):string=>r.id??JSON.stringify([r.service,r.task,r.start]);
const laneKey=(r:Row)=>r.service+"-"+r.task;
const observed=(r:Row)=>r.service>0&&r.task!=="PlaybackGap"&&r.source!=="Plan"&&r.exact!==false;
const distance=(at:number,r:Row)=>Math.max(0,r.start-at,at-r.end);
const intersects=(r:Row,w:Window)=>r.start<w.end&&(r.end>w.start||r.start===w.start);

// Count each second once even if multiple jobs run on the same instance.
// Samples, gaps, point events and simulated work cannot establish an overlap.
function overlaps(rows:Row[],window:Window) {
  const edges:number[][]=[];
  for(const r of rows)if(observed(r)&&r.end>r.start) {
    edges.push([Math.max(r.start,window.start),r.service,1],[Math.min(r.end,window.end),r.service,-1]);
  }
  const active=new Map<number,number>();
  const periods:Window[]=[];
  let previous=window.start;
  for(const [at,id,delta] of edges.sort((a,b)=>a[0]-b[0])){
    if(at>previous&&active.size>1) {
      const last=periods.at(-1);
      if(last?.end===previous)last.end=at;
      else periods.push({start:previous,end:at});
    }
    const count=(active.get(id)??0)+delta;
    if(count)active.set(id,count);
    else active.delete(id);
    previous=at;
  }
  return periods;
}

function position(r:Row,w:Window):React.CSSProperties {
  const span=w.end-w.start;
  const left=100*(Math.max(r.start,w.start)-w.start)/span;
  const width=100*(Math.min(w.end,r.end)-Math.max(w.start,r.start))/span;
  return {left:"min("+left+"%, calc(100% - 3px))",width:"max(3px,"+width+"%)"};
}

function nearest(rows:Row[],window:Window,target:HTMLElement,clientX:number) {
  const box=target.getBoundingClientRect();
  const point=window.start+(window.end-window.start)*(clientX-box.left)/box.width;
  return rows.reduce((best,row,index)=>
    distance(point,row)<distance(point,rows[best])?index:best,0);
}

type BandProps={name:string;kind:string;rows:Row[];window:Window;stamp:(n:number)=>string};
function Band({name,kind,rows,window,stamp}:BandProps) {
  const [selected,set]=useState<number>();
  const item=selected!=null?rows[selected]:undefined;
  const track=useRef<HTMLButtonElement>(null);
  function close(){set(undefined);track.current?.focus()}
  function move(by:number){set(i=>((i??(by<0?0:-1))+by+rows.length)%rows.length)}
  if(!rows.length)return null;
  return <div className={"timeline-band "+kind} onKeyDown={e=>{if(e.key==="Escape")close()}}>
    <div className="time-row">
      <small>{name} · {rows.length}</small>
      <button type="button" className="track" ref={track} aria-expanded={!!item} aria-label={name}
        onClick={e=>e.detail?set(nearest(rows,window,e.currentTarget,e.clientX)):item?close():set(0)}
        onKeyDown={e=>{
          if(e.key==="ArrowLeft"||e.key==="ArrowRight"){
            e.preventDefault();move(e.key==="ArrowLeft"?-1:1);
          }
        }}>
        {rows.map((entry,i)=><span key={i} data-active={entry===item} style={position(entry,window)}/>)}
      </button>
    </div>
    {item&&<div className="chart-detail">
      <div role="status">{name} · {selected!+1} of {rows.length} · {item.name&&item.name+" · "}
        {item.task&&item.task+" · "}{stamp(item.start)} – {stamp(item.end)}
        {kind==="forecast"&&<> · {item.source} · {item.samples} duration samples · Estimate only</>}
        {kind==="overlap"&&<> · Recorded intervals on at least two services</>}
        {kind==="plan"&&<> · Simulated backup</>}
        {kind==="gap"&&<> · Missing observations</>}
      </div>
      {rows.length>1&&<>
        <button type="button" onClick={()=>move(-1)}>Previous</button>
        <button type="button" onClick={()=>move(1)}>Next</button>
      </>}
      <button type="button" onClick={close}>Close details</button>
    </div>}
  </div>;
}

type TimelineProps={data:Row;runs:Row[];initial?:string;titles?:Row;onWindow?:(start:number,end:number)=>void};
export function Timeline(props:TimelineProps) {
  return <TimeChart key={props.data.start+"-"+props.data.end} {...props}/>;
}

function TimeChart({data,runs,initial,titles,onWindow}:TimelineProps) {
  const navigate=useContext(Investigations);
  const [preview,setPreview]=useState<string>();
  const [cursor,setCursor]=useState<string>();
  const [selected,select]=useState(initial);
  const origin=useRef<HTMLButtonElement|null>(null);
  const details=useRef<HTMLDivElement>(null);
  const finger=useRef<{id:number;x:number;y:number}|undefined>(undefined);
  const touchTrack=useRef<HTMLDivElement|null>(null);
  const full={start:Math.round(data.start),end:Math.round(data.end)};
  const [view,setView]=useState(full);
  const span=view.end-view.start;
  const clock=useMemo(()=>new Intl.DateTimeFormat("en-GB",{
    timeZone:data.tz,day:"numeric",month:"short",hour:"2-digit",minute:"2-digit",second:"2-digit",
  }),[data.tz]);
  const stamp=(n:number)=>clock.format(n*1000);
  const duration=(r:Row)=>r.source&&r.end===r.start?"Point":r.end-r.start<60?(r.end-r.start).toFixed(2)+" s":
    Math.floor((r.end-r.start)/60)+"m "+Math.floor((r.end-r.start)%60)+"s";
  const label=(r:Row)=>r.name+" · "+r.task+" · "+stamp(r.start)+" – "+stamp(r.end)+" · "+duration(r)+
    " · "+(r.source||"API")+" · "+(r.result||"Unknown")+
    (titles&&isImportEvent(r)?" · Import title · "+eventTitle(titles,r):"");
  const visible=useMemo(()=>runs.filter(r=>r.source!=="Plan"&&intersects(r,view)),[runs,view]);
  const picked=selected&&visible.find(r=>runKey(r)===selected);
  const readout=preview&&visible.find(r=>runKey(r)===preview);
  const lanes=useMemo(()=>{
    const groups=new Map<string,Row[]>();
    const first=visible.find(r=>r.id===initial&&initial!=null);
    const priority=first&&laneKey(first);
    for(const r of visible){
      const key=laneKey(r);
      if(!groups.has(key))groups.set(key,[]);
      groups.get(key)!.push(r);
    }
    for(const list of groups.values())list.sort((a,b)=>a.start-b.start);
    return Array.from(groups.entries()).sort(([ka,a],[kb,b])=>
      Number(kb===priority)-Number(ka===priority)||
      Number(b[0].task==="RssSync")-Number(a[0].task==="RssSync")||
      a[0].task.localeCompare(b[0].task)||a[0].name.localeCompare(b[0].name));
  },[visible,initial]);
  const overlap=useMemo(()=>overlaps(visible,view),[visible,view]);
  const gaps:Row[]=(data.gapWindows??[]).filter((r:Row)=>intersects(r,view));
  // Keep the simulated windows visible when narrowing the task rows to RSS.
  const planned:Row[]=(data.runs??runs).filter((r:Row)=>r.source==="Plan"&&intersects(r,view));
  const forecast:Row[]=data.forecasts??[];
  const now=data.now??data.end;
  const current=now>=view.start&&now<=view.end;
  // The range and its data come from two requests. Allow the second to
  // cross a second boundary without marking older dates as current.
  const latest=view.end===full.end&&now>=view.end&&now-view.end<=1;
  const marker=current||latest;
  const related=picked&&observed(picked)?visible.filter(r=>r!==picked&&observed(r)&&
    (r.start===picked.start||(r.start<picked.end&&r.end>picked.start))).slice(0,4):[];
  function resize(value:Window){
    setView(value);setPreview(undefined);
    if(picked&&!intersects(picked,value))select(undefined);
  }
  function zoom(factor:number){
    const size=Math.max(1,Math.min(Math.round(span*factor),full.end-full.start));
    const middle=picked?(picked.start+picked.end)/2:(view.start+view.end)/2;
    const start=Math.max(full.start,Math.min(full.end-size,Math.floor(middle-size/2)));
    resize({start,end:start+size});
  }
  function open(r:Row,trigger:HTMLButtonElement){
    origin.current=trigger;
    select(runKey(r));
    setPreview(undefined);
    requestAnimationFrame(()=>details.current?.focus());
  }
  function chooseAt(list:Row[],track:HTMLDivElement,x:number){
    const i=nearest(list,view,track,x);
    open(list[i],track.querySelectorAll<HTMLButtonElement>(".run-bar")[i]);
  }
  function close(){
    const bar=details.current?.parentElement?.querySelector<HTMLButtonElement>(".run-bar[aria-pressed=true]");
    select(undefined);
    (origin.current?.isConnected?origin.current:bar)?.focus();
  }
  const fullScale=span===full.end-full.start;
  return <section className="panel timeline" aria-label="Task timeline chart">
    <div className="chart-tools">
      <button type="button" onClick={()=>zoom(.5)} disabled={span<=1}><ZoomIn aria-hidden/> Zoom in</button>
      <button type="button" onClick={()=>zoom(2)} disabled={fullScale}><ZoomOut aria-hidden/> Zoom out</button>
      <button type="button" onClick={()=>resize(full)} disabled={fullScale}><RotateCcw aria-hidden/> Reset zoom</button>
      <small>{data.tz} · {Math.round(100*(full.end-full.start)/span)/100}×</small>
    </div>
    <details className="chart-range">
      <summary>Select time</summary>
      <div>
        <label>Start · {stamp(view.start)}
          <input aria-label="Selection start" type="range" min={full.start} max={full.end-1}
            value={view.start} aria-valuetext={stamp(view.start)}
            onChange={e=>resize({...view,start:Math.min(view.end-1,+e.target.value)})}/>
        </label>
        <label>End · {stamp(view.end)}
          <input aria-label="Selection end" type="range" min={full.start+1} max={full.end}
            value={view.end} aria-valuetext={stamp(view.end)}
            onChange={e=>resize({...view,end:Math.max(view.start+1,+e.target.value)})}/>
        </label>
        {onWindow&&<button type="button" onClick={()=>onWindow(view.start,view.end)}>Lock selection</button>}
      </div>
    </details>
    <div className="time-row chart-axis">
      <small>{marker?"Now · "+stamp(now):"Now outside selection"}</small>
      <div className="split"><small>{stamp(view.start)}</small><small>{stamp(view.end)}</small></div>
    </div>
    <React.Fragment key={view.start+"-"+view.end}>
      <Band name="Planned windows" kind="plan" rows={planned} window={view} stamp={stamp}/>
      <Band name="Observed overlaps" kind="overlap" rows={overlap} window={view} stamp={stamp}/>
      <Band name="Collection gaps" kind="gap" rows={gaps} window={view} stamp={stamp}/>
    </React.Fragment>
    <div className="readout" role="status">
      {readout?label(readout):picked?label(picked):"Tap a row for the nearest run. Use ← → to browse runs and Enter to open details."}
    </div>
    {!lanes.length&&<p>No matching runs in this window.</p>}
    {lanes.map(([key,list])=>{
      const index=picked?list.indexOf(picked):-1;
      const active=cursor?list.findIndex(r=>runKey(r)===cursor):-1;
      const stop=active>=0?active:Math.max(index,0);
      return <div key={key} className="lane">
        <small>{list[0].name} · {list[0].task}</small>
        <div className="track"
          onPointerDown={e=>{
            touchTrack.current=null;
            finger.current=undefined;
            if(e.pointerType==="mouse"||!e.isPrimary)return;
            // Use the physical contact, before a browser adjusts its synthetic
            // click toward a tiny neighboring button. Scroll cancels the tap.
            finger.current={id:e.pointerId,x:e.clientX,y:e.clientY};
          }}
          onPointerCancel={()=>{finger.current=undefined}}
          onPointerUp={e=>{
            const tap=finger.current;
            if(!tap||tap.id!==e.pointerId)return;
            finger.current=undefined;
            touchTrack.current=e.currentTarget;
            if(Math.hypot(e.clientX-tap.x,e.clientY-tap.y)<10)
              chooseAt(list,e.currentTarget,tap.x);
          }}
          onClick={e=>{
            if(touchTrack.current!==e.currentTarget)chooseAt(list,e.currentTarget,e.clientX);
          }}>
          {marker&&<span className="now-marker" aria-hidden style={{left:Math.min(100,100*(now-view.start)/span)+"%"}}/>}
          {list.map((r,i)=>{
            const pos=position(r,view);
            return <button key={runKey(r)} type="button" className="run-bar" aria-label={label(r)}
              tabIndex={i===stop?0:-1} aria-pressed={picked===r} data-source={r.source}
              onMouseEnter={()=>setPreview(runKey(r))} onMouseLeave={()=>setPreview(undefined)}
              onFocus={()=>{setPreview(runKey(r));setCursor(runKey(r))}} onBlur={()=>setPreview(undefined)}
              onClick={e=>{
                // Pointer clicks bubble to the row for time-based selection,
                // even where minimum-width marks visually overlap.
                if(e.detail===0){e.stopPropagation();open(r,e.currentTarget)}
              }}
              onKeyDown={e=>{
                if(e.key==="ArrowLeft"||e.key==="ArrowRight"){
                  e.preventDefault();
                  const j=Math.max(0,Math.min(list.length-1,i+(e.key==="ArrowLeft"?-1:1)));
                  const buttons=e.currentTarget.parentElement!.querySelectorAll<HTMLButtonElement>(".run-bar");
                  buttons[j].focus();
                }
              }}
              style={{...pos,backgroundColor:r.service>0?colors[(r.service-1)%colors.length]:"#efbd71"}}>
              <span className="run-tip" style={r.start-view.start>span/2?{right:0}:{left:0}}>
                {stamp(r.start).slice(-8)} · {duration(r)}
              </span>
            </button>;
          })}
        </div>
        {picked&&index>=0&&<div className="selected-run chart-detail" ref={details} tabIndex={-1}
          onKeyDown={e=>{if(e.key==="Escape")close()}}>
          <div role="status"><strong>{label(picked)}</strong>
            <div>Trigger · {picked.trigger||"Unknown"}</div>
          </div>
          {list.length>1&&<div className="chart-tools">
            <button type="button" disabled={!index} onClick={()=>select(runKey(list[index-1]))}>
              <ChevronLeft aria-hidden/> Previous run</button>
            <label>Run in row
              <select value={index} onChange={e=>select(runKey(list[+e.target.value]))}>
                {list.slice(Math.max(0,index-4),index+5).map((r,i)=>{
                  const j=Math.max(0,index-4)+i;
                  return <option key={j} value={j}>{j+1}/{list.length} · {stamp(r.start)} · {duration(r)}</option>;
                })}
              </select>
            </label>
            <button type="button" disabled={index===list.length-1} onClick={()=>select(runKey(list[index+1]))}>
              Next run <ChevronRight aria-hidden/></button>
          </div>}
          {observed(picked)&&<div>
            <strong>Related activity · same time in this view</strong>
            {related.length?related.slice(0,3).map(r=><div key={runKey(r)}>
              {r.task} on {r.name} · {stamp(r.start)} – {stamp(r.end)} · {r.source||"API"}
            </div>):
              <div>No concurrent recorded activity found.</div>}
            {related.length>3&&<small>Showing the first three matches.</small>}
          </div>}
          {!picked.source&&<Investigate item={picked} hours={data.hours}/>}
          {navigate&&picked.id!==initial&&/^(run|play|gap|job)-\d+$/.test(picked.id)&&
            <button type="button" onClick={()=>navigate({kind:"Timeline",id:picked.id,start:picked.start,end:picked.end})}>
              Open run</button>}
          <button type="button" onClick={close}>Close details</button>
        </div>}
      </div>;
    })}
    <small>{lanes.length} rows · {visible.length} runs · {data.gaps} recorded gaps in the full period</small>
    <p className="timeline-note">Points mark events. A minimum bar width keeps short events visible.
      Overlap alone cannot prove cause or disk activity.</p>
    {forecast.length>0&&<div className="forecast-block">
      <div className="time-row chart-axis"><small>Forecasts · Next 24 h</small>
        <div className="split"><small>Now · {stamp(now)}</small><small>{stamp(now+86400)}</small></div>
      </div>
      <Band name="Forecasts" kind="forecast" rows={forecast} window={{start:now,end:now+86400}} stamp={stamp}/>
    </div>}
  </section>;
}
