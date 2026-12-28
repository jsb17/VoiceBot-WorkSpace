const DAY=86400000;
export const METRICS={subscribers:'누적 가입자 수',installations:'앱 설치자·설치 수',downloads:'다운로드 수',dau:'일간 활성 이용자 (DAU)',wau:'주간 활성 이용자 (WAU)',mau:'월간 활성 이용자 (MAU)'};
export const dayNumber=value=>/^\d{4}-\d{2}-\d{2}$/.test(String(value))?Date.parse(value+'T00:00:00Z')/DAY:NaN;
export const safeSource=value=>/^https?:\/\//i.test(String(value||''))?value:undefined;
export function cleanPoints(values,end){
 const seen=new Set();return (Array.isArray(values)?values:[]).filter(p=>{
  if(!p.agent||!Object.hasOwn(METRICS,p.metric)||!Number.isSafeInteger(p.value)||p.value<0||!Number.isFinite(dayNumber(p.observed_on))||p.observed_on>end||!safeSource(p.source?.url))return false;
  const key=JSON.stringify([p.agent,p.metric,p.scope,p.platform||'범위 미공개',p.unit||'명',p.period_start,p.observed_on,p.value,p.qualifier,p.source.url]);if(seen.has(key))return false;seen.add(key);return true;
 }).sort((a,b)=>a.observed_on.localeCompare(b.observed_on)||a.agent.localeCompare(b.agent,'ko'));
}
const identity=p=>JSON.stringify([p.agent,p.metric,p.scope,p.platform||'범위 미공개',p.unit||'명',p.period_start||null,p.observed_on]);
export function conflictingKeys(points){const map=new Map();for(const p of points){const k=identity(p);if(!map.has(k))map.set(k,new Set());map.get(k).add(p.value)}return new Set([...map].filter(([,s])=>s.size>1).map(([k])=>k))}
export function chartPoints(points){const conflicts=conflictingKeys(points),seen=new Set();return points.filter(p=>{const key=identity(p);if(conflicts.has(key)||seen.has(key))return false;seen.add(key);return true})}
export function latestSubscribers(points){const map=new Map();for(const p of chartPoints(points).filter(p=>p.metric==='subscribers')){if(!map.has(p.agent)||map.get(p.agent).observed_on<p.observed_on)map.set(p.agent,p)}return [...map.values()].sort((a,b)=>b.value-a.value||a.agent.localeCompare(b.agent,'ko'))}
export function dailySegments(points){
 const byAgent=new Map();for(const p of chartPoints(points).filter(p=>p.metric==='dau'&&p.date_basis==='observation')){if(!byAgent.has(p.agent))byAgent.set(p.agent,[]);byAgent.get(p.agent).push(p)}
 return [...byAgent].map(([agent,rows])=>{rows.sort((a,b)=>a.observed_on.localeCompare(b.observed_on));let previous=null,segments=[];for(const row of rows){if(!previous||dayNumber(row.observed_on)-dayNumber(previous.observed_on)!==1)segments.push([]);segments.at(-1).push(row);previous=row}return {agent,rows,segments}});
}
export function latestMetric(points,metric){
 const map=new Map();for(const p of chartPoints(points).filter(p=>p.metric===metric)){const key=JSON.stringify([p.agent,p.platform||'범위 미공개',p.unit||'명']);if(!map.has(key)||map.get(key).observed_on<p.observed_on)map.set(key,p)}return [...map.values()].sort((a,b)=>b.value-a.value||a.agent.localeCompare(b.agent,'ko'));
}
export function trendSeries(points,metric){
 const groups=new Map();for(const p of chartPoints(points).filter(p=>p.metric===metric)){const window=p.period_start?dayNumber(p.observed_on)-dayNumber(p.period_start)+1:null;const key=JSON.stringify([p.agent,p.platform||'범위 미공개',p.unit||'명',p.date_basis,window]);if(!groups.has(key))groups.set(key,{label:p.agent+' · '+(p.platform||'범위 미공개')+(p.date_basis==='publication'?' · 보도일 기준':'')+(window?' · '+window+'일 집계':''),unit:p.unit||'명',rows:[]});groups.get(key).rows.push(p)}return [...groups.values()].map(s=>({...s,rows:s.rows.sort((a,b)=>a.observed_on.localeCompare(b.observed_on))}));
}
export const valueLabel=p=>(p.qualifier==='approx'?'약 ':'')+Number(p.value).toLocaleString('ko-KR')+(p.unit||'명')+(p.qualifier==='lower_bound'?' 이상':'');
