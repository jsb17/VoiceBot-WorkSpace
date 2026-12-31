import sys,tempfile,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
from stt_api import PrivacyService,PrivacyError

class MenuHistoryTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.service=PrivacyService(Path(self.temp.name)/'db')
 def tearDown(self):self.temp.cleanup()
 def job(self,owner,kind,status='complete',count=2):
  job=self.service.create(owner,kind);job.update(status=status,result_count=count);self.service.save(owner,job);return job
 def history(self,menu,owner='browser-a',**query):return self.service.get('history',{'menu':[menu],**query},owner,True)
 def test_menu_scoping_and_browser_isolation(self):
  ids={kind:self.job('browser-a',kind)['id'] for kind in ['single','batch','folder','import','simulation']}
  self.job('browser-b','batch')
  for menu,kinds in [('single',['single']),('batch',['batch']),('folder',['folder','import'])]:
   value=self.history(menu)
   self.assertEqual({r['id'] for r in value['records']},{ids[kind] for kind in kinds})
   self.assertNotIn('releases',value)
   self.assertEqual(self.history(menu,'different-browser')['total'],0)
  with self.assertRaises(PrivacyError):self.history('simulation')
  with self.assertRaises(PrivacyError):self.service.get('history',{'menu':['single']},'employee',False)
 def test_failures_cancellations_counts_and_search_are_preserved(self):
  self.job('browser-a','batch','failed');self.job('browser-a','batch','cancelled');self.job('browser-a','folder','complete',0)
  value=self.history('batch');self.assertEqual({r['status'] for r in value['records']},{'failed','cancelled'})
  self.assertEqual(self.history('folder')['records'][0]['count'],0)
  self.assertEqual(self.history('batch',q=['failed'])['total'],1)
  self.assertEqual(self.history('batch',offset=['1'])['total'],2)
  self.assertEqual(len(self.history('batch',offset=['1'])['records']),1)
 def test_master_only_contains_rule_changes(self):
  self.service.store.audit('한 건 검사',count=5)
  self.service.store.audit('관리자 로그인')
  self.service.store.audit('관리자 기준 저장',rule_id='test-rule')
  self.service.store.audit('검사 기준 ON/OFF',rule_id='test-rule',enabled=False)
  records=self.history('master')['records']
  self.assertEqual({r['action'] for r in records},{'관리자 기준 저장','검사 기준 ON/OFF'})
  self.assertEqual(records[0]['status'],'OFF')
 def test_rule_edits_still_require_authentication(self):
  rule=self.service.store.snapshot()[0]
  with self.assertRaises(PermissionError):self.service.post('rules/toggle',{'id':rule['id'],'reason':'test'},'browser-a',True)

if __name__=='__main__':unittest.main()
