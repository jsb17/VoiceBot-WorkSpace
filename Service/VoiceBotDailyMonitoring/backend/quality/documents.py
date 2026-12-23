"""Typed input reading and complete reference loading; no source workbook writes."""
from collections import Counter
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import shutil
import zipfile
from openpyxl import load_workbook

SPEAKERS={'고객','봇','액션'}
STATE_LABELS={'의도','세부의도','제품','모델명','증상','문의 내용','문의내용','상담 레벨','큐','DNIS','ARS_TYPE','PL 여부','consult_level','pl_flag'}


def text(value):
    if value is None:return ''
    if isinstance(value,datetime):return value.isoformat(sep=' ')
    return str(value)


def check_xlsx(path):
    if Path(path).stat().st_size>100*1024**2:raise ValueError('상담 파일은 100MB 이하로 나누어 주세요.')
    with zipfile.ZipFile(path) as archive:
        names=archive.namelist()
        if '[Content_Types].xml' not in names or 'xl/workbook.xml' not in names:raise ValueError('정상 XLSX 파일이 아닙니다.')
        if sum(item.file_size for item in archive.infolist())>512*1024**2:raise ValueError('압축 해제 크기가 너무 큽니다.')
        if any('vbaProject' in name or name.startswith('xl/externalLinks/') for name in names):raise ValueError('매크로·외부 연결이 있는 파일은 지원하지 않습니다.')


def read_calls(path,day=None,version=None):
    check_xlsx(path);book=load_workbook(path,read_only=True,data_only=False)
    try:
        if '개요' not in book.sheetnames:raise ValueError('개요 시트가 없습니다.')
        summary=book['개요'];header_row=None;headers={}
        for row in summary.iter_rows(max_row=10):
            values={text(c.value).strip():c.column for c in row if c.value is not None}
            if 'call_id' in values:header_row=row[0].row;headers=values;break
        if not header_row:raise ValueError('개요에서 call_id 열을 찾을 수 없습니다.')
        if '검수 상태' in headers:raise ValueError('검수 수정본이 아닌 원본 상담 이력 XLSX를 선택하세요.')
        calls=[];seen=set()
        for row in summary.iter_rows(min_row=header_row+1):
            ident=text(row[headers['call_id']-1].value).strip()
            if not ident:continue
            if text(row[0].value).strip() in ('구분','단계','기간','통화 수','시나리오 수') and ident not in book.sheetnames:break
            if ident in seen:raise ValueError('개요에 중복 call_id가 있습니다.')
            seen.add(ident)
            name=ident if ident in book.sheetnames else None
            if not name:
                for c in row:
                    # The call's actual sheet title may be linked rather than equal to call_id.
                    if text(c.value).replace('↗','').strip() in book.sheetnames:name=text(c.value).replace('↗','').strip();break
            if not name:raise ValueError('개요의 call_id에 대응하는 상담 시트가 없습니다: '+ident)
            meta={key:text(row[col-1].value) for key,col in headers.items() if col<=len(row)}
            if day and meta.get('시각') and not meta['시각'].startswith(str(day)):
                raise ValueError('다운로드 데이터의 날짜가 요청 날짜와 다릅니다.')
            if version and meta.get('에이전트 버전') and meta['에이전트 버전']!=version:
                raise ValueError('다운로드 데이터의 보이스봇 버전이 요청 버전과 다릅니다.')
            sheet=book[name];turns=[];states=[];turn=None;timing_cols={}
            for values in sheet.iter_rows():
                values=list(values)
                if len(values)>1 and text(values[1].value).strip()=='통화 정보':break
                if len(values)>1 and text(values[1].value).strip()=='화자':
                    timing_cols={text(c.value).removeprefix('발화 '):c.column for c in values if c.value in ('시작 일시','종료 일시','발화 시작 일시','발화 종료 일시')};continue
                if values and isinstance(values[0].value,(int,float)):turn=int(values[0].value)
                speaker=text(values[1].value).strip() if len(values)>1 else ''
                if speaker in SPEAKERS:
                    turns.append({'row':values[1].row,'cell':'C'+str(values[1].row),'turn':turn,'speaker':speaker,'text':text(values[2].value) if len(values)>2 else ''})
                    if timing_cols and speaker in ('고객','봇'):
                        turns[-1].update({label:text(values[col-1].value) if col<=len(values) else '' for label,col in timing_cols.items()})
                if len(values)>6 and values[5].value is not None and text(values[5].value).strip()!='상태':
                    states.append({'row':values[5].row,'turn':turn,'field':text(values[5].value),'cell':'G'+str(values[5].row),'value':text(values[6].value),
                                   'correctable':text(values[5].value).strip() in STATE_LABELS})
            has_dialogue=any(t['speaker'] in ('고객','봇') and t['text'].strip() for t in turns)
            # A greeting alone with no customer input cannot establish a completed conversation.
            has_dialogue=has_dialogue and any(t['speaker']=='고객' and t['text'].strip() for t in turns)
            call={'call_id':ident,'sheet':name,'summary_row':row[headers['call_id']-1].row,'metadata':meta,'turns':turns,'states':states,'has_dialogue':has_dialogue}
            if len(json.dumps(call,ensure_ascii=False))>150000:raise ValueError('한 콜의 원문이 너무 깁니다. 누락 없이 검수하도록 파일을 나누세요.')
            calls.append(call)
        if not calls:raise ValueError('검수할 상담 이력이 없습니다. 조회 날짜·버전을 확인하세요.')
        if len(calls)>10000:raise ValueError('한 번에 최대 10,000콜까지 지원합니다.')
        return {'calls':calls,'summary_header':header_row,'summary_columns':summary.max_column,'sheet_names':book.sheetnames}
    finally:book.close()


