"""Patch review annotations into AS-IS cells and append feedback below them.

Input files are never overwritten. Observed text remains visible, while only
identified wrong spans are struck and suggestions are red. Unchanged parts,
formulas and native hyperlinks are retained.
"""
from copy import deepcopy
import os
import math
import unicodedata
from pathlib import Path,PurePosixPath
import zipfile
from lxml import etree as ET
from openpyxl import load_workbook
from openpyxl.utils import get_column_letter

NS='http://schemas.openxmlformats.org/spreadsheetml/2006/main'
REL='http://schemas.openxmlformats.org/officeDocument/2006/relationships'
Q=lambda name:'{'+NS+'}'+name
PARSER=ET.XMLParser(resolve_entities=False,no_network=True)


def root(raw):return ET.fromstring(raw,PARSER)
def raw(element):return ET.tostring(element,encoding='utf-8',xml_declaration=True,standalone=True)


class Styles:
    def __init__(self,node):
        self.node=node;self.fonts=node.find(Q('fonts'));self.fills=node.find(Q('fills'));self.xfs=node.find(Q('cellXfs'));self.cache={}
    def create(self,base=0,red=False,header=False):
        key=(base,red,header)
        if key in self.cache:return self.cache[key]
        xf=deepcopy(self.xfs[int(base)] if int(base)<len(self.xfs) else self.xfs[0])
        font=deepcopy(self.fonts[int(xf.get('fontId','0'))])
        if red or header:
            for child in list(font):
                if child.tag==Q('color'):font.remove(child)
            ET.SubElement(font,Q('color'),rgb='FFFF0000')
        if header and font.find(Q('b')) is None:ET.SubElement(font,Q('b'))
        self.fonts.append(font);self.fonts.set('count',str(len(self.fonts)));xf.set('fontId',str(len(self.fonts)-1));xf.set('applyFont','1')
        if header:
            fill=ET.SubElement(self.fills,Q('fill'));pattern=ET.SubElement(fill,Q('patternFill'),patternType='solid')
            ET.SubElement(pattern,Q('fgColor'),rgb='FFFFF2B3');ET.SubElement(pattern,Q('bgColor'),indexed='64')
            self.fills.set('count',str(len(self.fills)));xf.set('fillId',str(len(self.fills)-1));xf.set('applyFill','1')
        alignment=xf.find(Q('alignment'))
        if alignment is None:alignment=ET.Element(Q('alignment'));xf.insert(0,alignment)
        alignment.set('wrapText','1');alignment.set('vertical','top');xf.set('applyAlignment','1')
        self.xfs.append(xf);self.xfs.set('count',str(len(self.xfs)));index=len(self.xfs)-1;self.cache[key]=index;return index


