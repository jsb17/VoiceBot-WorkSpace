import React,{Suspense,lazy,useEffect,useState} from 'react';
import './styles.css';
import './workspace.css';
import ServiceIcon,{ArrivalBell} from './ServiceIcon.jsx';
import {useReportFeed,useReportToast} from './reportNotifications.js';
import ReportToast from './ReportToast.jsx';
import '../../Service/CustomerAIAgentDailyReport/frontend/report.css';
import '../../Service/STTPrivacyGuard/frontend/privacy.css';
import '../../Service/VoiceBotDailyMonitoring/frontend/quality.css';

const COMPONENTS={
 'quality-monitor':lazy(()=>import('../../Service/VoiceBotDailyMonitoring/frontend/QualityMonitor.jsx')),
 'stt-privacy':lazy(()=>import('../../Service/STTPrivacyGuard/frontend/PrivacyGuard.jsx')),
 'setting-value':lazy(()=>import('../../Service/SettingValue/frontend/Settings.jsx')),
 'customer-ai-report':lazy(()=>import('../../Service/CustomerAIAgentDailyReport/frontend/DailyReport.jsx'))
};
const PLANNED_SERVICES=['GSCS 타임아웃 모니터링'];
const WORKSPACE_VERSION=__WORKSPACE_VERSION__;
export default function App(){
 const [path,setPath]=useState(location.pathname+location.search),[expanded,setExpanded]=useState({[location.pathname.split('/')[1]]:true});
 const [navigationKey,setNavigationKey]=useState(0);
 const {latest,reads,arrival}=useReportFeed();
 const {toast,dismiss}=useReportToast(latest,reads);
 const serviceHref=item=>item.id==='customer-ai-report'&&arrival?'/customer-ai-report/report?date='+arrival.date:'/'+item.id+'/'+item.menus[0].path;
 const [services,setServices]=useState([]),[error,setError]=useState('');
 useEffect(()=>{const pop=()=>{setPath(location.pathname+location.search);setNavigationKey(n=>n+1)};window.addEventListener('popstate',pop);fetch('/api/services').then(r=>{if(!r.ok)throw Error();return r.json()}).then(setServices).catch(()=>setError('서비스 목록을 불러오지 못했습니다. 새로고침해 주세요.'));return()=>window.removeEventListener('popstate',pop)},[]);
 const route=new URL(path,location.origin);
 const activeId=route.pathname.split('/')[1],service=services.find(s=>s.id===activeId),screen=route.pathname.split('/')[2]||service?.menus[0]?.path;
 const Page=COMPONENTS[activeId],screenName=service?.menus.find(m=>m.path===screen)?.name;
 const navigate=url=>{history.pushState(null,'',url);setPath(url);setNavigationKey(n=>n+1);window.scrollTo(0,0)};
 const link=(event,url)=>{if(event.button===0&&!event.ctrlKey&&!event.metaKey&&!event.shiftKey&&!event.altKey){event.preventDefault();navigate(url)}};
 useEffect(()=>{document.title=(service?(screenName||service.name)+' | ':'')+'보이스봇 통합 워크스페이스';if(activeId)setExpanded(v=>({...v,[activeId]:true}))},[path,service?.id,screenName]);
 return <div className={service?.theme||'theme-home'}>
  <aside className="workspace-sidebar"><a className="brand" href="/" onClick={e=>link(e,'/')}><img className="logo workspace-robot" src="/assets/robot.svg?v=1" alt="" aria-hidden="true"/><div><b>보이스봇</b><small>통합 워크스페이스</small></div></a>
   <nav className="workspace-nav" aria-label="서비스 메뉴">{services.map(item=><div key={item.id}>
    <div data-service={item.id} className={'service-row '+(activeId===item.id?'selected':'')+(item.id==='customer-ai-report'&&arrival?' has-report-alert':'')}><a href={serviceHref(item)} onClick={e=>link(e,serviceHref(item))}><span className="service-label">{item.name}</span>{item.id==='customer-ai-report'&&arrival&&<span className="sidebar-report-arrival" role="img" aria-label="새 리포트 도착"><ArrivalBell/></span>}</a><button aria-label={item.name+' 하위 메뉴'} aria-expanded={!!expanded[item.id]} aria-controls={'submenu-'+item.id} onClick={()=>setExpanded(v=>({...v,[item.id]:!v[item.id]}))}><span aria-hidden="true">{expanded[item.id]?'⌃':'⌄'}</span></button></div>
    {expanded[item.id]&&<div id={'submenu-'+item.id} className="submenu">{item.menus.map(menu=><a key={menu.path} href={'/'+item.id+'/'+menu.path} aria-current={activeId===item.id&&screen===menu.path?'page':undefined} onClick={e=>link(e,'/'+item.id+'/'+menu.path)}>{menu.name}</a>)}</div>}
   </div>)}{PLANNED_SERVICES.map(name=><div className="planned-service-row" key={name} aria-disabled="true"><span className="planned-service-name">{name}</span><span className="planned-service-tag">개발 예정</span></div>)}</nav>
  </aside>
  <div className="workspace"><header className="topbar"><div className="crumb"><strong>{service?service.name+' / '+(screenName||''):'워크스페이스'}</strong></div>{!activeId&&<span className="workspace-version" aria-label={'워크스페이스 버전 '+WORKSPACE_VERSION}>v{WORKSPACE_VERSION}</span>}</header>
   {activeId&&Page?<Suspense fallback={<main><p role="status">서비스를 불러오는 중입니다.</p></main>}><Page navigate={navigate} key={activeId} screen={screen||'report'} requestedDate={route.searchParams.get('date')} navigationKey={navigationKey}/></Suspense>:<main className="home-main"><div className="page-head"><div><span className="eyebrow">VOICEBOT WORKSPACE</span><h1>보이스봇 통합 워크스페이스</h1><p className="intro">운영에 필요한 서비스를 한곳에서 이용하세요.</p></div></div><section className="home-services" aria-label="사용 가능한 서비스">{services.map(item=><a className={'service-card '+(item.id==='customer-ai-report'&&arrival?'has-report-alert':'')} href={serviceHref(item)} key={item.id} onClick={e=>link(e,serviceHref(item))} style={{'--service-accent':item.accent}}>{item.id==='customer-ai-report'&&arrival&&<span className="report-arrival-badge" role="status"><ArrivalBell/>새 리포트</span>}<span className="service-icon service-art-holder"><ServiceIcon id={item.id} className="service-art"/></span><h2>{item.name}</h2><p>{item.description}</p><span className="service-open">{item.id==='customer-ai-report'&&arrival?'새 리포트 보기':'서비스 열기'}</span></a>)}</section>{error&&<p role="alert" className="edit-error">{error}</p>}</main>}
  </div>
  <ReportToast report={toast} close={dismiss} navigate={navigate}/>
 </div>;
}
