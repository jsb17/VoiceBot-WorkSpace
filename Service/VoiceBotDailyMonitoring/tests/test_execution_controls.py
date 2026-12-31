from datetime import datetime
from pathlib import Path
import sys,tempfile,threading,time,unittest
from unittest.mock import MagicMock,patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
from quality.execution import Execution
from quality.store import KST,atomic_json
from quality_api import QualityService,QualityError
from quality.aicc_pages import collect
from test_aicc_pages import Pager,content
from test_quality import FakeCollector
from fixtures import criteria,conversations,result
from quality.reviewer import Review,validate_result

def until(predicate,seconds=5):
 deadline=time.monotonic()+seconds
 while time.monotonic()<deadline:
  if predicate():return
  time.sleep(.01)
 raise AssertionError('Timed out waiting for fixture')

class ExecutionTests(unittest.TestCase):
 def test_pause_between_pages_resumes_without_redownload_or_partial_publish(self):
  with tempfile.TemporaryDirectory() as folder:
   token=threading.Event();control=Execution('2026-12-29',token)
   pager=Pager([content(['a']),content(['b'])]);target=Path(folder)/'all.csv';errors=[];events=[]
   def log(event,**data):
    events.append((event,data))
    if event=='aicc_page_collected' and data['page']==1:control.pause()
   def run():
    try:collect(None,None,target,token,log,pager,pager.download,control)
    except Exception as error:errors.append(error)
   thread=threading.Thread(target=run);thread.start()
   try:
    until(lambda:control.snapshot()['paused'])
    self.assertEqual(pager.selected,1);self.assertFalse(target.exists());self.assertFalse(token.is_set())
    time.sleep(.05);self.assertEqual(pager.selected,1)
   finally:control.resume();thread.join(5)
   self.assertFalse(thread.is_alive());self.assertEqual(errors,[]);self.assertTrue(target.exists());self.assertEqual(pager.selected,2)
   self.assertEqual([d['page'] for e,d in events if e=='aicc_page_collected'],[1,2])

 def test_pause_waits_for_inflight_and_cancel_unblocks(self):
  token=threading.Event();control=Execution('2026-12-29',token);entered=threading.Event();release=threading.Event();errors=[]
  def run():
   try:
    with control.work():entered.set();release.wait(3)
    control.checkpoint()
   except InterruptedError:errors.append('cancelled')
  thread=threading.Thread(target=run);thread.start();self.assertTrue(entered.wait(2));control.pause()
  self.assertFalse(control.snapshot()['paused']);release.set();until(lambda:control.snapshot()['paused'])
  before=control.elapsed(0);time.sleep(.05);self.assertLess(control.elapsed(0)-before,.025)
  token.set();thread.join(2);self.assertFalse(thread.is_alive());self.assertEqual(errors,['cancelled'])

 def test_scheduler_uses_configured_time_once_and_preserves_credentials_fields(self):
  with tempfile.TemporaryDirectory() as folder:
   now=[datetime(2026,12,30,20,9,tzinfo=KST)]
   service=QualityService(folder,MagicMock(),clock=lambda:now[0]);settings=service.repo.settings()
   settings.update(schedule_start_date='2026-12-01',custom='keep');atomic_json(service.repo.root/'settings.json',settings)
   try:
    for bad in ('24:00','9:00','12:60','bad',None):
     with self.assertRaises(QualityError):service.post('settings',{'schedule_enabled':True,'schedule_time':bad},True)
    with self.assertRaises(QualityError) as error:service.post('settings',{'schedule_enabled':True,'schedule_time':'20:10'},False)
    self.assertEqual(error.exception.status,403)
    service.post('settings',{'schedule_enabled':True,'schedule_time':'20:10'},True)
    self.assertEqual(service.repo.settings()['custom'],'keep')
    self.assertIn('20:10',service.daily_status()['reason'])
    with patch.object(service,'retry_daily') as run:
     service.tick();run.assert_not_called();now[0]=now[0].replace(minute=10);service.tick();service.tick();run.assert_called_once()
   finally:service.close()

 def test_llm_pause_keeps_same_run_and_completed_judgments(self):
  with tempfile.TemporaryDirectory() as folder:
   root=Path(folder);source=conversations(root/'calls.xlsx');criteria(root/'db');entered=threading.Event();release=threading.Event();calls=[]
   class FakeReviewer:
    def __init__(self,config,key,c,prompt,log):self.c=c
    def review(self,call,cancel):
     calls.append(call['call_id'])
     if len(calls)==1:entered.set();release.wait(3)
     value=result(call,False);value['evidence'][0]['reference_id']=next(r['id'] for r in self.c.core if '봇 처리' in r['fields'])
     return validate_result(Review(**value),call,self.c,set(self.c.references))
   service=QualityService(root/'db',FakeCollector(source),FakeReviewer)
   settings=service.repo.settings();settings['workers']=1;atomic_json(service.repo.root/'settings.json',settings)
   try:
    with patch('quality_api.shared_connection',return_value=({'provider':'azure','deployment':'fixture'},'fixture')):
     run=service.begin('2026-12-17','v5',local_paths=[source],ag_only=True)
     self.assertTrue(entered.wait(3));service.post('pause',{},True);release.set()
     until(lambda:service.execution.snapshot()['paused'])
     self.assertEqual(service.active,run['id']);self.assertEqual(len(calls),1);self.assertFalse(service.cancel.is_set())
     self.assertEqual(service.repo.run(run['id'])['progress'],1)
     service.post('resume',{},True);until(lambda:service.active is None)
     final=service.repo.run(run['id']);self.assertEqual(final['status'],'complete');self.assertEqual(final['progress'],2);self.assertEqual(len(calls),2)
   finally:release.set();service.close()

 def test_restart_releases_pause_and_waits_before_new_daily_start(self):
  with tempfile.TemporaryDirectory() as folder:
   service=QualityService(folder,MagicMock());service.new_execution('2026-12-30');service.operation={'status':'running','kind':'daily_retry'};service.execution.pause()
   try:
    with patch.object(service,'operation_start',return_value={}) as start:
     service.restart_daily();self.assertTrue(service.cancel.is_set());self.assertFalse(service.execution.requested)
     start.assert_not_called();service.operation={'status':'complete'};until(lambda:start.call_count==1)
     self.assertEqual(start.call_args.args,('daily_retry',))
   finally:service.close()

if __name__=='__main__':unittest.main()
