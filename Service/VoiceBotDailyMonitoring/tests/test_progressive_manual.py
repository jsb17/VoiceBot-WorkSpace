from datetime import datetime
import json,sys,tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch
from openpyxl import load_workbook
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
from quality_api import QualityService
from quality.collector import conversation_url
from quality.documents import read_calls
from quality.store import KST
from quality.workbook import stats_for
from fixtures import conversations,criteria,result
from test_quality import FakeCollector

class ProgressiveManualTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name);self.source=conversations(self.root/'source.xlsx');criteria(self.root/'db');self.collector=FakeCollector(self.source)
  class Reviewer:
   def __init__(self,*args):pass
   def review(self,call,cancel):
    assert not call['turns'][0].get('시작 일시')
    value=result(call);value.update(status='complete',score=100);return value
  self.s=QualityService(self.root/'db',self.collector,Reviewer,lambda:datetime(2026,12,18,tzinfo=KST))
  self.secret=patch('quality_api.shared_connection',return_value=({'provider':'azure'},'synthetic-key'));self.secret.start()
 def tearDown(self):self.s.close();self.secret.stop();self.temp.cleanup()
 def wait(self,r):
  deadline=time.monotonic()+10
  while self.s.active and time.monotonic()<deadline:time.sleep(.02)
  r=self.s.repo.run(r['id']);self.assertEqual(r['status'],'complete',r['error']);return r
 def test_employee_range_uses_ag_only_and_output_has_no_latency(self):
  r=self.wait(self.s.post('start-range',{'start_day':'2026-12-16','end_day':'2026-12-17'},False))
  self.assertTrue(r['ag_only']);self.assertEqual(r['end_day'],'2026-12-17');self.assertFalse(r['joined_path']);self.assertFalse(r['aicc_path'])
  self.assertEqual([c[0] for c in self.collector.calls],['download']);args=self.collector.calls[0][1];self.assertEqual(args['version'],'');self.assertEqual(args['end_day'],'2026-12-17')
  path=self.s.repo.file(r['output_path']);book=load_workbook(path,read_only=True)
  try:self.assertFalse(any('텀' in str(c.value or '') for ws in book for row in ws for c in row))
  finally:book.close()
  d=self.s.get('dashboard',{'scope':['manual']},False);self.assertIsNone(d['timing']);self.assertEqual(d['run']['stats']['good'],2)
 def test_progressive_dashboard_uses_only_committed_verdicts(self):
  p=read_calls(self.source);r=self.s.new_run('2026-12-17','v5',input_path=self.s.repo.relative(self.s.repo.root/'input/raw.xlsx'))
  import shutil
  shutil.copyfile(self.source,self.s.repo.root/'input/raw.xlsx')
  value=result(p['calls'][0],True);value.update(status='complete',score=80)
  self.s.repo.record(r['id'],p['calls'][0],value);self.s.repo.update(r['id'],status='reviewing',analysis_kind='manual',total=2,source_total=2,progress=1,ag_only=1)
  d=self.s.get('dashboard',{'scope':['manual']},False);self.assertTrue(d['run']['live']);self.assertEqual(d['run']['stats']['bad'],1);self.assertEqual(d['run']['stats']['pending'],1);self.assertEqual(d['run']['stats']['total'],2)
  o=self.s.get('overview',{'id':[r['id']]},False);at=o['columns'].index('라벨');self.assertEqual(o['rows'][0]['cells'][at],'BAD');self.assertEqual(o['rows'][1]['cells'][at],'')
  d=self.s.get('conversation',{'id':[r['id']],'call_id':['call-1']},False);self.assertEqual(d['payload']['corrections'][0]['new'],'수리');self.assertFalse(d['show_timing'])
 def test_date_validation_and_full_range_url(self):
  self.assertEqual(conversation_url('2026-12-09','', '2026-12-10'),'https://hitele-admin.allganize.ai/conversations?from=2026-12-09&to=2026-12-10')
  for body in ({'start_day':'2026-12-19','end_day':'2026-12-19'},{'start_day':'2026-12-17','end_day':'2026-12-16'}):
   with self.assertRaises(ValueError):self.s.post('start-range',body,False)
  with self.assertRaises(ValueError):self.s.read_run_calls(self.source,{'ag_only':1,'day':'2026-12-16','end_day':'2026-12-16','version':'all'})

if __name__=='__main__':unittest.main()
