import React from 'react';
import {ArrivalBell} from './ServiceIcon.jsx';

export default function SidebarNavigation({services,plannedServices,activeId,screen,expanded,setExpanded,serviceHref,link,arrival}){
 return <nav className="workspace-nav" aria-label="서비스 메뉴">{services.map(item=><div key={item.id}>
 <div data-service={item.id} className={'service-row '+(activeId===item.id?'selected':'')+(item.id==='customer-ai-report'&&arrival?' has-report-alert':'')}><a href={serviceHref(item)} onClick={e=>link(e,serviceHref(item))}><span className="service-label">{item.name}</span>{item.id==='customer-ai-report'&&arrival&&<span className="sidebar-report-arrival" role="img" aria-label="새 리포트 도착"><ArrivalBell/></span>}</a><button aria-label={item.name+' 하위 메뉴'} aria-expanded={!!expanded[item.id]} aria-controls={'submenu-'+item.id} onClick={()=>setExpanded(v=>({...v,[item.id]:!v[item.id]}))}><span aria-hidden="true">{expanded[item.id]?'⌃':'⌄'}</span></button></div>
 {expanded[item.id]&&<div id={'submenu-'+item.id} className="submenu">{item.menus.map(menu=><a key={menu.path} href={'/'+item.id+'/'+menu.path} aria-current={activeId===item.id&&screen===menu.path?'page':undefined} onClick={e=>link(e,'/'+item.id+'/'+menu.path)}>{menu.name}</a>)}</div>}
 </div>)}{plannedServices.map(item=><a className={'planned-service-row planned-service-link'+(activeId===item.id?' selected':'')} key={item.id} href={'/'+item.id} aria-current={activeId===item.id?'page':undefined} onClick={e=>link(e,'/'+item.id)}><span className="planned-service-name">{item.name}</span><span className="planned-service-tag">개발 예정</span></a>)}</nav>;
}
