"""Infer local run metadata from the source workbook without dropping calls."""
from datetime import date
import re
from openpyxl import load_workbook
from .documents import check_xlsx,text

def describe(path,fallback_day='',fallback_version=''):
    check_xlsx(path);book=load_workbook(path,read_only=True,data_only=False);records=[]
    try:
        if '개요' not in book.sheetnames:raise ValueError('보이스봇 엑셀에 개요 시트가 없습니다.')
        headers=None
        for row in book['개요'].iter_rows(values_only=True):
            values={text(v).strip():i for i,v in enumerate(row) if v is not None}
            if headers is None:
                if 'call_id' in values:
                    if '검수 상태' in values:raise ValueError('검수 수정본 대신 원본 상담 이력 XLSX를 입력하세요.')
                    headers=values
                continue
            ident=text(row[headers['call_id']]).strip()
            if not ident:continue
            if text(row[0]).strip() in ('구분','단계','기간','통화 수','시나리오 수'):break
            records.append({key:text(row[index]) for key,index in headers.items() if index<len(row)})
        if not records:raise ValueError('보이스봇 엑셀 개요에 검수할 상담 이력이 없습니다.')
    finally:book.close()
    days=set();versions=set()
    for meta in records:
        stamp=meta.get('시각','').strip()
        if stamp:
            try:days.add(date.fromisoformat(stamp[:10]).isoformat())
            except ValueError:raise ValueError('보이스봇 엑셀 개요의 시각을 날짜로 읽을 수 없습니다.') from None
        version=meta.get('에이전트 버전','').strip()
        if version:versions.add(version)
    if not days and fallback_day:days.add(date.fromisoformat(fallback_day).isoformat())
    if not days:raise ValueError('보이스봇 엑셀 개요에서 상담 날짜(시각)를 찾지 못했습니다.')
    version=next(iter(versions)) if len(versions)==1 else 'all' if versions else fallback_version or 'all'
    if not re.fullmatch(r'[A-Za-z0-9_.-]{1,40}',version):raise ValueError('보이스봇 엑셀의 에이전트 버전 형식을 확인하세요.')
    return dict(day=min(days),end_day=max(days),version=version,total=len(records))
