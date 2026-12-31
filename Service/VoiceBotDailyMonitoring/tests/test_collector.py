from datetime import timedelta
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import MagicMock,patch
import shutil

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
from quality.collector import BrowserCollector,LoginRequired,selected_version
from quality.store import Repository,now
from fixtures import conversations,aicc_csv

class CollectorTests(unittest.TestCase):
    def test_reference_downloads_use_exact_codes_pages_and_named_buttons(self):
        from quality.criteria_refresh import DOWNLOADS
        with tempfile.TemporaryDirectory() as folder:
            repo=Repository(Path(folder)/'db');source=conversations(Path(folder)/'source.xlsx');collector=BrowserCollector.__new__(BrowserCollector);collector.repo=repo;collector.lock=threading.Lock();collector.stop=threading.Event();collector.state={}
            page=MagicMock();page.url='https://hitele-admin.allganize.ai/agents';context=MagicMock();context.pages=[page];manager=MagicMock();runtime=manager.start.return_value;runtime.chromium.launch_persistent_context.return_value=context
            download=page.expect_download.return_value.__enter__.return_value.value;download.suggested_filename='reference.xlsx';download.failure.return_value=None;download.save_as.side_effect=lambda path:shutil.copyfile(source,path)
            with patch('quality.auto_session.ensure'),patch('quality.collector.capture_admin_auth'),patch('quality.collector.restore_admin_auth'),patch('playwright.sync_api.sync_playwright',return_value=manager),patch('quality.collector.selected_version',return_value='v9'):
                for kind,(route,label) in DOWNLOADS.items():
                    page.reset_mock();target=Path(folder)/(kind+'.xlsx');collector.perform('criteria_download',{'criterion':kind,'path':str(target)})
                    self.assertEqual(page.goto.call_args.args[0],'https://hitele-admin.allganize.ai'+route);page.get_by_role.assert_called_once_with('button',name=label,exact=True);self.assertEqual(target.read_bytes(),source.read_bytes())
                collector.aicc_session.close()
    def test_aicc_download_uses_aria_label_and_separate_profile(self):
        with tempfile.TemporaryDirectory() as folder:
            repo=Repository(Path(folder)/'db');source=aicc_csv(Path(folder)/'source.csv');collector=BrowserCollector.__new__(BrowserCollector);collector.repo=repo;collector.stop=threading.Event()
            manager=MagicMock();runtime=manager.start.return_value;context=runtime.chromium.launch_persistent_context.return_value;page=MagicMock();page.url='https://aicccloud.lguplus.co.kr/portal/callagent/monitoring/all-conversations';context.pages=[page];page.is_closed.return_value=False;context.storage_state.return_value={'cookies':[],'origins':[]};page.evaluate.return_value={};page.get_by_role.return_value.is_enabled.return_value=True;page.get_by_role.return_value.count.return_value=1
            download=page.expect_download.return_value.__enter__.return_value.value;download.suggested_filename='대화록.csv';download.failure.return_value=None;download.save_as.side_effect=lambda p:shutil.copyfile(source,p)
            target=repo.root/'input/aicc.csv'
            with patch('quality.auto_session.ensure'),patch('quality.collector.capture_admin_auth'),patch('quality.collector.restore_admin_auth'),patch('playwright.sync_api.sync_playwright',return_value=manager),patch('quality.aicc_session.protected_save'),patch('quality.aicc_session.protected_load',return_value=None),patch('quality.aicc_pages.collect',side_effect=lambda context,page,path,*args:((download.save_as(path),{'pages':1,'conversations':2,'rows':4})[1])):collector.perform_aicc('aicc_download',{'day':(now().date()-timedelta(days=1)).isoformat(),'path':str(target)})
            self.assertEqual(page.goto.call_args.args[0],'https://aicccloud.lguplus.co.kr/portal/callagent/monitoring/all-conversations?preset=custom&startDate='+ (now().date()-timedelta(days=1)).isoformat()+'&endDate='+now().date().isoformat())
            page.get_by_role.assert_called_once_with('button',name='대화록 다운로드',exact=True);self.assertEqual(target.read_bytes(),source.read_bytes());self.assertEqual(runtime.chromium.launch_persistent_context.call_args.args[0],str(repo.root/'chrome-aicc-profile'));context.close.assert_not_called();collector.aicc_session.close();context.close.assert_called_once()
    def test_aicc_yesterday_rejects_historical_mismatch(self):
        BrowserCollector.validate_aicc_day((now().date()-timedelta(days=1)).isoformat())
        BrowserCollector.validate_aicc_day('2000-01-01')
        with self.assertRaises(ValueError):BrowserCollector.validate_aicc_day('invalid-date')

    def test_selected_radio_name_is_read_without_changing_selection(self):
        page=MagicMock();radio=MagicMock();radio.is_visible.return_value=True;radio.inner_text.return_value='v5';page.locator.return_value.all.return_value=[radio]
        self.assertEqual(selected_version(page),'v5');page.locator.assert_called_once_with('[role="radio"][aria-checked="true"]');radio.click.assert_not_called()
        page.locator.return_value.all.return_value=[radio,radio]
        with self.assertRaises(ValueError):selected_version(page)
    def test_download_sequence_uses_dedicated_profile_and_preserves_file(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);repo=Repository(root/'db');source=conversations(root/'source.xlsx')
            collector=BrowserCollector.__new__(BrowserCollector);collector.repo=repo;collector.lock=threading.Lock();collector.stop=threading.Event();collector.state={}
            page=MagicMock();page.url='https://hitele-admin.allganize.ai/agents';context=MagicMock();context.pages=[page];manager=MagicMock();runtime=manager.start.return_value;runtime.chromium.launch_persistent_context.return_value=context
            download=page.expect_download.return_value.__enter__.return_value.value;download.suggested_filename='export.xlsx';download.failure.return_value=None;download.save_as.side_effect=lambda path:shutil.copyfile(source,path)
            target=root/'db/input/result.xlsx'
            with patch('quality.auto_session.ensure'),patch('quality.collector.capture_admin_auth'),patch('quality.collector.restore_admin_auth'),patch('playwright.sync_api.sync_playwright',return_value=manager),patch('quality.collector.selected_version',return_value='v5'),patch('quality.collector.wait_export_button') as ready,patch('quality.collector.receive_call_download',return_value=download) as receive:
                collector.perform('download',{'day':'2026-12-17','version':'v5','path':str(target)})
            self.assertEqual(target.read_bytes(),source.read_bytes());self.assertEqual(page.goto.call_args_list[1].args[0],'https://hitele-admin.allganize.ai/conversations?from=2026-12-17&to=2026-12-17&version=v5')
            self.assertEqual([c.args[1] for c in ready.call_args_list],['엑셀','내려받기'])
            self.assertEqual(receive.call_args.args[:2],(context,page))
            ready.return_value.click.assert_called_once_with(timeout=5000,no_wait_after=True)
            launch=runtime.chromium.launch_persistent_context.call_args;self.assertEqual(launch.args[0],str(repo.root/'chrome-admin-profile'));self.assertTrue(launch.kwargs['headless']);self.assertNotIn('ignore_https_errors',launch.kwargs);context.close.assert_called_once()
    def test_login_redirect_never_clicks_export(self):
        with tempfile.TemporaryDirectory() as folder:
            collector=BrowserCollector.__new__(BrowserCollector);collector.repo=Repository(folder);collector.lock=threading.Lock();collector.stop=threading.Event();collector.state={}
            page=MagicMock();page.url='https://hitele-admin.allganize.ai/sign-in';context=MagicMock();context.pages=[page];manager=MagicMock();manager.start.return_value.chromium.launch_persistent_context.return_value=context
            with patch('quality.auto_session.ensure'),patch('quality.collector.capture_admin_auth'),patch('quality.collector.restore_admin_auth'),patch('playwright.sync_api.sync_playwright',return_value=manager),self.assertRaises(LoginRequired):collector.perform('download',{})
            page.get_by_role.assert_not_called();context.close.assert_called_once()

if __name__=='__main__':unittest.main()
