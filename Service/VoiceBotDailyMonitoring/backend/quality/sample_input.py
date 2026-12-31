"""Select whole conversations before joining/review; never truncate utterances."""
from datetime import datetime
from pathlib import Path
import os,secrets
from openpyxl import load_workbook
from .documents import read_calls
from .store import KST

def select_calls(path,day,version,limit=0,cutoff_at=''):
    parsed=read_calls(path,day,version if version!='all' else None)
    calls=parsed['calls']
    if cutoff_at:
        cutoff=datetime.fromisoformat(cutoff_at)
        if cutoff.tzinfo is None:raise ValueError('수집 기준 시각에 시간대가 없습니다.')
        eligible=[]
        for call in calls:
            raw=call['metadata'].get('시각','')
            try:stamp=datetime.fromisoformat(raw.replace('Z','+00:00'))
            except ValueError:raise ValueError('상담 시작 시각을 확인할 수 없어 현재 시각 기준 수집을 중단했습니다.') from None
            if stamp.tzinfo is None:stamp=stamp.replace(tzinfo=KST)
            if stamp<=cutoff:eligible.append(call)
        calls=eligible
    if limit:calls=[c for c in calls if c.get('has_dialogue')][:limit]
    if not calls:raise ValueError('선택한 날짜·버전·시각 범위에 상담 이력이 없습니다.')
    if len(calls)==len(parsed['calls']):return parsed
    retained={c['call_id'] for c in calls};book=load_workbook(path)
    temp=Path(path).with_name(Path(path).stem+'.'+secrets.token_hex(4)+'.xlsx')
    try:
        for call in reversed(parsed['calls']):
            if call['call_id'] in retained:continue
            book['개요'].delete_rows(call['summary_row'])
            book.remove(book[call['sheet']])
        book.save(temp);os.replace(temp,path)
    finally:book.close();temp.unlink(missing_ok=True)
    return read_calls(path,day,version if version!='all' else None)
