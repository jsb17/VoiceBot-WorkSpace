import copy,sys,tempfile,threading,unittest,zipfile
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'backend'),str(ROOT/'vendor')]
from guard.engine import scan
from guard.rules import defaults
from guard.masking import spans_for
from guard.documents import process_document,DocumentError
import openpyxl

class RescanTests(unittest.TestCase):
    def test_mask_boundaries_and_normal_speech(self):
        for text in ['주소는  서울시 강남구 테헤란로 123입니다.','주소 : 서울시 강남구 테헤란로 123입니다.',
                     '[고객] 성함은 홍길동입니다.\n하시는 고객분 기준으로는 전원 버튼을 누릅니다.\n[상담사] 기사님 안내입니다.']:
            result=scan(text,defaults())
            self.assertNotIn('홍길동',result.output);self.assertNotIn('테헤란로',result.output)
            self.assertEqual(result.output,scan(result.output,defaults()).output)
            if '하시는' in text:self.assertIn('하시는 고객분',result.output);self.assertIn('[상담사]',result.output)
    def test_existing_placeholders_protect_only_marker_and_unit_is_masked(self):
        text='[고객] 주소는 [주소] 101동 1203호입니다. 이름은 [고객명]입니다.\n[상담사] 연락처 010-2345-6789 맞나요?'
        r=scan(text,defaults())
        for s in ['[주소]','[고객명]','[고객]','[상담사]']:self.assertIn(s,r.output)
        for s in ['101동','1203호','2345']:self.assertNotIn(s,r.output)
        self.assertEqual(r.output,scan(r.output,defaults()).output)
    def test_explicit_admin_rule_not_bypassed(self):
        r=copy.deepcopy(defaults()[0]);r.update(id='custom-test',name='업무 용어 직접 지정',kind='literal',pattern='하시는',builtin=False)
        self.assertEqual(scan('하시는 고객분',[r]).output,'*** 고객분')
    def test_digit_join_after_deletion_is_rescanned_and_offsets_correct(self):
        r=copy.deepcopy(defaults()[0]);r.update(id='custom-delete',name='구분말 삭제',kind='literal',pattern='TEST',replacement='',priority=120,builtin=False)
        result=scan('😀 010-23TEST45-6789 문의',defaults()+[r])
        self.assertNotIn('2345',result.output);self.assertEqual(result.output,scan(result.output,defaults()+[r]).output)
        for span in spans_for(result.findings):self.assertEqual(result.output[span['start']:span['end']],'***')
    def test_custom_hidden_risk_after_mask_is_still_processed(self):
        r=copy.deepcopy(defaults()[0]);r.update(id='custom-head',name='시작 위치 위험',kind='regex',pattern=r'^SECRET',builtin=False)
        result=scan('010-2345-6789SECRET',defaults()+[r])
        self.assertNotIn('SECRET',result.output);self.assertNotIn('2345',result.output)
    def test_cancel_checked_between_rules(self):
        stop=threading.Event();stop.set()
        self.assertRaises(InterruptedError,scan,'제품 문의',defaults(),stop)
    def test_scheduler_elapsed_time_is_not_charged_as_rule_cpu(self):
        from guard.engine import matches_for
        r=copy.deepcopy(defaults()[0]);r.update(kind='literal',pattern='가상코드',builtin=False)
        with patch('guard.engine.time.monotonic',side_effect=[1,100,200,300]):
            self.assertEqual(len(matches_for('*** 가상코드 *** 가상코드',r)),2)
    def test_cpu_limit_remains_fail_closed(self):
        from guard.engine import matches_for,ScanError
        with patch('guard.engine.time.thread_time',side_effect=[0,1]):
            self.assertRaises(ScanError,matches_for,'010-2345-6789',defaults()[1])

