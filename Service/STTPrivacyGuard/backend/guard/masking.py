"""Shared masking colors and safe, source-free presentation metadata."""

STYLES = {
    'name': {'label':'이름', 'color':'A50034', 'background':'FCE7EF'},
    'contact': {'label':'연락처', 'color':'6B0030', 'background':'F3E5ED'},
    'address': {'label':'주소', 'color':'975000', 'background':'FFF0DA'},
    'identifier': {'label':'식별정보', 'color':'704080', 'background':'F1E9F5'},
    'finance': {'label':'금융정보', 'color':'715040', 'background':'F3EBE5'},
    'sensitive': {'label':'민감·인증정보', 'color':'BD321C', 'background':'FFF0EA'},
    'other': {'label':'기타·관리자 기준', 'color':'555555', 'background':'EEEEEE'},
}
CATEGORY_TYPES = {'이름':'name','연락처':'contact','주소':'address',
                  '고유식별정보':'identifier','생년월일':'identifier','업무식별정보':'identifier',
                  '온라인식별정보':'identifier','금융정보':'finance','민감정보 후보':'sensitive','인증정보':'sensitive'}

def type_for(category):
    return CATEGORY_TYPES.get(category,'other')

def spans_for(findings):
    """Translate source offsets to output offsets, including legacy saved results."""
    spans=[];delta=0
    for f in sorted(findings,key=lambda x:x['start']):
        marker=f['replacement'];start=f['start']+delta;end=start+len(marker)
        typ=f.get('mask_type') or type_for(f.get('primary_category') or next(iter(f.get('categories',[])),''))
        if marker:
            spans.append({'start':start,'end':end,'type':typ,'rules':list(f.get('rules',[])),
                          'categories':list(f.get('categories',[]))})
        delta+=len(marker)-(f['end']-f['start'])
    return spans

def legend_text():
    return '마스킹 색상 안내\n'+ '\n'.join(f"{s['label']}: *** · #{s['color']}" for s in STYLES.values())+'\n색상은 탐지·치환 유형이며 위험 등급이나 검증 완료 표시가 아닙니다.\n여러 기준이 겹치면 우선 적용 기준의 색을 쓰고 처리 내역에 모든 기준을 남깁니다.\nTXT·CSV·일반 텍스트 복사는 색을 보존하지 않습니다. 처리 유형·문자 위치·기준을 함께 확인하세요.'

def labels_for(findings):
    return sorted({STYLES[f.get('mask_type') or type_for(f.get('primary_category',''))]['label'] for f in findings})

def pieces(text,spans):
    cursor=0
    for item in sorted(spans,key=lambda s:s['start']):
        a,b=item['start'],item['end']
        if a<cursor or b>len(text) or a<0 or b<=a:raise ValueError('마스킹 표시 위치가 올바르지 않습니다.')
        if a>cursor:yield text[cursor:a],None
        yield text[a:b],item
        cursor=b
    if cursor<len(text):yield text[cursor:],None

def excel_value(text,spans):
    if not spans:return text
    from openpyxl.cell.rich_text import CellRichText,TextBlock
    from openpyxl.cell.text import InlineFont
    blocks=[]
    for value,item in pieces(text,spans):
        blocks.append(TextBlock(InlineFont(rFont='LG스마트체 Regular',sz=11,b=True,color=STYLES[item['type']]['color']),value) if item else value)
    return CellRichText(blocks)

def detail_text(spans):
    return '\n'.join(f"{i}. 결과 문자 {s['start']+1}~{s['end']} · {STYLES[s['type']]['label']} · {' / '.join(s['rules'])}" for i,s in enumerate(spans,1))

def color_text(widget,text,spans,offset=0):
    """Add tags without changing the output or making a read-only widget editable."""
    # Text's +Nc modifier counts characters, including a supplementary Unicode
    # character as one; Tcl string length and line-column indices differ.
    def index(pos):return f"1.0+{pos}c"
    for typ,style in STYLES.items():
        tag='mask-'+typ
        widget.tag_configure(tag,foreground='#'+style['color'],background='#'+style['background'],underline=True)
    for s in spans:
        widget.tag_add('mask-'+s['type'],index(s['start']+offset),index(s['end']+offset))

def add_legend(parent,family,status=None):
    import tkinter as tk
    from tkinter import ttk
    box=ttk.Frame(parent)
    ttk.Label(box,text='마스킹 유형',font=(family,10,'bold')).grid(row=0,column=0,sticky='w',padx=(0,10))
    for i,(typ,s) in enumerate(STYLES.items(),1):
        label=tk.Label(box,text='*** '+s['label'],fg='#'+s['color'],bg='#'+s['background'],font=(family,10),padx=6,pady=4)
        label.grid(row=1+(i-1)//4,column=(i-1)%4,sticky='w',padx=(0,6),pady=(0,4))
        if status:label.bind('<Button-1>',lambda e,t=s['label']:status.set('마스킹 처리 유형: '+t+' · 색상은 위험 등급이 아닙니다.'))
    return box
