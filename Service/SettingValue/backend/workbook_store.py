"""Append a settings snapshot while preserving existing XLSX package parts."""
from collections import OrderedDict
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import tempfile
import threading
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape, quoteattr
from zipfile import ZipFile
import io
import posixpath
from settings_data import read_workbook_bytes, NS, REL

KST = timezone(timedelta(hours=9))
FIELDS = {'D':'테스트 경로','E':'Barge-in 사용 여부','F':'Barge-in 입력값','G':'Barge-in 잡음필터','H':'최대발화수집시간','I':'SPD (묵음대기)','J':'NER 이름','K':'NER 주소','L':'NER 시리얼 넘버','M':'LLM 모델','N':'TTS 화자','O':'TTS Rate','P':'TTS Pitch','Q':'TTS Volume'}


class SaveError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def clean_text(value, name, limit=2000, required=False):
    if not isinstance(value, str):
        raise SaveError(name+' 값을 확인해 주세요.')
    value = value.strip()
    if len(value)>limit or (required and not value) or re.search(r'[\x00-\x08\x0b\x0c\x0e-\x1f]',value):
        raise SaveError(name+' 값을 확인해 주세요.')
    return value


def normalized(key, value):
    if value is None or value=='':
        return None
    if key in ('E','J','K','L'):
        if value not in ('on','off'):
            raise SaveError(FIELDS[key]+'는 ON/OFF 또는 미기재를 선택해 주세요.')
        return value
    if key in ('F','G','O','P','Q'):
        if key=='G' and isinstance(value,str) and value.lower() in ('off','on'):
            return value.lower()
        if isinstance(value,bool):
            raise SaveError(FIELDS[key]+' 값을 확인해 주세요.')
        try:
            number=float(value)
        except (ValueError,TypeError):
            raise SaveError(FIELDS[key]+'는 숫자'+(' 또는 OFF/ON' if key=='G' else '')+'로 입력해 주세요.') from None
        if not math.isfinite(number) or number<0 or number>1e12:
            raise SaveError(FIELDS[key]+'의 숫자 범위를 확인해 주세요.')
        return int(number) if number.is_integer() else number
    return clean_text(value,FIELDS[key],300) or None


def latest(records, environment):
    selected=[r for r in records if r['C']==environment]
    return max(selected,key=lambda r:(r['B'] or '',int(r['A']))) if selected else None


def cell_xml(column, row_number, value, style):
    attrs=f' r="{column}{row_number}"'+(f' s="{style}"' if style is not None else '')
    if value is None:
        return f'<c{attrs}/>'
    if isinstance(value,(int,float)):
        return f'<c{attrs}><v>{value}</v></c>'
    return f'<c{attrs} t="inlineStr"><is><t xml:space="preserve">{escape(str(value))}</t></is></c>'


