import {useEffect,useState} from 'react';

const READ_KEY='voicebot-report-read',READ_EVENT='voicebot-report-read';
const memory={};
export function readReportVersions(){
 try{const stored=JSON.parse(localStorage.getItem(READ_KEY));return {...memory,...(stored&&typeof stored==='object'&&!Array.isArray(stored)?stored:{})}}catch{return {...memory}}
}
export function markReportRead(day,revision){
 if(!day||!revision)return;
 const reads={...readReportVersions(),[day]:revision};memory[day]=revision;
 try{localStorage.setItem(READ_KEY,JSON.stringify(reads))}catch{}
 window.dispatchEvent(new Event(READ_EVENT));
}
export function unreadReport(latest,reads){return latest?.ready&&latest.revision&&reads[latest.date]!==latest.revision?latest:null}

export function useReportArrival(){
 const [latest,setLatest]=useState(null),[reads,setReads]=useState(readReportVersions);
 useEffect(()=>{
  let alive=true,timer,busy=false,controller;
  const updateReads=()=>setReads(readReportVersions());
  async function poll(){
   if(busy)return;busy=true;controller=new AbortController();const timeout=setTimeout(()=>controller.abort(),7000);
   try{const response=await fetch('/customer-ai-report/api/notifications',{cache:'no-store',signal:controller.signal});if(response.ok){const data=await response.json();if(alive){setLatest(data.latest||null);updateReads()}}}catch{}
   finally{clearTimeout(timeout);busy=false;if(alive)timer=setTimeout(poll,3000)}
  }
  const wake=()=>{if(document.visibilityState==='visible'){clearTimeout(timer);poll();updateReads()}};
  window.addEventListener(READ_EVENT,updateReads);window.addEventListener('storage',updateReads);window.addEventListener('focus',wake);document.addEventListener('visibilitychange',wake);poll();
  return()=>{alive=false;clearTimeout(timer);controller?.abort();window.removeEventListener(READ_EVENT,updateReads);window.removeEventListener('storage',updateReads);window.removeEventListener('focus',wake);document.removeEventListener('visibilitychange',wake)};
 },[]);
 return unreadReport(latest,reads);
}
