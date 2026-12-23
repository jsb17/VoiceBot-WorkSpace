"""Observed customer-end → next-bot-start intervals; never inferred timestamps."""
from datetime import datetime,timedelta,timezone
import re

TITLE='봇 발화 생성까지의 텀(초)'
KST=timezone(timedelta(hours=9))
def parse(value):
    value=re.sub(r'^(\d{4})\.(\d{2})\.(\d{2})(?=[ T])',r'\1-\2-\3',str(value or '').strip())
    if len(value)<16:raise ValueError('시각 없음')
    d=datetime.fromisoformat(value.replace('Z','+00:00'))
    return d.replace(tzinfo=KST) if d.tzinfo is None else d

def intervals(call):
    result=[];previous=None
    # Ignore action metadata, but never skip an untimed customer/bot utterance.
    for turn in call['turns']:
        if turn['speaker'] not in ('고객','봇') or not turn['text'].strip():continue
        if turn['speaker']=='봇' and previous and previous['speaker']=='고객':
            item={'call_id':call['call_id'],'sheet':call['sheet'],'customer_row':previous['row'],'bot_row':turn['row'],'turn':turn['turn'],'customer_end':previous.get('종료 일시',''),'bot_start':turn.get('시작 일시',''),'seconds':None,'status':'missing_time'}
            try:
                customer_end=parse(previous.get('종료 일시'));bot_start=parse(turn.get('시작 일시'))
                customer_start=parse(previous['시작 일시']) if previous.get('시작 일시') else customer_end
                bot_end=parse(turn['종료 일시']) if turn.get('종료 일시') else bot_start
                seconds=(bot_start-customer_end).total_seconds()
                if customer_end<customer_start or bot_end<bot_start:item['status']='invalid_time'
                elif seconds<0:item['status']='overlap'
                else:item.update(seconds=round(seconds,6),status='measured')
            except (ValueError,TypeError,OverflowError):pass
            result.append(item)
        previous=turn
    return result

def summarize(calls):
    rows=[i for call in calls for i in intervals(call)];valid=[i for i in rows if i['seconds'] is not None]
    return {'pairs':len(rows),'measured':len(valid),'missing':sum(i['status']=='missing_time' for i in rows),'overlap':sum(i['status']=='overlap' for i in rows),'invalid':sum(i['status']=='invalid_time' for i in rows),
            'average_seconds':sum(i['seconds'] for i in valid)/len(valid) if valid else None,
            'minimum':min(valid,key=lambda i:i['seconds']) if valid else None,'maximum':max(valid,key=lambda i:i['seconds']) if valid else None,
            'basis':'직전 고객 발화 종료 → 다음 봇 발화 시작. AICC에 기록된 시각 차이이며 실제 모델 생성 시간만을 분리한 값은 아닙니다.'}

def write_columns(sheet,call):
    from .workbook import Sheet
    headers={''.join(c.itertext()):Sheet.col(c.get('r')) for c in sheet.rows.get(2,[])}
    start=headers.get('발화 시작 일시',headers.get('시작 일시'));end=headers.get('발화 종료 일시',headers.get('종료 일시'))
    if start is None or end is None:
        start=sheet.max_col+2;end=start+1
        for col,name,key in ((start,'발화 시작 일시','시작 일시'),(end,'발화 종료 일시','종료 일시')):
            sheet.width(col,25)
            for turn in call['turns']:sheet.write(turn['row'],col,turn.get(key,''))
    sheet.write(2,start,'발화 시작 일시',header=True);sheet.write(2,end,'발화 종료 일시',header=True)
    col=headers.get(TITLE,headers.get('봇 발화 생성까지의 텀',end+1))
    if TITLE not in headers and '봇 발화 생성까지의 텀' not in headers and any(Sheet.col(c.get('r'))==col for c in sheet.rows.get(2,[])):col=sheet.max_col+2
    sheet.width(col,27);sheet.write(2,col,TITLE,header=True)
    from openpyxl.utils import get_column_letter
    for position in (start,col):
        cell=sheet.cells.get(get_column_letter(position)+'1')
        if cell is not None and ''.join(cell.itertext()) in ('AICC 발화 시각 · ID/화자/발화순서 조인','초 · 고객 종료 → 다음 봇 시작'):sheet.write(1,position,'')
    by_row={i['bot_row']:i for i in intervals(call)}
    for turn in call['turns']:
        item=by_row.get(turn['row']);value=''
        if item:value=item['seconds'] if item['seconds'] is not None else {'missing_time':'미계산: 시각 누락','overlap':'미계산: 발화 겹침','invalid_time':'미계산: 시각 역전'}[item['status']]
        sheet.write(turn['row'],col,value)

def export_with_timing(source,target,parsed):
    """Add a derived column without altering any existing reviewed values or source file."""
    import os,zipfile
    from pathlib import Path
    from .workbook import Sheet,Styles,root,raw,Q,REL
    source,target=Path(source),Path(target)
    if source.resolve()==target.resolve():raise ValueError('원본은 덮어쓰지 않습니다.')
    if target.exists():return target
    target.parent.mkdir(parents=True,exist_ok=True)
    import tempfile
    fd,name=tempfile.mkstemp(suffix='.xlsx.tmp',dir=target.parent);os.close(fd);temp=Path(name)
    try:
        with zipfile.ZipFile(source) as archive:
            workbook=root(archive.read('xl/workbook.xml'));rels=root(archive.read('xl/_rels/workbook.xml.rels'));relmap={r.get('Id'):r.get('Target') for r in rels}
            paths={s.get('name'):(relmap[s.get('{'+REL+'}id')].lstrip('/') if relmap[s.get('{'+REL+'}id')].startswith('/') else 'xl/'+relmap[s.get('{'+REL+'}id')]) for s in workbook.find(Q('sheets'))}
            styles=Styles(root(archive.read('xl/styles.xml')));changes={}
            strings=[]
            if 'xl/sharedStrings.xml' in archive.namelist():
                strings=[''.join(v.itertext()) for v in root(archive.read('xl/sharedStrings.xml'))]
            def content(cell):
                if cell.get('t')=='s':
                    item=cell.find(Q('v'))
                    return strings[int(item.text)] if item is not None else ''
                return ''.join(cell.itertext())
            for path in paths.values():
                node=root(archive.read(path));dirty=False
                for row in node.find(Q('sheetData')):
                    if any(re.fullmatch(r'품질개선 분석 JSON \d+',content(c)) for c in row):
                        for cell in row:
                            for child in list(cell):cell.remove(child)
                            cell.attrib.pop('t',None)
                        dirty=True
                if dirty:changes[path]=raw(node)
            for call in parsed['calls']:
                sheet=Sheet(root(changes.get(paths[call['sheet']],archive.read(paths[call['sheet']]))),styles);write_columns(sheet,call);changes[paths[call['sheet']]]=sheet.finish()
            changes['xl/styles.xml']=raw(styles.node)
            with zipfile.ZipFile(temp,'w') as out:
                for item in archive.infolist():out.writestr(item,changes.get(item.filename,archive.read(item.filename)))
        os.replace(temp,target)
    finally:temp.unlink(missing_ok=True)
    return target
