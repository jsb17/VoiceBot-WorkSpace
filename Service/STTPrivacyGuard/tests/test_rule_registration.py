import sys,tempfile,unittest,threading
from pathlib import Path
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
from guard.storage import Store
from guard.engine import duplicate_checks
from stt_api import PrivacyService

def candidate(name='가상 내부 표지',pattern='MASKTAGALPHA',example='MASKTAGALPHA'):
 return {'id':'','name':name,'category':'가상 테스트','kind':'literal','pattern':pattern,'replacement':'***','example':example,'note':'synthetic only','enabled':True,'builtin':False,'priority':120,'source':'admin','reference':'테스트'}

class RuleRegistrationTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name);self.store=Store(self.root/'db')
  self.token=self.store.create_admin('synthetic-test-password')
 def tearDown(self):self.temp.cleanup()
 def assert_rejected_without_write(self,rule,ack=False):
  before=self.store.snapshot();raw=self.store.rules_path.read_bytes();history=self.store.history()
  with self.assertRaisesRegex(ValueError,'저장하지 않았습니다'):self.store.save_rule(self.token,rule,'가상 변경 사유',ack)
  self.assertEqual(self.store.snapshot(),before);self.assertEqual(self.store.rules_path.read_bytes(),raw);self.assertEqual(self.store.history(),history)
 def test_password_component_of_combined_builtin_name_is_blocked_without_example(self):
  for name in ('비밀번호','인증번호',' 비 밀 번 호 ','비밀\u200b번호','비밀번호/새 기준'):
   self.assert_rejected_without_write(candidate(name,'UNIQUEKEYVALUE',''))
 def test_keyword_matching_existing_component_is_blocked_even_with_different_name(self):
  self.assert_rejected_without_write(candidate('새 인증 기준','비밀번호',''))
 def test_combined_label_check_does_not_use_arbitrary_substrings(self):
  self.store.save_rule(self.token,candidate('비밀번호 안내 문구','UNIQUEKEYVALUE',''),'가상 등록')
 def test_api_precheck_and_save_both_reject_password_component(self):
  service=PrivacyService(self.root/'api-password-db');token=service.post('admin/create',{'password':'synthetic-test-password'},'browser',True)['token']
  for name in ('비밀번호','인증번호'):
   rule=candidate(name,'UNIQUEKEYVALUE','')
   body={'admin_token':token,'rule':rule,'reason':'가상 등록','acknowledge_overlap':True}
   before=service.store.snapshot();raw=service.store.rules_path.read_bytes();history=service.store.history()
   check=service.post('rules/check',body,'browser',True)
   self.assertTrue(any(issue['id']=='secret' for issue in check['issues']))
   with self.assertRaisesRegex(ValueError,'저장하지 않았습니다'):service.post('rules/save',body,'browser',True)
   self.assertEqual(service.store.snapshot(),before);self.assertEqual(service.store.rules_path.read_bytes(),raw);self.assertEqual(service.store.history(),history)
 def test_same_normalized_name_and_pattern_are_blocked(self):
  rule=candidate();self.store.save_rule(self.token,rule,'가상 등록')
  self.assert_rejected_without_write(candidate(' 가 상 내 부 표 지 ','OTHERMASKTAG','OTHERMASKTAG'))
  self.assert_rejected_without_write(candidate('다른 기준명','ｍａｓｋｔａｇａｌｐｈａ','ｍａｓｋｔａｇａｌｐｈａ'))
 def test_sample_overlap_cannot_be_overridden_by_old_acknowledgement_flag(self):
  rule=candidate('이메일 구간 중복','user@example.test','user@example.test')
  self.assertTrue(any(issue['level']=='검토' for issue in duplicate_checks(rule,self.store.snapshot())))
  self.assert_rejected_without_write(rule,False);self.assert_rejected_without_write(rule,True)
 def test_unique_rule_and_self_edit_remain_possible(self):
  ident=self.store.save_rule(self.token,candidate(),'가상 등록')
  edit=next(rule for rule in self.store.snapshot() if rule['id']==ident);edit['note']='가상 메모 수정'
  self.assertEqual(self.store.save_rule(self.token,edit,'가상 수정'),ident)
  self.assertEqual(sum(rule['id']==ident for rule in self.store.snapshot()),1)
 def test_disabled_rules_are_also_checked(self):
  ident=self.store.save_rule(self.token,candidate(),'가상 등록');self.store.toggle_rule(self.token,ident,'가상 OFF')
  self.assert_rejected_without_write(candidate('다른 기준명'))
 def test_concurrent_registration_cannot_bypass_atomic_duplicate_check(self):
  gate=threading.Barrier(2)
  def save(i):
   gate.wait()
   try:self.store.save_rule(self.token,candidate('동시 등록 '+str(i)),'가상 동시 등록');return True
   except ValueError:return False
  with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(save,range(2)))
  self.assertEqual(sum(results),1)
 def test_api_rechecks_even_if_check_endpoint_was_skipped(self):
  service=PrivacyService(self.root/'api-db');token=service.post('admin/create',{'password':'synthetic-test-password'},'browser',True)['token']
  body={'admin_token':token,'rule':candidate('전화 중복','010-2345-6789','010-2345-6789'),'reason':'가상 기준','acknowledge_overlap':True}
  before=service.store.snapshot()
  with self.assertRaises(ValueError):service.post('rules/save',body,'browser',True)
  self.assertEqual(service.store.snapshot(),before)

if __name__=='__main__':unittest.main()
