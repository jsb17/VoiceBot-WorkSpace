"""Canonical active reference names and verified download metadata."""
import hashlib,json
import re
from pathlib import Path

FILES={'usecase':'유즈케이스 정의.xlsx','intent':'코드관리_세부 의도.xlsx'}
LEGACY={'usecase':'유즈케이스 정의_20261211.xlsx','intent':'코드관리_세부 의도_20261210.xlsx'}
LABELS={'usecase':'유즈케이스 기준 문서','intent':'세부 의도 기준 문서'}

def safe_filename(value):
    if not isinstance(value,str) or not value or len(value)>200 or value!=value.strip() or re.search(r'[<>:"/\\|?*\x00-\x1f]',value) or value.startswith('~$') or not value.lower().endswith('.xlsx') or value.endswith((' ','.')):
        raise ValueError('사이트 기준 문서 파일명을 안전한 XLSX 파일명으로 확인하지 못했습니다.')
    if value.split('.')[0].upper() in {'CON','PRN','AUX','NUL',*(f'COM{i}' for i in range(1,10)),*(f'LPT{i}' for i in range(1,10))}:raise ValueError('사이트에서 사용할 수 없는 파일명을 반환했습니다.')
    return value

def recorded_path(root,kind):
    files=state(root).get('files',{});record=files.get(kind,{}) if isinstance(files,dict) else {}
    name=record.get('name','') if isinstance(record,dict) else ''
    if not isinstance(name,str) or not name.startswith('eval/base_doc/'):return None
    try:name=safe_filename(name.removeprefix('eval/base_doc/'))
    except ValueError:return None
    return Path(root)/'eval/base_doc'/name

def current_path(root,kind):
    recorded=recorded_path(root,kind)
    if recorded is not None:return recorded
    base=Path(root)/'eval/base_doc';canonical=base/FILES[kind];legacy=base/LEGACY[kind]
    return canonical if canonical.exists() or not legacy.exists() else legacy

def active_paths(root):
    base=Path(root)/'eval/base_doc'
    chosen={current_path(root,k).name for k in FILES}
    retired=state(root).get('retired_names',[])
    ignored=(set(FILES.values())|set(LEGACY.values())|{n for n in retired if isinstance(n,str)})-chosen
    managed=all(recorded_path(root,k) is not None for k in FILES)
    return [p for p in sorted(base.rglob('*')) if p.is_file() and p.suffix.lower() in ('.xlsx','.json') and not p.name.startswith('~$') and p.name not in ignored and (not managed or p.suffix.lower()=='.json' or p.name in chosen)]

def state(root):
    try:value=json.loads((Path(root)/'criteria-refresh.json').read_text(encoding='utf-8'))
    except (OSError,ValueError):return {'status':'unverified'}
    return value if isinstance(value,dict) else {'status':'unverified'}

def listing(root):
    root=Path(root);record=state(root);files=[];saved=record.get('files',{})
    if not isinstance(saved,dict):saved={}
    for path in active_paths(root):
        kind=next((k for k in FILES if path==current_path(root,k)),None);data=saved.get(kind,{}) if kind else {}
        if not isinstance(data,dict):data={}
        digest=hashlib.sha256(path.read_bytes()).hexdigest() if kind else None
        verified=bool(data.get('sha256') and data['sha256']==digest)
        files.append(dict(name=path.relative_to(root).as_posix(),label=LABELS.get(kind,path.name),kind=kind,
                          bytes=path.stat().st_size,updated_at=path.stat().st_mtime,downloaded_at=data.get('downloaded_at') if verified else None,
                          verified=verified,source_name=data.get('source_name','') if verified else '',
                          content_changed=data.get('content_changed') if verified else None))
    return dict(files=files,refresh=record,current_verified=all(any(f['kind']==k and f['verified'] for f in files) for k in FILES))
