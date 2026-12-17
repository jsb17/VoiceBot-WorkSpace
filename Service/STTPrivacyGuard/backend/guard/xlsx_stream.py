"""Bounded OOXML reader. Never expand the source archive or its rich-text XML.

Only decoded shared text is kept in memory (bounded by MAX_CHARS). Original
customer values are not written to a scratch database or temporary XML file.
The output workbook contains only inspected values and generated presentation.
"""
from __future__ import annotations
import math
import posixpath
import re
import zipfile
from pathlib import Path
from lxml import etree
from openpyxl.utils.cell import coordinate_to_tuple
from openpyxl.utils.escape import unescape
from .engine import scan
from .masking import STYLES, excel_value, detail_text

MAX_FILE = 100 * 1024 * 1024
MAX_EXPANDED = 2 * 1024 * 1024 * 1024
MAX_CHARS = 50_000_000
MAX_CELLS = 200_000
NS='http://schemas.openxmlformats.org/spreadsheetml/2006/main'
S='{'+NS+'}'
R='{http://schemas.openxmlformats.org/officeDocument/2006/relationships}'

def error(message):
    from .documents import DocumentError
    raise DocumentError(message)

class SafeReader:
    def __init__(self, stream, stats, title, size):
        self.stream,self.stats,self.title,self.size=stream,stats,title,size
        self.tail=b'';self.count=0
    def read(self,size=-1):
        self.stats.check_cancel()
        data=self.stream.read(min(size,65536) if size>=0 else 65536)
        self.count+=len(data)
        # Reject declarations even in UTF-16/32 and across read boundaries.
        probe=(self.tail+data).replace(b'\x00',b'').upper()
        if b'<!DOCTYPE' in probe or b'<!ENTITY' in probe:error('외부 엔터티가 있는 문서는 처리할 수 없습니다.')
        self.tail=data[-64:]
        self.stats.notify(f'{self.title} · {min(100,int(100*self.count/max(1,self.size)))}%')
        return data

def events(archive,name,stats,title,tags=None):
    with archive.open(name) as stream:
        reader=SafeReader(stream,stats,title,archive.getinfo(name).file_size)
        yield from etree.iterparse(reader,events=('start','end'),tag=tags,resolve_entities=False,load_dtd=False,no_network=True,huge_tree=False)

def clear(element):
    element.clear()
    while element.getprevious() is not None:del element.getparent()[0]

def small_xml(archive,name):
    from .documents import read_xml
    if archive.getinfo(name).file_size>8*1024*1024:error('Excel 구성 정보가 안전한 처리 범위를 초과합니다.')
    return read_xml(archive.read(name))

def shared_strings(archive,stats):
    if 'xl/sharedStrings.xml' not in archive.namelist():return []
    strings=[];parts=[];count=0;phonetic=0;length=0
    for event,node in events(archive,'xl/sharedStrings.xml',stats,'Excel 공통 문자열 읽기'):
        if event=='start':
            if node.tag==S+'rPh':phonetic+=1
            continue
        if node.tag==S+'t' and not phonetic:
            value=node.text or '';parts.append(value);length+=len(value)
            if length>200_000:error('Excel 셀 문자열이 안전한 처리 범위를 초과합니다.')
        elif node.tag==S+'rPh':phonetic-=1
        elif node.tag==S+'si':
            value=unescape(''.join(parts));parts=[];length=0
            if len(value)>32767:error('Excel 셀은 32,767자까지 처리할 수 있습니다.')
            count+=len(value)
            if count>MAX_CHARS or len(strings)>=MAX_CELLS:error('Excel 공통 문자열이 5,000만 자 또는 20만 개를 초과합니다.')
            strings.append(value)
        clear(node)
    return strings

