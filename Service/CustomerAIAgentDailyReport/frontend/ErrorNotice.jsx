import React,{useState} from 'react';

export default function ErrorNotice({children,occurrence=''}){
 const text=String(children||'처리 중 오류가 발생했습니다.').replace(/^(?:\s*⛔\s*)+/u,'').trim();
 const key='report-error-ack:'+occurrence+':'+text;
 const [dismissed,setDismissed]=useState(()=>{try{return sessionStorage.getItem(key)==='1'?key:null}catch{return null}});
 let acknowledged=dismissed===key;
 try{acknowledged=acknowledged||sessionStorage.getItem(key)==='1'}catch{}
 if(acknowledged)return null;
 function acknowledge(){try{sessionStorage.setItem(key,'1')}catch{}setDismissed(key)}
 return <div className="report-notice is-error report-error-notice" role="alert"><span><span aria-label="오류">⛔</span> {text}</span><button type="button" className="report-secondary" onClick={acknowledge} aria-label="오류 메시지 확인">확인</button></div>;
}
