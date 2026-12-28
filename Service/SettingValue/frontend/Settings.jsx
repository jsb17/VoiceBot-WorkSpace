import React,{useEffect,useRef,useState} from 'react';

const API='/setting-value/api';
const screenHeaders={
 current:{title:'현재 설정',description:'검수기와 상용기에 현재 적용된 설정값을 확인하고 변경할 수 있습니다.'},
 history:{title:'변경 이력',description:'환경별 설정 변경 내역을 확인하고 당시 설정을 직전 기록과 비교할 수 있습니다.'},
 definitions:{title:'설정 항목 안내',description:'설정 항목별 분류와 상담 흐름, 기능 및 관리 기준을 확인할 수 있습니다.'}
};

const groups=[
 {name:'기본 정보',code:'BASIC',fields:[['B','변경일시'],['C','환경'],['D','테스트 경로']]},
 {name:'STT 음성인식',code:'SPEECH TO TEXT',fields:[['E','Barge-in 사용 여부'],['F','Barge-in 입력값'],['G','Barge-in 잡음필터'],['H','최대발화수집시간'],['I','SPD (묵음대기)'],['J','NER 이름'],['K','NER 주소'],['L','NER 시리얼 넘버']]},
 {name:'LLM 판단/응답',code:'LANGUAGE MODEL',fields:[['M','LLM 모델']]},
 {name:'TTS 음성출력',code:'TEXT TO SPEECH',fields:[['N','TTS 화자'],['O','Rate'],['P','Pitch'],['Q','Volume']]},
 {name:'변경정보',code:'CHANGE',fields:[['R','변경 영역'],['S','변경 항목'],['T','변경 전 → 후'],['U','변경 사유 (원문)']]},
 {name:'관리정보',code:'MANAGEMENT',fields:[['V','작성자'],['W','상태'],['X','비고 / 확인사항']]}
];
const empty=v=>v===null||v===undefined||v==='';
const date=v=>v?String(v).replace('T',' ').slice(0,16):'일시 미기재';
const ordered=(data,env)=>data.records.filter(r=>r.C===env).sort((a,b)=>String(b.B||'').localeCompare(String(a.B||''))||Number(b.A)-Number(a.A));
async function request(path,options={}){
 const controller=new AbortController(),timer=setTimeout(()=>controller.abort(),15000);
 try{const response=await fetch(API+path,{cache:'no-store',...options,signal:controller.signal});const data=await response.json();if(!response.ok)throw Error(data.error||'데이터 요청을 완료하지 못했습니다.');return data;}finally{clearTimeout(timer)}
}
function Value({v,k}){return empty(v)?<span className="empty">미기재</span>:v==='on'||v==='off'?<span className={'value '+v}>{v.toUpperCase()}</span>:<>{k==='Q'&&typeof v==='number'?v.toFixed(1):String(v)}</>}
function Badge({status}){return <span className={'badge '+(status==='검증완료'?'':'warn')}>{status||'미기재'}</span>}
function Card({group,r,previous}){
 const changed=k=>previous&&JSON.stringify(previous[k]??null)!==JSON.stringify(r[k]??null)?'changed':'';
 let body;
 if(group.code==='BASIC')body=<dl>{group.fields.map(([k,label])=><div key={k}><dt>{label}</dt><dd>{k==='B'?date(r[k]):<Value v={r[k]} k={k}/>}</dd></div>)}</dl>;
 else if(group.code==='LANGUAGE MODEL')body=<div className="model-block"><div className={'model-name '+changed('M')}><Value v={r.M}/></div><p className="model-caption">응답 생성에 사용하는 모델</p></div>;
 else if(['CHANGE','MANAGEMENT'].includes(group.code))body=<div className="note-fields">{group.fields.map(([k,label])=><div key={k} className={'note-field '+changed(k)}><b>{label}</b><p>{k==='W'?<Badge status={r[k]}/>:<Value v={r[k]} k={k}/>}</p></div>)}</div>;
 else body=<div className="fields">{group.fields.map(([k,label])=><dl key={k} className={'kv '+changed(k)}><dt>{label}</dt><dd><Value v={r[k]} k={k}/></dd></dl>)}</div>;
 return <article className={'card '+(group.code==='BASIC'?'basic span-all':'')} aria-label={group.name}><div className="card-head"><h3>{group.name}</h3><span className="sub">{group.code}</span></div>{body}</article>;
}
function Cards({r,previous}){return <div className="grid"><Card group={groups[0]} r={r} previous={previous}/><Card group={groups[1]} r={r} previous={previous}/><div className="stack"><Card group={groups[2]} r={r} previous={previous}/><Card group={groups[3]} r={r} previous={previous}/></div><Card group={groups[4]} r={r} previous={previous}/><Card group={groups[5]} r={r} previous={previous}/></div>}
function Modal({title,subtitle,close,children,id}){
 const ref=useRef(null);
 useEffect(()=>{ref.current.showModal();const el=ref.current;return()=>el.close()},[]);
 return <dialog ref={ref} onCancel={e=>{e.preventDefault();close()}} aria-labelledby={id}><div className="dialog-head"><div><h2 id={id}>{title}</h2><p>{subtitle}</p></div><button type="button" className="close" onClick={close}>닫기</button></div>{children}</dialog>;
}
function History({list,onDetail,environment}){
 const [query,setQuery]=useState(''),[area,setArea]=useState(''),[status,setStatus]=useState(''),[sort,setSort]=useState('desc'),[menu,setMenu]=useState(false);
 const sortRef=useRef(null),sortButton=useRef(null);
 useEffect(()=>{const dismiss=e=>{if(!sortRef.current?.contains(e.target))setMenu(false)};document.addEventListener('click',dismiss);return()=>document.removeEventListener('click',dismiss)},[]);
 const filtered=(sort==='asc'?[...list].reverse():list).filter(r=>(!query||Object.values(r).join(' ').toLowerCase().includes(query.trim().toLowerCase()))&&(!area||String(r.R||'').includes(area))&&(!status||String(r.W||'').includes(status)));
 return <section id="history" className="section"><div className="section-head"><h2>{environment} 변경 이력<span className="count">{list.length}건</span></h2></div><div className="card"><div className="filters"><label className="search"><span className="screen-reader">변경 이력 검색</span><input type="search" value={query} onChange={e=>setQuery(e.target.value)} placeholder="변경 항목, 설정값, 사유, 작성자 검색"/></label><label><span className="screen-reader">변경 영역</span><select value={area} onChange={e=>setArea(e.target.value)}><option value="">전체 영역</option>{['STT','LLM','TTS','초기 설정'].map(v=><option key={v}>{v}</option>)}</select></label><label><span className="screen-reader">검증 상태</span><select value={status} onChange={e=>setStatus(e.target.value)}><option value="">전체 상태</option><option>검증완료</option><option>검증중</option><option value="미확인">검증상태 미확인</option></select></label><button className="secondary" onClick={()=>{setQuery('');setArea('');setStatus('')}}>초기화</button></div>
 <div className="table-wrap"><table><caption className="screen-reader">선택한 환경의 전체 설정 이력</caption><thead><tr><th aria-sort={sort==='desc'?'descending':'ascending'}><div className="date-header">변경일시<div className="sort-control" ref={sortRef}><button ref={sortButton} id="sort-toggle" aria-label={'변경일시 정렬: '+(sort==='desc'?'최신순':'오래된 순')} aria-haspopup="menu" aria-expanded={menu} onClick={()=>setMenu(!menu)}>▿</button>{menu&&<div id="sort-menu" role="menu" aria-label="변경일시 정렬" onKeyDown={e=>{if(e.key==='Escape'){setMenu(false);sortButton.current.focus()}if(['ArrowUp','ArrowDown'].includes(e.key)){e.preventDefault();const buttons=[...e.currentTarget.querySelectorAll('button')];buttons[(buttons.indexOf(document.activeElement)+1)%buttons.length].focus()}}}>{[['desc','최신순'],['asc','오래된 순']].map(([v,label])=><button role="menuitemradio" aria-checked={v===sort} key={v} autoFocus={v===sort} onClick={()=>{setSort(v);setMenu(false);sortButton.current.focus()}}>{label}</button>)}</div>}</div></div></th><th>영역</th><th>변경 항목 / 전후 값</th><th>작성자</th><th>상태</th><th>설정 상세</th></tr></thead><tbody>{filtered.map(r=><tr key={r._row}><td className="date">{date(r.B)}</td><td>{r.R||'미기재'}</td><td><div className="change-name">{r.S||'미기재'}</div><div className="change-text">{r.T||'미기재'}</div></td><td>{r.V||'미기재'}</td><td><Badge status={r.W}/></td><td><button className="link-btn" onClick={()=>onDetail(r)} aria-label={date(r.B)+' 설정 상세 보기'}>상세 보기</button></td></tr>)}{!filtered.length&&<tr><td colSpan="6" className="no-results">조건에 맞는 이력이 없습니다.</td></tr>}</tbody></table></div></div></section>;
}
function Definitions({definitions}){return <section className="section"><div className="card table-wrap definition"><table><caption className="screen-reader">설정 항목별 기능과 관리 기준</caption><thead><tr>{['항목','분류','상담 흐름','기능 / 관리 기준','이력 내 값'].map(v=><th scope="col" key={v}>{v}</th>)}</tr></thead><tbody>{definitions.map((r,i)=><tr key={i}>{['C','B','A','D','E'].map(k=><td key={k}>{k==='C'&&<span aria-hidden="true">✅ </span>}{r[k]??'미기재'}</td>)}</tr>)}</tbody></table></div></section>}
const requestId=()=>Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,'0')).join('');
const fieldValue=(key,v)=>v.trim()===''?null:['F','G','O','P','Q'].includes(key)&&Number.isFinite(Number(v))?Number(v):v.trim();
function Editor({environment,data,onData,close,onSaved}){
 const [draft,setDraft]=useState(null),[error,setError]=useState(''),[busy,setBusy]=useState(false),[loading,setLoading]=useState(true);
 const [author,setAuthor]=useState(''),[reason,setReason]=useState(''),[note,setNote]=useState(''),[status,setStatus]=useState('변경 적용 (검증상태 미확인)');
 const csrf=useRef(''),saving=useRef(false),active=useRef(true);
 async function load(){setLoading(true);setError('');try{const session=await request('/session');const next=await request('/settings');if(!active.current)return;csrf.current=session.csrf;onData(next);const base=ordered(next,environment)[0];if(!base)throw Error('수정할 기준 기록이 없습니다.');setDraft({base,revision:next.revision,id:requestId(),fields:Object.fromEntries([... 'DEFGHIJKLMNOPQ'].map(k=>[k,String(base[k]??'')]))})}catch(e){if(active.current)setError(e.message)}finally{if(active.current)setLoading(false)}}
 useEffect(()=>{active.current=true;load();return()=>{active.current=false}},[]);
 const changes=draft?groups.slice(0,4).flatMap(g=>g.fields).filter(([k])=>k in draft.fields&&fieldValue(k,draft.fields[k])!==(draft.base[k]??null)):[];
 async function save(e){e.preventDefault();if(saving.current||!draft)return;saving.current=true;setBusy(true);setError('');try{const session=await request('/session');csrf.current=session.csrf;const result=await request('/settings',{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':csrf.current},body:JSON.stringify({environment,base_revision:draft.revision,request_id:draft.id,fields:Object.fromEntries(Object.entries(draft.fields).map(([k,v])=>[k,fieldValue(k,v)])),author:author.trim(),reason:reason.trim(),note:note.trim(),status})});onData(result.data);onSaved();close()}catch(e){setError(e.name==='AbortError'?'저장 결과를 확인하지 못했습니다. 같은 내용으로 다시 저장하면 중복 기록을 방지합니다.':e.message)}finally{saving.current=false;setBusy(false)}}
 const dismiss=()=>{if(!saving.current)close()};
 return <Modal id="edit-title" title={environment+' 설정 변경'} subtitle="저장하면 원본 엑셀의 마지막에 변경 이력 한 행을 추가합니다." close={dismiss}><form onSubmit={save}><div className="dialog-body"><div className="basis">관리대장에 기록하는 기능입니다. 실제 보이스봇 서버 설정은 별도로 적용해야 합니다.</div>{loading&&<p role="status">최신 설정을 불러오는 중입니다.</p>}{draft&&!loading&&<>{groups.slice(0,4).map(g=>{const fields=g.fields.filter(([k])=>k in draft.fields);return <fieldset className="edit-group" key={g.code} disabled={busy}><legend>{g.name}</legend><div className="edit-grid">{fields.map(([k,label])=><label key={k} htmlFor={'field-'+k}>{label}{['E','J','K','L'].includes(k)?<select id={'field-'+k} value={draft.fields[k]} onChange={e=>setDraft({...draft,fields:{...draft.fields,[k]:e.target.value}})}><option value="">미기재</option><option value="on">ON</option><option value="off">OFF</option></select>:<input id={'field-'+k} type={['F','O','P','Q'].includes(k)?'number':'text'} min="0" step="any" maxLength="300" value={draft.fields[k]} onChange={e=>setDraft({...draft,fields:{...draft.fields,[k]:e.target.value}})}/>}</label>)}</div></fieldset>})}<fieldset className="edit-group" disabled={busy}><legend>변경정보</legend><label className="wide">변경 사유 <span className="required">필수</span><textarea required maxLength="2000" rows="3" placeholder="설정을 변경하는 이유를 입력해 주세요." value={reason} onChange={e=>setReason(e.target.value)}/></label><div className="change-review"><h3>변경 예정 항목</h3>{changes.length?changes.map(([k,label])=><div className="review-line" key={k}><b>{label}</b>{String(draft.base[k]??'미기재')} → {String(fieldValue(k,draft.fields[k])??'미기재')}</div>):<span className="quiet">설정값을 바꾸면 변경 전후 값이 표시됩니다.</span>}</div></fieldset><fieldset className="edit-group" disabled={busy}><legend>관리정보</legend><div className="edit-grid"><label>작성자 <span className="required">필수</span><input required maxLength="80" autoComplete="name" placeholder="작성자 이름" value={author} onChange={e=>setAuthor(e.target.value)}/></label><label>상태<select value={status} onChange={e=>setStatus(e.target.value)}>{['변경 적용 (검증상태 미확인)','검증중','검증완료'].map(v=><option key={v}>{v}</option>)}</select></label><label className="wide">비고 / 확인사항<textarea maxLength="2000" rows="2" value={note} onChange={e=>setNote(e.target.value)}/></label></div></fieldset></>}{draft&&draft.revision!==data.revision&&<div className="refresh-error" role="status">다른 변경이 감지됐습니다. 작성 중인 값은 유지됩니다. 저장 전 최신값 다시 불러오기를 눌러 변경 내용을 확인해 주세요.</div>}{error&&<div className="edit-error" role="alert">{error}</div>}</div><div className="edit-bottom"><button className="secondary" type="button" disabled={busy||loading} onClick={load}>최신값 다시 불러오기</button><span className="edit-spacer"/><button className="secondary" type="button" disabled={busy} onClick={dismiss}>취소</button><button className="primary" type="submit" disabled={busy||loading||!draft}>{busy?'저장 중…':'이력 추가하고 저장'}</button></div></form></Modal>;
}
export default function Settings({screen}){
 const header=screenHeaders[screen]||screenHeaders.current;
 const [downloading,setDownloading]=useState(false),[downloadError,setDownloadError]=useState('');
 const downloadPending=useRef(false);
 async function downloadWorkbook(){
  if(downloadPending.current)return;
  downloadPending.current=true;setDownloading(true);setDownloadError('');
  const controller=new AbortController(),timeout=setTimeout(()=>controller.abort(),30000);
  try{
   const response=await fetch(API+'/workbook',{cache:'no-store',signal:controller.signal});
   if(!response.ok){const failure=await response.json().catch(()=>({}));throw Error(failure.error||'엑셀을 다운로드하지 못했습니다.');}
   const blob=await response.blob();
   let filename='환경별설정값관리_하이텔레서비스.xlsx';
   const disposition=response.headers.get('Content-Disposition')||'';
   const encoded=/filename\*=UTF-8''([^;]+)/i.exec(disposition);
   if(encoded){try{filename=decodeURIComponent(encoded[1]);}catch{}}
   const url=URL.createObjectURL(blob),link=document.createElement('a');
   link.href=url;link.download=filename;document.body.append(link);link.click();link.remove();
   setTimeout(()=>URL.revokeObjectURL(url),30000);
  }catch(error){setDownloadError(error.name==='AbortError'?'다운로드 요청 시간이 초과됐습니다. 다시 시도해 주세요.':error.message);}
  finally{clearTimeout(timeout);downloadPending.current=false;setDownloading(false);}
 }

 const [data,setData]=useState(null),[environment,setEnvironment]=useState('상용기'),[error,setError]=useState(''),[detail,setDetail]=useState(null),[editing,setEditing]=useState(false),[toast,setToast]=useState(false);
 const revision=useRef('');
 const update=next=>{if(next.revision!==revision.current){revision.current=next.revision;setData(next);setDetail(null)}};
 useEffect(()=>{let alive=true,timer;async function poll(){try{const next=await request('/settings');if(!alive)return;if(!Array.isArray(next.records)||!Array.isArray(next.definitions))throw Error();update(next);setError('')}catch{if(alive)setError('원본 데이터 갱신에 실패했습니다. 마지막으로 불러온 값을 표시합니다.')}finally{if(alive)timer=setTimeout(poll,2000)}}poll();return()=>{alive=false;clearTimeout(timer)}},[]);
 useEffect(()=>{if(!toast)return;const timer=setTimeout(()=>setToast(false),6000);return()=>clearTimeout(timer)},[toast]);
 useEffect(()=>{setDetail(null)},[screen,environment]);
 const list=data?ordered(data,environment):[],latest=list[0],previous=detail?list[list.findIndex(r=>r._row===detail._row)+1]:null;
 return <main><div className="page-head"><div><span className="eyebrow">ENVIRONMENT SETTINGS</span><h1>{header.title}</h1><p className="intro">{header.description}</p></div>{['current','history'].includes(screen)&&<button type="button" className="secondary excel-download" onClick={downloadWorkbook} disabled={downloading} aria-busy={downloading}><svg viewBox="0 0 24 24" width="19" height="19" aria-hidden="true"><rect x="4" y="3" width="16" height="18" rx="2"/><path d="M4 9h16M4 15h16M10 9v12"/></svg>{downloading?'다운로드 중…':'엑셀 다운로드'}</button>}</div>{downloadError&&<div className="edit-error download-error" role="alert">{downloadError}</div>}
 {screen!=='definitions'&&<div className="tabs" role="tablist" aria-label="서버 환경">{['검수기','상용기'].map((env,i)=><button className="tab" role="tab" key={env} id={i===0?'tab-test':'tab-prod'} aria-selected={environment===env} tabIndex={environment===env?0:-1} aria-controls="environment-panel" onClick={()=>setEnvironment(env)} onKeyDown={e=>{if(['ArrowLeft','ArrowRight','Home','End'].includes(e.key)){e.preventDefault();const next=e.key==='Home'?'검수기':e.key==='End'?'상용기':environment==='검수기'?'상용기':'검수기';setEnvironment(next);document.getElementById(next==='검수기'?'tab-test':'tab-prod').focus()}}}>{env}<small>{i===0?'TEST':'PRODUCTION'}</small></button>)}</div>}
 {!data?<p role="status" className="no-results">{error?'데이터를 불러오지 못했습니다. 서버와 기준 엑셀을 확인해 주세요.':'설정을 불러오는 중입니다.'}</p>:screen==='definitions'?<Definitions definitions={data.definitions}/>:<div id="environment-panel" role="tabpanel" aria-labelledby={environment==='검수기'?'tab-test':'tab-prod'}>{screen==='history'?<History key={environment} environment={environment} list={list} onDetail={setDetail}/>:<section className="section"><div className="env-heading"><div className="heading-inline"><h2>{environment} 현재 설정</h2>{latest&&<Badge status={latest.W}/>}</div><div className="current-actions"><span className="quiet">{latest?'최종 기록 '+date(latest.B):''}</span><button className="primary" onClick={()=>setEditing(true)} disabled={!latest}>설정 변경</button></div></div>{latest?<Cards r={latest}/>:<p className="no-results">이 환경에 등록된 기록이 없습니다.</p>}</section>}</div>}
 {error&&<div className="refresh-error" role="status">{error}</div>}{detail&&<Modal id="detail-title" title={environment+' 설정 상세'} subtitle={date(detail.B)} close={()=>setDetail(null)}><div className="dialog-body"><div className="basis">{previous?<>직전 기록 <strong>{date(previous.B)}</strong> 대비 달라진 값을 초록색으로 표시합니다.</>:'최초 등록 기록입니다. 비교할 이전 기록이 없습니다.'}</div><Cards r={detail} previous={previous}/></div></Modal>}
 {editing&&data&&<Editor environment={environment} data={data} onData={update} close={()=>setEditing(false)} onSaved={()=>{setError('');setToast(true)}}/>}{toast&&<div className="save-toast" role="status">엑셀에 이력을 추가하고 현재 설정을 업데이트했습니다.</div>}
 </main>;
}
