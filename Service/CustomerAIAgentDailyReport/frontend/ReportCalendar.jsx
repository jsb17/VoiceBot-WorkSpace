import React,{useEffect,useRef,useState} from 'react';
import {calendarCells} from './reportModel.js';

export default function ReportCalendar({dates,value,onChange}){
 const available=new Set(dates),months=[...new Set(dates.map(day=>day.slice(0,7)))].sort();
 const [open,setOpen]=useState(false),[month,setMonth]=useState(value?.slice(0,7)||months[months.length-1]||'');
 const wrapper=useRef(null),trigger=useRef(null);
 useEffect(()=>{if(!open)return;const dismiss=e=>{if(!wrapper.current?.contains(e.target))setOpen(false)};document.addEventListener('pointerdown',dismiss);return()=>document.removeEventListener('pointerdown',dismiss)},[open]);
 const current=months.includes(month)?month:months[months.length-1]||'',index=months.indexOf(current);
 const label=current?current.slice(0,4)+'년 '+Number(current.slice(5))+'월':'';
 const toggle=()=>{if(!open)setMonth(available.has(value)?value.slice(0,7):months[months.length-1]||'');setOpen(v=>!v)};
 return <div className="report-calendar-control" ref={wrapper} onKeyDown={e=>{if(e.key==='Escape'){setOpen(false);trigger.current?.focus()}}}>
  <span className="report-calendar-label" id="report-calendar-label">보관된 리포트</span>
  <button className="report-calendar-trigger" type="button" ref={trigger} aria-labelledby="report-calendar-label report-calendar-value" aria-haspopup="dialog" aria-expanded={open} aria-controls="report-calendar-popup" disabled={!dates.length} onClick={toggle}><span id="report-calendar-value">{available.has(value)?value.replaceAll('-','.'):dates.length?'날짜 선택':'보관된 리포트 없음'}</span><svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="5" width="18" height="16" rx="3"/><path d="M3 11h18M8 3v5M16 3v5"/></svg></button>
  {open&&<div className="report-calendar-popup" id="report-calendar-popup" role="dialog" aria-label="보관된 리포트 달력" data-reload-block="true"><div className="report-calendar-heading"><button type="button" aria-label="이전 보관 월" disabled={index<=0} onClick={()=>setMonth(months[index-1])}><svg viewBox="0 0 20 20" aria-hidden="true"><path d="m12 5-5 5 5 5"/></svg></button><label><span className="screen-reader">보관 월</span><select value={current} onChange={e=>setMonth(e.target.value)}>{months.map(m=><option value={m} key={m}>{m.slice(0,4)}년 {Number(m.slice(5))}월</option>)}</select></label><button type="button" aria-label="다음 보관 월" disabled={index>=months.length-1} onClick={()=>setMonth(months[index+1])}><svg viewBox="0 0 20 20" aria-hidden="true"><path d="m8 5 5 5-5 5"/></svg></button></div><div className="report-calendar-week" aria-hidden="true">{['일','월','화','수','목','금','토'].map(d=><span key={d}>{d}</span>)}</div><div className="report-calendar-days" role="group" aria-label={label}>{calendarCells(current).map((day,i)=>day?<button type="button" key={day} disabled={!available.has(day)} aria-label={day.replaceAll('-','.')+(available.has(day)?' 리포트 보기':' 리포트 없음')} aria-pressed={day===value} className={day===value?'selected':''} onClick={()=>{if(available.has(day)){onChange(day);setOpen(false);trigger.current?.focus()}}}>{Number(day.slice(8))}</button>:<span key={'empty-'+i}/>)}</div><p>리포트가 저장된 날짜만 선택할 수 있습니다.</p></div>}
 </div>;
}
