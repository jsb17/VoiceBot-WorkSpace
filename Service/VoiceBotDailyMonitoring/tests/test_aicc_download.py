from pathlib import Path
import sys,unittest
from unittest.mock import MagicMock,patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
from quality.aicc_download import receive_download

class DownloadTests(unittest.TestCase):
    def setUp(self):
        self.context=MagicMock();self.page=MagicMock();self.page.is_closed.return_value=False;self.context.pages=[self.page];self.callbacks={};self.context_callbacks={};self.page.on.side_effect=lambda event,fn:self.callbacks.update({event:fn});self.context.on.side_effect=lambda event,fn:self.context_callbacks.update({event:fn});self.button=MagicMock();self.download=MagicMock()
    def test_immediate_download(self):
        self.button.click.side_effect=lambda **kw:self.callbacks['download'](self.download)
        self.assertIs(receive_download(self.context,self.page,self.button),self.download);self.context.remove_listener.assert_called_once()
    def test_download_from_new_popup_tab(self):
        popup=MagicMock()
        def clicked(**kw):
            callbacks={};popup.on.side_effect=lambda event,fn:callbacks.update({event:fn});self.context_callbacks['page'](popup);callbacks['download'](self.download)
        self.button.click.side_effect=clicked;self.assertIs(receive_download(self.context,self.page,self.button),self.download)
    def test_reason_dialog_fills_ten_characters_and_clicks_download(self):
        dialog=MagicMock();dialog.is_visible.return_value=True;dialog.inner_text.return_value='대화록 다운로드 / 다운로드 사유를 10자 이상 입력하세요.';self.page.get_by_role.return_value.all.return_value=[dialog]
        empty=MagicMock();empty.count.return_value=0;reason=MagicMock();reason.count.return_value=1
        dialog.get_by_label.side_effect=lambda pattern:empty if '비밀번호' in pattern.pattern else reason
        confirm=MagicMock();confirm.count.return_value=1;confirm.is_enabled.return_value=True;dialog.get_by_role.return_value=confirm;confirm.click.side_effect=lambda **kw:self.callbacks['download'](self.download)
        result=receive_download(self.context,self.page,self.button);self.assertIs(result,self.download);self.assertGreaterEqual(len(reason.fill.call_args.args[0].replace(' ','')),10);confirm.click.assert_called_once()
    def test_disappearing_reason_dialog_does_not_discard_file(self):
        dialog=MagicMock();dialog.is_visible.return_value=True;dialog.inner_text.side_effect=TimeoutError('modal unmounted')
        self.page.get_by_role.return_value.all.return_value=[dialog]
        self.page.wait_for_timeout.side_effect=lambda *_:self.callbacks['download'](self.download)
        self.assertIs(receive_download(self.context,self.page,self.button),self.download)

    def test_binding_terms_are_not_accepted_automatically(self):
        dialog=MagicMock();dialog.is_visible.return_value=True;dialog.inner_text.return_value='다운로드 이용약관';self.page.get_by_role.return_value.all.return_value=[dialog]
        with self.assertRaisesRegex(ValueError,'약관'):receive_download(self.context,self.page,self.button)
        dialog.get_by_role.assert_not_called()

if __name__=='__main__':unittest.main()
