"""Synthetic STT demonstrations; run the shipped inspection and document code."""
import csv
from copy import deepcopy
from .demo_common import DemoSession,frame
from .rules import defaults
from .engine import scan,duplicate_checks,validate_rule
from .files import SAMPLE,read_records,batch_scan,export_results
from .documents import scan_folder,format_word_run

PURPOSE='상담 STT와 문서의 개인정보 후보를 찾아 수정본을 만들고, 음성봇에 제공하기 전 사람이 확인할 근거를 제공합니다.'
OVERVIEW=[('입력','상담 STT 한 건\n상담내용 CSV·Excel\nWord·Excel·TXT·CSV 폴더'),('처리','기본·관리자 기준 탐지\n개인정보 구간 치환\n치환 결과 재검사'),('결과','원문·수정문 비교\n적용 기준·처리 위치\n수정 파일·검사 보고서')]
GUIDE=[('single','한 건 검사','상담 내용을 입력해 수정문과 적용 기준을 비교합니다. 개인정보는 ***로 표시하며 유형별 색상·범례·처리 내역으로 구분합니다. [고객]·[상담사]는 유지합니다.'),('batch','템플릿 파일 검사','상담내용 열을 읽어 상담별 수정 결과와 실패·빈 행을 확인합니다.'),('folder','폴더 문서 검사','Word·Excel에는 ***별 유형 색상과 범례를 넣습니다. TXT·CSV는 처리 내역으로 구분하며 원본은 유지합니다.'),('master','기준 마스터','기본·관리자 기준, 출처, ON/OFF와 중복·충돌을 관리합니다.'),('updates','업데이트','자동 업데이트 ON/OFF와 게시 위치·실행 이력을 관리합니다.')]
SCENARIOS=[('single','상담 STT 탐지·치환','가상 상담의 이름·연락처·주소를 처리하고 제품 문의 내용이 남는지 확인합니다.'),('spoken','구술 번호·검토 사항','한글로 읽은 전화번호와 남은 문맥 검토 사항을 실제 검사로 확인합니다.'),('custom','추가 기준·중복 점검','회사별 식별코드의 체험 기준을 ON/OFF하고, 동일 기준을 다시 넣었을 때 차단되는지 보여줍니다.'),('documents','Word·Excel·TXT·CSV','가상 문서 4개를 실제 폴더 검사 기능으로 처리해 수정본과 처리 내역을 만듭니다.')]
PARAMETERS=[('custom','추가 기준 주제 ON/OFF','ON',['ON','OFF'])]
SCENARIOS.append(('rescan','기존 마스킹·재검사','이미 가린 표시와 일반 안내는 유지하고, 남은 이름·번호·동호수를 처리한 뒤 다시 검사합니다.'))
GUIDE[2]=('folder','폴더 문서 검사','Excel은 100MB·실제 20만 셀·5,000만 자까지 순차 읽기합니다. 다른 문서는 10MB·500만 자입니다. 단계별 진행과 저장 후 재검사를 확인하며 원본은 유지합니다.')
STEPS=['자료 준비','개인정보 검사','결과·기준 검토','수정본 생성']
NARRATION=['이름과 번호가 포함된 가상 상담·문서를 준비합니다.','프로그램의 실제 기본 기준과 선택한 체험 기준으로 검사합니다.','***의 유형별 색상과 유지된 [고객]·[상담사] 구분, 탐지 근거를 비교합니다. 문서 주제는 실제 폴더 검사를 실행합니다.','실제 수정 파일·검사 결과와 발표용 시연 보고서를 저장합니다.']
LIMITS='자동 치환과 미탐지는 개인정보 부재를 보장하지 않습니다. 이름·주소·구술·간접 식별과 의미 보존은 사람이 최종 검토해야 합니다. 시연에는 프로그램 기본 기준을 사용하며 관리자에게 저장된 운영 기준은 변경하지 않습니다.'