def cell_value(cell,strings):
    typ=cell.get('t','n');v=cell.find(S+'v');formula=cell.find(S+'f') is not None
    if formula and (v is None or v.text is None):error('저장된 계산값이 없는 수식이 있습니다. Excel에서 계산·저장하거나 값으로 바꾼 뒤 다시 검사하세요.')
    if typ=='inlineStr':
        value=unescape(''.join(t.text or '' for t in cell.iter(S+'t') if not any(p.tag==S+'rPh' for p in t.iterancestors())))
    elif v is None or v.text is None:return None,formula
    elif typ=='s':
        index=int(v.text)
        if not 0<=index<len(strings):error('Excel 공통 문자열 참조가 올바르지 않습니다.')
        value=strings[index]
    elif typ=='d':
        from openpyxl.utils.datetime import from_ISO8601
        parsed=from_ISO8601(v.text)
        value=parsed.isoformat() if parsed is not None else v.text
    elif typ=='b':value=v.text=='1'
    elif typ=='n':
        value=float(v.text) if any(c in v.text for c in '.Ee') else int(v.text)
        if isinstance(value,float) and not math.isfinite(value):error('Excel 숫자 값을 읽을 수 없습니다.')
    else:value=unescape(v.text)
    if isinstance(value,str) and len(value)>32767:error('Excel 셀은 32,767자까지 처리할 수 있습니다.')
    return value,formula

def sheet_parts(archive):
    book=small_xml(archive,'xl/workbook.xml')
    links=small_xml(archive,'xl/_rels/workbook.xml.rels')
    targets={}
    for link in links:
        if not link.get('Type','').endswith('/worksheet'):continue
        if link.get('TargetMode')=='External':error('외부 연결 시트는 처리할 수 없습니다.')
        target=link.get('Target','')
        name=posixpath.normpath(target.lstrip('/') if target.startswith('/') else posixpath.join('xl',target))
        if not name.startswith('xl/') or '\\' in name or name not in archive.namelist():error('Excel 시트 경로가 올바르지 않습니다.')
        targets[link.get('Id')]=name
    sheets=book.find(S+'sheets')
    if sheets is None or not len(sheets) or len(sheets)>100:error('Excel 시트 개수는 1~100개여야 합니다.')
    result=[]
    for sheet in sheets:
        name=targets.get(sheet.get(R+'id'))
        if not name:error('지원하지 않는 시트가 포함되어 있습니다. 일반 워크시트로 저장하세요.')
        state=sheet.get('state','visible')
        if state not in {'visible','hidden','veryHidden'}:error('Excel 시트 표시 상태가 올바르지 않습니다.')
        result.append((name,state))
    return result

