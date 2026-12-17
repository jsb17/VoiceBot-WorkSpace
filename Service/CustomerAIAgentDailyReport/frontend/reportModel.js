export function buildAgentTabs(report){
 const normalize=value=>String(value||'').replace(/[^\p{L}\p{N}]/gu,'').toLocaleLowerCase();
 const updates=report.updates||[],profiles=report.agent_catalog||[];
 const tabs=[],lookup=new Map();
 for(const profile of profiles){
  const key=normalize(profile.name);if(!key||lookup.has(key))continue;
  const tab={name:profile.name,facts:[],profile};tabs.push(tab);
  for(const alias of [profile.name,...(profile.aliases||[])]){const name=normalize(alias);if(name&&!lookup.has(name))lookup.set(name,tab)}
 }
 for(const fact of updates){
  const key=normalize(fact.company);let tab=lookup.get(key);
  if(!tab){tab={name:fact.company||'명칭 확인 중',facts:[]};lookup.set(key,tab);tabs.push(tab)}
  tab.facts.push(fact);
 }
 return [{name:'전체',facts:updates},...tabs.filter(tab=>tab.facts.length||tab.profile?.status==='국내 이용 가능'&&tab.profile?.call_confirmed).sort((a,b)=>a.name.localeCompare(b.name,'ko'))];
}

export function calendarCells(month){
 if(!/^\d{4}-\d{2}$/.test(month))return [];
 const [year,m]=month.split('-').map(Number),offset=new Date(Date.UTC(year,m-1,1)).getUTCDay(),days=new Date(Date.UTC(year,m,0)).getUTCDate();
 const count=Math.ceil((offset+days)/7)*7;
 return Array.from({length:count},(_,i)=>i<offset||i>=offset+days?null:month+'-'+String(i-offset+1).padStart(2,'0'));
}
