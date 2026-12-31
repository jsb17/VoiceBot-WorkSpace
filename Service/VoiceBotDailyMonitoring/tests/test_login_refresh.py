from datetime import datetime
import json,shutil,tempfile,threading,unittest
from pathlib import Path
from unittest.mock import MagicMock,patch
import test_saved_login
from test_criteria_refresh import books,Collector
from quality import saved_login,auto_session
from quality.criteria_files import FILES,LEGACY,listing
from quality.criteria_refresh import refresh
from quality.documents import Criteria
from quality.store import Repository,KST

class ActorTests(test_saved_login.SavedLoginTests):
 def picker(self):
  page=MagicMock();page.url='https://hitele-admin.allganize.ai/sign-in'
  page.locator.return_value.count.return_value=0
  for item in (page.get_by_placeholder.return_value,page.get_by_role.return_value):item.count.return_value=1;item.is_visible.return_value=True
  return page
 def test_existing_actor_selected_then_registered(self):
  self.configure(actor_name='정세빈');page=self.picker()
  self.assertTrue(saved_login.complete_actor(self.repo,page));page.get_by_role.assert_any_call('button',name='정세빈',exact=True);page.get_by_placeholder.return_value.fill.assert_not_called()
 def test_actor_click_can_already_navigate_without_stale_register_click(self):
  self.configure(actor_name='정세빈');page=self.picker();choice=MagicMock();register=MagicMock()
  for item in (choice,register):item.count.return_value=1;item.is_visible.return_value=True
  page.get_by_role.side_effect=lambda role,**kw:choice if kw['name']=='정세빈' else register
  choice.click.side_effect=lambda **kw:setattr(page,'url','https://hitele-admin.allganize.ai/agents')
  self.assertTrue(saved_login.complete_actor(self.repo,page));register.click.assert_not_called()
 def test_missing_or_foreign_actor_never_creates_identity(self):
  self.configure();page=self.picker()
  with self.assertRaisesRegex(ValueError,'사용자 이름'):saved_login.complete_actor(self.repo,page)
  page.url='https://other.invalid/sign-in';self.assertFalse(saved_login.complete_actor(self.repo,page))
 def test_uplus_captcha_failure_is_reported_before_another_submission(self):
  from quality.collector import LoginRequired
  page=MagicMock();page.url='https://account.lguplus.com/login/email';failure=page.get_by_text.return_value.first;failure.count.return_value=1;failure.is_visible.return_value=True
  with patch('quality.auto_session.submit') as submit,self.assertRaisesRegex(LoginRequired,'캡챠 인증 요청 실패'):
   auto_session.ensure(self.repo,page,'aicc','',threading.Event())
  submit.assert_not_called()
 def test_actor_only_update_preserves_protected_password(self):
  from quality import login_credentials as credentials
  self.configure();credentials.save(self.repo,{'site':'admin','enabled':True,'username':'fixture-user','password':'','actor_name':'정세빈'})
  self.assertEqual(credentials.status(self.repo)['admin']['actor_name'],'정세빈');self.assertEqual(credentials.for_login(self.repo,'admin')['password'],'fixture-password')
 def test_actor_flow_does_not_resubmit_password(self):
  page=self.picker();ready=MagicMock();ready.count.return_value=1;ready.first.is_visible.return_value=True
  page.locator.return_value=ready
  def select(*args):page.url='https://hitele-admin.allganize.ai/agents';return True
  with patch('quality.auto_session.complete_actor',side_effect=select),patch('quality.auto_session.submit') as submit:
   auto_session.ensure(self.repo,page,'admin','https://hitele-admin.allganize.ai/agents',threading.Event());submit.assert_not_called()

class DownloadMetadataTests(unittest.TestCase):
 def test_legacy_migration_verified_timestamp_and_same_content_redownload(self):
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp);books(root/'db');books(root/'new');repo=Repository(root/'db')
   for kind,name in FILES.items():(repo.root/'eval/base_doc'/name).rename(repo.root/'eval/base_doc'/LEGACY[kind])
   self.assertFalse(listing(repo.root)['current_verified'])
   first=datetime(2026,12,30,17,0,tzinfo=KST);refresh(repo,Collector(root/'new'),threading.Event(),clock=lambda:first)
   info=listing(repo.root);self.assertTrue(info['current_verified']);self.assertEqual(info['refresh']['last_success_at'],first.isoformat())
   self.assertEqual(len([f for f in info['files'] if f['kind']]),2);self.assertEqual(Criteria(repo.root).case_codes,{'F010'})
   second=datetime(2026,12,30,18,0,tzinfo=KST);refresh(repo,Collector(root/'new'),threading.Event(),clock=lambda:second)
   self.assertTrue(all(f['downloaded_at']==second.isoformat() and f['content_changed'] is False for f in listing(repo.root)['files'] if f['kind']))
   before=listing(repo.root)['refresh']['last_success_at']
   with self.assertRaises(Exception):refresh(repo,Collector(root/'new',invalid=True),threading.Event())
   info=listing(repo.root);self.assertEqual(info['refresh']['status'],'failed');self.assertEqual(info['refresh']['last_success_at'],before);self.assertTrue(info['current_verified'])
 def test_manual_file_edit_invalidates_download_claim_and_stale_legacy_is_not_loaded(self):
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp);books(root/'db');books(root/'new');repo=Repository(root/'db');refresh(repo,Collector(root/'new'),threading.Event())
   books(root/'old',code='STALE');shutil.copyfile(root/'old/eval/base_doc'/FILES['usecase'],repo.root/'eval/base_doc'/LEGACY['usecase'])
   self.assertEqual(Criteria(repo.root).case_codes,{'F010'})
   path=repo.root/'eval/base_doc'/FILES['usecase'];path.write_bytes(path.read_bytes()+b'changed')
   info=listing(repo.root);self.assertFalse(info['current_verified']);self.assertIsNone(next(f for f in info['files'] if f['kind']=='usecase')['downloaded_at'])

if __name__=='__main__':unittest.main()
