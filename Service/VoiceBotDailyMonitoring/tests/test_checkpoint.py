from copy import deepcopy
import hashlib,json
from pathlib import Path
import sys,tempfile,threading,unittest,zipfile
from unittest.mock import patch
from openpyxl import load_workbook
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
from quality_api import QualityService
from quality.documents import read_calls,Criteria
from quality.reviewer import Review,validate_result
from quality.workbook import Q,root,write_review
from quality.report_view import detail
from fixtures import book,criteria,result,conversations
from test_quality import FakeCollector
import test_quality as quality_tests

def many(path,count=12):
    sheets={'개요':{1:{'A':'시각','B':'call_id','C':'모델','D':'에이전트 버전'}}}
    for i in range(1,count+1):
        ident='call-'+str(i);sheets['개요'][i+1]={'A':'2026-12-17 10:00:00','B':ident,'D':'v5'}
        sheets[ident]={1:{'A':ident},2:{'A':'턴','B':'화자','C':'발화','F':'상태'},3:{'A':1,'B':'고객','C':'수리를 요청합니다','F':'의도','G':'수리'},4:{'B':'봇','C':'접수를 도와드릴게요'},5:{'B':'액션','C':'route_repair'},8:{'B':'통화 정보'}}
    return book(path,sheets)

class CheckpointTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name);self.source=many(self.root/'raw.xlsx');criteria(self.root/'db');self.calls=[];self.stop_after=None;self.barrier=None
        test=self
        class Reviewer:
            def __init__(self,config,key,c,prompt,log):self.c=c
            def review(self,call,cancel):
                test.calls.append(call['call_id'])
                if test.barrier:test.barrier.wait(timeout=5);cancel.set()
                elif test.stop_after and len(test.calls)>=test.stop_after:cancel.set()
                v=result(call,False);v['evidence'][0]['reference_id']=next(r['id'] for r in self.c.core if '봇 처리' in r['fields'])
                return validate_result(Review(**v),call,self.c,set(self.c.references))
        self.service=QualityService(self.root/'db',FakeCollector(self.source),reviewer_factory=Reviewer)
        settings=self.service.repo.settings();settings['workers']=1
        from quality.store import atomic_json
        atomic_json(self.service.repo.root/'settings.json',settings)
        self.patch=patch('quality_api.shared_connection',return_value=({'provider':'azure','deployment':'test'},'test'));self.patch.start()
    def tearDown(self):self.service.close();self.patch.stop();self.temp.cleanup()
    def run_review(self,limit=0):
        path=self.service.repo.root/'input/raw.xlsx';path.parent.mkdir(exist_ok=True);path.write_bytes(self.source.read_bytes())
        run=self.service.new_run('2026-12-17','v5',input_path='input/raw.xlsx');self.service.repo.update(run['id'],review_limit=limit)
        self.service.cancel=threading.Event();self.service.active=run['id']
        # Isolate LLM/cancellation behavior from CSV collection in this test.
        with patch.object(self.service,'join_input',return_value=path):self.service.process(run['id'],'review',False)
        return self.service.repo.run(run['id'])
    def test_stop_saves_completed_and_marks_remaining_without_false_bad(self):
        self.stop_after=3;run=self.run_review();self.assertEqual(run['status'],'cancelled');self.assertEqual(run['progress'],3);self.assertEqual((run['stats']['good'],run['stats']['failed'],run['stats']['pending']),(3,0,9));self.assertEqual(len(self.calls),3)
        target=self.service.repo.file(run['output_path']);b=load_workbook(target,read_only=True)
        try:
            ws=b['개요'];heads={c.value:c.column for c in ws[1] if c.value};self.assertEqual(ws.cell(5,heads['검수 상태']).value,'미검수(중단)');self.assertIn(ws.cell(5,heads['라벨']).value,(None,''))
        finally:b.close()
        self.assertEqual(self.service.get('calls',{'id':[run['id']],'label':['failed']},True)['total'],0)
        self.assertEqual(self.service.get('calls',{'id':[run['id']],'label':['pending']},True)['total'],9)
        d=self.service.get('dashboard',{'id':[run['id']]},True);self.assertEqual(d['run']['id'],run['id']);self.assertEqual(d['trend'],[])
    def test_ten_call_test_limit_and_whole_source_kept_in_export(self):
        before=hashlib.sha256(self.source.read_bytes()).hexdigest();run=self.run_review(10)
        self.assertEqual(run['status'],'test_complete');self.assertEqual(len(self.calls),10);self.assertEqual((run['total'],run['source_total']),(10,12));self.assertEqual((run['stats']['good'],run['stats']['excluded'],run['stats']['failed']),(10,2,0));self.assertEqual(before,hashlib.sha256(self.source.read_bytes()).hexdigest())
        b=load_workbook(self.service.repo.file(run['output_path']),read_only=True)
        try:
            self.assertIn('call-12',b.sheetnames);ws=b['개요'];heads={c.value:c.column for c in ws[1] if c.value};self.assertEqual(ws.cell(12,heads['검수 상태']).value,'테스트 제외');self.assertIn(ws.cell(12,heads['라벨']).value,(None,''))
        finally:b.close()
        self.assertEqual(self.service.get('dashboard',{},True)['trend'],[])
    def test_test_run_does_not_replace_daily_dashboard_or_comparison(self):
        full=self.run_review();test=self.run_review(10);d=self.service.get('dashboard',{},True)
        self.assertEqual(d['run']['id'],full['id']);self.assertEqual(d['trend'][0]['good'],12)
        selected=self.service.get('dashboard',{'id':[test['id']]},True);self.assertEqual(selected['run']['id'],test['id']);self.assertEqual(selected['insights']['versions']['rows'][0]['total'],12)
    def test_inflight_results_are_kept_and_no_more_tasks_started(self):
        settings=self.service.repo.settings();settings['workers']=2
        from quality.store import atomic_json
        atomic_json(self.service.repo.root/'settings.json',settings);self.barrier=threading.Barrier(2)
        run=self.run_review();self.assertEqual(len(self.calls),2);self.assertEqual(run['stats']['good'],2);self.assertEqual(run['stats']['pending'],10)
    def test_invalid_test_limits_rejected(self):
        for limit in (-1,11,True,10.0,'10'):
            with self.assertRaises(ValueError):self.service.begin('2026-12-17','v5',review_limit=limit)
    def test_resume_reuses_passed_cache_from_stopped_run(self):
        self.stop_after=3;stopped=self.run_review();self.stop_after=None;resumed=self.run_review()
        self.assertEqual(resumed['status'],'complete');self.assertEqual(len(self.calls),12)
        self.assertEqual(self.service.repo.run(stopped['id'])['stats']['pending'],9)
    def test_cancel_before_first_llm_still_saves_unreviewed_workbook(self):
        path=self.service.repo.root/'input/raw.xlsx';path.parent.mkdir(exist_ok=True);path.write_bytes(self.source.read_bytes())
        run=self.service.new_run('2026-12-17','v5',input_path='input/raw.xlsx');self.service.cancel.set();self.service.process(run['id'],'review',False);run=self.service.repo.run(run['id'])
        self.assertEqual(run['status'],'cancelled');self.assertEqual(run['stats']['pending'],12);self.assertEqual(run['stats']['failed'],0);self.assertTrue(run['output_path']);self.assertFalse(self.calls)
    def test_fatal_api_stop_keeps_partial_excel_and_error(self):
        import httpx
        from openai import RateLimitError
        original=self.service.reviewer_factory;test=self
        class Limited(original):
            def review(self,call,cancel):
                if len(test.calls)==2:
                    test.calls.append(call['call_id']);raise RateLimitError('test',response=httpx.Response(429,request=httpx.Request('POST','https://example.invalid')),body={'code':'rate_limit_exceeded'})
                return super().review(call,cancel)
        self.service.reviewer_factory=Limited;run=self.run_review()
        self.assertEqual(run['status'],'failed');self.assertIn('429',run['error']);self.assertEqual((run['stats']['good'],run['stats']['failed'],run['stats']['pending']),(2,1,9));self.assertTrue(self.service.repo.file(run['output_path']).exists())
    def test_missing_action_preserves_the_already_correct_action(self):
        q=quality_tests.QualityTests();q.setUp()
        try:
            v=q.validated();v['corrections']=[];v['issues']=[{'category':'action','source_cell':'C5','as_is':'route_sales','detail':'발송 액션이 누락됨','expected':'알림톡 후 연결','reference_ids':[]}]
            v['analysis']['issue_details'][0]['subtype']='missing_action';v['to_be']=[{'row':5,'utterance':'','action':'알림톡 발송\nroute_sales','usecase':'F010','reason':'누락 보완'}]
            target=self.root/'missing-action.xlsx';write_review(q.source,target,q.parsed,[v,q.validated(1,False)],q.criteria.digest)
            with zipfile.ZipFile(target) as z:
                cell=root(z.read('xl/worksheets/sheet3.xml')).find('.//'+Q('c')+'[@r="C5"]');self.assertIsNone(cell.find('.//'+Q('strike')));self.assertIn('route_sales',''.join(cell.itertext()));self.assertIn('실제 실행 아님',''.join(cell.itertext()))
        finally:q.tearDown()
    def test_whitespace_normalized_issue_marks_original_span(self):
        q=quality_tests.QualityTests();q.setUp()
        try:
            v=q.validated();v['corrections']=[];v['to_be']=[];v['issues'][0].update(category='answer',source_cell='C4',as_is='구매   상담')
            target=self.root/'whitespace.xlsx';write_review(q.source,target,q.parsed,[v,q.validated(1,False)],q.criteria.digest)
            with zipfile.ZipFile(target) as z:
                cell=root(z.read('xl/worksheets/sheet3.xml')).find('.//'+Q('c')+'[@r="C4"]')
                struck=[r.find(Q('t')).text for r in cell.findall('.//'+Q('r')) if r.find(Q('rPr')+'/'+Q('strike')) is not None]
                self.assertEqual(struck,['구매 상담'])
        finally:q.tearDown()
    def test_inline_comments_strikes_and_popup_rich_text(self):
        # Reuse the independently grounded BAD fixture, then verify its actual XML and reader output.
        q=quality_tests.QualityTests();q.setUp()
        try:
            parsed=q.parsed;values=[q.validated(),q.validated(1,False)];target=self.root/'inline.xlsx';write_review(q.source,target,parsed,values,q.criteria.digest)
            with zipfile.ZipFile(target) as z:
                xml=root(z.read('xl/worksheets/sheet3.xml'));bot=xml.find('.//'+Q('c')+'[@r="C4"]');self.assertIsNotNone(bot.find('.//'+Q('strike')));text=''.join(bot.itertext());self.assertIn('구매 상담을 도와드릴게요',text);self.assertIn('고장 접수를 도와드릴게요',text)
                self.assertTrue(any(c.get('rgb')=='FFFF0000' for c in bot.findall('.//'+Q('color'))));headers=[''.join(c.itertext()) for c in xml.findall('.//'+Q('row')+'[@r="2"]/'+Q('c'))];self.assertNotIn('TO-BE 발화',headers)
            d=detail(target,parsed['calls'][0]);self.assertIn('C4',d['rich_cells']);self.assertTrue(any(r['strike'] for r in d['rich_cells']['C4']));self.assertTrue(any(r['color']=='FFFF0000' for r in d['rich_cells']['C4']))
        finally:q.tearDown()

if __name__=='__main__':unittest.main()
