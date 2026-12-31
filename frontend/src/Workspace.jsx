import React,{Suspense,lazy,useEffect,useState} from 'react';
import './styles.css';
import './workspace.css';
import ServiceIcon,{ArrivalBell} from './ServiceIcon.jsx';
import {useReportFeed,useReportToast} from './reportNotifications.js';
import ReportToast from './ReportToast.jsx';
import SidebarNavigation from './SidebarNavigation.jsx';
import {normalizeOrder,moveOrder,readNavigationOrder,saveNavigationOrder,NAVIGATION_KEY} from './navigationOrder.js';
import PlannedService from './PlannedService.jsx';
import WorkspaceFeedback from './WorkspaceFeedback.jsx';
import './sidebarTools.css';
import '../../Service/CustomerAIAgentDailyReport/frontend/report.css';
import '../../Service/STTPrivacyGuard/frontend/privacy.css';
import '../../Service/VoiceBotDailyMonitoring/frontend/quality.css';

const COMPONENTS={
 'callbot-manager':lazy(()=>import('../../Service/CallbotManager/frontend/CallbotManager.jsx')),
 'quality-monitor':lazy(()=>import('../../Service/VoiceBotDailyMonitoring/frontend/QualityMonitor.jsx')),
 'stt-privacy':lazy(()=>import('../../Service/STTPrivacyGuard/frontend/PrivacyGuard.jsx')),
 'setting-value':lazy(()=>import('../../Service/SettingValue/frontend/Settings.jsx')),
 'customer-ai-report':lazy(()=>import('../../Service/CustomerAIAgentDailyReport/frontend/DailyReport.jsx'))
};
const PLANNED_SERVICES=[{id:'gscs-timeout',name:'GSCS 타임아웃 모니터링',description:'보이스봇 Agent에서 GSCS 일배치 타임아웃이 발생하였는지 여부를 확인할 수 있는 서비스입니다.',theme:'theme-planned-service',menus:[]}];
const WORKSPACE_VERSION=__WORKSPACE_VERSION__;
export default function App(){
 const [path,setPath]=useState(location.pathname+location.search),[expanded,setExpanded]=useState({[location.pathname.split('/')[1]]:true});
 const [navigationKey,setNavigationKey]=useState(0);
 const [ordering,setOrdering]=useState(()=>readNavigationOrder(localStorage));
 useEffect(()=>{const changed=e=>{if(e.key===NAVIGATION_KEY)setOrdering(readNavigationOrder(localStorage))};window.addEventListener('storage',changed);return()=>window.removeEventListener('storage',changed)},[]);
 const updateOrder=(source,target)=>setOrdering(previous=>{const next={...previous,services:moveOrder(normalizeOrder(previous.services,[...services,...PLANNED_SERVICES].map(x=>x.id)),source,target)};saveNavigationOrder(localStorage,next);return next});
 const updateMenuOrder=(id,source,target)=>setOrdering(previous=>{const available=services.find(x=>x.id===id)?.menus.map(x=>x.path)||[];const next={...previous,menus:{...previous.menus,[id]:moveOrder(normalizeOrder(previous.menus[id],available),source,target)}};saveNavigationOrder(localStorage,next);return next});
 const {latest,reads,arrival}=useReportFeed();
 const {toast,dismiss}=useReportToast(latest,reads);
 const serviceHref=item=>item.id==='customer-ai-report'&&arrival?'/customer-ai-report/report?date='+arrival.date:'/'+item.id+'/'+item.menus[0].path;
 const [services,setServices]=useState([]),[error,setError]=useState('');
 useEffect(()=>{const pop=()=>{setPath(location.pathname+location.search);setNavigationKey(n=>n+1)};window.addEventListener('popstate',pop);fetch('/api/services').then(r=>{if(!r.ok)throw Error();return r.json()}).then(items=>setServices(items.map(item=>item.id==='quality-monitor'?{...item,menus:item.menus.filter(menu=>menu.path!=='settings')}:item.id==='stt-privacy'?{...item,menus:item.menus.filter(menu=>menu.path!=='help')}:item))).catch(()=>setError('서비스 목록을 불러오지 못했습니다. 새로고침해 주세요.'));return()=>window.removeEventListener('popstate',pop)},[]);
 const orderedIds=normalizeOrder(ordering.services,[...services,...PLANNED_SERVICES].map(x=>x.id));
 const navigationItems=orderedIds.map(id=>{const item=[...services,...PLANNED_SERVICES].find(x=>x.id===id);return {...item,planned:PLANNED_SERVICES.some(x=>x.id===id),menus:normalizeOrder(ordering.menus[id],item.menus.map(x=>x.path)).map(path=>item.menus.find(x=>x.path===path))}});
 const orderedServices=navigationItems.filter(item=>!item.planned);
 const route=new URL(path,location.origin);
 const activeId=route.pathname.split('/')[1],planned=PLANNED_SERVICES.find(item=>item.id===activeId),service=services.find(s=>s.id===activeId)||planned,screen=route.pathname.split('/')[2]||service?.menus[0]?.path;
 const Page=planned?PlannedService:COMPONENTS[activeId],screenName=service?.menus.find(m=>m.path===screen)?.name;
 const navigate=url=>{history.pushState(null,'',url);setPath(url);setNavigationKey(n=>n+1);window.scrollTo(0,0)};
 const link=(event,url)=>{if(event.button===0&&!event.ctrlKey&&!event.metaKey&&!event.shiftKey&&!event.altKey){event.preventDefault();navigate(url)}};
 useEffect(()=>{document.title=(service?(screenName||service.name)+' | ':'')+'보이스봇 통합 워크스페이스';if(activeId)setExpanded(v=>({...v,[activeId]:true}))},[path,service?.id,screenName]);
 return <div className={service?.theme||'theme-home'}>
  <aside className="workspace-sidebar"><a className="brand" href="/" onClick={e=>link(e,'/')}><img className="logo workspace-robot" src="/assets/robot.svg?v=1" alt="" aria-hidden="true"/><div><b>보이스봇</b><small>통합 워크스페이스</small></div></a>
   <SidebarNavigation items={navigationItems} reorder={updateOrder} reorderMenu={updateMenuOrder} activeId={activeId} screen={screen} expanded={expanded} setExpanded={setExpanded} serviceHref={serviceHref} link={link} arrival={arrival}/>
   <WorkspaceFeedback services={services}/>
  </aside>
  <div className="workspace"><header className="topbar"><div className="crumb"><strong>{service?(planned?service.name:service.name+' / '+(screenName||'')):'워크스페이스'}</strong></div>{!activeId&&<div className="workspace-header-links"><a href="https://hitele-admin.allganize.ai/agents" target="_blank" rel="noopener noreferrer">보이스봇 ↗</a><a href="https://aicccloud.lguplus.co.kr/portal/callagent/monitoring/all-conversations?preset=yesterday" target="_blank" rel="noopener noreferrer">U+ ↗</a><span className="workspace-version" aria-label={'워크스페이스 버전 '+WORKSPACE_VERSION}>v{WORKSPACE_VERSION}</span></div>}</header>
   {activeId&&Page?<Suspense fallback={<main><p role="status">서비스를 불러오는 중입니다.</p></main>}><Page service={service} navigate={navigate} key={activeId} screen={screen||'report'} requestedDate={route.searchParams.get('date')} navigationKey={navigationKey}/></Suspense>:<main className="home-main"><div className="page-head"><div><span className="eyebrow">VOICEBOT WORKSPACE</span><h1>보이스봇 통합 워크스페이스</h1><p className="intro">운영에 필요한 서비스를 한곳에서 이용하세요.</p></div></div><section className="home-services" aria-label="사용 가능한 서비스">{orderedServices.map(item=><a className={'service-card '+(item.id==='customer-ai-report'&&arrival?'has-report-alert':'')} href={serviceHref(item)} key={item.id} onClick={e=>link(e,serviceHref(item))} style={{'--service-accent':item.accent}}>{item.id==='customer-ai-report'&&arrival&&<span className="report-arrival-badge" role="status"><ArrivalBell/>새 리포트</span>}<span className="service-icon service-art-holder"><ServiceIcon id={item.id} className="service-art"/></span><h2>{item.name}</h2><p>{item.description}</p><span className="service-open">{item.id==='customer-ai-report'&&arrival?'새 리포트 보기':'서비스 열기'}</span></a>)}</section>{error&&<p role="alert" className="edit-error">{error}</p>}</main>}
  </div>
  <ReportToast report={toast} close={dismiss} navigate={navigate}/>
 </div>;
}

import './navigationDrag.css';
