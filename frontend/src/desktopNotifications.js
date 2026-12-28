export function desktopStatus(env=window){
 if(!env.isSecureContext)return {available:false,message:'현재 HTTP 주소에서는 윈도우 알림을 사용할 수 없습니다. 직원·관리자 모두에게 제공하려면 신뢰할 수 있는 HTTPS 주소가 필요합니다.'};
 if(!env.Notification)return {available:false,message:'이 브라우저는 시스템 알림을 지원하지 않습니다.'};
 return {available:true,permission:env.Notification.permission,message:env.Notification.permission==='denied'?'브라우저 사이트 설정에서 알림 차단을 해제해 주세요.':''};
}
export async function enableDesktopNotifications(env=window){
 const state=desktopStatus(env);if(!state.available)throw Error(state.message);
 const permission=await env.Notification.requestPermission();
 if(permission!=='granted')throw Error('알림 권한이 허용되지 않았습니다. 브라우저 사이트 설정을 확인해 주세요.');
 return true;
}
export function showDesktopReport(report,env=window){
 if(!desktopStatus(env).available||env.Notification.permission!=='granted')return false;
 try{
  const notice=new env.Notification('데일리 리포트 · 새 리포트 도착',{body:report.date+' · '+(report.title||'고객 AI Agent'),icon:'/assets/report-notification.svg',tag:'voicebot-report-'+report.date+'-'+report.revision});
  notice.onclick=()=>{env.focus();env.location.assign('/customer-ai-report/report?date='+encodeURIComponent(report.date));notice.close()};
  return true;
 }catch{return false}
}