class Simulation(DemoSession):
    def __init__(self,base,scenario,parameters):
        if scenario not in {x[0] for x in SCENARIOS}:raise ValueError('시연 주제를 확인하세요.')
        custom=parameters.get('custom','ON')
        if custom not in ('ON','OFF'):raise ValueError('시연 추가 기준을 확인하세요.')
        super().__init__(base,scenario,{'시연 추가 기준':custom,'검사 기준':'프로그램 기본값'})
        self.rules=defaults();self.input_dir=self.folder/'가상입력';self.output_dir=self.folder/'가상결과'
        self.candidate={'id':'demo-partner-code','name':'시연 제휴 식별코드','category':'업무식별정보','kind':'literal',
            'pattern':'VXDEMO-ALPHA','replacement':'***','source':'local','reference':'가상 시연',
            'example':'제휴 식별코드는 VXDEMO-ALPHA입니다.','note':'운영 기준에 저장하지 않는 체험 기준',
            'priority':95,'review':True,'enabled':custom=='ON','builtin':False}
        validate_rule(self.candidate)
        if scenario=='custom':self.rules.append(deepcopy(self.candidate))
        self.folder_result=None

    def prepare(self,cancel):
        self.input_dir.mkdir();self.output_dir.mkdir()
        if self.scenario=='spoken':
            self.text='[가상 시연 자료]\n고객: 전화번호는 공일공 이삼사오 육칠팔구입니다.\n고객: 성함은 홍길동입니다.\n고객: 이메일은 sample 골뱅이 example 닷컴이라고 읽습니다.\n상담사: 전원 버튼을 눌러도 반응이 없는 증상을 확인했습니다.'
        elif self.scenario=='custom':
            self.text='[가상 시연 자료]\n고객: 제휴 식별코드는 VXDEMO-ALPHA입니다.\n고객: 연락처는 010-2345-6789입니다.\n상담사: 전원 버튼을 눌러도 반응이 없는 증상을 확인했습니다.'
        elif self.scenario=='rescan':
            self.text='[가상 시연 자료]\n[고객] 주소는  [주소] 101동 1203호입니다. 성함은 홍길동입니다. 연락처 010-2345-6789입니다.\n[상담사] 하시는 고객분 기준으로는 전원 버튼을 눌러 주세요. 기사님 안내도 확인하세요.'
        else:self.text='[가상 시연 자료]\n'+SAMPLE
        self.text=self.text.replace('고객:', '[고객]').replace('상담사:', '[상담사]')
        (self.input_dir/'가상상담.txt').write_text(self.text,'utf-8')
        if self.scenario=='documents':
            from docx import Document
            from docx.shared import RGBColor
            import openpyxl
            from openpyxl.styles import Font,PatternFill
            with (self.input_dir/'가상상담.csv').open('w',encoding='utf-8-sig',newline='') as f:
                writer=csv.writer(f);writer.writerow(['자료구분','상담내용']);writer.writerow(['가상 시연',self.text])
            doc=Document();run=doc.add_paragraph().add_run('가상 시연 상담 문서');format_word_run(run,True,16);run.font.color.rgb=RGBColor.from_string('A50034')
            for line in self.text.splitlines():format_word_run(doc.add_paragraph().add_run(line))
            doc.save(self.input_dir/'가상상담.docx')
            book=openpyxl.Workbook();sheet=book.active;sheet.title='가상상담'
            sheet.append(['자료구분','상담내용']);sheet.append(['가상 시연',self.text])
            for row in sheet:
                for cell in row:
                    cell.font=Font(name='LG스마트체 Regular',size=11,color='333333',bold=cell.row==1)
                    if cell.row==1:cell.fill=PatternFill('solid',fgColor='FCE7EF')
            sheet.column_dimensions['A'].width=20;sheet.column_dimensions['B'].width=85
            book.save(self.input_dir/'가상상담.xlsx');book.close()
        detail=('Word·Excel·TXT·CSV 가상 문서 4개' if self.scenario=='documents' else '가상 STT TXT 1개')+'를 만들었습니다.\n\n'+self.text
        return frame('가상 입력 파일 준비 완료',detail,self.text)

    def process(self,cancel):
        records,notes=read_records(self.input_dir/'가상상담.txt')
        self.results=batch_scan(records,self.rules,cancel=cancel)
        if any('실패' in r['status'] for r in self.results):raise ValueError('시연 검사에 실패했습니다. 결과를 완료로 저장하지 않습니다.')
        self.checked=self.results[0]
        self.detail='탐지 구간: '+str(len(self.checked['findings']))+'개\n'+self.checked['status']+'\n\n수정문\n'+self.checked['output']
        return frame('실제 개인정보 검사 완료',self.detail,self.text,self.detail)

    def review(self,cancel):
        evidence='\n'.join(' / '.join(f['rules'])+' → '+f['replacement'] for f in self.checked['findings'])
        evidence+='\n\n검토 사항\n'+'\n'.join(self.checked['review'])
        if self.scenario=='rescan':
            repeated=scan(self.checked['output'],self.rules,cancel)
            if repeated.output!=self.checked['output']:raise ValueError('시연 수정문 재검사 결과가 일치하지 않습니다.')
            evidence+='\n\n실제 재검사: 추가 탐지 '+str(len(repeated.findings))+'구간 · 수정문 일치\n기존 [주소] 표시와 일반 안내 표현을 유지하고 남은 상세주소·이름·번호를 처리했습니다.'
        if self.scenario=='custom':
            baseline=scan(self.text,defaults());duplicates=duplicate_checks(self.candidate,self.rules)
            self.duplicate_count=sum(x['level']=='차단' for x in duplicates)
            evidence+='\n\n기본 기준 탐지: '+str(len(baseline.findings))+'개 / 체험 기준 탐지: '+str(len(self.checked['findings']))+'개'
            evidence+='\n추가 기준 '+self.parameters['시연 추가 기준']+' / 동일 기준 재등록 차단: '+str(self.duplicate_count)+'건'
            evidence+='\n코드 제거 여부: '+('제거됨' if 'VXDEMO-ALPHA' not in self.checked['output'] else '남아 있음 · 추가 기준 OFF')
        if self.scenario=='documents':
            self.folder_result=scan_folder(self.input_dir,self.output_dir,self.rules,cancel=cancel)
            report=self.folder_result['report']
            if report['cancelled']:raise InterruptedError('문서 검사를 취소했습니다.')
            if report['failed']:raise ValueError('문서 수정본 일부가 생성되지 않았습니다.')
            evidence+='\n\n실제 폴더 검사\n전체 '+str(report['total'])+'개 / 수정본 '+str(report['completed'])+'개 / 실패 '+str(report['failed'])+'개'
            evidence+='\n'+'\n'.join(r['extension']+' · 탐지 '+str(r['findings'])+'구간 · '+r['status'] for r in report['results'])
            from pathlib import Path
            report_path=Path(self.folder_result['folder'])/'검사결과.txt'
            report_path.write_text('가상 자료 · 실제 폴더 검사 시연\n'+report_path.read_text('utf-8-sig'),'utf-8-sig')
        self.review_text=self.detail+'\n\n'+evidence
        return frame('탐지 근거·수정 결과 검토 완료',self.review_text,self.text,self.review_text)

    def export(self,cancel):
        artifacts=[]
        for suffix in ('.txt','.csv','.json'):
            path=self.output_dir/('가상상담_수정결과'+suffix)
            export_results(path,self.results,['가상 시연 자료 · 실제 고객 상담이 아닙니다.']);artifacts.append(path)
        if self.folder_result:
            from pathlib import Path
            folder=Path(self.folder_result['folder'])
            artifacts.append(folder/'검사결과.txt')
            artifacts.extend(folder/r['output'] for r in self.folder_result['report']['results'] if r['output'])
        detail=self.review_text+'\n\n실제 생성 파일\n'+'\n'.join(p.name for p in artifacts)
        result=frame('가상 수정본·시연 보고서 생성 완료',detail,self.text,self.review_text)
        self.receipt(result,artifacts)
        return result
