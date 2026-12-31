from copy import deepcopy
from datetime import datetime
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import zipfile
from lxml import etree as ET
from openpyxl import load_workbook

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent/'backend'))
from quality.documents import Criteria,parse_gscs,read_calls
from quality.reviewer import Review,Reviewer,validate_result
from quality.store import KST,atomic_json
from quality.workbook import write_review,stats_for,NS,Q
from quality.collector import conversation_url,selected_version
from quality_api import QualityService,QualityError
from fixtures import conversations,criteria,result,aicc_csv

class FakeCollector:
    def __init__(self,source=None):self.calls=[];self.source=source;self.version='v5';self.stop=threading.Event()
    def status(self):return {'status':'connected','message':'테스트 연결','version':self.version}
    def call(self,kind,**kwargs):
        self.calls.append((kind,kwargs))
        if kind=='aicc_download':return {'path':str(aicc_csv(kwargs['path']))}
        if kind=='download':
            path=Path(kwargs['path']);path.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(self.source,path);return {'path':str(path)}
        return {'version':self.version,'checked_at':'2026-12-18T00:00:00+09:00'}

class QualityTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name);self.source=conversations(self.root/'raw.xlsx');criteria(self.root/'db');self.criteria=Criteria(self.root/'db');self.parsed=read_calls(self.source,'2026-12-17','v5')
        self.ref=next(r['id'] for r in self.criteria.core if '봇 처리' in r['fields'])
    def tearDown(self):self.temp.cleanup()
    def validated(self,index=0,bad=True):
        call=self.parsed['calls'][index];value=result(call,bad)
        value['evidence'][0]['reference_id']=self.ref
        for item in value['issues']+value['corrections']:item['reference_ids']=[self.ref]
        return validate_result(Review(**value),call,self.criteria,set(self.criteria.references))
    def test_parser_ignores_footer_and_auxiliary(self):
        self.assertEqual([c['call_id'] for c in self.parsed['calls']],['call-1','call-2'])
        call=self.parsed['calls'][0];self.assertEqual([t['speaker'] for t in call['turns']],['고객','봇','액션']);self.assertEqual(call['states'][0]['cell'],'G3');self.assertEqual(call['turns'][1]['turn'],1)
    def test_wrong_date_and_version_rejected(self):
        for day,version in [('2026-12-16','v5'),('2026-12-17','v6')]:
            with self.assertRaises(ValueError):read_calls(self.source,day,version)
    def test_gscs_wrapper_and_all_definitions(self):
        records,adapted=parse_gscs(self.root/'db/eval/base_doc/GSCS_THREE.json');self.assertTrue(adapted);self.assertEqual(len(records),1);self.assertEqual(len(self.criteria.core),2);self.assertIn('F010',self.criteria.case_codes)
        self.assertEqual(len(self.criteria.context(self.parsed['calls'][0])['definitions']),2)
    def test_grounding_and_state_cell_guards(self):
        good=self.validated();self.assertEqual(good['score'],80)
        variants=[('call_id','other'),('usecases',['F999']),('evidence',[{'reference_id':self.ref,'quote':'만들어낸 규칙'}]),('corrections',[{'cell':'C3','old':'세탁기가 고장났어요','new':'수리','reason':'x','reference_ids':[self.ref]}]),('to_be',[{'row':3,'utterance':'오류','action':'','usecase':'F010','reason':'x'}])]
        for key,value in variants:
            candidate={k:v for k,v in good.items() if k in Review.model_fields};candidate[key]=value
            with self.subTest(key=key),self.assertRaises(ValueError):validate_result(Review(**candidate),self.parsed['calls'][0],self.criteria,set(self.criteria.references))
    def test_false_as_is_and_good_corrections_rejected(self):
        value=self.validated();value={k:v for k,v in value.items() if k in Review.model_fields};value['issues'][0]['as_is']='없는 원문'
        with self.assertRaises(ValueError):validate_result(Review(**value),self.parsed['calls'][0],self.criteria,set(self.criteria.references))
        value['label']='GOOD'
        with self.assertRaises(ValueError):validate_result(Review(**value),self.parsed['calls'][0],self.criteria,set(self.criteria.references))
    def test_writer_preserves_original_and_adds_rich_state(self):
        before=hashlib.sha256(self.source.read_bytes()).hexdigest();target=self.root/'reviewed.xlsx';results=[self.validated(),self.validated(1,False)]
        stats=write_review(self.source,target,self.parsed,results,self.criteria.digest);self.assertEqual((stats['good'],stats['bad']),(1,1));self.assertEqual(before,hashlib.sha256(self.source.read_bytes()).hexdigest())
        with zipfile.ZipFile(self.source) as src,zipfile.ZipFile(target) as dst:
            for name in src.namelist():
                if name not in ('xl/styles.xml','xl/worksheets/sheet1.xml','xl/worksheets/sheet3.xml','xl/worksheets/sheet4.xml'):self.assertEqual(src.read(name),dst.read(name))
            old=ET.fromstring(src.read('xl/worksheets/sheet3.xml'));new=ET.fromstring(dst.read('xl/worksheets/sheet3.xml'))
            for address in ('C3','C5','J20'):
                self.assertEqual(ET.tostring(old.find('.//'+Q('c')+f'[@r="{address}"]')),ET.tostring(new.find('.//'+Q('c')+f'[@r="{address}"]')))
            self.assertTrue({c.get('ref') for c in old.find(Q('mergeCells'))}<={c.get('ref') for c in new.find(Q('mergeCells'))});self.assertEqual(ET.tostring(old.find(Q('hyperlinks'))),ET.tostring(new.find(Q('hyperlinks'))))
            self.assertIsNotNone(new.find('.//'+Q('c')+'[@r="C4"]').find('.//'+Q('strike')))
            changed=new.find('.//'+Q('c')+'[@r="G3"]');self.assertIsNotNone(changed.find('.//'+Q('strike')));self.assertEqual(changed.find('.//'+Q('color')).get('rgb'),'FFFF0000')
        book=load_workbook(target,read_only=True);self.assertEqual(book['개요'].cell(1,16).value,'라벨');self.assertEqual(book['개요'].cell(2,16).value,'BAD');self.assertEqual(book['개요'].cell(3,16).value,'GOOD');book.close()
        with self.assertRaises(ValueError):write_review(self.source,self.source,self.parsed,results,self.criteria.digest)
    def test_stats_separate_failed_and_no_dialogue(self):
        values=[self.validated(),{'label':'에러','status':'complete','score':0,'confidence':100},{'label':'','status':'failed'}];stats=stats_for(values)
        self.assertEqual(stats['total'],stats['good']+stats['bad']+stats['no_dialogue']+stats['failed']);self.assertEqual(stats['average_score'],80);self.assertEqual(stats['good_rate'],0)
    def test_no_dialogue_skips_api(self):
        reviewer=Reviewer({'provider':'azure'},'fake',self.criteria,'test',lambda *a,**k:None);call=deepcopy(self.parsed['calls'][0]);call['has_dialogue']=False
        with patch.object(reviewer,'complete',side_effect=AssertionError('API must not be called')):self.assertEqual(reviewer.review(call,threading.Event())['label'],'에러')
    def test_repair_happens_once_and_stays_grounded(self):
        reviewer=Reviewer({'provider':'azure'},'fake',self.criteria,'test',lambda *a,**k:None);valid=self.validated();valid={k:v for k,v in valid.items() if k in Review.model_fields}
        with patch.object(reviewer,'complete',side_effect=['{}',json.dumps(valid)]) as complete:self.assertEqual(reviewer.review(self.parsed['calls'][0],threading.Event())['label'],'BAD');self.assertEqual(complete.call_count,2)
    def service(self):return QualityService(self.root/'db',FakeCollector(self.source),clock=lambda:datetime(2026,12,18,0,0,tzinfo=KST))
    def test_schedule_2350_today_and_once_only(self):
        service=self.service();settings=service.repo.settings();settings['schedule_start_date']='2026-12-18';atomic_json(service.repo.root/'settings.json',settings)
        try:
            with patch.object(service,'begin',return_value={'id':'fixture'}),patch.object(service,'refresh_criteria') as criteria,patch.object(service,'retry_daily',wraps=service.retry_daily) as retry:
                service.tick();self.assertFalse(service.collector.calls)
                service.clock=lambda:datetime(2026,12,18,23,49,tzinfo=KST);service.tick();retry.assert_not_called()
                service.clock=lambda:datetime(2026,12,18,23,50,tzinfo=KST);service.tick();service.tick();retry.assert_called_once();criteria.assert_called_once()
            service.collector.version='v6';service.refresh_version();self.assertEqual(service.repo.query('SELECT version FROM versions')[0]['version'],'v6')
        finally:service.close()

    def test_schedule_disabled_and_next_day_guard(self):
        service=self.service();service.tick();self.assertFalse(service.collector.calls);settings=service.repo.settings();settings.update(schedule_enabled=False,schedule_start_date='2026-12-01');atomic_json(service.repo.root/'settings.json',settings);service.tick();self.assertFalse(service.collector.calls);service.close()
    def test_full_pipeline_and_exact_cache_reuse(self):
        service=self.service();count=[];test=self
        class FakeReviewer:
            def __init__(self,*args):pass
            def review(self,call,cancel):count.append(call['call_id']);return test.validated(0,True) if call['call_id']=='call-1' else test.validated(1,False)
        service.reviewer_factory=FakeReviewer
        with patch('quality_api.shared_connection',return_value=({'provider':'azure','endpoint':'https://example.invalid','deployment':'test','api_version':'test'},'fake')):
            first=service.new_run('2026-12-17','v5');service.process(first['id'],'pipeline',False);first=service.repo.run(first['id']);self.assertEqual(first['status'],'complete');self.assertTrue(service.repo.file(first['output_path']).exists())
            second=service.new_run(first['day'],first['version'],input_path=first['input_path']);service.process(second['id'],'review',False);self.assertEqual(service.repo.run(second['id'])['status'],'complete');self.assertEqual(len(count),2)
            third=service.new_run(first['day'],first['version'],input_path=first['input_path']);service.process(third['id'],'review',True);self.assertEqual(len(count),4)
        service.close()
    def test_local_management_and_download_path_boundaries(self):
        service=self.service()
        with self.assertRaises(QualityError):service.post('settings',{},False)
        with self.assertRaises(ValueError):service.repo.file('../raw.xlsx')
        atomic_json(service.repo.root/'connection.json',{'status':'secret'})
        with self.assertRaises(QualityError):service.download({'kind':['criterion'],'file':['connection.json']})
        with self.source.open('rb') as stream:run=service.import_file('2026-12-17','v5',self.source.stat().st_size,stream)
        path,_,_=service.download({'kind':['input'],'id':[run['id']]});self.assertEqual(path.read_bytes(),self.source.read_bytes());service.close()
    def test_partial_failure_is_not_good_and_retry_only_failed_calls(self):
        service=self.service();seen=[];test=self
        class PartialReviewer:
            def __init__(self,*args):pass
            def review(self,call,cancel):
                seen.append(call['call_id'])
                if call['call_id']=='call-2' and seen.count('call-2')==1:raise ValueError('synthetic validation failure')
                return test.validated(0,True) if call['call_id']=='call-1' else test.validated(1,False)
        service.reviewer_factory=PartialReviewer
        with patch('quality_api.shared_connection',return_value=({'provider':'azure','deployment':'test'},'fake')):
            first=service.new_run('2026-12-17','v5');service.process(first['id'],'pipeline',False);first=service.repo.run(first['id']);self.assertEqual(first['status'],'partial');self.assertEqual(first['stats']['failed'],1);self.assertEqual(first['stats']['good'],0)
            second=service.new_run(first['day'],first['version'],input_path=first['input_path']);service.process(second['id'],'review',False);self.assertEqual(service.repo.run(second['id'])['status'],'complete');self.assertEqual(seen.count('call-1'),1);self.assertEqual(seen.count('call-2'),2)
            dashboard=service.get('dashboard',{'id':[first['id']]},True);self.assertEqual(dashboard['run']['id'],first['id']);self.assertEqual(dashboard['trend'][0]['good'],1)
        service.close()
    def test_conversation_url_validates_parameters(self):
        self.assertEqual(conversation_url('2026-12-17','v5'),'https://hitele-admin.allganize.ai/conversations?from=2026-12-17&to=2026-12-17&version=v5')
        with self.assertRaises(ValueError):conversation_url('2026-12-17','v5&from=other')

if __name__=='__main__':unittest.main()