class StreamTests(unittest.TestCase):
    def setUp(self):self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
    def tearDown(self):self.temp.cleanup()
    def workbook(self,text='제품 문의'):
        src=self.root/'in.xlsx';b=openpyxl.Workbook();b.active['A1']='상담내용';b.active['A2']=text;b.save(src);b.close();return src
    def rewrite(self,path,transform):
        with zipfile.ZipFile(path) as z:parts={n:z.read(n) for n in z.namelist()}
        transform(parts)
        with zipfile.ZipFile(path,'w',zipfile.ZIP_DEFLATED) as z:
            for name,value in parts.items():z.writestr(name,value)
    def test_large_shared_rich_xml_is_streamed_and_color_kept(self):
        src=self.workbook();dst=self.root/'out.xlsx'
        def change(parts):
            parts['xl/worksheets/sheet1.xml']=b'<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData><row r="1"><c r="A1" t="inlineStr"><is><t>content</t></is></c></row><row r="2"><c r="A2" t="s"><v>0</v></c></row></sheetData></worksheet>'
            run='<r><rPr><sz val="11"/></rPr><t>성함은 홍길동입니다. 연락처 010-2345-6789입니다.</t></r>'
            parts['xl/sharedStrings.xml']=('<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><si>'+run+'<rPh sb="0" eb="1"><t>숨은발음</t></rPh></si></sst>').encode()
        self.rewrite(src,change)
        events=[];result=process_document(src,dst,defaults(),detail_progress=events.append)
        b=openpyxl.load_workbook(dst,rich_text=True);text=str(b.active['A2'].value)
        self.assertNotIn('홍길동',text);self.assertNotIn('2345',text);self.assertNotIn('숨은발음',text)
        self.assertIsNotNone(b.active['A2'].comment);self.assertIn('마스킹 안내',b.sheetnames);b.close()
        self.assertTrue(events);self.assertTrue(any('재검사 완료' in s for s in result['notes']))
    def test_more_than_old_five_million_chars(self):
        src=self.root/'large.xlsx';b=openpyxl.Workbook();b.active.append(['상담내용'])
        for i in range(161):b.active.append(['제품 문의입니다. ' * 2900])
        b.save(src);b.close()
        result=process_document(src,self.root/'out.xlsx',defaults())
        self.assertEqual(result['checked_units'],162)
    def test_sparse_dimensions_do_not_scan_empty_rectangle(self):
        src=self.workbook();b=openpyxl.load_workbook(src);b.active['XFD1048576']='연락처 010-2345-6789';b.save(src);b.close()
        result=process_document(src,self.root/'out.xlsx',defaults());self.assertEqual(result['checked_units'],3)
    def test_utf16_entity_is_rejected_and_no_stage_remains(self):
        src=self.workbook();dst=self.root/'out.xlsx'
        def change(parts):parts['xl/sharedStrings.xml']=('<?xml version="1.0" encoding="UTF-16"?><!DOCTYPE s [<!ENTITY bad "private">]><s>&bad;</s>').encode('utf-16')
        self.rewrite(src,change);self.assertRaises(DocumentError,process_document,src,dst,defaults())
        self.assertFalse(dst.exists());self.assertFalse(list(self.root.glob('.stage-*')))
    def test_cancel_read_and_atomic_export(self):
        src=self.workbook('連絡先');dst=self.root/'out.xlsx';stop=threading.Event()
        def progress(_):stop.set()
        self.assertRaises(InterruptedError,process_document,src,dst,defaults(),True,stop,progress)
        self.assertFalse(dst.exists());self.assertFalse(list(self.root.glob('.stage-*')))
    def test_source_changed_during_inspection_does_not_publish(self):
        src=self.workbook();dst=self.root/'out.xlsx'
        def progress(_):
            import os
            s=src.stat();os.utime(src,ns=(s.st_atime_ns,s.st_mtime_ns+1_000_000))
        self.assertRaises(DocumentError,process_document,src,dst,defaults(),detail_progress=progress)
        self.assertFalse(dst.exists())
    def test_dates_use_workbook_epoch_and_do_not_copy_format_text(self):
        from datetime import datetime
        from openpyxl.utils.datetime import MAC_EPOCH
        for epoch1904 in (False,True):
            src=self.workbook();b=openpyxl.load_workbook(src)
            if epoch1904:b.epoch=MAC_EPOCH
            b.active['A2']=datetime(2026,11,11,9,30);b.active['A2'].number_format='yyyy-mm-dd hh:mm "숨은고객명"';b.save(src);b.close()
            rules=defaults()
            for r in rules:
                if r['id']=='long-number':r['enabled']=False
            dst=self.root/f'date-{epoch1904}.xlsx';process_document(src,dst,rules)
            out=openpyxl.load_workbook(dst);self.assertEqual(out.active['A2'].value,'2026-11-11T09:30:00');out.close()
            with zipfile.ZipFile(dst) as z:self.assertNotIn('숨은고객명',z.read('xl/styles.xml').decode())

if __name__=='__main__':unittest.main()
