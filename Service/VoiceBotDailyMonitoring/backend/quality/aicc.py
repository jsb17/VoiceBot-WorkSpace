"""AICC CSV input and conservative per-speaker, chronological utterance join."""
from collections import defaultdict
from datetime import date,datetime,timedelta,timezone
import csv
import io
import json
import os
import re
from pathlib import Path
import zipfile
from urllib.parse import urlencode
from openpyxl import load_workbook
from .documents import read_calls
from .workbook import Sheet,Styles,root,raw,Q,REL

AICC_SITE='https://aicccloud.lguplus.co.kr'
AICC_PATH='/portal/callagent/monitoring/all-conversations'
REQUIRED=('대화ID','화자','시작 일시','종료 일시')
ROLE={'콜봇':'봇','고객':'고객'}
KST=timezone(timedelta(hours=9))

def aicc_url(start,end=None):
    start=date.fromisoformat(str(start));end=date.fromisoformat(str(end)) if end else start
    if end<start or (end-start).days>=31:raise ValueError('U+ 사이트 조회 기간은 시작일 이후 최대 31일까지 지정하세요.')
    return AICC_SITE+AICC_PATH+'?preset=custom&startDate='+start.isoformat()+'&endDate='+(end+timedelta(days=1)).isoformat()

def timestamp(value,row):
    value=value.strip()
    try:
        normalized=re.sub(r'^(\d{4})\.(\d{2})\.(\d{2})(?=[ T])',r'\1-\2-\3',value)
        parsed=datetime.fromisoformat(normalized.replace('Z','+00:00'))
        if len(value)<16:raise ValueError()
        return value,(parsed.replace(tzinfo=KST) if parsed.tzinfo is None else parsed).astimezone(KST)
    except ValueError:raise ValueError(f'AICC CSV {row}행의 시작/종료 일시가 올바르지 않습니다. 날짜와 시각을 확인하세요.') from None

def read_aicc(path):
    path=Path(path)
    if not 0<path.stat().st_size<=100*1024**2:raise ValueError('U+ 사이트 CSV는 100MB 이하의 비어 있지 않은 파일이어야 합니다.')
    content=path.read_bytes();encodings=['utf-16'] if content.startswith((b'\xff\xfe',b'\xfe\xff')) else ['utf-8-sig','cp949']
    for encoding in encodings:
        try:decoded=content.decode(encoding);break
        except UnicodeDecodeError:continue
    else:raise ValueError('U+ 사이트 CSV 인코딩은 UTF-8, UTF-16 또는 CP949여야 합니다.')
    try:delimiter=csv.Sniffer().sniff(decoded[:8192],delimiters=',\t;').delimiter
    except csv.Error:delimiter=','
    reader=csv.DictReader(io.StringIO(decoded,newline=''),delimiter=delimiter)
    if not reader.fieldnames:raise ValueError('U+ 사이트 CSV 헤더가 없습니다.')
    reader.fieldnames=[x.strip().lstrip('\ufeff') for x in reader.fieldnames]
    if any(reader.fieldnames.count(h)!=1 for h in REQUIRED):raise ValueError('U+ 사이트 CSV에 대화ID, 화자, 시작 일시, 종료 일시 컬럼이 각각 하나씩 필요합니다.')
    records=[];seen=set();ignored_roles=0;ignored_empty=0;missing_times=0
    for rownum,row in enumerate(reader,2):
        if rownum>500002:raise ValueError('U+ 사이트 CSV는 최대 500,000행까지 지원합니다.')
        if not any(row.values()):continue
        speaker=ROLE.get((row.get('화자') or '').strip())
        if not speaker:ignored_roles+=1;continue
        # The actual AICC export includes empty bot placeholders without times.
        # XLSX also excludes empty utterances from timing correspondence.
        utterance_header='발화' if '발화' in reader.fieldnames else '대화' if '대화' in reader.fieldnames else None
        if utterance_header and not (row.get(utterance_header) or '').strip():ignored_empty+=1;continue
        ident=(row.get('대화ID') or '').strip()
        if not ident:raise ValueError(f'AICC CSV {rownum}행의 대화ID가 없습니다.')
        if not (row.get('시작 일시') or '').strip() or not (row.get('종료 일시') or '').strip():
            missing_times+=1;records.append({'id':ident,'speaker':speaker,'start':row.get('시작 일시') or '', 'end':row.get('종료 일시') or '', 'order':None,'row':rownum});continue
        start,start_dt=timestamp(row.get('시작 일시') or '',rownum);end,end_dt=timestamp(row.get('종료 일시') or '',rownum)
        if end_dt<start_dt:raise ValueError(f'AICC CSV {rownum}행의 종료 일시가 시작 일시보다 빠릅니다.')
        # IDs stay strings: never round numeric-looking call_id values.
        key=(ident,speaker,start_dt,end_dt)
        if key in seen:raise ValueError('U+ 사이트 CSV에 같은 대화ID·화자·시작/종료 일시가 중복됩니다. 중복 발화를 확인하세요.')
        seen.add(key);records.append({'id':ident,'speaker':speaker,'start':start,'end':end,'order':(start_dt,end_dt,rownum),'row':rownum})
    if not records:raise ValueError('U+ 사이트 CSV에 고객 또는 콜봇 발화가 없습니다.')
    return records,{'csv_rows':len(records),'ignored_speaker_rows':ignored_roles,'ignored_empty_utterances':ignored_empty,'missing_time_rows':missing_times}

