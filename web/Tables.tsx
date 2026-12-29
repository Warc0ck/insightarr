import React, { useState } from "react";
import { ArrowUp, ArrowDown, ArrowUpDown, RotateCcw } from "lucide-react";
import {time,dur,speed,gigabytes} from "./format";

type Row = Record<string, any>;
export type ColumnSort = {column:string; direction:"ascending"|"descending"};

export const countLabel=(n:number,label:string)=>n+" "+label+(n===1?"":"s");
export const textOrder=new Intl.Collator("en",{numeric:true,sensitivity:"base"});
export function useTableOrder() {
  const [active,set]=useState<ColumnSort|null>(null);
  function select(column:string) {
    set(current=>({column,direction:current?.column===column&&current.direction==="ascending"?"descending":"ascending"}));
  }
  return {active,select,reset:()=>set(null)};
}

export function ordered<T>(items:T[], order:ColumnSort|null, fields:(item:T)=>Row):T[] {
  if(!order) return items;
  const sign=order.direction==="ascending"?1:-1;
  return items.map(item=>({item,value:fields(item)[order.column]})).sort(({value:x},{value:y})=>{
    if(x==null||y==null) return Number(x==null)-Number(y==null);
    return sign*(typeof x==="number"&&typeof y==="number"?x-y:textOrder.compare(String(x),String(y)));
  }).map(pair=>pair.item);
}

export function SortControls({columns,sorting}:{
  columns:string[]; sorting:ReturnType<typeof useTableOrder>;
}) {
  return <>
    <label>Sort by<select value={sorting.active?.column??""} onChange={event=>{
      const column=event.target.value;
      if(column)sorting.select(column); else sorting.reset();
    }}>
      <option value="">Default order</option>
      {columns.map(column=><option key={column}>{column}</option>)}
    </select></label>
    <button type="button" disabled={!sorting.active} aria-label="Reverse order"
      aria-description={sorting.active?.direction==="descending"?"Descending":"Ascending"}
      onClick={()=>sorting.active&&sorting.select(sorting.active.column)}>
      {sorting.active?.direction==="descending"?<><ArrowDown aria-hidden="true"/> DESC</>:<><ArrowUp aria-hidden="true"/> ASC</>}
    </button>
  </>;
}

type Compact = {kind:"queue"|"runs"|"decisions"; fold:string[]; toggle?:string};

export function Table({
  heads,
  sorting,
  rowKeys,
  rows,
  detail,
  compact,
  empty = "No observations yet",
}: {
  heads: string[];
  compact?:Compact;
  sorting?: {active:ColumnSort|null; select:(column:string)=>void; skip?:string};
  rowKeys?:string[];
  rows: any[][];
  detail?: { index:number; content:React.ReactNode };
  empty?: string;
}) {
  const [picked,pick]=useState<string>();
  const active=compact?.toggle&&picked?rowKeys?.indexOf(picked):detail?.index;
  return (
    <div className="scroll">
      <table className={compact?"adaptive "+compact.kind:undefined}>
        <thead>
          <tr>
            {heads.map((v, i) => {
              const direction=sorting?.active?.column===v?sorting.active.direction:undefined;
              const Icon=direction==="ascending"?ArrowUp:direction==="descending"?ArrowDown:ArrowUpDown;
              return <th key={i} scope="col" aria-sort={direction}>
                {sorting && sorting.skip!==v?<button type="button" className="column-sort" onClick={()=>sorting.select(v)}
                  title={"Sort "+v+" "+(direction==="ascending"?"descending":"ascending")}>
                  {v}<Icon aria-hidden="true"/>
                </button>:v}
              </th>;
            })}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <React.Fragment key={rowKeys?.[i]??i}>
              <tr className={active === i ? "expanded-item" : undefined}>
                {r.map((v, j) => <td key={j} data-column={heads[j]}
                  className={compact?.fold.includes(heads[j])?"secondary-field":undefined}>
                  {v}
                  {compact?.toggle===heads[j]&&<button type="button" className="row-toggle"
                    aria-expanded={active===i} onClick={()=>pick(active===i?undefined:rowKeys?.[i])}>
                    {active===i?"Hide details":"Show details"}
                  </button>}
                </td>)}
              </tr>
              {detail?.index === i && <tr className="detail-row">
                <td colSpan={heads.length}>{detail.content}</td>
              </tr>}
            </React.Fragment>
          ))}
        </tbody>
      </table>
      {!rows.length && <p className="empty">{empty}</p>}
    </div>
  );
}
type TableCell = string | number | null | undefined | {raw:number|null; text:string};
export const displayValue=(raw:number|null|undefined,text:string)=>({raw:raw??null,text});
export const dateCell=(t:number|null)=>displayValue(t,time(t!,true));
export const durationCell=(seconds:number|null)=>displayValue(seconds,dur(seconds));
export const rateCell=(n:number|null)=>displayValue(n,speed(n));
export const volumeCell=(n:number|null)=>displayValue(n,gigabytes(n));

