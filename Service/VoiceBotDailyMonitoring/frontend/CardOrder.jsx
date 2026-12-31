import React,{useRef,useState} from 'react';
import './dashboard-layout.css';
export function reorder(ids,source,target){if(source===target||!ids.includes(source)||!ids.includes(target))return ids;const next=ids.filter(id=>id!==source);next.splice(ids.indexOf(target),0,source);return next}
export default function CardOrder({group,columns=1,items}){
 const key='qm-card-order:'+group,[saved,setSaved]=useState(()=>{try{const v=JSON.parse(localStorage.getItem(key)||'[]');return Array.isArray(v)?v:[]}catch{return []}}),[over,setOver]=useState(''),[notice,setNotice]=useState(''),dragging=useRef(null);
 const ids=[...saved.filter(id=>items.some(i=>i.id===id)),...items.map(i=>i.id).filter(id=>!saved.includes(id))];
 function move(source,target){const next=reorder(ids,source,target);setSaved(next);try{localStorage.setItem(key,JSON.stringify(next))}catch{}setNotice('카드 배치를 변경했습니다.');setOver('')}
 function destination(e){const node=document.elementFromPoint(e.clientX,e.clientY)?.closest('[data-card-id]');return node?.getAttribute('data-card-group')===group?node.getAttribute('data-card-id'):''}
 function begin(e,id){if(e.button!==0)return;e.preventDefault();e.currentTarget.setPointerCapture(e.pointerId);dragging.current={id,x:e.clientX,y:e.clientY,moving:false}}
 function track(e){const d=dragging.current;if(!d)return;if(Math.hypot(e.clientX-d.x,e.clientY-d.y)>6)d.moving=true;if(d.moving)setOver(destination(e))}
 function finish(e){const d=dragging.current;if(!d)return;const target=destination(e);if(d.moving&&target)move(d.id,target);dragging.current=null;setOver('');if(e.currentTarget.hasPointerCapture(e.pointerId))e.currentTarget.releasePointerCapture(e.pointerId)}
 return <div className={'qm-reorder-grid qm-reorder-'+columns}><span className="qm-sr-only" role="status">{notice}</span>{ids.map(id=>{const item=items.find(i=>i.id===id);return <div key={id} data-card-id={id} data-card-group={group} className={'qm-card-slot'+(over===id?' is-drop-target':'')}><button type="button" className="qm-card-handle" aria-label={item.title+' 카드 순서 이동'} title="드래그하여 같은 크기 카드 이동 · 방향키로 이동" onPointerDown={e=>begin(e,id)} onPointerMove={track} onPointerUp={finish} onPointerCancel={()=>{dragging.current=null;setOver('')}} onKeyDown={e=>{if(!['ArrowLeft','ArrowRight','ArrowUp','ArrowDown'].includes(e.key))return;e.preventDefault();const delta=['ArrowLeft','ArrowUp'].includes(e.key)?-1:1,target=ids[ids.indexOf(id)+delta];if(target)move(id,target)}}>⠿</button>{item.content}</div>})}</div>
}
