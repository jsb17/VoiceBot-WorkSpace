from copy import deepcopy
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from openpyxl import load_workbook
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
from quality.timing import intervals,summarize,export_with_timing,TITLE
from quality.aicc import join_workbook
from quality.documents import read_calls
from quality.workbook import write_review,stats_for
from quality.report_view import overview,detail
from quality.reviewer import Review,validate_result
from quality.documents import Criteria
from quality_api import QualityService
from fixtures import conversations,aicc_csv,criteria,result
from test_quality import FakeCollector

class TimingTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name);self.source=conversations(self.root/'raw.xlsx');self.csv=aicc_csv(self.root/'aicc.csv');self.joined=self.root/'joined.xlsx';join_workbook(self.source,self.csv,self.joined);self.parsed=read_calls(self.joined)
    def tearDown(self):self.temp.cleanup()
    def test_exact_pair_and_non_speech_not_an_interval(self):
        call=self.parsed['calls'][0];rows=intervals(call);self.assertEqual(len(rows),1);self.assertEqual(rows[0]['seconds'],1);self.assertEqual((rows[0]['customer_row'],rows[0]['bot_row']),(3,4));self.assertEqual(summarize(self.parsed['calls'])['measured'],2)
    def test_missing_overlap_and_bad_duration_are_not_zero(self):
        call=deepcopy(self.parsed['calls'][0]);call['turns'][1]['시작 일시']=''
        self.assertIsNone(intervals(call)[0]['seconds']);self.assertEqual(summarize([call])['missing'],1)
        call['turns'][1]['시작 일시']='2026-12-17 10:00:01';self.assertEqual(intervals(call)[0]['status'],'overlap')
        call['turns'][1]['종료 일시']='2026-12-17 09:59:00';self.assertEqual(intervals(call)[0]['status'],'invalid_time')
    def test_only_adjacent_customer_bot_and_cross_midnight_precision(self):
        c=deepcopy(self.parsed['calls'][0]);c['turns'][0]['종료 일시']='2026.12.17 23:59:59.750';c['turns'][1].update({'시작 일시':'2026.12.18 00:00:00.125','종료 일시':'2026.12.18 00:00:01'})
        self.assertEqual(intervals(c)[0]['seconds'],.375)
        c['turns'].insert(1,{**c['turns'][1],'row':30,'text':'별도 봇 발화','시작 일시':''});self.assertEqual(len(intervals(c)),1);self.assertIsNone(intervals(c)[0]['seconds'])
    def test_latest_customer_not_first_and_greeting_excluded(self):
        c=deepcopy(self.parsed['calls'][0]);c['turns'].insert(0,{'speaker':'봇','row':2,'turn':0,'text':'인사'})
        extra={**c['turns'][1],'row':30,'종료 일시':'2026-12-17 10:00:02.5'};c['turns'].insert(2,extra)
        r=intervals(c);self.assertEqual(len(r),1);self.assertEqual(r[0]['seconds'],.5);self.assertEqual(r[0]['customer_row'],30)
    def test_zero_valid_and_mean_is_per_response_not_mean_of_call_means(self):
        calls=deepcopy(self.parsed['calls']);calls[0]['turns'][1]['시작 일시']='2026-12-17 10:00:02';calls[1]['turns'][1]['시작 일시']='2026-12-17 11:00:05'
        s=summarize(calls);self.assertEqual(s['average_seconds'],1.5);self.assertEqual(s['minimum']['seconds'],0);self.assertEqual(s['maximum']['call_id'],'call-2')
        self.assertIsNone(summarize([])['minimum'])
    def test_join_and_export_numeric_column_preserve_source(self):
        book=load_workbook(self.joined,read_only=True)
        try:
            ws=book['call-1'];h={c.value:c.column for c in ws[2] if c.value};self.assertEqual(h[TITLE],h['발화 종료 일시']+1);self.assertEqual(ws.cell(4,h[TITLE]).value,1)
        finally:book.close()
        original=hashlib.sha256(self.joined.read_bytes()).hexdigest();target=self.root/'export.xlsx';export_with_timing(self.joined,target,self.parsed)
        self.assertEqual(original,hashlib.sha256(self.joined.read_bytes()).hexdigest());self.assertTrue(target.exists())
    def test_legacy_export_removes_only_generated_json_feedback(self):
        # Fallback path: judgments unavailable, so preserve old Excel annotations
        # and source JSON while clearing the generated JSON label and blob.
        book=load_workbook(self.joined)
        book['call-1']['A30']='품질개선 분석 JSON 1'
        book['call-1']['D30']='{"schema":"old","analysis":{"private":"generated"}}'
        book['call-1']['A31']='품질개선 분석 JSON 2'
        book['call-1']['D31']='continued-json-payload'
        book['call-1']['C8']='{"original_dialogue":"keep"}'
        book['call-1']['C9']='기존 빨간 의견 유지'
        from openpyxl.styles import Font
        book['call-1']['C9'].font=Font(color='FFFF0000')
        source=self.root/'legacy.xlsx';book.save(source);book.close()
        target=self.root/'legacy-export.xlsx';export_with_timing(source,target,self.parsed)
        result=load_workbook(target)
        try:
            self.assertIsNone(result['call-1']['A30'].value);self.assertIsNone(result['call-1']['D30'].value)
            self.assertIsNone(result['call-1']['D31'].value)
            self.assertEqual(result['call-1']['C8'].value,'{"original_dialogue":"keep"}')
            self.assertEqual(result['call-1']['C9'].font.color.rgb,'FFFF0000')
        finally:result.close()
    def test_overview_and_detail_keep_real_columns_and_blank_rows(self):
        o=overview(self.joined,self.parsed);self.assertEqual(o['columns'][1],'call_id');self.assertEqual(len(o['rows']),2);self.assertEqual(o['rows'][0]['call_id'],'call-1')
        d=detail(self.joined,self.parsed['calls'][0]);self.assertEqual(d['rows'][5]['row'],6);self.assertIn('세탁기가 고장났어요',d['rows'][2]['cells'])
        self.assertEqual(overview(self.joined,self.parsed,label='BAD',labels={'call-1':'BAD'})['total'],1)
    def test_api_legacy_results_get_timing_without_llm_or_relabel(self):
        service=QualityService(self.root/'db',FakeCollector(self.source));criteria(self.root/'db')
        try:
            with self.source.open('rb') as stream:run=service.import_file('2026-12-17','v5',self.source.stat().st_size,stream)
            run=service.import_aicc(run['id'],self.csv.stat().st_size,io.BytesIO(self.csv.read_bytes()))
            parsed=read_calls(service.repo.file(run['joined_path']));crit=Criteria(service.repo.root);ref=next(r['id'] for r in crit.core if '봇 처리' in r['fields']);values=[]
            for call in parsed['calls']:
                v=result(call,False);v['evidence'][0]['reference_id']=ref;v=validate_result(Review(**v),call,crit,set(crit.references));values.append(v);service.repo.record(run['id'],call,v)
            output=service.repo.root/'output/review.xlsx';write_review(service.repo.file(run['joined_path']),output,parsed,values,crit.digest)
            service.repo.update(run['id'],output_path=service.repo.relative(output),status='complete',stats=json.dumps(stats_for(values)))
            query={'id':[run['id']]}
            with patch('quality_api.shared_connection',return_value=({},'')):
                d=service.get('dashboard',query,True);self.assertEqual(d['timing']['average_seconds'],1)
                self.assertEqual(service.get('overview',query,True)['total'],2)
                conv=service.get('conversation',{**query,'call_id':['call-1']},True);self.assertEqual(conv['intervals'][0]['seconds'],1);self.assertEqual(conv['payload']['label'],'GOOD')
                file,_,name=service.download(query);self.assertTrue(file.exists());self.assertIn('발화텀',name)
            with self.assertRaises(ValueError):service.get('conversation',{**query,'call_id':['nonexistent']},True)
        finally:service.close()

if __name__=='__main__':unittest.main()
