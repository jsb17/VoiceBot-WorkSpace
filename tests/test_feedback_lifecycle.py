import sys,tempfile,unittest,threading,smtplib
from pathlib import Path
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import MagicMock
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from workspace_feedback import FeedbackStore,FeedbackError
from workspace_feedback_mail import FeedbackNotifier

class FeedbackLifecycleTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.store=FeedbackStore(Path(self.temp.name)/'feedback.sqlite3')
  self.smtp=MagicMock();self.smtp.send_message.return_value={}
  self.account=lambda:({'sender':'fixture@naver.com'},'fixture',lambda c,p:self.smtp)
  self.notifier=FeedbackNotifier(self.store,self.account)
 def tearDown(self):self.notifier.close();self.temp.cleanup()
 def submit(self,ident=1,owner='browser-one-fixture',**extra):
  return self.store.submit({'request_id':f'lifecycle-fixture-{ident:08d}','email':'writer@example.test','message':'합성 테스트 의견입니다.','service_id':'workspace',**extra},False,[],owner=owner)
 def mail_status(self):
  with closing(self.store.connect()) as db:return [r[0] for r in db.execute('SELECT status FROM feedback_completion_mail ORDER BY feedback_id')]
 def test_same_email_does_not_grant_other_browsers_ownership(self):
  first=self.submit();second=self.submit(2,owner='browser-two-fixture')
  self.assertEqual([r['id'] for r in self.store.own('browser-one-fixture')['items']],[first['id']])
  with self.assertRaises(FeedbackError):self.store.delete_own({'id':second['id']},'browser-one-fixture',False)
  with self.assertRaises(FeedbackError):self.submit(owner='browser-two-fixture')
 def test_only_owner_can_delete_and_pending_mail_is_cancelled(self):
  item=self.submit();self.store.delete_own({'id':item['id']},'browser-one-fixture',False)
  self.assertEqual(self.store.own('browser-one-fixture')['total'],0);self.assertEqual(self.store.list(True)['total'],0)
  self.assertEqual(self.store.summary(True)['unresolved_total'],0)
  self.notifier.deliver_pending();self.smtp.send_message.assert_not_called()
  with closing(self.store.connect()) as db:self.assertIsNotNone(db.execute('SELECT deleted_at FROM feedback WHERE id=?',(item['id'],)).fetchone()[0])
 def test_badge_remains_after_read_until_every_feedback_is_completed(self):
  first=self.submit();second=self.submit(2)
  self.store.mark_read({'id':first['id']},True);self.assertEqual(self.store.summary(True)['unresolved_total'],2)
  self.store.complete({'id':first['id']},True);self.assertEqual(self.store.summary(True)['unresolved_total'],1)
  self.store.complete({'id':second['id']},True);self.assertEqual(self.store.summary(True)['unresolved_total'],0)
 def test_completion_uses_saved_author_address_not_body_recipient(self):
  item=self.submit();self.store.complete({'id':item['id'],'recipient':'intruder@example.test'},True)
  self.notifier.deliver_completions();self.assertEqual(self.smtp.send_message.call_args.kwargs['to_addrs'],['writer@example.test'])
  message=self.smtp.send_message.call_args.args[0];self.assertIn('반영 완료',message['Subject']);self.assertIn('합성 테스트',message.get_body(preferencelist=('plain',)).get_content())
  self.assertEqual(self.mail_status(),['sent'])
 def test_duplicate_completion_is_not_sent_twice_and_works_with_admin_alert_off(self):
  item=self.submit();self.store.save_notifications({'enabled':False,'recipient':'owner@example.test'},True)
  self.store.complete({'id':item['id']},True);self.store.complete({'id':item['id']},True)
  self.notifier.deliver_completions();self.store.complete({'id':item['id']},True);self.notifier.deliver_completions()
  self.smtp.send_message.assert_called_once()
 def test_unknown_delivery_result_is_not_requeued_by_repeated_complete(self):
  item=self.submit();self.smtp.send_message.side_effect=TimeoutError('synthetic')
  self.store.complete({'id':item['id']},True);self.notifier.deliver_completions()
  self.assertEqual(self.mail_status(),['uncertain'])
  self.store.complete({'id':item['id']},True);self.notifier.deliver_completions();self.smtp.send_message.assert_called_once()
 def test_known_failure_can_be_retried_only_when_admin_clicks_again(self):
  item=self.submit();self.smtp.send_message.side_effect=smtplib.SMTPRecipientsRefused({'x':(550,b'fixture')})
  self.store.complete({'id':item['id']},True);self.notifier.deliver_completions();self.assertEqual(self.mail_status(),['failed'])
  self.smtp.send_message.side_effect=None;self.store.complete({'id':item['id']},True);self.notifier.deliver_completions();self.assertEqual(self.mail_status(),['sent'])
 def test_delete_before_completion_delivery_cancels_mail(self):
  item=self.submit();self.store.complete({'id':item['id']},True)
  self.store.delete_own({'id':item['id']},'browser-one-fixture',False);self.notifier.deliver_completions();self.smtp.send_message.assert_not_called()
  self.assertEqual(self.mail_status(),['skipped'])
 def test_non_admin_cannot_complete_and_admin_cannot_delete_employee_text(self):
  item=self.submit()
  with self.assertRaises(FeedbackError):self.store.complete({'id':item['id']},False)
  with self.assertRaises(FeedbackError):self.store.delete_own({'id':item['id']},'browser-one-fixture',True)
  self.assertEqual(self.mail_status(),[])
 def test_email_and_owner_are_required(self):
  for email in ('','invalid','a@example.test\nBcc: b@example.test'):
   with self.assertRaises(FeedbackError):self.submit(email=email)
  with self.assertRaises(FeedbackError):self.submit(owner='')
 def test_multiple_workers_claim_completion_once(self):
  item=self.submit();self.store.complete({'id':item['id']},True);other=FeedbackNotifier(FeedbackStore(self.store.path),self.account);gate=threading.Barrier(2)
  def run(worker):gate.wait();worker.deliver_completions()
  with ThreadPoolExecutor(max_workers=2) as executor:list(executor.map(run,[self.notifier,other]))
  self.smtp.send_message.assert_called_once()

if __name__=='__main__':unittest.main()
