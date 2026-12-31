"""Read-only views of the actual workbook, retaining source column order."""
from openpyxl import load_workbook
from .documents import text
def overview(path,parsed,offset=0,label='',labels=None):
    calls=[c for c in parsed['calls'] if not label or (labels or {}).get(c['call_id'])==label]
    selected=calls[offset:offset+50];rows={c['summary_row']:c for c in selected}
    book=load_workbook(path,read_only=True,data_only=False)
    try:
        ws=book['개요'];header=parsed['summary_header'];columns=[text(c.value) for c in ws[header]]
        add_label=labels is not None and '라벨' not in columns
        if add_label:columns.append('라벨')
        result=[]
        for number,row in enumerate(ws.iter_rows(min_row=min(rows,default=header+1),max_row=max(rows,default=header)),min(rows,default=header+1)):
            call=rows.get(number)
            if call:result.append({'call_id':call['call_id'],'sheet':call['sheet'],'cells':[text(c.value) for c in row]+([(labels or {}).get(call['call_id'],'')] if add_label else [])})
        return {'columns':columns,'rows':result,'total':len(calls),'offset':offset}
    finally:book.close()

def detail(path,call,offset=0,limit=150):
    from openpyxl.cell.rich_text import CellRichText,TextBlock
    book=load_workbook(path,read_only=True,data_only=False,rich_text=True)
    try:
        ws=book[call['sheet']]
        if limit is None and ws.max_row>10000:raise ValueError('대화 시트가 10,000행을 넘어 한 화면에 표시할 수 없습니다.')
        last=ws.max_row if limit is None else min(ws.max_row,offset+limit)
        if ws.max_column>180:raise ValueError('대화 시트 열이 너무 많아 표시할 수 없습니다.')
        rows=list(ws.iter_rows(min_row=offset+1,max_row=last));rich={}
        # The read-only Excel parser flattens inline rich text; read only this sheet's OOXML runs.
        import zipfile
        from .workbook import root,Q,REL
        with zipfile.ZipFile(path) as archive:
            workbook=root(archive.read('xl/workbook.xml'));rels=root(archive.read('xl/_rels/workbook.xml.rels'));targets={r.get('Id'):r.get('Target') for r in rels}
            item=next(n for n in workbook.find(Q('sheets')) if n.get('name')==call['sheet']);target=targets[item.get('{'+REL+'}id')];part=target.lstrip('/') if target.startswith('/') else 'xl/'+target
            node=root(archive.read(part))
            for cell in node.findall('.//'+Q('sheetData')+'/'+Q('row')+'/'+Q('c')):
                address=cell.get('r');number=int(''.join(c for c in address if c.isdigit()))
                if not offset<number<=last:continue
                inline=cell.find(Q('is'))
                if inline is None or inline.find(Q('r')) is None:continue
                spans=[]
                for run in inline.findall(Q('r')):
                    props=run.find(Q('rPr'));strike=props.find(Q('strike')) if props is not None else None;color=props.find(Q('color')) if props is not None else None
                    spans.append({'text':''.join(run.itertext()),'strike':strike is not None and strike.get('val','1') not in ('0','false'),'color':color.get('rgb') if color is not None else None})
                rich[address]=spans
        return {'rich_cells':rich,'call_id':call['call_id'],'sheet':call['sheet'],'columns':ws.max_column,'total_rows':ws.max_row,'offset':offset,
                'rows':[{'row':number,'cells':[text(c.value) for c in row]} for number,row in enumerate(rows,offset+1)],'turns':call['turns'],'states':call['states']}
    finally:book.close()