def match_times(parsed,records):
    groups=defaultdict(list)
    for record in records:groups[(record['id'],record['speaker'])].append(record)
    for rows in groups.values():rows.sort(key=lambda r:(r['order'] is None,r['order'] or ()))
    matches={};issues=[];total=0;target_ids={c['call_id'] for c in parsed['calls']}
    for call in parsed['calls']:
        for speaker in ('고객','봇'):
            turns=[t for t in call['turns'] if t['speaker']==speaker and t['text'].strip()]
            source=groups.get((call['call_id'],speaker),[]);total+=len(turns)
            if any(r['order'] is None for r in source):
                issues.append({'call_id':call['call_id'],'speaker':speaker,'xlsx_rows':len(turns),'csv_rows':len(source),'reason':'CSV 발화 시작/종료 일시 누락'});continue
            if len(turns)!=len(source):
                issues.append({'call_id':call['call_id'],'speaker':speaker,'xlsx_rows':len(turns),'csv_rows':len(source),'reason':'발화 건수 불일치'});continue
            # Same-speaker overlapping/equal starts cannot establish a unique chronology.
            if any(b['order'][0]<a['order'][1] or b['order'][0]==a['order'][0] for a,b in zip(source,source[1:])):
                issues.append({'call_id':call['call_id'],'speaker':speaker,'xlsx_rows':len(turns),'csv_rows':len(source),'reason':'화자 내 시각 중복·겹침'});continue
            for turn,record in zip(turns,source):matches[(call['call_id'],turn['row'])]=record
    matched_calls=len({ident for ident,_ in matches})
    return matches,{'total_calls':len(target_ids),'matched_calls':matched_calls,'total_utterances':total,'matched_utterances':len(matches),'unmatched_utterances':total-len(matches),'extra_csv_conversations':len({r['id'] for r in records}-target_ids),'issues':issues,'matching':'대화ID + 화자(콜봇→봇) + 화자별 시작 시각 순서, 건수 일치 시에만 연결'}

def join_workbook(source,csv_path,target,parsed=None):
    source,target=Path(source).resolve(),Path(target).resolve()
    if source==target:raise ValueError('콜이력 원본은 덮어쓸 수 없습니다.')
    parsed=parsed if parsed is not None else read_calls(source);records,csv_info=read_aicc(csv_path);matches,report=match_times(parsed,records);report.update(csv_info)
    if not matches:raise ValueError('조인 가능한 발화가 없습니다. 대화ID·화자별 건수와 CSV 조회 기간을 확인하세요.')
    with zipfile.ZipFile(source) as archive:
        workbook=root(archive.read('xl/workbook.xml'));rels=root(archive.read('xl/_rels/workbook.xml.rels'));relmap={r.get('Id'):r.get('Target') for r in rels}
        paths={s.get('name'):(relmap[s.get('{'+REL+'}id')].lstrip('/') if relmap[s.get('{'+REL+'}id')].startswith('/') else 'xl/'+relmap[s.get('{'+REL+'}id')]) for s in workbook.find(Q('sheets'))}
        styles=Styles(root(archive.read('xl/styles.xml')));changes={}
        for call in parsed['calls']:
            sheet=Sheet(root(archive.read(paths[call['sheet']])),styles)
            headers={''.join(c.itertext()):c.get('r') for c in sheet.rows.get(2,[])}
            first=Sheet.col(headers['발화 시작 일시']) if '발화 시작 일시' in headers and '발화 종료 일시' in headers else Sheet.col(headers['시작 일시']) if '시작 일시' in headers and '종료 일시' in headers else sheet.max_col+2
            sheet.width(first,25);sheet.width(first+1,25)
            sheet.write(2,first,'발화 시작 일시',header=True);sheet.write(2,first+1,'발화 종료 일시',header=True)
            for turn in call['turns']:
                if turn['speaker'] not in ('고객','봇'):continue
                record=matches.get((call['call_id'],turn['row']))
                sheet.write(turn['row'],first,record['start'] if record else '')
                sheet.write(turn['row'],first+1,record['end'] if record else '')
            from .timing import write_columns
            timed={**call,'turns':[{**turn,**({'시작 일시':matches[(call['call_id'],turn['row'])]['start'],'종료 일시':matches[(call['call_id'],turn['row'])]['end']} if (call['call_id'],turn['row']) in matches else {})} for turn in call['turns']]}
            write_columns(sheet,timed)
            changes[paths[call['sheet']]]=sheet.finish()
        changes['xl/styles.xml']=raw(styles.node);target.parent.mkdir(parents=True,exist_ok=True);temp=target.with_suffix('.xlsx.tmp')
        try:
            with zipfile.ZipFile(temp,'w') as out:
                for item in archive.infolist():out.writestr(item,changes.get(item.filename,archive.read(item.filename)))
            with temp.open('rb') as stream:
                checked=load_workbook(stream,read_only=True,data_only=False)
                try:
                    if checked.sheetnames!=parsed['sheet_names']:raise ValueError('조인본의 시트 구성이 변경되었습니다.')
                finally:checked.close()
            # Re-read the actual saved XML through the same parser used by analysis.
            stream=temp.open('rb');verified=load_workbook(stream,read_only=True,data_only=False)
            try:
                for call in parsed['calls']:
                    ws=verified[call['sheet']];headers={str(c.value):c.column for c in ws[2] if c.value is not None};col=headers['발화 시작 일시']
                    for turn in call['turns']:
                        record=matches.get((call['call_id'],turn['row']))
                        if record and (ws.cell(turn['row'],col).value!=record['start'] or ws.cell(turn['row'],col+1).value!=record['end']):raise ValueError('저장된 발화 시각이 조인 결과와 다릅니다.')
            finally:verified.close();stream.close()
            os.replace(temp,target)
        finally:temp.unlink(missing_ok=True)
    return report
