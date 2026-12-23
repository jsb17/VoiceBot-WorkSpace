"""Small OOXML fixtures, authored as XML so tests never depend on Excel writing."""
from pathlib import Path
from xml.sax.saxutils import escape
import zipfile

NS='http://schemas.openxmlformats.org/spreadsheetml/2006/main'
def cell(address,value):
    if isinstance(value,(int,float)):return f'<c r="{address}"><v>{value}</v></c>'
    return f'<c r="{address}" t="inlineStr"><is><t xml:space="preserve">{escape(str(value))}</t></is></c>'
def book(path,sheets):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    names=list(sheets)
    with zipfile.ZipFile(path,'w',zipfile.ZIP_DEFLATED) as z:
        z.writestr('[Content_Types].xml','<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'+''.join(f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>' for i in range(1,len(names)+1))+'</Types>')
        z.writestr('_rels/.rels','<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        z.writestr('xl/workbook.xml',f'<workbook xmlns="{NS}" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>'+''.join(f'<sheet name="{escape(name)}" sheetId="{i}" r:id="rId{i}"/>' for i,name in enumerate(names,1))+'</sheets></workbook>')
        z.writestr('xl/_rels/workbook.xml.rels','<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'+''.join(f'<Relationship Id="rId{i}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{i}.xml"/>' for i in range(1,len(names)+1))+f'<Relationship Id="styles" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>')
        z.writestr('xl/styles.xml',f'<styleSheet xmlns="{NS}"><fonts count="1"><font><sz val="11"/><name val="Calibri"/></font></fonts><fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills><borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders><cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs><cellXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/></cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>')
        for i,(name,rows) in enumerate(sheets.items(),1):
            extra='<mergeCells count="1"><mergeCell ref="C3:E3"/></mergeCells><hyperlinks><hyperlink ref="I2" location="\'개요\'!A1" display="개요"/></hyperlinks>' if name.startswith('call-') else ''
            data=''.join(f'<row r="{r}">'+''.join(cell(f'{col}{r}',v) for col,v in cells.items())+'</row>' for r,cells in sorted(rows.items()))
            if name.startswith('call-'):data+='<row r="20"><c r="J20"><f>1+2</f><v>3</v></c></row>'
            z.writestr(f'xl/worksheets/sheet{i}.xml',f'<worksheet xmlns="{NS}"><dimension ref="A1:J25"/><sheetData>{data}</sheetData>{extra}</worksheet>')
    return path

def conversations(path):
    rows={1:dict(zip('ABCDEFGHI',['시각','call_id','모델','에이전트 버전','턴 수','종료','상담 유형','화자','대화'])),2:{'A':'2026-12-17 10:00:00','B':'call-1','D':'v5'},3:{'A':'2026-12-17 11:00:00','B':'call-2','D':'v5'},6:{'A':'구분','B':'콜 기록'},7:{'A':'통화 수','B':2}}
    return book(path,{'개요':rows,'화자 변수':{1:{'A':'보존할 보조 시트'}},'call-1':{1:{'A':'call-1'},2:{'A':'턴','B':'화자','C':'발화','F':'상태','I':'개요'},3:{'A':1,'B':'고객','C':'세탁기가 고장났어요','F':'의도','G':'잘못된 의도'},4:{'B':'봇','C':'구매 상담을 도와드릴게요'},5:{'B':'액션','C':'route_sales'},8:{'B':'통화 정보'},9:{'B':'발신번호','C':'테스트'}},'call-2':{1:{'A':'call-2'},2:{'A':'턴','B':'화자','C':'발화','F':'상태'},3:{'A':1,'B':'고객','C':'수리를 요청합니다','F':'의도','G':'수리'},4:{'B':'봇','C':'접수를 도와드릴게요'},8:{'B':'통화 정보'}}})

def criteria(root):
    root=Path(root);base=root/'eval/base_doc'
    book(base/'유즈케이스.xlsx',{'유즈케이스':{1:{'A':'유즈케이스','B':'의도','C':'봇 처리'},2:{'A':'F010','B':'수리','C':'고장 접수 의도를 수리로 분류한다'}}})
    book(base/'의도.xlsx',{'세부 의도':{1:{'A':'의도','B':'세부의도','C':'정의'},2:{'A':'수리','B':'고장접수','C':'고장난 제품의 수리를 요청'}}})
    (base/'GSCS_THREE.json').write_text('{\n [{"product_name":"세탁기","symp_code_three":"S1","symp_name_three":"고장","consult_level":"1","pl_flag":"N"}]\n}',encoding='utf-8')
    prompt=root/'eval/prompt/review.md';prompt.parent.mkdir(parents=True,exist_ok=True);prompt.write_text('정의서로 검수합니다.',encoding='utf-8')

def result(call,bad=False):
    value={'call_id':call['call_id'],'label':'BAD' if bad else 'GOOD','confidence':95,'state_score':10 if bad else 20,'flow_score':20 if bad else 30,'action_score':30,'routing_score':20,'usecases':['F010'],'reason':'의도 기준에 따른 실제 판정','limitations':[],'evidence':[{'reference_id':'REF','quote':'고장 접수 의도를 수리로 분류한다'}],'issues':[{'category':'intent','source_cell':'G3','detail':'수리 목적을 잘못 분류','as_is':'잘못된 의도','expected':'수리','reference_ids':['REF']}] if bad else [],'corrections':[{'cell':'G3','old':'잘못된 의도','new':'수리','reason':'접수 목적','reference_ids':['REF']}] if bad else [],'to_be':[{'row':4,'utterance':'고장 접수를 도와드릴게요','action':'route_repair','usecase':'F010','reason':'고객 목적에 맞는 안내'}] if bad else []}
    value['analysis']={'customer_goal':{'value':'수리 요청','evidence':[{'cell':'C3','quote':call['turns'][0]['text']}]},'product':{'value':'','evidence':[]},'symptom':{'value':'','evidence':[]},'outcome':{'status':'unknown','reason':'완료 여부 확인 불가','evidence':[]},'issue_details':[{'issue_index':0,'usecase':'F010','stage':'intent','subtype':'intent_misclassification','severity':'medium','root_cause':'수리 목적을 잘못 분류','improvement':'수리 접수 의도로 전환'}] if bad else [],'friction':[]}
    return value


def aicc_csv(path,encoding='utf-8-sig'):
    content='대화ID,화자,시작 일시,종료 일시\ncall-2,콜봇,2026-12-17 11:00:03,2026-12-17 11:00:05\ncall-1,고객,2026-12-17 10:00:00,2026-12-17 10:00:02\ncall-1,콜봇,2026-12-17 10:00:03,2026-12-17 10:00:05\ncall-2,고객,2026-12-17 11:00:00,2026-12-17 11:00:02\n'
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(content.encode(encoding));return path
