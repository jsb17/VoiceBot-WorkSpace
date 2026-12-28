import {useEffect,useRef,useState} from 'react';
import {showDesktopReport} from './desktopNotifications.js';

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

export function useReportFeed(){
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
 return {latest,reads,arrival:unreadReport(latest,reads)};
}

export function useReportArrival(){return useReportFeed().arrival}

const PREFERENCE_KEY='voicebot-report-notifications',PREFERENCE_EVENT='voicebot-report-notifications-change';
let preferenceMemory=false;
export function readToastPreference(){
 try{return localStorage.getItem(PREFERENCE_KEY)===null?preferenceMemory:JSON.parse(localStorage.getItem(PREFERENCE_KEY))===true}catch{return preferenceMemory}
}
export function setToastPreference(enabled){
 preferenceMemory=enabled===true;
 try{localStorage.setItem(PREFERENCE_KEY,JSON.stringify(preferenceMemory))}catch{}
 window.dispatchEvent(new Event(PREFERENCE_EVENT));
}
export function useToastPreference(){
 const [enabled,setEnabled]=useState(readToastPreference);
 useEffect(()=>{const update=()=>setEnabled(readToastPreference());window.addEventListener(PREFERENCE_EVENT,update);window.addEventListener('storage',update);return()=>{window.removeEventListener(PREFERENCE_EVENT,update);window.removeEventListener('storage',update)}},[]);
 return [enabled,setToastPreference];
}

export function shouldShowReportToast(latest,reads,notified,changed=false){
 return !!(latest?.ready&&latest.date&&latest.revision&&notified[latest.date]!==latest.revision&&(changed||reads[latest.date]!==latest.revision));
}
const toastedMemory={};
function toastedVersions(){
 try{const value=JSON.parse(localStorage.getItem('voicebot-report-toasted'));return {...toastedMemory,...(value&&typeof value==='object'&&!Array.isArray(value)?value:{})}}catch{return {...toastedMemory}}
}
export function useReportToast(latest,reads){
 const [enabled]=useToastPreference(),[toast,setToast]=useState(null),[visible,setVisible]=useState(()=>document.visibilityState==='visible');
 const previous=useRef(null),pendingChange=useRef(null);
 useEffect(()=>{const wake=()=>setVisible(document.visibilityState==='visible');document.addEventListener('visibilitychange',wake);return()=>document.removeEventListener('visibilitychange',wake)},[]);
 useEffect(()=>{
  if(!latest)return;
  const token=latest.date+':'+latest.revision;
  if(previous.current!==null&&previous.current!==token)pendingChange.current=token;
  previous.current=token;
  if(!enabled){setToast(null);return}
  if(!shouldShowReportToast(latest,reads,toastedVersions(),pendingChange.current===token))return;
  const nativeShown=showDesktopReport(latest);
  if(!nativeShown&&(!visible||document.querySelector('dialog[open]')))return;
  const notified={...toastedVersions(),[latest.date]:latest.revision};toastedMemory[latest.date]=latest.revision;
  try{localStorage.setItem('voicebot-report-toasted',JSON.stringify(notified))}catch{}
  pendingChange.current=null;if(!nativeShown)setToast(latest);
 },[latest,reads,enabled,visible]);
 useEffect(()=>{if(!toast)return;const timer=setTimeout(()=>setToast(null),12000);return()=>clearTimeout(timer)},[toast]);
 return {toast,dismiss:()=>setToast(null)};
}
