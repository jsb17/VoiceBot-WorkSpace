import sys,tempfile,unittest,sqlite3,smtplib
from pathlib import Path
from contextlib import closing
from unittest.mock import MagicMock
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from workspace_feedback import FeedbackStore,FeedbackError
from workspace_feedback_mail import FeedbackNotifier

class FeedbackReplyTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.store=FeedbackStore(Path(self.temp.name)/'feedback.sqlite3')
  self.smtp=MagicMock();self.smtp.send_message.return_value={}
  self.notifier=FeedbackNotifier(self.store,lambda:({'sender':'fixture@naver.com'},'fixture',lambda *a:self.smtp))
 def tearDown(self):self.notifier.close();self.temp.cleanup()
 def submit(self):return self.store.submit({'request_id':'feedback-reply-fixture-0001','email':'writer@example.test','service_id':'workspace','message':'합성 원본 의견'},False,[],owner='fixture-browser-owner')
 def complete(self,ident,note=''):return self.store.complete({'id':ident,'admin_note':note},True)
 def message(self):return self.smtp.send_message.call_args.args[0]
 def test_optional_blank_note_is_omitted_in_both_mail_bodies(self):
  item=self.submit();self.complete(item['id'],' \n ');self.notifier.deliver_completions()
  for kind in ('plain','html'):self.assertNotIn('관리자 의견',self.message().get_body(preferencelist=(kind,)).get_content())
  self.assertEqual(self.store.list(True)['items'][0]['admin_note'],'')
 def test_multiline_note_is_saved_and_escaped_in_html(self):
  item=self.submit();note='첫 줄: 반영했습니다.\n둘째 줄: <script>가상 문구</script>'
  self.complete(item['id'],note);self.notifier.deliver_completions()
  self.assertEqual(self.store.list(True)['items'][0]['admin_note'],note)
  self.assertEqual(self.store.own('fixture-browser-owner')['items'][0]['admin_note'],note)
  self.assertEqual(self.store.own('different-browser-owner')['total'],0)
  self.assertIn(note,self.message().get_body(preferencelist=('plain',)).get_content())
  html=self.message().get_body(preferencelist=('html',)).get_content();self.assertIn('white-space:pre-wrap',html);self.assertIn('&lt;script&gt;',html);self.assertNotIn('<script>',html)
  self.assertEqual(self.smtp.send_message.call_args.kwargs['to_addrs'],['writer@example.test'])
 def test_invalid_note_does_not_complete_or_queue_mail(self):
  item=self.submit()
  for note in (None,[],1,'x'*2001,'bad\x00note'):
   with self.assertRaises(FeedbackError):self.complete(item['id'],note)
  row=self.store.list(True)['items'][0];self.assertIsNone(row['completed_at']);self.assertEqual(row['admin_note'],'')
  self.notifier.deliver_completions();self.smtp.send_message.assert_not_called()
 def test_pending_and_sent_note_cannot_be_overwritten_by_duplicate_requests(self):
  item=self.submit();self.complete(item['id'],'첫 의견');self.complete(item['id'],'뒤늦은 다른 의견')
  self.notifier.deliver_completions();self.assertIn('첫 의견',self.message().get_body(preferencelist=('plain',)).get_content())
  self.assertNotIn('뒤늦은 다른 의견',self.message().get_body(preferencelist=('plain',)).get_content())
  self.complete(item['id'],'발송 후 다른 의견');self.notifier.deliver_completions();self.smtp.send_message.assert_called_once()
  self.assertEqual(self.store.list(True)['items'][0]['admin_note'],'첫 의견')
 def test_explicit_retry_after_known_failure_can_change_the_note(self):
  item=self.submit();self.complete(item['id'],'기존 의견');self.smtp.send_message.side_effect=smtplib.SMTPRecipientsRefused({'x':(550,b'fixture')})
  self.notifier.deliver_completions();self.smtp.send_message.side_effect=None
  self.complete(item['id'],'재시도 의견');self.notifier.deliver_completions()
  self.assertIn('재시도 의견',self.message().get_body(preferencelist=('plain',)).get_content());self.assertEqual(self.store.list(True)['items'][0]['admin_note'],'재시도 의견')
 def test_old_feedback_without_email_keeps_note_without_sending(self):
  item=self.submit()
  with closing(self.store.connect()) as db,db:db.execute("UPDATE feedback SET email='' WHERE id=?",(item['id'],))
  result=self.complete(item['id'],'기존 의견도 반영');self.assertFalse(result['mail_available'])
  self.notifier.deliver_completions();self.smtp.send_message.assert_not_called();self.assertEqual(self.store.list(True)['items'][0]['admin_note'],'기존 의견도 반영')
 def test_existing_completion_queue_migrates_without_losing_rows(self):
  with closing(sqlite3.connect(self.store.path)) as db,db:
   db.execute("CREATE TABLE feedback_completion_mail(feedback_id INTEGER PRIMARY KEY,status TEXT NOT NULL,message_id TEXT NOT NULL DEFAULT '',recipient TEXT NOT NULL DEFAULT '',updated_at TEXT NOT NULL,error TEXT NOT NULL DEFAULT '')")
   db.execute("INSERT INTO feedback_completion_mail VALUES(1,'sent','fixture','writer@example.test','2026-12-29','')")
  with closing(self.store.connect()) as db:
   row=db.execute('SELECT status,admin_note FROM feedback_completion_mail WHERE feedback_id=1').fetchone();self.assertEqual(tuple(row),('sent',''))

if __name__=='__main__':unittest.main()
