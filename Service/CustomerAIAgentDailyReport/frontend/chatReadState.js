export const REMINDER_INTERVAL_MS=60_000;
export const readKey=(day,revision,thread)=>`report-chat-read:${day}:${revision}:${thread}`;
export function completedIds(view,threadId){return view?.thread?.mine&&view.thread.id===threadId?(view.messages||[]).filter(m=>m.status==='complete').map(m=>m.id):[]}
export function unreadIds(completed,seen){const read=new Set(Array.isArray(seen)?seen:[]);return completed.filter(id=>!read.has(id))}
export function parseSeen(raw){try{const v=JSON.parse(raw||'[]');return Array.isArray(v)?v.filter(id=>typeof id==='string'):[]}catch{return []}}
