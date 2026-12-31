from datetime import datetime
from pathlib import Path
import csv,json,shutil,sys,tempfile,threading,time,unittest
from unittest.mock import MagicMock,patch
from openpyxl import load_workbook
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
from quality_api import QualityService,QualityError
from quality.sample_input import select_calls
from quality.documents import read_calls
from quality.reviewer import Review,validate_result
from quality.store import KST
from fixtures import criteria,result
from test_checkpoint import many
from test_execution_controls import until
from test_aicc_pages import Pager,content
from quality.aicc_pages import collect

def source(path):
 many(path,12);book=load_workbook(path)
 for i in range(2,14):book['개요'].cell(i,1,f'2026-12-23 10:{i:02d}:00');book['개요'].cell(i,4,'v9')
 book.save(path);book.close();return path

class Collector:
 def __init__(self,source):self.source=source;self.stop=threading.Event();self.calls=[]
 def status(self):return {'status':'connected'}
 def call(self,kind,**args):
  self.calls.append((kind,args))
  if kind=='criteria_download':
   from test_criteria_refresh import books
   from quality.criteria_refresh import FILES
   with tempfile.TemporaryDirectory() as tmp:
    books(tmp,definition='고장 접수 의도를 수리로 분류한다');target=Path(args['path']);target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(Path(tmp)/'eval/base_doc'/FILES[args['criterion']],target)
   return {'source_name':FILES[args['criterion']]}
  if kind=='download':
   path=Path(args['path']);path.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(self.source,path);return {}
  if kind=='aicc_download':
   path=Path(args['path']);path.parent.mkdir(parents=True,exist_ok=True)
   with path.open('w',encoding='utf-8-sig',newline='') as stream:
    out=csv.writer(stream);out.writerow(['대화ID','화자','시작 일시','종료 일시','발화'])
    for ident in args.get('target_ids',[]):
     out.writerow([ident,'고객','2026-12-23 10:00:00','2026-12-23 10:00:01','수리를 요청합니다'])
     out.writerow([ident,'콜봇','2026-12-23 10:00:02','2026-12-23 10:00:03','접수를 도와드릴게요'])
   return {'pages':1}
  return {'version':'v9','checked_at':'2026-12-30T10:00:00+09:00'}

