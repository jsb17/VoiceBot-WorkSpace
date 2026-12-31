import React from 'react';

const date=value=>value?new Intl.DateTimeFormat('ko-KR',{timeZone:'Asia/Seoul',dateStyle:'medium',timeStyle:'medium'}).format(new Date(value)):'확인 기록 없음';
export default function CriteriaDocuments({data,api}){
 const files=data?.files||[],refresh=data?.refresh||{},updating=refresh.status==='updating';
 return <section id="qm-setting-criteria" role="tabpanel" aria-labelledby="qm-tab-criteria"><h3>검수 기준 문서</h3><p className="qm-help">대화 품질 검수 시 아래의 기준 문서를 기반으로 대화가 잘 되었는지를 평가합니다.</p>
 <div className={'qm-criteria-refresh '+(refresh.status==='failed'?'failed':'')} role="status"><strong>{updating?'기준 문서 갱신 중…':refresh.status==='failed'?'⛔ 최근 기준 갱신 실패':data?.current_verified?'최신 기준 문서 적용됨':'다운로드 확인 필요'}</strong><span>최근 갱신 완료 · {date(refresh.last_success_at)}</span>{refresh.status==='failed'&&<p>{refresh.error} 기존 문서는 보존되며, 다음 검수 시작 시 다시 갱신합니다.</p>}</div>
 {files.length?<ul className="qm-criteria-files">{files.map(file=><li key={file.name}><div><strong>{file.label||file.name.split('/').pop()}</strong><small>{file.name.split('/').pop()} · {(file.bytes/1024).toLocaleString('ko-KR',{maximumFractionDigits:1})} KB</small><small>{file.kind?(file.verified?'사이트 다운로드 · '+date(file.downloaded_at)+(file.content_changed===false?' · 이전과 동일한 내용':''):'사이트 다운로드 기록 확인 필요'):'로컬 기준 파일 · '+date(file.updated_at*1000)}</small></div><a className="qm-button" href={api+'/download?'+new URLSearchParams({kind:'criterion',file:file.name})} download aria-label={file.name.split('/').pop()+' 다운로드'}><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true"><path d="M12 3v12m-5-5 5 5 5-5M4 16v5h16v-5"/></svg>다운로드</a></li>)}</ul>:<p>설정된 기준 문서가 없습니다.</p>}</section>
}
