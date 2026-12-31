import React,{useEffect,useId,useRef,useState} from 'react';

const API='/stt-privacy/api';
const MENUS=[['folder','파일 검사'],['single','직접 검사'],['master','마스킹 기준 항목']];
const TYPES=['.docx','.xlsx','.txt','.csv'];
const SCREEN_DESCRIPTIONS={
 single:'붙여 넣은 상담 STT 내용의 개인정보를 마스킹하고 적용 기준 및 결과를 확인합니다.',
 folder:'파일 또는 폴더를 지정해 개인정보를 찾아 마스킹한 수정본을 만듭니다.',
 master:'개인 정보 탐지 기준을 정의하고 적용 여부를 관리합니다.'
};

async function request(path,body){
 const controller=new AbortController(),timer=setTimeout(()=>controller.abort(),25000);
 try{
  const options={cache:'no-store',signal:controller.signal};
  if(body!==undefined){const response=await fetch('/api/session',options);if(!response.ok)throw Error('서버 연결을 확인하세요.');const {csrf}=await response.json();options.method='POST';options.headers={'Content-Type':'application/json','X-CSRF-Token':csrf};options.body=JSON.stringify(body)}
  const response=await fetch(API+path,options),data=await response.json();if(!response.ok)throw Object.assign(Error(data.error||'처리하지 못했습니다.'),{status:response.status});return data;
 }catch(e){throw e.name==='AbortError'?Error('서버 응답이 지연됩니다. 진행 중인 작업은 잠시 후 다시 확인하세요.'):e}finally{clearTimeout(timer)}
}
function Dialog({title,close,children}){const ref=useRef(null);useEffect(()=>{ref.current.showModal();const el=ref.current;return()=>el.close()},[]);return <dialog className="stt-dialog" ref={ref} aria-label={title} onCancel={e=>{e.preventDefault();close()}}><div className="dialog-head"><h2>{title}</h2><button className="close" onClick={close}>닫기</button></div><div className="stt-dialog-body">{children}</div></dialog>}
function Notice({children,error=false,onDismiss}){return children?<div className={'stt-notice '+(error?'is-error':'')+(onDismiss?' stt-dismissible':'')} role={error?'alert':'status'}><span>{children}</span>{onDismiss&&<button type="button" className="stt-button" onClick={onDismiss}>확인</button>}</div>:null}
function Panel({title,tools,children}){return <section className="stt-panel">{(title||tools)&&<div className="stt-panel-head">{title&&<h2>{title}</h2>}{tools}</div>}{children}</section>}
function InstallerDownload({ready}){
 const tipId=useId(),tip='관리자가 아닌 일반 사용자가 개인 PC에서 사용하려면 설치 파일을 다운로드하여 로컬에서 실행하세요. 사내 업로드 차단 정책으로 웹에서는 직원 PC의 파일을 검사할 수 없습니다.';
 return <span className="stt-installer-tool">{ready?<a className="stt-installer-icon" href={API+'/download?kind=installer'} download aria-label="개인 PC용 설치 파일 다운로드" aria-describedby={tipId}><svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M12 3v12m-5-5 5 5 5-5M4 16v4a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-4"/></svg></a>:<span className="stt-installer-icon" aria-disabled="true" aria-label="설치 파일 준비 중">↓</span>}<span id={tipId} role="tooltip" className="stt-installer-tooltip">{ready?tip:'설치 파일이 준비되지 않았습니다.'}</span></span>;
}
function Tabs({items,value,onChange}){
 const prefix=useId();return <div className="stt-tabs" role="tablist" aria-label="상세 화면">{items.map(([id,name],i)=><button type="button" key={id} role="tab" id={prefix+id} aria-selected={value===id} tabIndex={value===id?0:-1} onClick={()=>onChange(id)} onKeyDown={e=>{let next=i;if(e.key==='ArrowRight')next=(i+1)%items.length;else if(e.key==='ArrowLeft')next=(i-1+items.length)%items.length;else if(e.key==='Home')next=0;else if(e.key==='End')next=items.length-1;else return;e.preventDefault();onChange(items[next][0]);e.currentTarget.parentElement.querySelectorAll('[role=tab]')[next].focus()}}>{name}</button>)}</div>
}
function downloadUrl(id,extra){return API+'/download?'+new URLSearchParams({id,...extra})}
function Downloads({job,exports=false,files=false}){
 const [error,setError]=useState(''),[busy,setBusy]=useState('');
 async function save(e,format){e.preventDefault();if(busy)return;setBusy(format);setError('');try{const response=await fetch(downloadUrl(job.id,{kind:'export',format}),{cache:'no-store'});if(!response.ok){const value=await response.json();throw Error(value.error||'결과를 저장하지 못했습니다.')}const blob=await response.blob(),url=URL.createObjectURL(blob),link=document.createElement('a');link.href=url;link.download='STT_개인정보처리결과.'+format;link.click();setTimeout(()=>URL.revokeObjectURL(url),30000)}catch(e){setError(e.message)}finally{setBusy('')}}
 return job?<div><div className="stt-actions">{exports?['csv','txt','json'].map(format=><a className="stt-button" aria-disabled={!!busy} key={format} href={downloadUrl(job.id,{kind:'export',format})} onClick={e=>save(e,format)} download>{busy===format?'저장 중…':format.toUpperCase()+' 저장'}</a>):files&&<a className="stt-button primary" href={downloadUrl(job.id,{kind:'zip'})} download>전체 결과 ZIP 다운로드</a>}</div><Notice error>{error}</Notice></div>:null;
}
function MaskedText({result,styles={}}){
 if(!result)return <div className="stt-empty">검사를 실행하면 마스킹 결과를 확인할 수 있습니다.</div>;
 const text=Array.from(result.output||''),parts=[];let cursor=0,delta=0;
 for(const [index,f] of [...(result.findings||[])].sort((a,b)=>a.start-b.start).entries()){
  const start=f.start+delta,length=Array.from(f.replacement||'').length,end=start+length,type=f.mask_type||'other',style=styles[type]||styles.other;
  if(start>cursor)parts.push(text.slice(cursor,start).join(''));
  if(length)parts.push(<mark key={index} style={style?{color:'#'+style.color,background:'#'+style.background}:undefined} title={(f.rules||[]).join(' · ')}>{text.slice(start,end).join('')}</mark>);
  cursor=end;delta+=length-(f.end-f.start);
 }
 parts.push(text.slice(cursor).join(''));
 return <pre className="stt-masked">{parts}</pre>;
}
function Legend({styles}){return <div className="stt-legend" aria-label="마스킹 유형 범례">{Object.entries(styles||{}).map(([id,s])=><span key={id} style={{color:'#'+s.color,background:'#'+s.background}}>*** {s.label}</span>)}</div>}
function Review({result}){return result?<><Notice>{result.status} · 적용 기준 {result.active_rules}개 · 검사 {result.elapsed_ms??0}ms</Notice><ul className="stt-help-list">{(result.review||[]).map((r,i)=><li key={i}>{r}</li>)}</ul><div className="stt-table-wrap"><table><thead><tr><th>원문 위치</th><th>정보 유형</th><th>적용 기준</th><th>처리 방식</th></tr></thead><tbody>{(result.findings||[]).map((f,i)=><tr key={i}><td>{f.start+1}~{f.end}</td><td>{(f.categories||[]).join(', ')}</td><td>{(f.rules||[]).join(', ')}</td><td>{f.replacement||'완전 삭제'}</td></tr>)}</tbody></table></div></>:<div className="stt-empty">검사 후 적용 기준과 처리 위치를 확인하세요.</div>}
function Pager({offset,total,onChange}){return <div className="stt-pager"><span>{total?Math.floor(offset/50)+1:0} / {Math.ceil(total/50)} 페이지 · {total.toLocaleString()}건</span><button disabled={offset===0} onClick={()=>onChange(Math.max(0,offset-50))}>이전</button><button disabled={offset+50>=total} onClick={()=>onChange(offset+50)}>다음</button></div>}
function ResultFiles({job,result}){return <>{result?.files?.length>0&&<Panel title="생성 파일" tools={<Downloads job={job} files/>}><div className="stt-table-wrap stt-file-list"><table><thead><tr><th>파일</th><th>크기</th><th>저장</th></tr></thead><tbody>{result.files.map(file=><tr key={file.name}><td>{file.name}</td><td>{(file.size/1024).toFixed(1)} KB</td><td><a href={downloadUrl(job.id,{file:file.name})} download>다운로드</a></td></tr>)}</tbody></table></div></Panel>}</>}

export default function PrivacyGuard({screen='folder',navigate}){
 const [meta,setMeta]=useState(null),[rules,setRules]=useState([]),[sources,setSources]=useState([]),[jobs,setJobs]=useState([]),[ids,setIds]=useState({}),[result,setResult]=useState(null),[offset,setOffset]=useState(0),[busy,setBusy]=useState(false),[phase,setPhase]=useState(''),[error,setError]=useState(''),[message,setMessage]=useState(''),[text,setText]=useState('');
 const [token,setToken]=useState(''),[auth,setAuth]=useState(false),[password,setPassword]=useState(''),[detail,setDetail]=useState(null),[copyFallback,setCopyFallback]=useState(null);
 const [historySelection,setHistorySelection]=useState(null);
 const singleDraftVersion=useRef(0),singleJobVersions=useRef(new Map()),singleHistoryRequest=useRef(0);
 function changeSingleText(value){if(value!==text){singleDraftVersion.current+=1;singleHistoryRequest.current+=1}setText(value)}
 const alive=useRef(true),active=MENUS.some(m=>m[0]===screen)?screen:'folder';
 const job=jobs.find(j=>j.id===ids[active])||(active==='single'||active==='folder'?null:jobs.find(j=>j.kind===active));
 const running=jobs.find(j=>j.status==='running');
 const title=MENUS.find(([id])=>id===active)?.[1];
 useEffect(()=>{if(screen!==active&&navigate)navigate('/stt-privacy/'+active)},[screen,active]);
 useEffect(()=>{singleHistoryRequest.current+=1;return()=>{singleHistoryRequest.current+=1}},[active]);
 useEffect(()=>{if(active!=='folder')setIds(old=>old.folder?{...old,folder:undefined}:old)},[active]);
 useEffect(()=>{if(active==='single'){setMessage('');setError('');setText('');setCopyFallback(null);setDetail(null);singleDraftVersion.current+=1;setIds(old=>old.single?{...old,single:undefined}:old);setResult(null);setHistorySelection(null)}else setIds(old=>old.single?{...old,single:undefined}:old)},[active]);
 async function refresh(){const m=await request('/status');if(alive.current)setMeta(m);if(!m.can_select_server_folder)return;const [r,j]=await Promise.all([request('/rules'),request('/jobs')]);if(alive.current){setRules(r.rules);setSources(r.sources);setJobs(j.jobs)}}
 useEffect(()=>{alive.current=true;let timer;async function poll(){try{await refresh()}catch(e){if(alive.current)setError(e.message)}finally{if(alive.current)timer=setTimeout(poll,2000)}}poll();return()=>{alive.current=false;clearTimeout(timer)}},[]);
 useEffect(()=>{setOffset(0);setResult(null)},[job?.id]);
 useEffect(()=>{if(!job||job.status==='running')return;let live=true;request('/result?id='+job.id+'&offset='+offset).then(data=>{if(live)setResult(data.result)}).catch(e=>{if(live)setError(e.message)});return()=>{live=false}},[job?.id,job?.status,job?.progress,offset]);
 async function action(path,body={}){setError('');setMessage('');try{return await request('/'+path,{...body,admin_token:token})}catch(e){setError(e.message);if(e.status===403&&token){setToken('');setAuth(true)}throw e}}
 async function execute(kind,body={}){if(busy||running)return;singleHistoryRequest.current+=1;setBusy(true);setError('');const draftVersion=singleDraftVersion.current;try{const next=await action(kind,body);if(kind==='single')singleJobVersions.current.set(next.id,draftVersion);setIds(old=>({...old,[kind==='import'?'folder':kind]:next.id}));await refresh()}catch{}finally{setBusy(false);setPhase('')}}
 async function selectHistory(id){
  const requestVersion=++singleHistoryRequest.current;
  if(active==='single'){
   setError('');setMessage('');
   try{
    const data=await request('/result?id='+encodeURIComponent(id));
    if(!alive.current||requestVersion!==singleHistoryRequest.current)return;
    const original=data.result?.source_text;
    singleDraftVersion.current+=1;singleJobVersions.current.set(id,singleDraftVersion.current);
    setText(typeof original==='string'?original:'');setResult(data.result);
    if(typeof original!=='string')setMessage('이전 이력에는 원문이 저장되어 있지 않아 마스킹 결과만 표시합니다.');
   }catch(e){if(alive.current&&requestVersion===singleHistoryRequest.current)setError(e.message);return}
  }
  setIds(old=>({...old,[active]:id}));setOffset(0);setHistorySelection({menu:active,id});window.scrollTo(0,0);
 }
 async function copy(value){try{if(navigator.clipboard&&window.isSecureContext)await navigator.clipboard.writeText(value);else{const box=document.createElement('textarea');box.value=value;box.style.position='fixed';box.style.left='-9999px';document.body.append(box);box.select();const success=document.execCommand('copy');box.remove();if(!success)throw Error()}setMessage('복사했습니다.')}catch{setCopyFallback(value)}}
 async function showDetail(index){try{const value=await request('/detail?id='+job.id+'&index='+index);setDetail(value.result)}catch(e){setError(e.message)}}
 const common={error,meta,rules,sources,job,result,busy:busy||!!running,action,refresh,execute,setMessage,setError,offset,setOffset,showDetail,copy,historySelection};
 if(!meta)return <main className="stt-main"><Notice error>{error}</Notice><div className="stt-empty">STT 개인 정보 마스킹 서비스를 불러오는 중입니다.</div></main>;
 if(!meta.can_select_server_folder)return <EmployeeInstaller meta={meta} title={title} screen={active}/>;
 return <main className="stt-main"><div className="page-head"><div><span className="eyebrow">STT PRIVACY GUARD</span><h1>{title}</h1><p className="intro">{SCREEN_DESCRIPTIONS[active]}</p></div>{['folder','single'].includes(active)&&<InstallerDownload ready={meta.installer_ready}/>}</div>
  <Notice error onDismiss={()=>setError('')}>{error}</Notice><Notice onDismiss={()=>setMessage('')}>{message}</Notice>{busy&&<Notice>{phase||'요청 처리 중…'}</Notice>}
  {running&&<div className="stt-progress" role="status"><div><strong>{MENUS.find(m=>m[0]===running.kind)?.[1]||'문서 검사'} 진행 중</strong><span>{running.phase}</span></div><progress value={running.progress} max={running.total||1}/><button className="stt-button" onClick={()=>action('cancel',{id:running.id}).then(refresh).catch(()=>{})}>검사 취소</button></div>}
  {job?.error&&<Notice error>{job.error}</Notice>}
  <div hidden={active!=='single'}><Single {...common} text={text} setText={changeSingleText} resultCurrent={(singleJobVersions.current.get(job?.id)??0)===singleDraftVersion.current}/></div>
  <div hidden={active!=='folder'}><Folder {...common} active={active==='folder'}/></div>
  <div hidden={active!=='master'}><Master {...common} token={token} requireAdmin={()=>setAuth(true)} logout={()=>action('admin/logout').then(()=>setToken('')).catch(()=>{})}/></div>
  <MenuExecutionHistory key={active} menu={active} title={title} onSelect={selectHistory}/>
  {auth&&<Dialog title={meta.admin_configured?'관리자 로그인':'관리자 최초 설정'} close={()=>{setAuth(false);setPassword('')}}><p className="stt-help">{meta.admin_configured?'기준 변경에는 관리자 인증이 필요합니다. 변경 작업 없이 10분이 지나면 다시 인증합니다.':'서버 PC에서 10~200자 비밀번호를 설정하세요. 기본 비밀번호는 없습니다.'}</p><form onSubmit={async e=>{e.preventDefault();try{const value=await action(meta.admin_configured?'admin/login':'admin/create',{password});setToken(value.token);setPassword('');setAuth(false);await refresh()}catch{}}}><label className="stt-field">관리자 비밀번호<input type="password" autoComplete={meta.admin_configured?'current-password':'new-password'} value={password} onChange={e=>setPassword(e.target.value)} minLength={meta.admin_configured?1:10} maxLength={200} required/></label><Notice error>{error}</Notice><button className="stt-button primary" disabled={!meta.admin_configured&&!meta.can_select_server_folder}>{meta.admin_configured?'로그인':'최초 설정 저장'}</button></form></Dialog>}
  {detail&&<Dialog title={'검사 결과 · 원본 '+detail.source_row+'행'} close={()=>setDetail(null)}><MaskedText result={detail} styles={meta.styles}/><Legend styles={meta.styles}/><Review result={detail}/></Dialog>}
  {copyFallback!==null&&<Dialog title="텍스트 직접 복사" close={()=>setCopyFallback(null)}><p>아래 내용을 선택하고 Ctrl+C로 복사하세요.</p><textarea readOnly value={copyFallback} onFocus={e=>e.target.select()} rows={12}/></Dialog>}
 </main>;
}

function Single({meta,job,result,text,setText,busy,execute,copy,resultCurrent}){
 const [dismissedJob,setDismissedJob]=useState(null);
 const record=resultCurrent&&job?.kind==='single'?result?.results?.[0]:null;
 return <Panel title="개인 정보 직접 마스킹" tools={<div className="stt-actions"><button className="stt-button" onClick={()=>setText(meta.sample)}>예시 불러오기</button><button className="stt-button" onClick={()=>setText('')}>내용 비우기</button><button className="stt-button primary" disabled={busy||!text.trim()} onClick={()=>execute('single',{text})}>검사 시작</button></div>}><div className="stt-columns stt-direct-columns"><div><label className="stt-field">상담 원문 STT<textarea rows={15} maxLength={100000} value={text} onChange={e=>setText(e.target.value)} placeholder={'예) 이름은 홍길동입니다.\n연락처는 010-2345-6789입니다.'} data-reload-block={text?'true':'false'}/></label><span className="stt-help">{Array.from(text).length.toLocaleString()} / 100,000자</span></div><div><h3 className="stt-result-title">마스킹 결과</h3><div className="stt-direct-output"><button type="button" className="stt-copy-icon" aria-label="마스킹 결과 복사" title="마스킹 결과 복사" disabled={!record} onClick={()=>copy(record.output)}><svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><rect x="8" y="8" width="12" height="13" rx="2"/><path d="M16 8V5a2 2 0 0 0-2-2H5a2 2 0 0 0-2 2v9a2 2 0 0 0 2 2h3"/></svg></button><MaskedText result={record} styles={meta.styles}/></div></div></div><Legend styles={meta.styles}/>{record&&dismissedJob!==job.id&&<Notice onDismiss={()=>setDismissedJob(job.id)}>마스킹 완료되었습니다</Notice>}</Panel>;
}
function Folder({meta,job,result,busy,execute,active}){
 const [settings,setSettings]=useState({extensions:TYPES,recursive:true,first_row_header:true,source:'',output:''}),[ready,setReady]=useState(false),[preferenceError,setPreferenceError]=useState('');
 const live=useRef(false),timer=useRef(null),pending=useRef(null),queue=useRef(Promise.resolve()),sequence=useRef(0);
 function persist(value){
  const version=++sequence.current,options={...value,extensions:TYPES,source:''};
  const task=queue.current.catch(()=>{}).then(()=>request('/preferences',{settings:options}));queue.current=task;
  task.then(()=>{if(live.current&&version===sequence.current)setPreferenceError('')},e=>{if(live.current&&version===sequence.current)setPreferenceError('검사 옵션을 자동 저장하지 못했습니다. '+e.message)});
  return task;
 }
 function flush(){clearTimeout(timer.current);if(!pending.current)return Promise.resolve();const value=pending.current;pending.current=null;return persist(value)}
 useEffect(()=>{live.current=true;request('/preferences').then(data=>{if(live.current){setSettings(old=>({...data.settings,extensions:TYPES,source:old.source}));setReady(true)}}).catch(e=>{if(live.current){setPreferenceError('검사 옵션을 불러오지 못했습니다. '+e.message);setReady(true)}});return()=>{live.current=false;flush().catch(()=>{})}},[]);
 useEffect(()=>{if(active)setSettings(old=>({...old,source:''}))},[active]);
 function change(key,value){const next={...settings,[key]:value};setSettings(next);if(key==='source')return;pending.current=next;clearTimeout(timer.current);if(key==='output')timer.current=setTimeout(()=>flush().catch(()=>{}),450);else flush().catch(()=>{})}
 const data=job&&['folder','import'].includes(job.kind)?result:null;
 return <Panel title="파일 업로드 후 마스킹" tools={<button className="stt-button primary" disabled={!ready||!meta.local_path_inputs||busy||!settings.source.trim()} onClick={async()=>{try{clearTimeout(timer.current);pending.current=null;await persist(settings);await execute('folder',{...settings,extensions:TYPES})}catch{}}}>검사 실행</button>}><p className="stt-help">서버 PC의 폴더 또는 파일 경로를 입력하세요. DOCX·XLSX·TXT·CSV 파일을 모두 검사하며 원본은 보존합니다.</p><div className="stt-columns"><label className="stt-field">입력 폴더 또는 파일 경로<input value={settings.source} onChange={e=>change('source',e.target.value)} placeholder="C:\문서\원본"/></label><label className="stt-field">결과 폴더 경로 (option)<input value={settings.output} disabled={!ready} onBlur={()=>flush().catch(()=>{})} onChange={e=>change('output',e.target.value)} placeholder="비워 두면 서비스 DB 폴더 사용"/></label></div><div className="stt-options"><label><input type="checkbox" checked={settings.recursive} disabled={!ready} onChange={e=>change('recursive',e.target.checked)}/>하위 폴더 포함</label><label><input type="checkbox" checked={settings.first_row_header} disabled={!ready} onChange={e=>change('first_row_header',e.target.checked)}/>첫 행을 열 제목으로 사용</label></div><Notice error onDismiss={()=>setPreferenceError('')}>{preferenceError}</Notice>{data?.report&&<div className="stt-table-wrap stt-inline-results"><table><caption className="screen-reader">문서 검사 결과</caption><thead><tr><th>원본 파일 경로</th><th>마스킹 건수</th><th>마스킹 결과{data.files?.length>1&&<a className="stt-result-download stt-bulk-download" href={downloadUrl(job.id,{kind:'zip'})} download aria-label="마스킹 결과 모두 다운로드" title="마스킹 결과 파일 모두 다운로드 (ZIP)"><DownloadIcon/></a>}</th></tr></thead><tbody>{data.report.results.map(r=><tr key={r.id}><td className="stt-original-path">{data.mapping?.[r.id]||r.id}</td><td>{r.output?r.findings:'—'}</td><td>{r.output?<a className="stt-result-download" href={downloadUrl(job.id,{file:data.folder+'/'+r.output})} download aria-label="마스킹 결과 다운로드" title={'마스킹 결과 다운로드: '+r.output}><DownloadIcon/></a>:<span className="stt-file-failure" title={r.notes?.join(' / ')}>{r.status?.includes('취소')?'중단됨':'검사 실패'}{r.notes?.[0]&&' · '+r.notes[0]}</span>}</td></tr>)}{!data.report.results.length&&<tr><td colSpan={3}>검사할 지원 파일이 없습니다.</td></tr>}</tbody></table></div>}</Panel>;
}
function DownloadIcon(){return <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M12 3v12m-5-5 5 5 5-5M4 16v4a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-4"/></svg>}

function RuleSource({rule,sources}){
 const source=sources.find(item=>item.id===rule.source),name=source?.name||(rule.source==='admin'?'사용자 등록 기준':'출처 미등록');
 return <small className="stt-rule-source">출처: {source?.url?<a href={source.url} target="_blank" rel="noopener noreferrer" title={source.note}>{name}</a>:name}{rule.reference&&' · '+rule.reference}</small>;
}
function Master({error,rules,sources,action,refresh,token,requireAdmin,setMessage,logout}){
 const [query,setQuery]=useState(''),[editor,setEditor]=useState(null),[reason,setReason]=useState(''),[issues,setIssues]=useState(null),[view,setView]=useState(null),[toggle,setToggle]=useState(null),[saving,setSaving]=useState(false),[formError,setFormError]=useState(''),[deleting,setDeleting]=useState(null),[deleteBusy,setDeleteBusy]=useState(false);
 useEffect(()=>{setIssues(null);setFormError('')},[editor?.name,editor?.kind,editor?.pattern,editor?.example,editor?.replacement]);
 function edit(rule){if(!token){requireAdmin();return}setReason('');setIssues(null);setFormError('');setEditor(rule?{...rule}:{id:'',name:'',category:'관리자 정의',kind:'literal',pattern:'',replacement:'***',example:'',note:'관리자가 등록한 업무 기준',enabled:true,builtin:false,priority:120,source:'admin',reference:'관리자 정의',review:true})}
 async function save(e){e.preventDefault();if(saving)return;setSaving(true);setFormError('');setIssues(null);try{const check=await action('rules/check',{rule:editor});setIssues(check);if(check.issues.length){setFormError('중복되거나 겹치는 기준이 있어 저장하지 않았습니다. 아래 항목을 확인하고 기준을 수정해 주세요.');return}await action('rules/save',{rule:editor,reason});setEditor(null);await refresh();setMessage('기준을 저장했습니다. 다음 검사부터 적용됩니다.')}catch{}finally{setSaving(false)}}
 const filtered=rules.filter(r=>(r.name+' '+r.category+' '+r.pattern).toLowerCase().includes(query.toLowerCase()));
 return <><Panel><div className="stt-criteria-toolbar"><input className="stt-search" aria-label="마스킹 기준 검색" value={query} onChange={e=>setQuery(e.target.value)} placeholder="기준명 · 유형 · 검사식 검색"/><div className="stt-actions">{token&&<button className="stt-button" onClick={logout}>편집 인증 해제</button>}<button className="stt-button primary" onClick={()=>edit(null)}>기준 항목 추가</button></div></div><div className="stt-table-wrap"><table><thead><tr><th>적용</th><th>기준 항목</th><th>유형</th><th>구분</th><th>방식</th></tr></thead><tbody>{filtered.map(r=><tr key={r.id}><td><button className={'stt-rule-state '+(r.enabled?'on':'')} onClick={()=>{if(!token){requireAdmin();return}setToggle(r);setReason('')}}>{r.enabled?'ON':'OFF'}</button></td><td><button className="stt-link-button" onClick={()=>setView(r)}>{r.name}</button><RuleSource rule={r} sources={sources}/></td><td>{r.category}</td><td>{r.builtin?'기본 기준':'사용자 기준'}</td><td>{r.kind==='regex'?'정규식':'키워드'}</td></tr>)}</tbody></table></div></Panel>
 {view&&<Dialog title={view.name} close={()=>setView(null)}><RuleSource rule={view} sources={sources}/><dl className="stt-rule-details">{[['유형','category'],['검사 방식','kind'],['검사식','pattern'],['치환','replacement'],['예시','example'],['적용 범위·한계','note'],['참고 분류','reference']].map(([name,key])=><React.Fragment key={key}><dt>{name}</dt><dd>{view[key]||'완전 삭제'}</dd></React.Fragment>)}</dl>{!view.builtin&&<div className="stt-actions"><button className="stt-button" onClick={()=>{setView(null);edit(view)}}>기준 항목 수정</button><button className="stt-button danger" onClick={()=>{setView(null);if(!token){requireAdmin();return}setReason('');setDeleting(view)}}>기준 항목 삭제</button></div>}</Dialog>}
 {editor&&<Dialog title={editor.id?'기준 항목 수정':'기준 항목 추가'} close={()=>{if(!saving)setEditor(null)}}><form className="stt-form" onSubmit={save}><fieldset className="stt-rule-editor" disabled={saving}>{[['기준명','name',70],['정보 유형','category',70],['검증용 가상 예시','example',10000],['적용 범위·한계','note',1000]].map(([label,key,max])=><label className="stt-field" key={key}>{label}<input value={editor[key]} maxLength={max} onChange={e=>setEditor(old=>({...old,[key]:e.target.value}))} required={key==='name'}/></label>)}<label className="stt-field">검사 방식<select value={editor.kind} onChange={e=>setEditor(old=>({...old,kind:e.target.value}))}><option value="literal">키워드</option><option value="regex">정규식</option></select></label><label className="stt-field">키워드 / 검사식<textarea rows={3} maxLength={1000} value={editor.pattern} onChange={e=>setEditor(old=>({...old,pattern:e.target.value}))} required/></label><label className="stt-field">치환 방식<select value={editor.replacement} onChange={e=>setEditor(old=>({...old,replacement:e.target.value}))}><option value="***">***</option><option value="">완전 삭제</option></select></label><label className="stt-field">변경 사유<input value={reason} onChange={e=>setReason(e.target.value)} required maxLength={2000}/></label><label><input type="checkbox" checked={editor.enabled} onChange={e=>setEditor(old=>({...old,enabled:e.target.checked}))}/>이 기준을 ON으로 적용</label></fieldset>{issues?.issues.length>0&&<ul className="stt-duplicate-issues" aria-label="저장을 차단한 중복 기준">{issues.issues.map((issue,i)=><li key={issue.id+'-'+i}><b>{issue.name}</b> · {issue.reason}{issue.conflict?' · 치환 표현 충돌':''}</li>)}</ul>}<Notice error>{formError||error}</Notice><p className="stt-help">저장 시 자동 중복 검사 · 중복 항목은 저장할 수 없습니다.</p><div className="stt-actions"><button className="stt-button primary" disabled={saving||!!issues?.issues.length}>{saving?'중복 확인·저장 중…':'기준 저장'}</button></div></form></Dialog>}
 {deleting&&<Dialog title="기준 항목 삭제" close={()=>{if(!deleteBusy)setDeleting(null)}}><form className="stt-form" onSubmit={async e=>{e.preventDefault();if(deleteBusy)return;setDeleteBusy(true);try{await action('rules/delete',{id:deleting.id,reason});setDeleting(null);await refresh();setMessage('기준을 삭제했습니다. 다음 검사부터 적용됩니다.')}catch{}finally{setDeleteBusy(false)}}}><p><strong>{deleting.name}</strong> 기준을 삭제하시겠습니까?</p><p className="stt-help">다음 검사부터 이 기준을 사용하지 않습니다. 기존 검사 결과와 수정 이력은 유지됩니다.</p><label className="stt-field">삭제 사유<input value={reason} onChange={e=>setReason(e.target.value)} maxLength={2000} required disabled={deleteBusy}/></label><Notice error>{error}</Notice><div className="stt-actions"><button type="button" className="stt-button" disabled={deleteBusy} onClick={()=>setDeleting(null)}>취소</button><button className="stt-button danger" disabled={deleteBusy||!reason.trim()}>{deleteBusy?'삭제 중…':'삭제'}</button></div></form></Dialog>}
 {toggle&&<Dialog title={toggle.name+' 적용 변경'} close={()=>setToggle(null)}><form className="stt-form" onSubmit={async e=>{e.preventDefault();try{await action('rules/toggle',{id:toggle.id,reason});setToggle(null);await refresh()}catch{}}}><p>{toggle.enabled?'OFF':'ON'}으로 변경합니다.</p><label className="stt-field">변경 사유<input value={reason} onChange={e=>setReason(e.target.value)} required maxLength={2000}/></label><Notice error>{error}</Notice><button className="stt-button primary">변경 저장</button></form></Dialog>}
 </>;
}

function MenuExecutionHistory({menu,title,onSelect}){
 const [data,setData]=useState(null),[offset,setOffset]=useState(0),[query,setQuery]=useState(''),[error,setError]=useState('');
 useEffect(()=>{let live=true,timer;async function load(){try{const value=await request('/history?'+new URLSearchParams({menu,offset,q:query}));if(live){setData(value);setError('')}}catch(e){if(live)setError(e.message)}finally{if(live)timer=setTimeout(load,5000)}}load();return()=>{live=false;clearTimeout(timer)}},[menu,offset,query]);
 const historyTitle=menu==='master'?'기준 항목 수정 이력':title+' 실행 이력';
 const statuses={running:'처리 중',complete:'완료',cancelled:'취소',failed:'실패',waiting:'대기'};
 return <div className="stt-menu-history"><Panel title={historyTitle}><input className="stt-search" value={query} onChange={e=>{setQuery(e.target.value);setOffset(0)}} placeholder="이력 검색" aria-label={historyTitle+' 검색'}/><Notice error>{error}</Notice><div className="stt-table-wrap"><table><caption className="screen-reader">{historyTitle}</caption><thead><tr><th>시각</th><th>작업</th><th>건수</th><th>상태</th>{menu!=='master'&&<th>결과</th>}</tr></thead><tbody>{data?.records.map((r,i)=><tr key={r.id||r.at+'-'+i}><td>{String(r.at).replace('T',' ').slice(0,19)}</td><td>{r.action}</td><td>{r.count??'—'}</td><td>{statuses[r.status]||r.status||'—'}</td>{menu!=='master'&&<td>{r.id&&['complete','cancelled'].includes(r.status)?<button className="stt-link-button" onClick={()=>onSelect(r.id)}>결과 보기</button>:r.status==='running'?'진행 중':'—'}</td>}</tr>)}{data&&!data.records.length&&<tr><td colSpan={menu==='master'?4:5} className="stt-history-empty">이 메뉴의 실행 이력이 없습니다.</td></tr>}</tbody></table></div><Pager offset={offset} total={data?.total||0} onChange={setOffset}/></Panel></div>;
}
function EmployeeInstaller({meta,title,screen}){
 return <main className="stt-main"><div className="page-head"><div><span className="eyebrow">STT PRIVACY GUARD</span><h1>{title}</h1><p className="intro">내 PC에서 안전하게 문서를 검사하세요.</p></div>{['folder','single'].includes(screen)&&<InstallerDownload ready={meta.installer_ready}/>}</div><Panel title="직원용 프로그램 다운로드"><p>사내 업로드 차단 정책으로 웹사이트에 파일을 올릴 수 없어, 직원은 설치 파일을 내려받아 본인 PC에서 직접 검사합니다.</p><p className="stt-help">웹의 로컬 경로 입력 검사는 서버 PC 관리자 전용입니다. 다른 직원 PC의 파일 경로는 서버에서 읽을 수 없습니다.</p>{meta.installer_ready?<a className="stt-button primary" href={API+'/download?kind=installer'} download>STTPrivacyGuard 1.4.3 설치 파일 다운로드</a>:<Notice>설치 파일 다운로드는 서버 업데이트 후 사용할 수 있습니다.</Notice>}<ol className="stt-help-list"><li>설치 파일을 내려받아 실행합니다.</li><li>본인 PC에서 검사할 폴더 또는 파일을 선택합니다.</li><li>검사 후 생성된 수정본을 확인하고 최종 검토합니다.</li></ol><p className="stt-help">검사 문서는 웹 서버에 업로드하지 않습니다.</p></Panel></main>;
}