class DatePreviewTests(unittest.TestCase):
 def test_preview_reviews_five_and_never_writes_normal_history_or_cache(self):
  with tempfile.TemporaryDirectory() as folder:
   root=Path(folder);raw=source(root/'calls.xlsx');criteria(root/'db');collector=Collector(raw);calls=[]
   class Reviewer:
    def __init__(self,config,key,c,prompt,log):self.c=c
    def review(self,call,cancel):
     calls.append(call['call_id']);v=result(call,False);v['evidence'][0]['reference_id']=next(r['id'] for r in self.c.core if '봇 처리' in r['fields'])
     return validate_result(Review(**v),call,self.c,set(self.c.references))
   service=QualityService(root/'db',collector,Reviewer)
   try:
    with patch('quality_api.shared_connection',return_value=({'provider':'azure','deployment':'fixture'},'fixture')):
     run=service.post('start-preview',{},True);until(lambda:not service.preview_running())
     child=service.preview;final=child.repo.run(run['id'])
     self.assertEqual([k for k,_ in collector.calls[:2]],['criteria_download','criteria_download']);self.assertTrue(service.get('criteria',{},True)['current_verified']);self.assertEqual(final['status'],'complete');self.assertEqual(final['total'],5);self.assertEqual(len(calls),5)
     self.assertEqual(service.repo.query('SELECT * FROM runs'),[]);self.assertEqual(service.repo.query('SELECT * FROM cache'),[])
     self.assertFalse(list((service.repo.root/'input').rglob('*.xlsx')))
     self.assertEqual(len(read_calls(child.repo.file(final['input_path']))['calls']),5)
     self.assertEqual(len(next(args['target_ids'] for k,args in collector.calls if k=='aicc_download')),5)
     self.assertEqual(service.get('runs',{},True)['runs'],[])
     preview=service.get('dashboard',{'preview':['1']},True);self.assertEqual(preview['run']['stats']['total'],5)
     with self.assertRaises(QualityError):service.get('dashboard',{'preview':['1']},False)
     self.assertFalse(service.get('status',{},False)['preview']['available'])
     location=child.repo.root;service.post('clear-preview',{},True);self.assertFalse(location.exists());self.assertFalse(collector.stop.is_set())
   finally:service.close()

 def test_reference_failure_prevents_sample_download_and_llm(self):
  with tempfile.TemporaryDirectory() as folder:
   root=Path(folder);criteria(root);collector=Collector(None);service=QualityService(root,collector)
   try:
    with patch.object(service,'refresh_criteria',side_effect=ValueError('기준 다운로드 실패')):
     run=service.start_preview();until(lambda:not service.preview_running())
    self.assertEqual(service.preview.repo.run(run['id'])['status'],'failed');self.assertFalse(collector.calls);self.assertEqual(service.repo.query('SELECT * FROM runs'),[])
   finally:service.close()

 def test_preview_and_calendar_execution_are_admin_only(self):
  with tempfile.TemporaryDirectory() as folder:
   service=QualityService(folder,MagicMock())
   try:
    for action,body in [('start-preview',{}),('clear-preview',{}),('start-day',{'day':'2026-12-23','version':'v9'})]:
     with self.assertRaises(QualityError) as error:service.post(action,body,False)
     self.assertEqual(error.exception.status,403)
    with self.assertRaises(QualityError):service.post('start-day',{'day':'2026-12-23','version':''},True)
   finally:service.close()

 def test_today_cutoff_removes_later_conversations_and_whole_sheets(self):
  with tempfile.TemporaryDirectory() as folder:
   path=source(Path(folder)/'calls.xlsx');book=load_workbook(path)
   book['개요'].cell(2,1,'2026-12-23 00:00:00');book['개요'].cell(3,1,'2026-12-23 14:00:00')
   for row in range(4,14):book['개요'].cell(row,1,'2026-12-23 14:00:01')
   book.save(path);book.close()
   parsed=select_calls(path,'2026-12-23','v9',cutoff_at='2026-12-23T14:00:00+09:00')
   self.assertEqual([c['call_id'] for c in parsed['calls']],['call-1','call-2']);self.assertNotIn('call-3',parsed['sheet_names'])

 def test_selected_day_keeps_requested_version_and_freezes_current_cutoff(self):
  with tempfile.TemporaryDirectory() as folder:
   clock=lambda:datetime(2026,12,30,14,0,tzinfo=KST);service=QualityService(folder,Collector(None),clock=clock)
   try:
    with patch.object(service,'refresh_criteria'),patch.object(service,'begin',return_value={}) as begin:
     service.post('start-day',{'day':'2026-12-30','version':'v9'},True);until(lambda:service.operation['status']!='running')
     self.assertEqual(begin.call_args.args,('2026-12-30','v9'));self.assertEqual(begin.call_args.kwargs['cutoff_at'],'2026-12-30T14:00:00+09:00')
     service.post('start-day',{'day':'2026-12-23','version':'v9'},True);until(lambda:service.operation['status']!='running')
     self.assertEqual(begin.call_args.kwargs['cutoff_at'],'')
   finally:service.close()

 def test_test_csv_can_stop_after_all_requested_ids_without_extra_pages(self):
  with tempfile.TemporaryDirectory() as folder:
   pager=Pager([content(['a','b','unused']),content(['c'])]);target=Path(folder)/'a.csv'
   collect(None,None,target,threading.Event(),lambda *a,**kw:None,pager,pager.download,target_ids=['a','b'])
   self.assertEqual(pager.selected,1)
   with target.open(encoding='utf-8-sig',newline='') as stream:self.assertEqual({r['대화ID'] for r in csv.DictReader(stream)},{'a','b'})

 def test_trend_denominator_includes_every_call_and_newest_result_per_version(self):
  with tempfile.TemporaryDirectory() as folder:
   service=QualityService(folder,MagicMock())
   try:
    for good,bad,failed in [(1,9,0),(60,20,20)]:
     r=service.new_run('2026-12-23','v9');service.repo.update(r['id'],analysis_kind='daily',status='complete',total=good+bad+failed,stats=json.dumps({'total':good+bad+failed,'good':good,'bad':bad,'failed':failed}))
    with patch.object(service,'report_source',return_value=(None,{},None)),patch('quality_api.build_insights',return_value={}):d=service.get('dashboard',{'scope':['daily']},True)
    self.assertEqual(d['trend'][0]['total'],100);self.assertEqual(d['trend'][0]['bad'],20);self.assertEqual(d['trend'][0]['bad_rate'],20)
   finally:service.close()

if __name__=='__main__':unittest.main()
