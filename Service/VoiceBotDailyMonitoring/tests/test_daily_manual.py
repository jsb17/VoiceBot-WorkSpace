from datetime import datetime
import hashlib,json
from pathlib import Path
import sys,tempfile,time,unittest
from unittest.mock import patch
from openpyxl import load_workbook
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
from quality_api import QualityService
from quality.documents import Criteria,read_calls
from quality.reviewer import Review,validate_result
from quality.store import KST,atomic_json
from quality.timing import TITLE
from fixtures import conversations,aicc_csv,criteria,result
from test_quality import FakeCollector

class DailyManualTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name);self.ag=conversations(self.root/'ag.xlsx');self.csv=aicc_csv(self.root/'uplus.csv');criteria(self.root/'db');self.collector=FakeCollector(self.ag);self.model_calls=[];self.with_csv=True;test=self
        class Evaluator:
            def __init__(self,config,key,c,prompt,log):self.criteria=c
            def review(self,call,cancel):
                # LLM inputs must already carry joined original timestamps.
                test.assertEqual(bool(call['turns'][0].get('시작 일시')),test.with_csv) if not test.collector.calls else None;test.model_calls.append(call['call_id'])
                v=result(call,False);v['evidence'][0]['reference_id']=next(r['id'] for r in self.criteria.core if '봇 처리' in r['fields'])
                return validate_result(Review(**v),call,self.criteria,set(self.criteria.references))
        self.service=QualityService(self.root/'db',self.collector,reviewer_factory=Evaluator,clock=lambda:datetime(2026,12,18,0,6,tzinfo=KST))
        self.connection=patch('quality_api.shared_connection',return_value=({'provider':'azure','deployment':'test'},'test'));self.connection.start()
    def tearDown(self):self.service.close();self.connection.stop();self.temp.cleanup()
    def start(self):
        r=self.service.post('start-local',{'day':'2026-12-17','version':'v5','ag_path':str(self.ag),'aicc_path':str(self.csv)},True)
        deadline=time.monotonic()+10
        while self.service.active and time.monotonic()<deadline:time.sleep(.02)
        return self.service.repo.run(r['id'])
    def test_local_files_copy_join_then_llm_without_browser(self):
        before=[hashlib.sha256(p.read_bytes()).hexdigest() for p in (self.ag,self.csv)];r=self.start()
        self.assertEqual(r['status'],'complete');self.assertEqual(r['analysis_kind'],'manual');self.assertEqual(len(self.model_calls),2);self.assertFalse(self.collector.calls)
        self.assertEqual(before,[hashlib.sha256(p.read_bytes()).hexdigest() for p in (self.ag,self.csv)])
        self.assertTrue(r['joined_path']);self.assertTrue(r['aicc_path']);book=load_workbook(self.service.repo.file(r['output_path']),read_only=True)
        try:
            ws=book['call-1'];headers=[c.value for c in ws[2]];self.assertIn('발화 시작 일시',headers);self.assertIn('발화 종료 일시',headers);self.assertIn(TITLE,headers)
            text=' '.join(str(c.value or '') for c in ws[1]);self.assertNotIn('AICC 발화 시각',text);self.assertNotIn('초 · 고객',text)
        finally:book.close()
    def test_xlsx_only_needs_no_date_version_or_browser(self):
        self.with_csv=False;r=self.service.post('start-local',{'ag_path':str(self.ag),'aicc_path':''},True)
        deadline=time.monotonic()+10
        while self.service.active and time.monotonic()<deadline:time.sleep(.02)
        r=self.service.repo.run(r['id']);self.assertEqual(r['status'],'complete');self.assertEqual(r['day'],'2026-12-17');self.assertEqual(r['version'],'v5');self.assertTrue(r['ag_only']);self.assertFalse(r['aicc_path']);self.assertFalse(self.collector.calls)

    def test_remote_and_relative_path_inputs_rejected(self):
        body={'day':'2026-12-17','version':'v5','ag_path':str(self.ag),'aicc_path':str(self.csv)}
        with self.assertRaises(ValueError):self.service.post('start-local',body,False)
        with self.assertRaises(ValueError):self.service.post('start-local',{**body,'ag_path':'ag.xlsx'},True)
        self.assertFalse(self.model_calls)
    def test_daily_and_manual_results_are_isolated(self):
        manual=self.start();daily=self.service.new_run('2026-12-17','v5',input_path=manual['input_path'])
        self.service.repo.update(daily['id'],analysis_kind='daily',analysis_day='2026-12-17',status='complete',output_path=manual['output_path'],joined_path=manual['joined_path'],stats=json.dumps(manual['stats']),criteria_hash=manual['criteria_hash'],prompt_hash=manual['prompt_hash'])
        rows=self.service.repo.query('SELECT call_id,sheet,payload FROM judgments WHERE run_id=?',(manual['id'],))
        for row in rows:self.service.repo.record(daily['id'],row,json.loads(row['payload']))
        self.assertEqual(self.service.get('dashboard',{'scope':['daily']},True)['run']['id'],daily['id'])
        self.assertEqual(self.service.get('dashboard',{'scope':['manual']},True)['run']['id'],manual['id'])
        self.service.clock=lambda:datetime(2026,12,17,23,55,tzinfo=KST)
        self.assertEqual(self.service.daily_status()['state'],'complete');self.assertEqual(self.service.daily_status()['run_id'],daily['id'])
        self.assertEqual(self.service.get('dashboard',{'scope':['daily']},True)['days'],['2026-12-17'])
    def test_daily_failure_reason_exposes_blocking_criterion_error(self):
        self.service.repo.execute("INSERT INTO tasks VALUES(?,'criteria','failed',?)",('2026-12-18','관리자 사이트 로그인 만료'))
        self.service.repo.execute("INSERT INTO tasks VALUES(?,'prepare-2350','failed',?)",('2026-12-18','관리자 사이트 로그인 만료'))
        d=self.service.daily_status();self.assertEqual(d['state'],'failed');self.assertIn('로그인 만료',d['reason']);self.assertEqual(d['conversation_day'],'2026-12-18')
    def test_failure_log_groups_are_short_and_pending_is_excluded(self):
        r=self.service.new_run('2026-12-17','v5');self.service.repo.record(r['id'],{'call_id':'bad','sheet':'bad'},{'status':'failed','label':'','reason':'판정 검증 실패: evidence[0].quote 인용문 불일치'})
        self.service.repo.record(r['id'],{'call_id':'pending','sheet':'pending'},{'status':'pending','label':'','reason':'미검수'})
        d=self.service.get('failures',{'id':[r['id']]},False);self.assertEqual(d['total'],1);self.assertEqual(d['groups'][0]['name'],'기준 원문 인용 불일치')
    def test_manual_source_path_is_admin_only(self):
        r=self.start()
        with self.assertRaises(ValueError):self.service.get('manual-source',{'id':[r['id']]},False)
        d=self.service.get('manual-source',{'id':[r['id']]},True);self.assertTrue(Path(d['ag_path']).is_file());self.assertTrue(Path(d['aicc_path']).is_file())
    def test_yesterday_version_is_used_without_overwriting_current_agent_version(self):
        self.service.repo.execute('INSERT INTO versions VALUES(?,?,?,NULL)',('2026-12-17','v4','2026-12-17T00:00:00+09:00'))
        self.service.refresh_version('2026-12-18')
        self.assertEqual(self.service.daily_query_version('2026-12-17','v5'),'v4')
        self.assertEqual(self.service.daily_query_version('2026-12-16','v5'),'v5')
        self.assertEqual(self.service.repo.query('SELECT version FROM versions WHERE day=?',('2026-12-18',))[0]['version'],'v5')
    def test_daily_retry_refreshes_current_version_and_criteria(self):
        self.service.repo.execute('INSERT INTO versions VALUES(?,?,?,NULL)',('2026-12-18','v4','2026-12-18T00:00:00+09:00'))
        with patch.object(self.service,'refresh_criteria') as criteria,patch.object(self.service,'begin',return_value={'id':'fixture'}) as begin:
            self.service.retry_daily()
            begin.assert_called_once_with('2026-12-18','v5',analysis_kind='daily',analysis_day='2026-12-18');criteria.assert_called_once()
            self.assertEqual(self.service.repo.query('SELECT version FROM versions WHERE day=?',('2026-12-18',))[0]['version'],'v5')

if __name__=='__main__':unittest.main()
