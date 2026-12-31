import base64,json,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
from guard.storage import Store,protect
from stt_api import PrivacyService,PrivacyError

class RuleDeletionTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
  self.service=PrivacyService(self.root/'db');self.store=self.service.store
  self.token=self.store.create_admin('synthetic-test-password')
  rule=dict(id='',name='가상 삭제 표지',category='가상 테스트',kind='literal',pattern='MASKTAGALPHA',replacement='***',example='',note='',enabled=True,builtin=False,source='admin',reference='테스트')
  self.ident=self.store.save_rule(self.token,rule,'가상 등록')
 def tearDown(self):self.temp.cleanup()
 def delete(self,**extra):
  body={'admin_token':self.token,'id':self.ident,'reason':'가상 삭제 사유',**extra}
  return self.service.post('rules/delete',body,'browser',True)
 def test_delete_persists_and_is_listed_in_master_history(self):
  self.assertTrue(self.delete()['ok'])
  self.assertNotIn(self.ident,{r['id'] for r in self.store.snapshot()})
  self.assertNotIn(self.ident,{r['id'] for r in Store(self.root/'db').snapshot()})
  records=self.service.get('history',{'menu':['master']},'browser',True)['records']
  self.assertEqual(records[0]['action'],'관리자 기준 삭제');self.assertEqual(records[0]['status'],'삭제 완료')
 def test_pre_deletion_revision_preserves_rule_and_reason(self):
  before=set((self.root/'db/master-history').glob('*.json'));rules=self.store.snapshot()
  self.delete();created=set((self.root/'db/master-history').glob('*.json'))-before
  self.assertEqual(len(created),1)
  envelope=json.loads(created.pop().read_text(encoding='utf-8'))
  revision=json.loads(protect(base64.b64decode(envelope['data']),True))
  self.assertEqual(revision['rules'],rules);self.assertEqual(revision['reason'],'가상 삭제 사유')
 def test_authentication_and_reason_are_required(self):
  before=self.store.snapshot();raw=self.store.rules_path.read_bytes()
  with self.assertRaises(PermissionError):self.delete(admin_token='')
  for reason in ('','   ',None):
   with self.assertRaises(ValueError):self.delete(reason=reason)
  self.assertEqual(self.store.snapshot(),before);self.assertEqual(self.store.rules_path.read_bytes(),raw)
 def test_employee_cannot_delete_even_with_admin_token(self):
  with self.assertRaises(PrivacyError):self.service.post('rules/delete',{'admin_token':self.token,'id':self.ident,'reason':'test'},'employee',False)
  self.assertIn(self.ident,{r['id'] for r in self.store.snapshot()})
 def test_builtin_and_unknown_rule_are_rejected(self):
  before=self.store.snapshot()
  for ident in (next(r['id'] for r in before if r['builtin']),'unknown'):
   with self.assertRaises(ValueError):self.delete(id=ident)
  self.assertEqual(self.store.snapshot(),before)
 def test_publication_failure_keeps_rule_and_does_not_log_success(self):
  before=self.store.snapshot();raw=self.store.rules_path.read_bytes();history=self.store.history()
  with patch.object(self.store,'_save_rules',side_effect=OSError('synthetic write failure')):
   with self.assertRaises(OSError):self.delete()
  self.assertEqual(self.store.snapshot(),before);self.assertEqual(self.store.rules_path.read_bytes(),raw);self.assertEqual(self.store.history(),history)
 def test_existing_results_are_not_deleted(self):
  job=self.service.create('browser','single');job.update(status='complete');self.service.save('browser',job)
  self.delete()
  self.assertIn(job['id'],{j['id'] for j in self.service.list_jobs('browser')})

if __name__=='__main__':unittest.main()
