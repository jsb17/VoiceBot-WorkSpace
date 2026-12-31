import sys,threading,unittest
from pathlib import Path
from unittest.mock import MagicMock,patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
from quality.admin_download import wait_export_button,receive_call_download,ExportStateError,complete_export_reason

class Clock:
 def __init__(self):self.value=0
 def now(self):return self.value
 def wait(self,ms):self.value+=ms/1000

class AdminExportTests(unittest.TestCase):
 def setUp(self):
  self.clock=Clock();self.patcher=patch('quality.admin_download.time.monotonic',self.clock.now);self.patcher.start();self.addCleanup(self.patcher.stop)
  self.page=MagicMock();self.page.url='https://hitele-admin.allganize.ai/conversations';self.page.is_closed.return_value=False;self.page.wait_for_timeout.side_effect=self.clock.wait
  self.dialogs=MagicMock();self.dialogs.all.return_value=[];self.buttons=MagicMock()
  self.page.get_by_role.side_effect=lambda role,**kw:self.dialogs if role=='dialog' else self.buttons
  self.button=MagicMock();self.button.is_visible.return_value=True;self.button.is_enabled.return_value=True;self.button.get_attribute.return_value=None;self.buttons.all.return_value=[self.button]
  self.context=MagicMock();self.context.pages=[self.page];self.listeners={};self.context.on.side_effect=lambda event,callback:self.listeners.update({event:callback})
 def test_live_dialog_button_is_preferred_and_hidden_duplicate_is_excluded(self):
  dialog=MagicMock();dialog.is_visible.return_value=True;hidden=MagicMock();hidden.is_visible.return_value=False
  dialog.get_by_role.return_value.all.return_value=[hidden,self.button];self.dialogs.all.return_value=[dialog]
  self.assertIs(wait_export_button(self.page,'내려받기'),self.button)
  self.button.click.assert_called_once_with(trial=True,timeout=1000);hidden.click.assert_not_called()
 def test_disabled_button_waits_until_enabled(self):
  self.button.is_enabled.side_effect=[False,False,True]
  self.assertIs(wait_export_button(self.page,'내려받기'),self.button)
  self.assertEqual(self.clock.value,.5);self.button.click.assert_called_once_with(trial=True,timeout=1000)
 def test_only_explicit_export_reason_is_filled_and_existing_value_is_preserved(self):
  dialog=MagicMock();field=dialog.get_by_label.return_value
  field.count.return_value=1;field.is_visible.return_value=True;field.is_enabled.return_value=True;field.get_attribute.return_value='text';field.input_value.return_value=''
  self.assertTrue(complete_export_reason(dialog,MagicMock()));self.assertIn('데이터 분석',field.fill.call_args.args[0])
  field.reset_mock();field.input_value.return_value='이미 입력한 목적'
  self.assertFalse(complete_export_reason(dialog,MagicMock()));field.fill.assert_not_called()
 def test_unlabelled_or_password_field_is_never_filled(self):
  dialog=MagicMock();dialog.get_by_label.return_value.count.return_value=0;dialog.get_by_placeholder.return_value.count.return_value=0
  self.assertFalse(complete_export_reason(dialog,MagicMock()));dialog.get_by_role.assert_not_called()
  field=dialog.get_by_label.return_value;field.count.return_value=1;field.get_attribute.return_value='password'
  self.assertFalse(complete_export_reason(dialog,MagicMock()));field.fill.assert_not_called()
 def test_overlay_readiness_retries_without_force_or_real_click(self):
  self.button.click.side_effect=[TimeoutError(),None]
  self.assertIs(wait_export_button(self.page,'내려받기'),self.button)
  self.assertTrue(all(c.kwargs=={'trial':True,'timeout':1000} for c in self.button.click.call_args_list))
 def test_disabled_missing_and_ambiguous_controls_have_distinct_errors(self):
  self.button.is_enabled.return_value=False
  with self.assertRaisesRegex(ExportStateError,'비활성화'):wait_export_button(self.page,'내려받기',timeout=.5)
  self.button.click.assert_not_called();self.buttons.all.return_value=[]
  with self.assertRaisesRegex(ExportStateError,'표시되지'):wait_export_button(self.page,'내려받기',timeout=.5)
  self.buttons.all.return_value=[self.button,self.button]
  with self.assertRaisesRegex(ExportStateError,'여러 개'):wait_export_button(self.page,'내려받기')
 def test_cancel_and_login_expiry_do_not_click(self):
  cancel=threading.Event();cancel.set()
  with self.assertRaises(InterruptedError):wait_export_button(self.page,'내려받기',cancel=cancel)
  self.page.url='https://hitele-admin.allganize.ai/sign-in'
  class LoginExpired(ValueError):pass
  with self.assertRaises(LoginExpired):wait_export_button(self.page,'내려받기',login_error=LoginExpired)
  self.button.click.assert_not_called()
 def emit_download(self,download):
  handler=next(c.args[1] for c in self.page.on.call_args_list if c.args[0]=='download');handler(download)
 def test_one_export_request_receives_file_without_navigation_wait(self):
  download=object();self.button.click.side_effect=lambda **kw:self.emit_download(download)
  self.assertIs(receive_call_download(self.context,self.page,self.button),download)
  self.button.click.assert_called_once_with(timeout=5000,no_wait_after=True)
  self.assertEqual(self.context.remove_listener.call_count,2);self.assertEqual(self.page.remove_listener.call_count,2)
 def test_download_from_new_popup_tab_is_received(self):
  popup=MagicMock();download=object()
  def click(**kw):
   self.listeners['page'](popup)
   handler=next(c.args[1] for c in popup.on.call_args_list if c.args[0]=='download');handler(download)
  self.button.click.side_effect=click
  self.assertIs(receive_call_download(self.context,self.page,self.button),download)
  self.assertEqual(popup.remove_listener.call_count,2)
 def test_click_timeout_and_file_timeout_are_distinct_and_never_resubmit(self):
  self.button.click.side_effect=TimeoutError()
  with self.assertRaisesRegex(ExportStateError,'클릭이 차단'):receive_call_download(self.context,self.page,self.button)
  self.button.reset_mock();self.button.click.side_effect=None
  with self.assertRaisesRegex(ExportStateError,'요청은 실행됐지만'):receive_call_download(self.context,self.page,self.button,timeout=.5)
  self.button.click.assert_called_once()
 def test_unknown_confirmation_is_not_accepted(self):
  dialog=MagicMock();dialog.type='confirm'
  def click(**kw):
   handler=next(c.args[1] for c in self.page.on.call_args_list if c.args[0]=='dialog');handler(dialog)
  self.button.click.side_effect=click
  with self.assertRaisesRegex(ExportStateError,'추가 확인창'):receive_call_download(self.context,self.page,self.button)
  dialog.dismiss.assert_called_once();dialog.accept.assert_not_called()

if __name__=='__main__':unittest.main()
