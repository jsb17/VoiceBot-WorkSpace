import ReportChat from './ReportChat.jsx';
import AgentAudience from './AgentAudience.jsx';
import {desktopStatus,enableDesktopNotifications} from '../../../frontend/src/desktopNotifications.js';
import ErrorNotice from './ErrorNotice.jsx';
import React,{useEffect,useRef,useState} from 'react';
import ReportCalendar from './ReportCalendar.jsx';
import MailSettings from './MailSettings.jsx';
import {buildAgentTabs} from './reportModel.js';
import {markReportRead,useToastPreference} from '../../../frontend/src/reportNotifications.js';

const API='/customer-ai-report/api';
const dayLabel=value=>String(value||'').replaceAll('-','.');
const safeUrl=value=>/^https?:\/\//i.test(String(value||''))?String(value):undefined;
async function api(path,options={}){
 const controller=new AbortController(),timer=setTimeout(()=>controller.abort(),options.timeout||20000);
 try{
  const headers={...options.headers};
  if(options.method==='POST'){
   const session=await fetch('/api/session',{cache:'no-store',signal:controller.signal});
   if(!session.ok)throw Error('서버 연결을 확인해 주세요.');
   headers['X-CSRF-Token']=(await session.json()).csrf;headers['Content-Type']='application/json';
  }
  const response=await fetch(API+path,{cache:'no-store',...options,headers,signal:controller.signal});
  const data=await response.json();if(!response.ok)throw Error(data.error||'요청을 완료하지 못했습니다.');return data;
 }catch(error){if(error.name==='AbortError')throw Error('요청 시간이 초과되었습니다. 서버 상태를 확인해 주세요.');throw error}finally{clearTimeout(timer)}
}
const post=(path,body,timeout)=>api(path,{method:'POST',body:JSON.stringify(body),timeout});
function Dialog({title,close,children}){
 const ref=useRef(null);useEffect(()=>{ref.current.showModal();const el=ref.current;return()=>el.close()},[]);
 return <dialog className="report-dialog" ref={ref} aria-label={title} onCancel={e=>{e.preventDefault();close()}}><div className="dialog-head"><h2>{title}</h2><button className="close" type="button" onClick={close}>닫기</button></div>{children}</dialog>;
}
function Notice({children,error=false,errorKey}){if(error)return <ErrorNotice occurrence={errorKey}>{children}</ErrorNotice>;return <div className={'report-notice '+(error?'is-error':'')} role={error?'alert':'status'}>{children}</div>}
function Citation({source,label}){return source&&safeUrl(source.url)?<a className="report-citation" href={source.url} target="_blank" rel="noopener noreferrer">{label||source.title||'출처 문서'}<span> · {source.published||'발행일 미확인'}</span></a>:null}
function Fact({fact,sources}){
 const source=sources[fact.source_id];
 return <article className="report-fact"><div className="report-fact-top"><span className="report-chip">{fact.company}</span><span className="report-fact-status">{fact.status}</span></div><h3>{fact.title}</h3><p>{fact.detail}</p><div className="report-change"><b>변화 포인트</b><span>{fact.change}</span></div><Citation source={source}/>{fact.evidence&&<details className="report-evidence"><summary>원문 근거 확인</summary><blockquote>{fact.evidence}</blockquote></details>}</article>;
}
function ReportBody({report}){
 const [agent,setAgent]=useState('전체');useEffect(()=>setAgent('전체'),[report.date]);
 const sources=Object.fromEntries((report.sources||[]).map(s=>[s.id,s])),tabs=buildAgentTabs(report),active=tabs.find(t=>t.name===agent)||tabs[0];
 return <div className="report-content">
  <section className="report-section" aria-labelledby="report-summary"><div className="report-section-head"><h2 id="report-summary">핵심 요약</h2><span>오늘의 핵심</span></div><div className="report-summary">{report.summary.map((text,i)=><p key={i}><span aria-hidden="true">•</span>{text}</p>)}</div></section>
  <section className="report-section" aria-labelledby="report-news"><div className="report-section-head"><h2 id="report-news">고객 AI Agent 최근 소식</h2><span>최근 7일</span></div><div className="report-agent-tabs" role="tablist" aria-label="AI Agent 서비스">{tabs.map(tab=><button type="button" role="tab" aria-selected={active.name===tab.name} key={tab.name} onClick={()=>setAgent(tab.name)}>{tab.name}<small>{tab.facts.length}</small></button>)}</div>
   {active.profile&&<div className="report-agent-note"><p><strong>{active.profile.status}</strong>{active.profile.note&&' · '+active.profile.note}</p>{(active.profile.source_ids||[]).slice(0,2).map(id=><Citation key={id} source={sources[id]} label="서비스 이용 근거"/>)}</div>}
   <div className="report-facts">{active.facts.length?active.facts.map((fact,i)=><Fact fact={fact} sources={sources} key={i}/>):<div className="report-empty compact">최근 7일 내 출처로 확인된 새 소식이 없습니다.</div>}</div>
   {(report.agent_catalog||[]).length>0&&<details className="report-catalog"><summary>고객 AI Agent 목록 한 눈에 보기 </summary><div className="table-wrap"><table><thead><tr><th>서비스</th><th>이용 상태</th><th>통화 대행 확인</th><th>확인 내용</th></tr></thead><tbody>{report.agent_catalog.map(p=><tr key={p.name}><td>{p.name}</td><td>{p.status}</td><td>{p.call_confirmed?'확인':'확인 중'}</td><td>{p.note}</td></tr>)}</tbody></table></div></details>}
   <AgentAudience report={report}/>
  </section>
  <section className="report-section" aria-labelledby="report-responses"><div className="report-section-head"><h2 id="report-responses">타사 콜센터 대응 방식</h2><span>LG전자 제외</span></div><div className="report-facts">{report.responses?.length?report.responses.map((f,i)=><Fact key={i} fact={f} sources={sources}/>):<div className="report-empty compact">출처로 확인된 타사 대응 소식이 없습니다.</div>}</div></section>
  {report.recommendations?.length>0&&<section className="report-section" aria-labelledby="report-ideas"><div className="report-section-head"><h2 id="report-ideas">보이스봇 대응 시사점</h2><span>AI 분석</span></div><div className="report-ideas">{report.recommendations.map((idea,i)=><article className="report-fact" key={i}><span className="report-priority">{idea.priority}</span><h3>{idea.title}</h3><p>{idea.action}</p>{idea.voicebot_example&&<blockquote>{idea.voicebot_example}</blockquote>}{idea.kpi&&<p className="report-help">측정 지표 · {idea.kpi}</p>}{(idea.basis_ids||[]).map(id=><Citation key={id} source={sources[id]}/>)}</article>)}</div></section>}
 </div>;
}
function ReportView({meta,selected,setSelected,refresh}){
 const selectionRoot=useRef(null);
 const [result,setResult]=useState(null),[error,setError]=useState(''),[loading,setLoading]=useState(false),[starting,setStarting]=useState(false),[exporting,setExporting]=useState('');
 useEffect(()=>{if(!selected)return;let alive=true;setLoading(true);setError('');api('/report?date='+selected).then(next=>{if(alive){setResult(next);if(next.revision){markReportRead(selected,next.revision)}}}).catch(e=>{if(alive)setError(e.message)}).finally(()=>{if(alive)setLoading(false)});return()=>{alive=false}},[selected,meta.reports_revision]);
 async function generate(){if(starting)return;setStarting(true);setError('');try{await post('/generate',{force:true});await refresh()}catch(e){setError(e.message)}finally{setStarting(false)}}
 async function download(format){if(exporting)return;setExporting(format);setError('');const controller=new AbortController(),timer=setTimeout(()=>controller.abort(),120000);try{const response=await fetch(API+'/export?date='+selected+'&format='+format,{cache:'no-store',signal:controller.signal});if(!response.ok){const value=await response.json();throw Error(value.error||'문서를 내려받지 못했습니다.')}const blob=await response.blob(),url=URL.createObjectURL(blob),link=document.createElement('a');link.href=url;link.download='고객_AI_Agent_리포트_'+selected+'.'+format;document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),30000)}catch(e){setError(e.name==='AbortError'?'문서 변환 시간이 초과됐습니다.':e.message)}finally{clearTimeout(timer);setExporting('')}}
 const report=result?.report,job=meta.job||{},running=job.status==='running';
 return <>
  <div className="report-toolbar"><ReportCalendar dates={meta.dates} value={selected} onChange={setSelected}/><button className="report-primary" disabled={!meta.key_saved||running||starting} onClick={generate}>{running||starting?'리포트 생성 중…':'오늘 리포트 생성'}</button></div>
  {!meta.key_saved&&<Notice>공용 API 연결을 먼저 설정해 주세요. 저장된 리포트는 연결 없이 열람할 수 있습니다.</Notice>}
  {running&&<Notice><span className="report-spinner" aria-hidden="true"/> 자료를 수집하고 분석 중입니다. 이 화면을 닫아도 서버에서 작업을 계속합니다.</Notice>}
  {job.status==='failed'&&<Notice error errorKey={job.id||job.started_at||job.error}>{job.error}</Notice>}{error&&<Notice error>{error}</Notice>}
  {meta.dates[0]&&meta.dates[0]!==selected&&<div className="report-latest">최근 리포트 · {dayLabel(meta.dates[0])}<button onClick={()=>setSelected(meta.dates[0])}>최근 리포트 보기</button></div>}
  {loading?<div className="report-empty" role="status">리포트를 불러오는 중입니다.</div>:report?<><div className="report-document-head"><div><span className="report-date-label">{dayLabel(report.date)} · 일일 리포트</span><h2>{report.title}</h2><p className="report-help">소식 {report.updates?.length||0} · 타사 대응 {report.responses?.length||0} · 시사점 {report.recommendations?.length||0}</p></div><div className="report-downloads" aria-label="리포트 다운로드">{[['docx','Word'],['pdf','PDF']].map(([format,label])=><button key={format} disabled={!!exporting} onClick={()=>download(format)}>{exporting===format?'변환 중…':label+' 다운로드'}</button>)}</div></div><div ref={selectionRoot}><ReportBody report={report}/></div><ReportChat key={report.date+':'+result.revision} report={report} revision={result.revision} rootRef={selectionRoot} api={api} post={post}/></>:<div className="report-empty"><span aria-hidden="true">▤</span><h2>선택한 날짜의 리포트가 없습니다.</h2><p>보관된 날짜를 선택하거나 오늘의 리포트를 생성해 주세요.</p></div>}

 </>;
}
function ApiSettings({meta,refresh}){
 const [draft,setDraft]=useState({...meta.settings}),[key,setKey]=useState(''),[valid,setValid]=useState(false),[busy,setBusy]=useState(''),[message,setMessage]=useState(''),[error,setError]=useState('');
 const disabled=!!busy||!meta.can_configure;
 const change=(field,value)=>{setDraft(d=>({...d,[field]:value}));setValid(false);setMessage('')};
 async function action(kind){if(busy)return;setBusy(kind);setError('');setMessage('');try{{const result=await post('/connection/'+kind,{settings:draft,api_key:key},160000);if(kind==='validate')setValid(true);if(kind==='save'){setKey('');setValid(false)}setMessage(result.message)}await refresh()}catch(e){setError(e.message)}finally{setBusy('')}}
 return <div className="report-settings-layout"><section className="report-panel"><div className="report-panel-title"><h2>API 연결 정보</h2><span className={'report-status '+(meta.key_saved?'ready':'')}>{meta.key_saved?'공용 키 저장됨':'연결 대기'}</span></div>{!meta.can_configure&&<Notice>공용 연결과 예약 설정 변경은 서버 PC에서 접속해 진행해 주세요.</Notice>}
 <fieldset disabled={disabled} className="report-form"><label>API 제공자<select value={draft.provider} onChange={e=>change('provider',e.target.value)}><option value="azure">Azure OpenAI</option><option value="openai">OpenAI</option></select></label>{draft.provider==='azure'?<><label>Azure endpoint<input value={draft.endpoint} onChange={e=>change('endpoint',e.target.value)} maxLength="1000"/></label><div className="report-form-columns"><label>Azure deployment<input value={draft.deployment} onChange={e=>change('deployment',e.target.value)} maxLength="1000"/></label><label>API version<input value={draft.api_version} onChange={e=>change('api_version',e.target.value)} maxLength="1000"/></label></div></>:<label>OpenAI model<input value={draft.openai_model} onChange={e=>change('openai_model',e.target.value)} maxLength="1000"/></label>}<label>공용 API 키<input type="password" value={key} autoComplete="new-password" maxLength="4096" placeholder={meta.key_saved?'저장된 키를 사용하려면 비워 두세요.':'API 키를 입력해 주세요.'} onChange={e=>{setKey(e.target.value);setValid(false)}}/></label></fieldset>
 <div className="report-button-row"><button type="button" className="report-secondary" disabled={disabled} onClick={()=>action('validate')}>{busy==='validate'?'연결 확인 중…':'연결 확인'}</button><button type="button" className="report-primary" disabled={disabled||!valid} onClick={()=>action('save')}>{busy==='save'?'저장 중…':'연결 정보 저장'}</button></div></section>

 {message&&<Notice>{message}</Notice>}{error&&<Notice error>{error}</Notice>}{meta.key_storage_error&&<Notice error>{meta.key_storage_error}</Notice>}{meta.schedule_error&&<Notice error>{meta.schedule_error}</Notice>}
 </div>;
}
function Prompt(){
 const [text,setText]=useState(''),[original,setOriginal]=useState(''),[defaults,setDefaults]=useState(''),[loading,setLoading]=useState(true),[saving,setSaving]=useState(false),[message,setMessage]=useState(''),[error,setError]=useState('');
 useEffect(()=>{let alive=true;api('/prompt').then(data=>{if(alive){setText(data.text);setOriginal(data.text);setDefaults(data.default_text)}}).catch(e=>{if(alive)setError(e.message)}).finally(()=>{if(alive)setLoading(false)});return()=>{alive=false}},[]);
 async function save(e){e.preventDefault();if(saving)return;setSaving(true);setError('');try{const value=await post('/prompt',{text});setOriginal(value.text);setText(value.text);setMessage('✅ 저장했습니다. 새로 생성하는 리포트부터 적용됩니다.')}catch(e){setError(e.message)}finally{setSaving(false)}}
 return <section className="report-panel"><h2>리포트 생성 프롬프트</h2><form onSubmit={save} data-reload-block={text!==original?'true':'false'}><label className="report-prompt-label">생성 지침<textarea className="report-prompt" value={text} maxLength="24000" rows="20" disabled={loading||saving} onChange={e=>{setText(e.target.value);setMessage('')}}/></label><div className="report-prompt-footer"><span>{text.length.toLocaleString()} / 24,000자{text!==original?' · 저장하지 않은 변경':''}</span><div className="report-button-row"><button type="button" className="report-secondary" disabled={loading||saving} onClick={()=>{setText(defaults);setMessage('기본값을 불러왔습니다. 저장하면 적용됩니다.')}}>기본값 불러오기</button><button className="report-primary" type="submit" disabled={loading||saving||!text.trim()}>{saving?'저장 중…':'프롬프트 저장'}</button></div></div></form>{message&&<Notice>{message}</Notice>}{error&&<Notice error>{error}</Notice>}</section>;
}
function NotificationSettings({meta,refresh,notifications,setNotifications}){
 const [enabled,setEnabled]=useState(meta.settings.auto_generate_enabled),[time,setTime]=useState(meta.settings.notify_time),[busy,setBusy]=useState(false),[message,setMessage]=useState(''),[error,setError]=useState('');
 async function save(){if(busy)return;setBusy(true);setError('');try{await post('/schedule',{enabled,notify_time:time});await refresh();setMessage('✅ 알림·예약 설정을 저장했습니다.')}catch(e){setError(e.message)}finally{setBusy(false)}}

 return <section className="report-panel"><h2>알림 설정</h2><p className="report-help">서버가 실행 중이면 평일(월~금, 한국시간)에만 알림 시각 30분 전부터 리포트를 준비합니다. 주말에는 자동 생성·메일 발송을 쉬며 수동 생성은 가능합니다.</p>{!meta.can_configure&&<Notice>공용 예약 설정은 서버 PC에서 변경해 주세요.</Notice>}<fieldset className="report-form" disabled={busy||!meta.can_configure}><label className="report-check"><input type="checkbox" checked={enabled} onChange={e=>setEnabled(e.target.checked)}/>평일 리포트 자동 생성</label><label>알림 시각 · 한국시간<input type="time" value={time} onChange={e=>setTime(e.target.value)}/></label></fieldset><button className="report-primary" disabled={busy||!meta.can_configure} onClick={save}>{busy?'저장 중…':'예약 설정 저장'}</button><hr/><div className="report-toast-setting"><div><h3 id="report-toast-label">토스트 알림</h3><p className="report-help" id="report-toast-description">워크스페이스 탭을 열어 두면 새 리포트가 생성되었을 때 우측 하단에 토스트 알림이 생성됩니다.</p></div><button type="button" role="switch" className="report-toast-toggle" aria-labelledby="report-toast-label" aria-describedby="report-toast-description" aria-checked={notifications} onClick={async()=>{setError('');if(notifications){setNotifications(false);setMessage('알림을 껐습니다.');return}try{if(desktopStatus().available){await enableDesktopNotifications();setMessage('윈도우 알림을 켰습니다.')}else{setMessage('화면 내 토스트 알림을 켰습니다.')}setNotifications(true)}catch(e){setError(e.message)}}}><span className="report-toggle-track" aria-hidden="true"><span/></span><span aria-hidden="true">{notifications?'ON':'OFF'}</span></button></div>{notifications&&desktopStatus().available&&desktopStatus().permission!=='granted'&&<div className="report-notice"><p>현재 ON은 기존 화면 내 알림 설정입니다. 윈도우 알림은 추가 권한 허용이 필요합니다.</p><button className="report-secondary" onClick={async()=>{try{await enableDesktopNotifications();setNotifications(true);setMessage('윈도우 알림 권한을 허용했습니다.');setError('')}catch(e){setError(e.message)}}}>윈도우 알림 권한 허용</button></div>}{message&&<Notice>{message}</Notice>}{error&&<Notice error>{error}</Notice>}{meta.schedule_error&&<Notice error>{meta.schedule_error}</Notice>}</section>;
}
function SettingsDialog({initial,close,meta,refresh,notifications,setNotifications}){
 const [tab,setTab]=useState(initial||'notifications');
 const tabs=[['notifications','알림 설정'],['mail','메일 발송 설정'],['api','API 설정'],['prompt','프롬프트 편집']];
 return <Dialog title="리포트 설정" close={close}><div className="report-settings-popup"><nav role="tablist" aria-label="리포트 설정 메뉴" aria-orientation="vertical">{tabs.map(([id,label])=><button type="button" key={id} id={'settings-tab-'+id} role="tab" aria-controls={'settings-panel-'+id} aria-selected={tab===id} onClick={()=>setTab(id)}>{label}</button>)}</nav><div className="report-settings-content">{tabs.map(([id])=><div key={id} id={'settings-panel-'+id} role="tabpanel" aria-labelledby={'settings-tab-'+id} hidden={tab!==id}>{id==='notifications'?<NotificationSettings meta={meta} refresh={refresh} notifications={notifications} setNotifications={setNotifications}/>:id==='mail'?<MailSettings meta={meta} api={api} post={post}/>:id==='api'?<ApiSettings meta={meta} refresh={refresh}/>:<Prompt/>}</div>)}</div></div></Dialog>;
}
export default function DailyReport({screen,requestedDate,navigationKey}){
 const [meta,setMeta]=useState(null),[error,setError]=useState(''),[selected,setSelected]=useState(()=>requestedDate||new URLSearchParams(location.search).get('date')||'');
 const [notifications,setNotifications]=useToastPreference();
 const [settings,setSettings]=useState(()=>screen==='connection'?'api':screen==='prompt'?'prompt':null);
 const alive=useRef(true),priorJob=useRef(null);
 useEffect(()=>{if(requestedDate&&/^\d{4}-\d{2}-\d{2}$/.test(requestedDate))setSelected(requestedDate)},[requestedDate,navigationKey]);
 async function refresh(){const next=await api('/status');if(alive.current){setMeta(next);setError('');setSelected(current=>next.dates.includes(current)?current:next.dates[0]||'');if(priorJob.current?.status==='running'&&next.job?.status==='succeeded')setSelected(next.job.date);priorJob.current=next.job}return next}
 useEffect(()=>{alive.current=true;let timer;async function poll(){try{await refresh()}catch(e){if(alive.current)setError(e.message)}finally{if(alive.current)timer=setTimeout(poll,3000)}}poll();return()=>{alive.current=false;clearTimeout(timer)}},[]);

 return <main className="daily-report"><div className="page-head"><div><span className="eyebrow">CUSTOMER AI AGENT DAILY REPORT</span><h1>고객 AI Agent 리포트</h1><p className="intro">국내 통화 대행 고객 AI Agent의 최신 소식과 자사 생성형 보이스봇의 대응 방안을 살펴보세요.</p></div><button type="button" className="report-settings-gear" aria-label="리포트 설정" title="리포트 설정" disabled={!meta} onClick={()=>setSettings('notifications')}><svg viewBox="0 0 24 24" aria-hidden="true"><path d="m9 3-.5 2-2 1-2-.5-2 3 1.5 1.5v3L2.5 15l2 3 2-.5 2 1L9 21h4l.5-2.5 2-1 2 .5 2-3-1.5-2v-3L19.5 8l-2-3-2 .5-2-1L13 3Z"/><circle cx="11" cy="12" r="3"/></svg></button></div>{error&&<Notice error>{error}</Notice>}{!meta?<div className="report-empty" role="status">리포트 서비스를 불러오는 중입니다.</div>:<ReportView meta={meta} selected={selected} setSelected={setSelected} refresh={refresh}/>} {meta&&settings&&<SettingsDialog initial={settings} close={()=>setSettings(null)} meta={meta} refresh={refresh} notifications={notifications} setNotifications={setNotifications}/>}</main>;
}
