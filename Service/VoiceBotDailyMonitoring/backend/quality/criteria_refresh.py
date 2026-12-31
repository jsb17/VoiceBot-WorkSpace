"""Download and validate both reference books before replacing the active pair."""
from datetime import datetime
import hashlib
import json
import secrets
import os
from pathlib import Path
import tempfile
from .documents import Criteria

from .criteria_files import FILES,LEGACY,current_path,state,safe_filename
from .store import now
DOWNLOADS={'usecase':('/codes?kind=usecase&key=A001','유즈케이스 엑셀'),'intent':('/codes?kind=intent&key=FAULT','의도/세부의도 엑셀')}

def atomic_write(path,data):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    fd,name=tempfile.mkstemp(dir=path.parent,suffix='.tmp');temp=Path(name)
    try:
        with os.fdopen(fd,'wb') as stream:stream.write(data);stream.flush();os.fsync(stream.fileno())
        os.replace(temp,path)
    finally:temp.unlink(missing_ok=True)

def refresh(repo,collector,cancel,clock=now):
    sources={key:current_path(repo.root,key) for key in FILES}
    originals={key:path.read_bytes() if path.exists() else None for key,path in sources.items()}
    old_state=state(repo.root);attempt=clock().isoformat();state_path=repo.root/'criteria-refresh.json'
    def save_state(value):atomic_write(state_path,json.dumps(value,ensure_ascii=False,indent=2).encode('utf-8'))
    save_state({**old_state,'status':'updating','last_attempt_at':attempt,'error':''})
    try:
        with tempfile.TemporaryDirectory(prefix='criteria-refresh-',dir=repo.root) as folder:
            stage=Path(folder);base=stage/'eval/base_doc';base.mkdir(parents=True);downloads={}
            for kind,name in FILES.items():
                control=getattr(collector,'execution',None)
                if control and not control.finished:
                    control.update('criteria','보이스봇 사이트 · '+('유즈케이스' if kind=='usecase' else '의도/세부의도')+' 기준 문서 다운로드 중');control.checkpoint()
                if cancel.is_set():raise InterruptedError('기준 갱신을 취소했습니다.')
                downloads[kind]=collector.call('criteria_download',criterion=kind,path=str(base/name),cancel=cancel) or {}
            names={key:safe_filename(downloads[key].get('source_name') or FILES[key]) for key in FILES}
            if len(set(names.values()))!=len(names):raise ValueError('두 기준 문서의 다운로드 파일명이 같아 저장을 중단했습니다.')
            targets={key:repo.root/'eval/base_doc'/name for key,name in names.items()}
            previous={key:path.read_bytes() if path.exists() else None for key,path in targets.items()}
            validated=Criteria(stage)
            if not validated.case_codes:raise ValueError('새 유즈케이스 기준이 비어 있습니다.')
            intents=[r for r in validated.core if r.get('sheet','').replace(' ','')=='세부의도']
            if not intents or not any(r['fields'].get('정의','').strip() for r in intents):raise ValueError('새 세부 의도 시트에 정의가 없습니다.')
            if any('코드' in r['fields'] for r in intents):raise ValueError('세부 의도 코드 열 제외 검증 실패')
            if cancel.is_set():raise InterruptedError('기준 갱신을 취소했습니다.')
            for key,path in targets.items():
                actual=path.read_bytes() if path.exists() else None
                active=sources[key].read_bytes() if sources[key].exists() else None
                if actual!=previous[key] or active!=originals[key]:raise ValueError('다운로드 도중 기준 파일이 변경되었습니다. 기존 파일을 유지합니다.')
            stamp=clock().strftime('%Y%m%d-%H%M%S-%f')+'-'+secrets.token_hex(3);backup=repo.root/'criteria-history'/stamp
            for key,raw in originals.items():
                if raw is not None:atomic_write(backup/sources[key].name,raw)
            for key,raw in previous.items():
                if raw is not None and targets[key]!=sources[key]:atomic_write(backup/'displaced'/targets[key].name,raw)
            atomic_write(backup/'previous-refresh.json',json.dumps(old_state,ensure_ascii=False).encode('utf-8'))
            changed=[]
            try:
                for key,path in targets.items():
                    atomic_write(path,(base/FILES[key]).read_bytes());changed.append(key)
                completed=clock().isoformat();records={}
                for key,path in targets.items():
                    raw=path.read_bytes();value=downloads[key] if isinstance(downloads[key],dict) else {}
                    records[key]={'name':path.relative_to(repo.root).as_posix(),'sha256':hashlib.sha256(raw).hexdigest(),'bytes':len(raw),
                                  'source_name':path.name,'downloaded_at':completed,'content_changed':raw!=originals[key]}
                retired=(set(old_state.get('retired_names',[]))|set(FILES.values())|set(LEGACY.values())|{p.name for p in sources.values()})-set(names.values())
                save_state({'status':'success','last_attempt_at':attempt,'last_success_at':completed,'error':'','files':records,'retired_names':sorted(retired),'backup':backup.relative_to(repo.root).as_posix()})
            except BaseException:
                for key in changed:
                    if previous[key] is None:targets[key].unlink(missing_ok=True)
                    else:atomic_write(targets[key],previous[key])
                raise
            # Keep dated originals in history; never use both old and current definitions.
            for name in retired:
                try:safe_filename(name)
                except ValueError:continue
                old=repo.root/'eval/base_doc'/name
                if old.exists():
                    try:
                        retired_folder=backup/'retired';retired_folder.mkdir(parents=True,exist_ok=True);os.replace(old,retired_folder/name)
                    except OSError:repo.log('legacy_criteria_retained',name=name)
            return {'files':list(records.values()),'refreshed_at':completed,'usecase_count':len(validated.case_codes),'intent_count':len(intents),'backup':backup.relative_to(repo.root).as_posix()}
    except BaseException as error:
        try:save_state({**old_state,'status':'failed','last_attempt_at':attempt,'error':str(error)[:500] if isinstance(error,(ValueError,InterruptedError)) else '기준 문서 갱신 실패: '+type(error).__name__})
        except OSError:repo.log('criteria_refresh_state_save_failed',error_type=type(error).__name__)
        raise