def parse_gscs(path):
    raw=path.read_text(encoding='utf-8-sig').strip();adapted=False
    try:value=json.loads(raw)
    except json.JSONDecodeError:
        # Supplied GSCS exports wrap a JSON array in an extra pair of braces.
        if raw.startswith('{') and raw.endswith('}') and raw[1:-1].strip().startswith('['):
            value=json.loads(raw[1:-1]);adapted=True
        else:raise ValueError('GSCS JSON 형식 오류: '+path.name) from None
    if isinstance(value,dict):
        candidates=[v for v in value.values() if isinstance(v,list)]
        if len(candidates)!=1:raise ValueError('GSCS 배열을 명확히 식별할 수 없습니다.')
        value=candidates[0]
    if not isinstance(value,list) or any(not isinstance(r,dict) for r in value):raise ValueError('GSCS 레코드 형식을 확인하세요.')
    return value,adapted


def norm(value):return re.sub(r'\s+','',str(value)).lower()
def grams(value):
    value=norm(value)
    return set(value[i:i+2] for i in range(max(0,len(value)-1)))


class Criteria:
    def __init__(self,root):
        self.root=Path(root);paths=sorted((self.root/'eval/base_doc').rglob('*'))
        paths=[p for p in paths if p.is_file() and p.suffix.lower() in ('.xlsx','.json') and not p.name.startswith('~$')]
        self.files=[{'name':p.relative_to(self.root).as_posix(),'sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'bytes':p.stat().st_size} for p in paths]
        self.digest=hashlib.sha256(json.dumps({'reader_version':'intent-without-code-1','files':self.files},sort_keys=True).encode()).hexdigest()
        self.snapshot=self.root/'snapshots'/self.digest[:20];self.snapshot.mkdir(parents=True,exist_ok=True)
        self.references={};self.gscs=[];self.warnings=[];self.case_codes=set();self.core=[]
        for index,path in enumerate(paths):
            target=self.snapshot/(str(index)+'_'+path.name)
            if not target.exists():shutil.copyfile(path,target)
            if hashlib.sha256(target.read_bytes()).hexdigest()!=self.files[index]['sha256']:raise ValueError('기준 파일 복사 검증에 실패했습니다.')
            if path.suffix.lower()=='.xlsx':
                book=load_workbook(target,read_only=True,data_only=True)
                try:
                    intent_book=any(sh.title.replace(' ','')=='세부의도' for sh in book)
                    for sheet in book:
                        if intent_book and sheet.title.replace(' ','')!='세부의도':continue
                        rows=list(sheet.iter_rows(values_only=True))
                        if not rows:continue
                        headers=[text(v) for v in rows[0]]
                        for rownum,row in enumerate(rows[1:],2):
                            if not any(v is not None for v in row):continue
                            fields={headers[i] or 'column_'+str(i+1):text(v) for i,v in enumerate(row) if i<len(headers) and not (intent_book and headers[i].strip()=='코드')}
                            # Preserve original export columns and add semantic aliases with the same values.
                            if intent_book:
                                if '이름' in fields:fields.setdefault('세부의도',fields['이름'])
                                if '설명' in fields:fields.setdefault('정의',fields['설명'])
                            elif sheet.title.replace(' ','')=='유즈케이스':
                                if '코드' in fields:fields.setdefault('유즈케이스',fields['코드'])
                                if '세부 의도' in fields:fields.setdefault('세부의도',fields['세부 의도'])
                            ident=f'X{index}:{sheet.title}:{rownum}'
                            record={'id':ident,'file':path.name,'sheet':sheet.title,'row':rownum,'fields':fields}
                            self.references[ident]=record;self.core.append(record)
                            code=fields.get('유즈케이스','')
                            if re.fullmatch(r'[A-Z]\d{3}',code):self.case_codes.add(code)
                finally:book.close()
            else:
                records,adapted=parse_gscs(target)
                if adapted:self.warnings.append(path.name+': 원본은 보존하고 배열 바깥 중괄호를 읽기 시 해석했습니다.')
                for rownum,row in enumerate(records,1):
                    fields={k:row[k] for k in ('product_code','product_name','symp_code_one','symp_name_one','symp_code_two','symp_name_two','symp_code_three','symp_name_three','symp_name_three_kakao','keyword_list','consult_level','pl_flag','use_flag') if k in row}
                    record={'id':f'G{index}:{rownum}','file':path.name,'row':rownum,'fields':fields}
                    self.references[record['id']]=record
                    if 'symp_code_three' in fields:
                        self.gscs.append((record,grams(' '.join(text(v) for v in fields.values()))))
        if not self.case_codes:raise ValueError('기준 폴더에 유즈케이스 정의가 없습니다.')
        if not any('정의' in r['fields'] and '세부의도' in r['fields'] for r in self.core):raise ValueError('세부 의도 정의서가 없습니다.')
        self.core_text=json.dumps(self.core,ensure_ascii=False)
        if len(self.core_text)>250000:raise ValueError('정의서가 너무 큽니다. 기준을 나누어 주세요.')
        atomic=self.snapshot/'manifest.json'
        if not atomic.exists():atomic.write_text(json.dumps({'hash':self.digest,'files':self.files},ensure_ascii=False,indent=2),encoding='utf-8')

    def context(self,call):
        words=' '.join(t['text'] for t in call['turns'] if t['speaker']=='고객')+' '+' '.join(s['value'] for s in call['states'] if s['field'] in ('제품','증상','제품 코드','증상 코드'))
        query=grams(words);plain=norm(words);ranked=[]
        for record,tokens in self.gscs:
            f=record['fields'];score=len(query&tokens)
            for key in ('product_code','symp_code_three'):
                if norm(f.get(key,'')) and norm(f[key]) in plain:score+=80
            if norm(f.get('product_name','')) and norm(f['product_name']) in plain:score+=25
            if score:ranked.append((score,record))
        selected=[r for _,r in sorted(ranked,key=lambda item:item[0],reverse=True)[:40]]
        return {'definitions':self.core,'format_notice':'관리자 사이트 유즈케이스 엑셀의 설명에는 고객 상황·봇 처리·예시 대화가 함께 들어 있습니다. 설명 전체를 읽고 적용 조건과 비교하세요. 조건 열에 수락/거절 등 배타적인 분기 상태가 함께 나열되어 있으면 모두 동시에 충족해야 하는 AND 조건으로 해석하지 말고 설명의 해당 분기를 적용하세요. 연결 방식·큐·DNIS만으로 설명에 명시된 다른 분기를 덮어쓰지 마세요. 세부 의도는 원본 코드 열을 제외했고 이름/설명은 세부의도/정의에도 같은 값으로 제공합니다.','gscs_candidates':selected,'gscs_scope':{'total_three':len(self.gscs),'provided':len(selected),'complete':False,
          'notice':'GSCS는 제품·증상 검색 후보입니다. 원문 제품/증상과 실제 일치하는지 확인하고 후보에 정답이 없으면 속성을 단정하지 마세요.'}}