def append_xlsx(raw, record):
    """Only replace the history sheet entry; leave all other parts byte-identical."""
    with ZipFile(io.BytesIO(raw)) as source:
        workbook=ET.fromstring(source.read('xl/workbook.xml'))
        rels={r.attrib['Id']:r.attrib['Target'] for r in ET.fromstring(source.read('xl/_rels/workbook.xml.rels'))}
        sheet=next(s for s in workbook.find('s:sheets',NS) if s.attrib['name']=='설정 변경 History')
        target=rels[sheet.attrib[REL]]
        target=target.lstrip('/') if target.startswith('/') else posixpath.normpath('xl/'+target)
        original=source.read(target).decode('utf-8')
        tree=ET.fromstring(original)
        rows=tree.findall('s:sheetData/s:row',NS)
        if not rows:
            raise SaveError('엑셀의 이력 표 구조를 확인해 주세요.')
        if tree.find('s:sheetProtection',NS) is not None:
            raise SaveError('보호된 시트에는 저장할 수 없습니다.',423)
        if tree.find('s:tableParts',NS) is not None:
            raise SaveError('이력 시트에 새 Excel 표 개체가 추가돼 형식 확인이 필요합니다. 저장하지 않았습니다.',409)
        row_number=max(int(r.attrib['r']) for r in rows)+1
        if row_number>1048576:
            raise SaveError('엑셀의 최대 행 수에 도달했습니다.')
        template=rows[-1]
        styles={re.match('[A-Z]+',c.attrib['r']).group():c.attrib.get('s') for c in template.findall('s:c',NS)}
        rowattrs={k:v for k,v in template.attrib.items() if k not in ('r','spans','hidden')}
        attrs=''.join(' '+k+'='+quoteattr(v) for k,v in rowattrs.items())
        write_values=dict(record)
        epoch1904=workbook.find('s:workbookPr',NS)
        epoch=datetime(1904,1,1) if epoch1904 is not None and epoch1904.attrib.get('date1904') in ('1','true') else datetime(1899,12,30)
        write_values['B']=(datetime.fromisoformat(record['B'])-epoch).total_seconds()/86400
        new_row=f'<row r="{row_number}"{attrs}>'+''.join(cell_xml(chr(65+i),row_number,write_values.get(chr(65+i)),styles.get(chr(65+i))) for i in range(24))+'</row>'
        closing=re.search(r'</(?:[A-Za-z_][\w.-]*:)?sheetData\s*>',original)
        if not closing:
            raise SaveError('엑셀 이력 표를 찾을 수 없습니다.')
        # The current workbook uses the spreadsheet namespace as default.
        if '<sheetData' not in original:
            raise SaveError('이 엑셀의 XML 형식에는 추가 확인이 필요합니다. 저장하지 않았습니다.',409)
        updated=original[:closing.start()]+new_row+original[closing.start():]
        updated=re.sub(r'(<dimension\b[^>]*\bref=")([^"]+)(")',lambda m:m[1]+'A1:X'+str(row_number)+m[3],updated,count=1)
        # Extend an existing sheet filter only if it ended at the previous final row.
        def extend_filter(m):
            ref=m[2]
            return m[1]+re.sub(r'(?<=[A-Z])'+str(row_number-1)+r'$',str(row_number),ref)+m[3]
        updated=re.sub(r'(<autoFilter\b[^>]*\bref=")([^"]+)(")',extend_filter,updated,count=1)
        ET.fromstring(updated)
        result=io.BytesIO()
        with ZipFile(result,'w') as destination:
            destination.comment=source.comment
            for info in source.infolist():
                destination.writestr(info,updated.encode('utf-8') if info.filename==target else source.read(info.filename))
    return result.getvalue(),row_number