def clean_xlsx_path(source,target,stats,first_row_header):
    import openpyxl
    from openpyxl.styles import Font,PatternFill,Alignment
    from openpyxl.styles.numbers import BUILTIN_FORMATS,is_date_format,is_timedelta_format
    from openpyxl.utils.datetime import from_excel,MAC_EPOCH,WINDOWS_EPOCH
    from openpyxl.comments import Comment
    from .documents import plain_value
    stats.max_chars=MAX_CHARS;stats.retain_verify_values=False
    count=0;formulas=0;custom_formats=0;merges=0
    output=openpyxl.Workbook();output.remove(output.active)
    body_font=Font(name='LG스마트체 Regular',size=11,color='333333')
    header_font=Font(name='LG스마트체 Regular',size=11,color='A50034',bold=True)
    header_fill=PatternFill('solid',fgColor='FCE7EF')
    align=Alignment(vertical='top',wrap_text=True)
    try:
        with zipfile.ZipFile(source) as archive:
            infos=archive.infolist();names=archive.namelist()
            if len(infos)>3000 or len(set(names))!=len(names) or sum(i.file_size for i in infos)>MAX_EXPANDED:error('Excel 내부 구성은 3,000개, 압축 해제 크기는 2GB까지 지원합니다.')
            if any(i.flag_bits & 1 for i in infos):error('암호화된 Excel은 처리할 수 없습니다.')
            sheets=sheet_parts(archive)
            formats=['General'];date_flags=[False];date_count=0
            properties=small_xml(archive,'xl/workbook.xml').find(S+'workbookPr')
            epoch=MAC_EPOCH if properties is not None and properties.get('date1904') in {'1','true'} else WINDOWS_EPOCH
            if 'xl/styles.xml' in names:
                styles=small_xml(archive,'xl/styles.xml');xfs=styles.find(S+'cellXfs')
                if xfs is not None:
                    if len(xfs)>65000:error('Excel 셀 서식이 너무 많습니다.')
                    custom={int(n.get('numFmtId')):n.get('formatCode','') for n in styles.findall(S+'numFmts/'+S+'numFmt')}
                    formats=[BUILTIN_FORMATS.get(int(x.get('numFmtId','0'))) for x in xfs]
                    source_formats=[BUILTIN_FORMATS.get(int(x.get('numFmtId','0')),custom.get(int(x.get('numFmtId','0')),'General')) for x in xfs]
                    date_flags=[is_date_format(fmt) and not is_timedelta_format(fmt) for fmt in source_formats]
            strings=shared_strings(archive,stats)
            for si,(part,state) in enumerate(sheets,1):
                dest=output.create_sheet('시트'+str(si));dest.sheet_state=state
                dest.freeze_panes='A2' if first_row_header else None
                headers={};seen=set()
                tags=(S+'c',S+'row',S+'col',S+'mergeCell')
                for event,node in events(archive,part,stats,f'시트{si} 읽기·개인정보 검사',tags):
                    if event=='start':
                        if node.tag==S+'row':
                            ri=int(node.get('r','0'))
                            if not 1<=ri<=1048576:error('Excel 행 위치가 올바르지 않습니다.')
                            if node.get('ht'):dest.row_dimensions[ri].height=min(409,max(0,float(node.get('ht'))))
                            if node.get('hidden')=='1':dest.row_dimensions[ri].hidden=True
                        continue
                    if node.tag==S+'c':
                        coordinate=node.get('r','');row,col=coordinate_to_tuple(coordinate)
                        if not 1<=row<=1048576 or not 1<=col<=16384 or coordinate in seen:error('Excel 셀 위치가 올바르지 않거나 중복됩니다.')
                        seen.add(coordinate);count+=1
                        if count>MAX_CELLS:error('Excel은 파일 전체 실제 셀 200,000개까지 지원합니다.')
                        value,formula=cell_value(node,strings);formulas+=int(formula)
                        style=int(node.get('s','0'))
                        if style<0 or style>=len(formats):error('Excel 서식 참조가 올바르지 않습니다.')
                        if date_flags[style] and isinstance(value,(int,float)) and not isinstance(value,bool):
                            try:value=from_excel(value,epoch).isoformat()
                            except (OverflowError,ValueError):error('Excel 날짜 계산값이 올바르지 않습니다.')
                            date_count+=1
                        cell=dest.cell(row,col)
                        if value is not None:
                            text=plain_value(value)
                            if row==1:headers[col]=text
                            label=headers.get(col) if first_row_header and row>1 else None
                            location=f'시트{si} · {coordinate}'
                            cleaned=stats.clean(text,label,location)
                            if len(cleaned)>32767:error(f'{location} · 처리 후 셀 문자열이 32,767자를 초과하여 내보내기를 차단했습니다.')
                            if isinstance(value,str) or cleaned!=text:
                                cell.value=excel_value(cleaned,stats.last_spans);cell.data_type='s'
                                if stats.last_spans:cell.comment=Comment(detail_text(stats.last_spans)[:30000],'STT GUARD')
                            else:cell.value=value
                        cell.number_format=formats[style] or 'General'
                        custom_formats+=int(formats[style] is None)
                        cell.font=header_font if first_row_header and row==1 else body_font
                        if first_row_header and row==1:cell.fill=header_fill
                        cell.alignment=align
                        stats.notify(f'시트{si} 검사 중 · {count:,}셀 · {stats.chars:,}자')
                    elif node.tag==S+'col':
                        lo,hi=int(node.get('min','0')),int(node.get('max','0'))
                        if not 1<=lo<=hi<=16384:error('Excel 열 범위가 올바르지 않습니다.')
                        from openpyxl.utils.cell import get_column_letter
                        dimension=dest.column_dimensions[get_column_letter(lo)]
                        dimension.min=lo;dimension.max=hi;dimension.width=min(65,max(10,float(node.get('width','16'))));dimension.hidden=node.get('hidden')=='1'
                    elif node.tag==S+'mergeCell':
                        from openpyxl.worksheet.cell_range import CellRange
                        span=CellRange(node.get('ref'));merges+=(span.max_row-span.min_row+1)*(span.max_col-span.min_col+1)
                        if merges>MAX_CELLS:error('Excel 병합 영역이 200,000셀을 초과합니다.')
                        # Do not discard a stored value in a malformed merged cell.
                        if any(c.value is not None and (c.row,c.column)!=(span.min_row,span.min_col) for row_values in dest.iter_rows(min_row=span.min_row,max_row=span.max_row,min_col=span.min_col,max_col=span.max_col) for c in row_values):error('병합 영역에 여러 값이 있습니다. 병합을 풀고 다시 검사하세요.')
                        dest.merge_cells(str(span))
                    clear(node)
            strings.clear()
            omitted=sum(n.startswith(('xl/media/','xl/embeddings/','xl/charts/')) and not n.endswith('/') for n in names)
        legend=output.create_sheet('마스킹 안내');legend.append(['마스킹 유형','색상 표시'])
        for s in STYLES.values():
            legend.append([s['label'],'***']);legend.cell(legend.max_row,2).font=Font(name='LG스마트체 Regular',size=12,bold=True,color=s['color'])
        legend.column_dimensions['A'].width=28;legend.column_dimensions['B'].width=22
        for cell in legend[1]:cell.font=header_font;cell.fill=header_fill
        output.properties.creator='';output.properties.lastModifiedBy='';output.properties.title='개인정보 처리 수정본'
        stats.notify('Excel 수정본 저장 중',force=True);stats.check_cancel();output.save(target)
        stats.notes.append('Excel은 압축 내부를 순서대로 읽어 모든 시트의 실제 셀을 검사합니다. 100MB·압축 해제 2GB·20만 셀·전체 5,000만 자까지 지원합니다.')
        stats.notes.append('시트명은 일반 번호로 바꾸며 원본 메모·연결·이름 정의·개체·매크로·문서 속성은 복사하지 않습니다. 마스킹 안내와 원문 값 없는 유형 메모를 추가합니다.')
        if formulas:stats.notes.append(f'수식 {formulas}개를 저장된 계산값으로 바꿨습니다.')
        if custom_formats:stats.notes.append(f'사용자 지정 숫자 서식 {custom_formats}개를 기본 서식으로 바꿨습니다.')
        if date_count:stats.notes.append(f'날짜·시각 {date_count}개는 Excel 기준일을 반영한 표준 날짜 문자열로 검사·저장했습니다. 서식 안의 원문 문자열은 복사하지 않습니다.')
        if omitted:stats.notes.append(f'그림·차트·첨부 {omitted}개 제외: 개체 안의 내용은 검사하지 않았습니다.')
    finally:output.close()
    # Read the physical saved file and inspect every stored value, not its model.
    checked=0
    with zipfile.ZipFile(target) as archive:
        for si,(part,_) in enumerate(sheet_parts(archive),1):
            for event,node in events(archive,part,stats,f'저장된 수정본 재검사 · 시트{si}',(S+'c',S+'row')):
                if event=='start':continue
                if node.tag==S+'c':
                    value,formula=cell_value(node,[])
                    if formula:error('수정본에 수식이 남아 있어 내보내기를 차단했습니다.')
                    if value is not None:
                        text=plain_value(value);checked+=1
                        if text.strip() and scan(text,stats.rules,stats.cancel).output!=text:error(f'시트{si} · {node.get("r")} · 저장된 수정본 재검사에서 위험이 남아 내보내기를 차단했습니다.')
                    stats.notify(f'저장된 수정본 재검사 · {checked:,}셀')
                clear(node)
    stats.notes.append(f'저장된 수정본 {checked:,}셀 재검사 완료 · 적용 기준에서 추가 탐지 없음. 문맥·재식별 위험은 최종 검토가 필요합니다.')