class Sheet:
    def __init__(self,node,styles):
        self.node=node;self.styles=styles;self.data=node.find(Q('sheetData'))
        self.rows={int(r.get('r')):r for r in self.data};self.cells={c.get('r'):c for r in self.data for c in r if c.tag==Q('c')}
        self.max_row=max(self.rows,default=1);self.max_col=1;self.widths={}
        existing_cols=node.find(Q('cols'))
        if existing_cols is not None:
            for col in existing_cols:
                for index in range(int(col.get('min')),int(col.get('max'))+1):self.widths[index]=float(col.get('width','12'))
        for address in self.cells:
            letters=''.join(x for x in address if x.isalpha());num=0
            for letter in letters:num=num*26+ord(letter)-64
            self.max_col=max(self.max_col,num)
    def cell(self,row,col):
        address=get_column_letter(col)+str(row)
        if address in self.cells:return self.cells[address]
        if row not in self.rows:
            node=ET.Element(Q('row'),r=str(row));position=next((i for i,v in enumerate(self.data) if int(v.get('r'))>row),len(self.data));self.data.insert(position,node);self.rows[row]=node
        node=ET.Element(Q('c'),r=address)
        existing=list(self.rows[row]);position=next((i for i,v in enumerate(existing) if v.tag==Q('c') and self.col(v.get('r'))>col),len(existing))
        self.rows[row].insert(position,node);self.cells[address]=node;self.max_row=max(self.max_row,row);self.max_col=max(self.max_col,col);return node
    @staticmethod
    def col(address):
        result=0
        for letter in ''.join(c for c in address if c.isalpha()):result=result*26+ord(letter)-64
        return result
    def write(self,row,col,value,red=False,header=False,base=0,runs=None):
        cell=self.cell(row,col);style=int(cell.get('s',base));cell.set('s',str(self.styles.create(style,red,header)))
        for child in list(cell):cell.remove(child)
        if isinstance(value,(int,float)) and runs is None:
            cell.attrib.pop('t',None);ET.SubElement(cell,Q('v')).text=str(value)
        else:
            cell.set('t','inlineStr');inline=ET.SubElement(cell,Q('is'))
            if runs is None:node=ET.SubElement(inline,Q('t'));node.set('{http://www.w3.org/XML/1998/namespace}space','preserve');node.text='' if value is None else str(value)
            else:
                for content,strike,color in runs:
                    if not content:continue
                    run=ET.SubElement(inline,Q('r'));props=ET.SubElement(run,Q('rPr'))
                    if strike:ET.SubElement(props,Q('strike'))
                    if color:ET.SubElement(props,Q('color'),rgb=color)
                    node=ET.SubElement(run,Q('t'));node.set('{http://www.w3.org/XML/1998/namespace}space','preserve');node.text=content
        text_value=str(value or '') if runs is None else ''.join(part[0] for part in runs)
        width=max(8,self.widths.get(col,12)-2)
        lines=min(18,sum(max(1,math.ceil(sum(2 if unicodedata.east_asian_width(ch) in ('W','F') else 1 for ch in line)/width)) for line in text_value.split('\n')))
        rownode=self.rows[row];height=max(float(rownode.get('ht','15')),min(300,15*lines))
        rownode.set('ht',str(height));rownode.set('customHeight','1')
    def width(self,col,width):
        self.widths[col]=width
        columns=self.node.find(Q('cols'))
        if columns is None:
            columns=ET.Element(Q('cols'));position=list(self.node).index(self.data);self.node.insert(position,columns)
        # Authored columns are always beyond the original sheet extent.
        ET.SubElement(columns,Q('col'),min=str(col),max=str(col),width=str(width),customWidth='1')
    def finish(self):
        dimension=self.node.find(Q('dimension'))
        if dimension is not None:dimension.set('ref','A1:'+get_column_letter(self.max_col)+str(self.max_row))
        return raw(self.node)


DETAIL_LABELS={'intent':'BAD-의도 인식 오류','product':'BAD-제품/증상 인식 오류','state':'BAD-기타 상태값 오류','answer':'BAD-질문 미응답/오답','flow':'BAD-대화 흐름 오류','action':'BAD-액션 오류/누락','routing':'BAD-큐/DNIS 오류','other':'BAD-기타 요구사항 위반'}


def stats_for(results):
    from collections import Counter
    labels=Counter(r.get('label','') for r in results if r.get('status')=='complete')
    valid=[r for r in results if r.get('status')=='complete' and r.get('label') in ('GOOD','BAD')]
    categories=Counter(issue['category'] for r in valid for issue in r.get('issues',[]))
    cases=Counter(code for r in valid if r['label']=='BAD' for code in set(r.get('usecases',[])))
    detail=Counter()
    for r in valid:
        tags={DETAIL_LABELS.get(i['category'],'BAD-기타 요구사항 위반') for i in r.get('issues',[])}
        if r['label']=='GOOD' and not tags:tags.add('GOOD-정상')
        if r.get('confidence',100)<80:tags.add('판정 근거 재확인')
        detail.update(tags)
    confidence_bands=[('0~59',0,59),('60~79',60,79),('80~89',80,89),('90~100',90,100)]
    score_bands=[('0~39',0,39),('40~59',40,59),('60~79',60,79),('80~89',80,89),('90~99',90,99),('100',100,100)]
    return {'total':len(results),'good':labels['GOOD'],'bad':labels['BAD'],'no_dialogue':labels['에러'],
            'failed':sum(r.get('status')=='failed' for r in results),'pending':sum(r.get('status')=='pending' for r in results),'excluded':sum(r.get('status')=='excluded' for r in results),'processed':sum(r.get('status') in ('complete','failed') for r in results),'evaluated':len(valid),
            'bad_rate':round(labels['BAD']/len(valid)*100,2) if valid else None,
            'good_rate':round(labels['GOOD']/len(valid)*100,2) if valid else None,
            'average_score':round(sum(r['score'] for r in valid)/len(valid),2) if valid else None,
            'average_confidence':round(sum(r['confidence'] for r in valid)/len(valid),2) if valid else None,
            'low_confidence':sum(r['confidence']<80 for r in valid),
            'confidence_distribution':[{'label':name,'count':sum(low<=r['confidence']<=high for r in valid)} for name,low,high in confidence_bands],
            'score_distribution':[{'label':name,'count':sum(low<=r['score']<=high for r in valid)} for name,low,high in score_bands],
            'detail_labels':[{'label':name,'count':n} for name,n in detail.most_common()],
            'categories':[{'label':name,'count':n} for name,n in categories.most_common()],
            'bad_usecases':[{'label':name,'count':n} for name,n in cases.most_common(15)]}


