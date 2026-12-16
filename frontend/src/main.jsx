import React, {Suspense, lazy, useEffect, useState} from 'react';
import {createRoot} from 'react-dom/client';
import './styles.css';
import './workspace.css';

const Settings = lazy(()=>import('../../Service/SettingValue/frontend/Settings.jsx'));
const WORKSPACE_VERSION=__WORKSPACE_VERSION__;
const screens={current:'현재 설정',history:'변경 이력',definitions:'설정 항목 안내'};
function App(){
 const [path,setPath]=useState(location.pathname),[expanded,setExpanded]=useState(location.pathname.startsWith('/setting-value'));
 const [services,setServices]=useState([]),[error,setError]=useState('');
 useEffect(()=>{const pop=()=>setPath(location.pathname);window.addEventListener('popstate',pop);fetch('/api/services').then(r=>{if(!r.ok)throw Error();return r.json()}).then(setServices).catch(()=>setError('서비스 목록을 불러오지 못했습니다. 새로고침해 주세요.'));return()=>window.removeEventListener('popstate',pop)},[]);
 const navigate=(url)=>{history.pushState(null,'',url);setPath(url);window.scrollTo(0,0)};
 const setting=path.startsWith('/setting-value'),screen=path.split('/')[2]||'current';
 useEffect(()=>{document.title=(setting?screens[screen]+' | ':'')+'보이스봇 통합 워크스페이스';if(setting)setExpanded(true)},[path]);
 const link=(event,url)=>{if(event.button===0&&!event.ctrlKey&&!event.metaKey&&!event.shiftKey&&!event.altKey){event.preventDefault();navigate(url)}};
 return <div className={setting?'theme-settings':'theme-home'}>
  <aside className="workspace-sidebar"><a className="brand" href="/" onClick={e=>link(e,'/')}><img className="logo workspace-robot" src="/assets/robot.svg?v=1" alt="" aria-hidden="true"/><div><b>보이스봇</b><small>통합 워크스페이스</small></div></a>
   <nav className="workspace-nav" aria-label="서비스 메뉴">{services.map(service=><div key={service.id}>
    <div className={'service-row '+(setting?'selected':'')}><a href={'/'+service.id+'/current'} onClick={e=>link(e,'/'+service.id+'/current')}>{service.name}</a><button aria-label={service.name+' 하위 메뉴'} aria-expanded={expanded} aria-controls="settings-submenu" onClick={()=>setExpanded(v=>!v)}><span aria-hidden="true">{expanded?'⌃':'⌄'}</span></button></div>
    {expanded&&<div id="settings-submenu" className="submenu">{service.menus.map(menu=><a key={menu.path} href={'/'+service.id+'/'+menu.path} aria-current={setting&&screen===menu.path?'page':undefined} onClick={e=>link(e,'/'+service.id+'/'+menu.path)}>{menu.name}</a>)}</div>}
   </div>)}</nav>
  </aside>
  <div className="workspace"><header className="topbar"><div className="crumb"><a href="/" onClick={e=>link(e,'/')}>보이스봇 통합 워크스페이스</a><strong>{setting?'환경별 설정값 관리 / '+screens[screen]:'워크스페이스'}</strong></div>{!setting&&<span className="workspace-version" aria-label={'워크스페이스 버전 '+WORKSPACE_VERSION}>v{WORKSPACE_VERSION}</span>}</header>
   {setting?<Suspense fallback={<main><p role="status">서비스를 불러오는 중입니다.</p></main>}><Settings screen={screen}/></Suspense>:<main className="home-main"><div className="page-head"><div><span className="eyebrow">VOICEBOT WORKSPACE</span><h1>보이스봇 통합 워크스페이스</h1><p className="intro">운영에 필요한 서비스를 한곳에서 이용하세요.</p></div></div><section className="home-services" aria-label="사용 가능한 서비스">{services.map(service=><a className="service-card" href={'/'+service.id+'/current'} key={service.id} onClick={e=>link(e,'/'+service.id+'/current')} style={{'--service-accent':service.accent}}><span className="service-icon" aria-hidden="true">▦</span><h2>{service.name}</h2><p>환경별 현재 설정을 확인하고 변경 이력을 관리합니다.</p><span className="service-open">서비스 열기</span></a>)}</section>{error&&<p role="alert" className="edit-error">{error}</p>}</main>}
  </div>
 </div>;
}
createRoot(document.getElementById('root')).render(<App/>);