// Keep formatted text for filtering and the underlying value for comparison.
export function DataTable({heads,rows,name,plain=false,action,detail,rowKeys,cells,compact,phoneCards=false}:{
  heads:string[];rows:TableCell[][];name:string;plain?:boolean;
  phoneCards?:boolean;compact?:Compact;
  action?:{column:string;render:(index:number)=>React.ReactNode}
  cells?:Record<string,(index:number,text:string|number)=>React.ReactNode>;
  detail?:{index:number;content:React.ReactNode};rowKeys?:string[];
}) {
  const [query,setQuery]=useState("");
  const [column,setColumn]=useState("");
  const sorting=useTableOrder();
  const search=query.trim().toLowerCase();
  const index=heads.indexOf(column);
  const items=rows.map((row,rowIndex)=>({
    rowIndex,
    text:row.map(c=>c==null?"—":typeof c==="object"?c.text:c),
    raw:row.map(c=>c==null||c==="—"?null:typeof c==="object"?c.raw:c)
  }));
  if(plain) return <Table heads={heads} rows={items.map(item=>item.text)}/>;
  const filtered=items.filter(item=>!search||item.text.some((v,i)=>
    (index<0||index===i)&&String(v).toLowerCase().includes(search)));
  const sorted=ordered(filtered,sorting.active,item=>Object.fromEntries(heads.map((h,i)=>[h,item.raw[i]])));
  return <section className={phoneCards?"data-table phone-cards":"data-table"} aria-label={name}>
    <div className="data-tools">
      <select aria-label="Filter column" value={column} onChange={e=>setColumn(e.target.value)}>
        <option value="">All columns</option>
        {heads.map(h=><option key={h}>{h}</option>)}
      </select>
      <input type="search" autoComplete="off" aria-label="Filter rows" placeholder="Filter rows" value={query} onChange={e=>setQuery(e.target.value)}/>
      <button type="button" disabled={!column&&!query&&!sorting.active} onClick={()=>{
        setQuery("");setColumn("");sorting.reset();
      }}><RotateCcw/> Reset</button>
      <span role="status">{sorted.length} of {countLabel(items.length,"row")}</span>
    </div>
    {phoneCards&&<div className="alert-order card-order">
      <SortControls columns={heads} sorting={sorting}/>
    </div>}
    <Table heads={heads} compact={compact} rowKeys={rowKeys && sorted.map(item=>rowKeys[item.rowIndex])}
      detail={detail && {...detail,index:sorted.findIndex(item=>item.rowIndex===detail.index)}}
      rows={sorted.map(item=>!action&&!cells?item.text:item.text.map((text,i)=>
      cells?.[heads[i]]?cells[heads[i]](item.rowIndex,text):
      action&&heads[i]===action.column ? <div className="task-action">
        <span>{text}</span>{action.render(item.rowIndex)}
      </div> : text))} sorting={sorting}
      empty={search?"No matching rows":"No observations yet"}/>
  </section>;
}

export function Severity({level}:{level:string}) {
  return level?<span className={"level "+level.toLowerCase()}>{level}</span>:null;
}

export function ChoiceFilter({label,options,value,onChange}:{
  label:string; options:string[]; value:string; onChange:(value:string)=>void
}) {
  // A refresh may remove the current selection from the available rows.
  const values=new Set(options);
  if(value) values.add(value);
  return <label>{label}
    <select value={value} onChange={event=>onChange(event.target.value)}>
      <option value="">All</option>
      {[...values].sort(textOrder.compare).map(v=><option key={v} value={v}>{v}</option>)}
    </select>
  </label>;
}