def write_review(source,target,parsed,results,criteria_hash,include_timing=True):
    source,target=Path(source).resolve(),Path(target).resolve()
    if source==target:raise ValueError('원본 파일은 덮어쓸 수 없습니다.')
    if len(results)!=len(parsed['calls']):raise ValueError('검수 대상과 결과 건수가 다릅니다.')
    by_id={r['call_id']:r for r in results}
    if len(by_id)!=len(results) or set(by_id)!={c['call_id'] for c in parsed['calls']}:raise ValueError('콜 ID 매핑이 일치하지 않습니다.')
    replacements={};stats=stats_for(results)
    with zipfile.ZipFile(source) as archive:
        workbook=root(archive.read('xl/workbook.xml'));rels=root(archive.read('xl/_rels/workbook.xml.rels'))
        relmap={r.get('Id'):r.get('Target') for r in rels}
        paths={}
        for item in workbook.find(Q('sheets')):
            path=relmap[item.get('{'+REL+'}id')]
            paths[item.get('name')]=path.lstrip('/') if path.startswith('/') else 'xl/'+path
        styles=Styles(root(archive.read('xl/styles.xml')))
        summary=Sheet(root(archive.read(paths['개요'])),styles)
        first=summary.max_col+1
        columns=['올바른 유즈케이스','상세 라벨','라벨 신뢰도','대화 점수','대화 점수 근거','검수 상태','라벨']
        for i,name in enumerate(columns):summary.write(parsed['summary_header'],first+i,name,header=True);summary.width(first+i,[24,38,15,15,65,18,12][i])
        for call in parsed['calls']:
            value=by_id[call['call_id']];complete=value.get('status')=='complete';label=value.get('label','')
            tag_names={'intent':'BAD-의도 인식 오류','product':'BAD-제품/증상 인식 오류','state':'BAD-기타 상태값 오류','answer':'BAD-질문 미응답/오답','flow':'BAD-대화 흐름 오류','action':'BAD-액션 오류/누락','routing':'BAD-큐/DNIS 오류','other':'BAD-기타 요구사항 위반'}
            tags=sorted({tag_names[i['category']] for i in value.get('issues',[])})
            if not tags:tags=['GOOD-정상'] if label=='GOOD' else ['에러-대화 기록 없음'] if label=='에러' else []
            if complete and label in ('GOOD','BAD') and value.get('confidence',100)<80:tags.append('판정 근거 재확인')
            values=[' → '.join(value.get('usecases',[])),' | '.join(tags),value.get('confidence') if complete else '',
                    value.get('score') if complete else '',value.get('reason',''), '검수 완료' if complete else {'pending':'미검수(중단)','excluded':'테스트 제외'}.get(value.get('status'),'검수 실패'),label if complete else '']
            for i,item in enumerate(values):summary.write(call['summary_row'],first+i,item,red=i in (1,2,3,6))
            if not complete:continue
            sheet=Sheet(root(archive.read(paths[call['sheet']])),styles)
            from .timing import write_columns
            if include_timing:write_columns(sheet,call)
            feedback_col=1
            if label=='BAD':
                from .inline_review import annotate
                annotate(sheet,call,value)
            feedback=sheet.max_row+3
            for col,title in enumerate(['피드백 항목','설명','해당 라벨','입력'],feedback_col):sheet.write(feedback,col,title,header=True)
            rows=[('라벨','검수 결과','항상',label),('유즈케이스','시간순 실제 매핑','항상',' → '.join(value.get('usecases',[])) or '판정 불가(대화 없음)'),
                  ('라벨 신뢰도','판정 근거의 명확성','항상',value.get('confidence','')),('대화 점수','AS-IS 수행 품질','항상',value.get('score','')),
                  ('판정 근거','기준과 실제 수행 비교','항상',value.get('reason','')),('문제 유형','확인된 불일치','BAD','요구사항 위반' if label=='BAD' else ''),
                  ('어긴 문장','실제 AS-IS 원문','BAD','\n'.join(i['as_is'] for i in value.get('issues',[]))),
                  ('원하는 동작','고객 목적에 맞는 처리','BAD','\n'.join(i['expected'] for i in value.get('issues',[]))),
                  ('검증 제한','확인할 수 없었던 범위','항상','\n'.join(value.get('limitations',[]))),
                  ('기준 인용','기준 ID와 원문','항상','\n'.join(e['reference_id']+': '+e['quote'] for e in value.get('evidence',[])))]
            analysis=value.get('analysis')
            if analysis:
                rows += [('고객 목적','실제 고객 요청','분석',analysis['customer_goal']['value']),('제품 / 증상','검수에서 확인한 분류','분석',(analysis['product']['value'] or '미확정')+' / '+(analysis['symptom']['value'] or '미확정')),
                         ('상담 결과','실제 기록에서 확인한 처리 결과','분석',analysis['outcome']['status']+' · '+analysis['outcome']['reason']),
                         ('문제 원인 / 개선안','문제별 단계·심각도·조치','분석','\n'.join(f"{d['usecase']} / {d['stage']} / {d['severity']} / {d['subtype']}\n원인: {d['root_cause']}\n개선: {d['improvement']}" for d in analysis['issue_details'])),
                         ('반복 / 정체','실제 인용 근거가 있는 진행 문제','분석','\n'.join(f"{f['kind']} / {f['stage']}: {f['reason']}" for f in analysis['friction']))]
            from .inline_review import merge_feedback_input
            merge_feedback_input(sheet,feedback)
            for offset,row in enumerate(rows,1):
                merge_feedback_input(sheet,feedback+offset)
                for col,item in enumerate(row,feedback_col):sheet.write(feedback+offset,col,item,red=col==feedback_col+3)
            replacements[paths[call['sheet']]]=sheet.finish()
        footer=summary.max_row+3
        lines=[('검증 결과',f"GOOD {stats['good']} / BAD {stats['bad']} / 대화 없음 {stats['no_dialogue']} / 검수 실패 {stats['failed']} / 미검수 {stats['pending']} / 테스트 제외 {stats['excluded']} (전체 {stats['total']})"),
               ('라벨 비율 분모','GOOD/BAD 비율은 검수 완료 GOOD+BAD 기준. 대화 없음·검수 실패·미검수·테스트 제외는 별도 표시합니다.'),('대화 점수 평균',stats['average_score']),
               ('라벨 신뢰도 평균',stats['average_confidence']),('점수 집계 분모','실제 대화가 있는 검수 완료 GOOD/BAD만 포함'),('기준 SHA-256',criteria_hash)]
        lines += [('신뢰도 '+r['label'],r['count']) for r in stats['confidence_distribution']]+[('대화 점수 '+r['label'],r['count']) for r in stats['score_distribution']]
        for i,(label,value) in enumerate(lines):summary.write(footer+i,1,label,red=True);summary.write(footer+i,2,value,red=i==0)
        replacements[paths['개요']]=summary.finish();replacements['xl/styles.xml']=raw(styles.node)
        target.parent.mkdir(parents=True,exist_ok=True);temp=target.with_suffix('.xlsx.tmp')
        try:
            with zipfile.ZipFile(temp,'w') as output:
                for item in archive.infolist():output.writestr(item,replacements.get(item.filename,archive.read(item.filename)))
            # Reopen the actual saved package and reconcile every label before publication.
            with temp.open('rb') as saved:
                checked=load_workbook(saved,read_only=True,data_only=False)
                try:
                    if checked.sheetnames!=parsed['sheet_names']:raise ValueError('원본 시트 구조가 변경되었습니다.')
                    for call in parsed['calls']:
                        expected=by_id[call['call_id']].get('label','') if by_id[call['call_id']].get('status')=='complete' else None
                        if checked['개요'].cell(call['summary_row'],first+6).value not in (expected,'' if expected is None else expected):raise ValueError('저장된 라벨이 검수 결과와 다릅니다.')
                finally:checked.close()
            os.replace(temp,target)
        finally:temp.unlink(missing_ok=True)
    return stats
