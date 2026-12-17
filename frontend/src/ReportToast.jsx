import React from 'react';
import ServiceIcon from './ServiceIcon.jsx';

export default function ReportToast({report,close,navigate}){
 if(!report)return null;
 return <div role="complementary" className="workspace-report-toast" aria-label="새 리포트 알림">
  <span className="workspace-toast-icon" aria-hidden="true"><ServiceIcon id="customer-ai-report"/></span>
  <div className="workspace-toast-content"><div role="status" aria-live="polite"><strong>새 리포트가 도착했어요</strong><p>{report.date.replaceAll('-','.')} · {report.title||'고객 AI Agent 리포트'}</p></div><button type="button" className="workspace-toast-open" onClick={()=>{close();navigate('/customer-ai-report/report?date='+encodeURIComponent(report.date))}}>리포트 보기 <span aria-hidden="true">→</span></button></div>
  <button type="button" className="workspace-toast-close" aria-label="리포트 알림 닫기" onClick={close}>×</button>
 </div>;
}
