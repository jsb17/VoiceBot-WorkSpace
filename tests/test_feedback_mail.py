import sys,tempfile,unittest,sqlite3,smtplib,threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import MagicMock
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from workspace_feedback import FeedbackStore,FeedbackError
from workspace_feedback_mail import FeedbackNotifier,build_message

class FeedbackMailTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.path=Path(self.temp.name)/'feedback.sqlite3';self.store=FeedbackStore(self.path)
  self.smtp=MagicMock();self.smtp.send_message.return_value={};self.account=MagicMock(return_value=({'sender':'fixture@naver.com'},'fixture-secret',lambda c,p:self.smtp))
  self.notifier=FeedbackNotifier(self.store,self.account)
 def tearDown(self):self.notifier.close();self.temp.cleanup()
 def submit(self,ident=1,**extra):
  return self.store.submit({'request_id':f'feedback-fixture-{ident:08d}','name':'가상 직원','email':'writer@example.test','service_id':'workspace','message':'가상 개선 의견입니다.',**extra},False,[],owner='fixture-browser-owner')
 def states(self):
  with closing(self.store.connect()) as db:return [r[0] for r in db.execute('SELECT status FROM feedback_mail ORDER BY feedback_id')]
 def test_duplicate_submission_sends_one_notification(self):
  self.submit();self.submit();self.notifier.deliver_pending();self.notifier.deliver_pending()
  self.smtp.send_message.assert_called_once();self.assertEqual(self.states(),['sent'])
  message=self.smtp.send_message.call_args.args[0];self.assertIn('미확인 1건',message['Subject']);self.assertEqual(message['To'],'sebin1.jung@lge.com')
 def test_unread_count_read_action_and_digest_batch(self):
  first=self.submit();self.submit(2);self.store.mark_read({'id':first['id']},True)
  self.assertEqual(self.store.list(True)['unread_total'],1)
  self.notifier.deliver_pending();self.assertEqual(self.states(),['skipped','sent'])
  message=self.smtp.send_message.call_args.args[0];self.assertIn('미확인 1건',message['Subject'])
  self.store.mark_read({'id':first['id']},True);self.assertEqual(self.store.list(True)['unread_total'],1)
 def test_multiple_pending_events_are_one_email_with_five_short_summaries(self):
  for i in range(7):self.submit(i+1,message='가상 의견 '+str(i)+' 내용'*100)
  self.notifier.deliver_pending();self.smtp.send_message.assert_called_once();self.assertEqual(self.states(),['sent']*7)
  message=self.smtp.send_message.call_args.args[0];self.assertIn('미확인 7건',message['Subject']);html=message.get_body(preferencelist=('html',)).get_content()
  self.assertEqual(html.count('<strong>'),5);self.assertNotIn('내용'*80,html)
 def test_off_does_not_queue_new_feedback_or_send_pending_backlog(self):
  self.submit();self.store.save_notifications({'enabled':False,'recipient':'owner@example.test'},True);self.submit(2)
  self.notifier.deliver_pending();self.smtp.send_message.assert_not_called();self.assertEqual(self.states(),['skipped'])
  self.store.save_notifications({'enabled':True,'recipient':'owner@example.test'},True);self.notifier.deliver_pending();self.smtp.send_message.assert_not_called()
  self.submit(3);self.notifier.deliver_pending();self.assertEqual(self.smtp.send_message.call_args.kwargs['to_addrs'],['owner@example.test'])
 def test_employee_cannot_mark_read_or_change_notification_destination(self):
  item=self.submit()
  with self.assertRaises(FeedbackError):self.store.mark_read({'id':item['id']},False)
  with self.assertRaises(FeedbackError):self.store.save_notifications({'enabled':True,'recipient':'other@example.test'},False)
  for bad in ('bad','a@example.test\nBcc:other@example.test'):
   with self.assertRaises(FeedbackError):self.store.save_notifications({'enabled':True,'recipient':bad},True)
  self.assertEqual(self.store.list(True)['unread_total'],1)
 def test_missing_account_does_not_lose_feedback_or_report_success(self):
  self.submit();self.account.side_effect=ValueError('fixture secret must not escape')
  self.notifier.deliver_pending();self.assertEqual(self.states(),['failed']);self.assertEqual(self.store.list(True)['total'],1)
  self.assertNotIn('fixture secret',self.store.list(True)['latest_delivery']['error']);self.smtp.send_message.assert_not_called()
 def test_unknown_send_result_is_not_retried(self):
  self.submit();self.smtp.send_message.side_effect=TimeoutError('unknown delivery')
  self.notifier.deliver_pending();self.notifier.deliver_pending();self.assertEqual(self.states(),['uncertain']);self.smtp.send_message.assert_called_once()
 def test_known_refusal_is_failed_not_uncertain(self):
  self.submit();self.smtp.send_message.side_effect=smtplib.SMTPRecipientsRefused({'recipient':(550,b'refused')})
  self.notifier.deliver_pending();self.assertEqual(self.states(),['failed'])
 def test_existing_rows_migrate_without_retroactive_mail(self):
  with closing(sqlite3.connect(self.path)) as db, db:
   db.execute('CREATE TABLE feedback(id INTEGER PRIMARY KEY,request_id TEXT UNIQUE NOT NULL,name TEXT NOT NULL,service_id TEXT NOT NULL,service_name TEXT NOT NULL,message TEXT NOT NULL,created_at TEXT NOT NULL)')
   db.execute("INSERT INTO feedback VALUES(1,'legacy-fixture','', 'workspace','워크스페이스','old','2026-12-28')")
  self.assertEqual(self.store.list(True)['unread_total'],1);self.notifier.deliver_pending();self.smtp.send_message.assert_not_called();self.assertEqual(self.states(),[])
 def test_two_workers_atomically_claim_each_event_once(self):
  self.submit();other=FeedbackNotifier(FeedbackStore(self.path),self.account);gate=threading.Barrier(2)
  def work(notifier):gate.wait();notifier.deliver_pending()
  with ThreadPoolExecutor(max_workers=2) as executor:list(executor.map(work,[self.notifier,other]))
  self.smtp.send_message.assert_called_once();self.assertEqual(self.states(),['sent'])
 def test_restart_marks_inflight_uncertain_without_resending(self):
  self.submit();self.notifier.claim();self.notifier.start();self.notifier.close()
  self.assertEqual(self.states(),['uncertain']);self.smtp.send_message.assert_not_called()
 def test_mail_escapes_html_and_uses_feedback_link(self):
  message=build_message({'unread_total':1,'recipient':'owner@example.test','items':[{'service_name':'<script>','name':'<b>x</b>','message':'<img src=x onerror=alert(1)>'}]},'fixture@naver.com','<fixture@local>')
  html=message.get_body(preferencelist=('html',)).get_content();self.assertNotIn('<script>',html);self.assertNotIn('<img ',html);self.assertIn('&lt;img',html);self.assertIn('feedback=1',html)

if __name__=='__main__':unittest.main()
