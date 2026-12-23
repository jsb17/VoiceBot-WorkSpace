"""Download and validate both reference books before replacing the active pair."""
from datetime import datetime
import hashlib
import os
from pathlib import Path
import tempfile
from .documents import Criteria

FILES={'usecase':'유즈케이스 정의_20261211.xlsx','intent':'코드관리_세부 의도_20261210.xlsx'}
DOWNLOADS={'usecase':('/codes?kind=usecase&key=A001','유즈케이스 엑셀'),'intent':('/codes?kind=intent&key=FAULT','의도/세부의도 엑셀')}

def atomic_write(path,data):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    fd,name=tempfile.mkstemp(dir=path.parent,suffix='.tmp');temp=Path(name)
    try:
        with os.fdopen(fd,'wb') as stream:stream.write(data);stream.flush();os.fsync(stream.fileno())
        os.replace(temp,path)
    finally:temp.unlink(missing_ok=True)

def refresh(repo,collector,cancel):
    targets={key:repo.root/'eval/base_doc'/name for key,name in FILES.items()}
    originals={key:path.read_bytes() if path.exists() else None for key,path in targets.items()}
    with tempfile.TemporaryDirectory(prefix='criteria-refresh-',dir=repo.root) as folder:
        stage=Path(folder);base=stage/'eval/base_doc';base.mkdir(parents=True)
        for kind,name in FILES.items():
            if cancel.is_set():raise InterruptedError('기준 갱신을 취소했습니다.')
            collector.call('criteria_download',criterion=kind,path=str(base/name),cancel=cancel)
        validated=Criteria(stage)
        if not validated.case_codes:raise ValueError('새 유즈케이스 기준이 비어 있습니다.')
        intents=[r for r in validated.core if r.get('sheet','').replace(' ','')=='세부의도']
        if not intents or not any(r['fields'].get('정의','').strip() for r in intents):raise ValueError('새 세부 의도 시트에 정의가 없습니다.')
        if any('코드' in r['fields'] for r in intents):raise ValueError('세부 의도 코드 열 제외 검증 실패')
        if cancel.is_set():raise InterruptedError('기준 갱신을 취소했습니다.')
        for key,path in targets.items():
            if (path.read_bytes() if path.exists() else None)!=originals[key]:raise ValueError('다운로드 도중 기준 파일이 변경되었습니다. 기존 파일을 유지합니다.')
        stamp=datetime.now().strftime('%Y%m%d-%H%M%S-%f');backup=repo.root/'criteria-history'/stamp
        for key,raw in originals.items():
            if raw is not None:atomic_write(backup/FILES[key],raw)
        changed=[]
        try:
            for key,path in targets.items():
                raw=(base/FILES[key]).read_bytes();atomic_write(path,raw);changed.append(key)
        except BaseException:
            for key in changed:
                if originals[key] is None:targets[key].unlink(missing_ok=True)
                else:atomic_write(targets[key],originals[key])
            raise
        return {'files':[{'name':FILES[key],'sha256':hashlib.sha256(target.read_bytes()).hexdigest(),'bytes':target.stat().st_size} for key,target in targets.items()],
                'usecase_count':len(validated.case_codes),'intent_count':len(intents),'backup':backup.relative_to(repo.root).as_posix()}