class WorkbookRepository:
    def __init__(self,path,backup_directory):
        self.path=Path(path).resolve()
        self.backup_directory=Path(backup_directory)
        self.lock=threading.RLock()
        self._requests=OrderedDict()

    def snapshot(self):
        with self.lock:
            return read_workbook_bytes(self.path.read_bytes(),self.path.name)

    def download(self):
        """Return a complete saved workbook without creating a file or backup."""
        with self.lock:
            raw=self.path.read_bytes()
            read_workbook_bytes(raw,self.path.name)
            return self.path.name,raw

    @contextmanager
    def write_lock(self):
        lock_path=self.path.with_name(self.path.name+'.web.lock')
        try:
            descriptor=os.open(lock_path,os.O_CREAT|os.O_EXCL|os.O_WRONLY)
        except FileExistsError:
            raise SaveError('다른 저장 작업이 진행 중입니다. 잠시 후 다시 시도해 주세요.',423) from None
        try:
            with os.fdopen(descriptor,'w') as file:
                file.write(str(os.getpid()))
            yield
        finally:
            lock_path.unlink(missing_ok=True)

    def save(self,payload):
        if not isinstance(payload,dict):
            raise SaveError('저장 요청 형식을 확인해 주세요.')
        request_id=payload.get('request_id','')
        if not isinstance(request_id,str) or not re.fullmatch(r'[A-Za-z0-9_-]{20,80}',request_id):
            raise SaveError('저장 요청 식별자가 없습니다. 편집 화면을 다시 열어 주세요.')
        fingerprint=hashlib.sha256(json.dumps(payload,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
        with self.lock,self.write_lock():
            if request_id in self._requests:
                old_fingerprint,no=self._requests[request_id]
                if old_fingerprint!=fingerprint:
                    raise SaveError('같은 저장 요청이 다른 값으로 재사용되었습니다.')
                return {'data':self.snapshot(),'record_id':no,'replayed':True}
            if self.path.with_name('~$'+self.path.name).exists():
                raise SaveError('원본 엑셀이 Excel에서 열려 있습니다. 파일을 닫은 뒤 다시 저장해 주세요.',423)
            raw=self.path.read_bytes()
            data=read_workbook_bytes(raw,self.path.name)
            if payload.get('base_revision')!=data['revision']:
                raise SaveError('다른 사용자가 먼저 수정했거나 엑셀 파일이 바뀌었습니다. 최신값을 불러온 뒤 다시 저장해 주세요.',409)
            environment=payload.get('environment')
            if environment not in ('검수기','상용기'):
                raise SaveError('환경을 선택해 주세요.')
            before=latest(data['records'],environment)
            if before is None:
                raise SaveError('이 환경의 기준 기록이 없습니다. 원본 엑셀을 확인해 주세요.')
            fields=payload.get('fields')
            if not isinstance(fields,dict) or set(fields)!=set(FIELDS):
                raise SaveError('설정 항목이 누락됐습니다. 편집 화면을 다시 열어 주세요.')
            after=dict(before)
            after.update({k:normalized(k,v) for k,v in fields.items()})
            changed=[k for k in FIELDS if before.get(k)!=after.get(k)]
            if not changed:
                raise SaveError('변경된 설정값이 없습니다.')
            actor=clean_text(payload.get('author'),'작성자',80,True)
            reason=clean_text(payload.get('reason'),'변경 사유',2000,True)
            note=clean_text(payload.get('note',''),'비고',2000)
            status=payload.get('status')
            if status not in ('검증중','검증완료','변경 적용 (검증상태 미확인)'):
                raise SaveError('상태를 선택해 주세요.')
            now=datetime.now(KST).replace(tzinfo=None,microsecond=0)
            if before['B'] and datetime.fromisoformat(before['B'])>now:
                raise SaveError('기존 최신 기록이 현재 시각보다 미래입니다. 원본 변경일시를 확인해 주세요.',409)
            after.update(A=max(int(r['A']) for r in data['records'])+1,B=now.isoformat(timespec='seconds'),C=environment,V=actor,W=status,X=note or None,U=reason)
            areas=[]
            for k in changed:
                area='기본정보' if k=='D' else 'STT' if k in 'EFGHIJKL' else 'LLM' if k=='M' else 'TTS'
                if area not in areas:
                    areas.append(area)
            after['R']=' / '.join(areas)
            after['S']='\n'.join(FIELDS[k] for k in changed)
            display=lambda v:'미기재' if v is None else str(v)
            after['T']='\n'.join(FIELDS[k]+': '+display(before.get(k))+' → '+display(after.get(k)) for k in changed)
            new_raw,row_number=append_xlsx(raw,after)
            checked=read_workbook_bytes(new_raw,self.path.name)
            if len(checked['records'])!=len(data['records'])+1:
                raise SaveError('엑셀 저장 전 검증에 실패했습니다.',500)
            self.backup_directory.mkdir(parents=True,exist_ok=True)
            backup=self.backup_directory/(self.path.stem+'_'+now.strftime('%Y%m%d_%H%M%S')+'_'+data['revision'][:12]+'.xlsx')
            if not backup.exists():
                backup.write_bytes(raw)
            temporary=None
            try:
                with tempfile.NamedTemporaryFile(dir=self.path.parent,prefix='.settings-',suffix='.tmp',delete=False) as file:
                    temporary=Path(file.name)
                    file.write(new_raw);file.flush();os.fsync(file.fileno())
                if hashlib.sha256(self.path.read_bytes()).hexdigest()!=data['revision']:
                    raise SaveError('저장 중 원본이 변경되었습니다. 최신값을 다시 불러와 주세요.',409)
                os.replace(temporary,self.path)
            except PermissionError:
                raise SaveError('원본 엑셀이 잠겨 있거나 쓰기 권한이 없습니다. Excel을 닫고 권한을 확인해 주세요.',423) from None
            finally:
                if temporary is not None:
                    temporary.unlink(missing_ok=True)
            self._requests[request_id]=(fingerprint,after['A'])
            while len(self._requests)>1000:
                self._requests.popitem(last=False)
            return {'data':checked,'record_id':after['A'],'replayed':False}
