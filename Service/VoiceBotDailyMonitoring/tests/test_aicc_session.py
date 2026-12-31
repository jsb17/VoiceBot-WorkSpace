from datetime import timedelta
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import MagicMock,patch
import shutil
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
from quality.collector import BrowserCollector
from quality.aicc_session import AiccSession
from quality.store import Repository,now
from fixtures import aicc_csv

URL='https://aicccloud.lguplus.co.kr/portal/callagent/monitoring/all-conversations'

class AiccSessionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name);self.repo=Repository(self.root/'db');self.manager=MagicMock();self.runtime=self.manager.start.return_value
        self.context=self.runtime.chromium.launch_persistent_context.return_value;self.page=MagicMock();self.page.is_closed.return_value=False;self.page.url=URL;self.context.pages=[self.page];self.context.storage_state.return_value={'cookies':[],'origins':[]};self.page.evaluate.return_value={};self.page.get_by_role.return_value.is_enabled.return_value=True;self.page.get_by_role.return_value.count.return_value=1
        self.save_patch=patch('quality.aicc_session.protected_save');self.save_patch.start();self.load_patch=patch('quality.aicc_session.protected_load',return_value=None);self.load_patch.start();self.export_patch=patch('quality.aicc_pages.collect',side_effect=lambda context,page,path,*args:((page.expect_download.return_value.__enter__.return_value.value.save_as(path),{'pages':1,'conversations':2,'rows':4})[1]));self.export_patch.start()
    def tearDown(self):self.save_patch.stop();self.load_patch.stop();self.export_patch.stop();self.temp.cleanup()
    def collector(self):
        collector=BrowserCollector.__new__(BrowserCollector);collector.repo=self.repo;collector.stop=threading.Event();collector.lock=threading.Lock();collector.state={};return collector
    def test_login_and_two_downloads_keep_the_same_context_and_tab(self):
        collector=self.collector();source=aicc_csv(self.root/'source.csv');download=self.page.expect_download.return_value.__enter__.return_value.value;download.suggested_filename='history.csv';download.failure.return_value=None
        download.save_as.side_effect=lambda p:shutil.copyfile(source,p)
        with patch('quality.collector.capture_admin_auth'),patch('quality.collector.restore_admin_auth'),patch('playwright.sync_api.sync_playwright',return_value=self.manager):
            self.assertTrue(collector.perform_aicc('aicc_login',{'day':(now().date()-timedelta(days=1)).isoformat()})['kept_open'])
            self.context.close.assert_not_called();self.runtime.stop.assert_not_called()
            for name in ('one','two'):
                result=collector.perform_aicc('aicc_download',{'day':(now().date()-timedelta(days=1)).isoformat(),'path':str(self.root/(name+'.csv'))});self.assertTrue(result['browser_reused'])
                self.assertEqual((self.root/(name+'.csv')).read_bytes(),source.read_bytes())
            self.runtime.chromium.launch_persistent_context.assert_called_once();self.context.close.assert_not_called();self.assertIs(collector.aicc_session.page,self.page)
            collector.aicc_session.close();self.context.close.assert_called_once();self.runtime.stop.assert_called_once()
    def test_sso_completed_in_new_tab_reuses_that_tab(self):
        first=self.page;first.url='https://aicccloud.lguplus.co.kr/portal/login/tenants';authenticated=MagicMock();authenticated.is_closed.return_value=False;authenticated.url=URL;authenticated.evaluate.return_value={};self.context.pages=[first,authenticated]
        collector=self.collector()
        with patch('quality.collector.capture_admin_auth'),patch('quality.collector.restore_admin_auth'),patch('playwright.sync_api.sync_playwright',return_value=self.manager):
            collector.perform_aicc('aicc_login',{});self.assertIs(collector.aicc_session.page,authenticated)
            context,page,reused=collector.aicc_session.open();self.assertIs(page,authenticated);self.assertTrue(reused);self.context.close.assert_not_called();collector.aicc_session.close()
    def test_headless_attempt_reopens_visible_window_for_manual_login(self):
        with patch('quality.collector.capture_admin_auth'),patch('quality.collector.restore_admin_auth'),patch('playwright.sync_api.sync_playwright',return_value=self.manager):
            settings=self.repo.settings();settings['aicc_headless']=True
            from quality.store import atomic_json
            atomic_json(self.repo.root/'settings.json',settings)
            session=AiccSession(self.repo);session.open();self.assertFalse(session.headed);session.open(login=True);self.assertTrue(session.headed)
            self.assertEqual(self.runtime.chromium.launch_persistent_context.call_count,2);self.context.close.assert_called_once();session.close()
    def test_user_closed_tab_reopens_instead_of_reusing_dead_page(self):
        with patch('quality.collector.capture_admin_auth'),patch('quality.collector.restore_admin_auth'),patch('playwright.sync_api.sync_playwright',return_value=self.manager):
            session=AiccSession(self.repo);session.open(login=True);self.page.is_closed.return_value=True
            session.open(login=True);self.assertEqual(self.runtime.chromium.launch_persistent_context.call_count,2);session.close()
    def test_worker_shutdown_closes_browser_on_its_owner_thread(self):
        collector=BrowserCollector(self.repo);session=MagicMock();collector.aicc_session=session;collector.close();self.assertFalse(collector.thread.is_alive());session.close.assert_called_once()

    def test_restore_is_restricted_to_aicc_origin(self):
        state={'origin':'https://aicccloud.lguplus.co.kr','cookies':[{'domain':'aicccloud.lguplus.co.kr','name':'test','value':'test-only','path':'/'},{'domain':'other.invalid','name':'other','value':'not-copied'}],'origins':[{'origin':'https://aicccloud.lguplus.co.kr','localStorage':[{'name':'test-local','value':'test-value'}]},{'origin':'https://other.invalid','localStorage':[{'name':'other','value':'not-copied'}]}],'session':{'test-session':'test-only'}}
        with patch('quality.aicc_session.protected_load',return_value=state),patch('playwright.sync_api.sync_playwright',return_value=self.manager):
            session=AiccSession(self.repo);session.open();cookies=self.context.add_cookies.call_args.args[0];self.context.set_storage_state.assert_not_called();self.assertEqual(len(cookies),1);script=self.context.add_init_script.call_args.args[0];self.assertIn('location.origin!==saved.origin',script);self.assertNotIn('not-copied',script);session.close()

    def test_old_snapshot_never_overwrites_persistent_chrome_sso(self):
        import time
        state={'origin':'https://aicccloud.lguplus.co.kr','captured_at':time.time()-3600,'cookies':[],'origins':[],'session':{'old':'synthetic'}}
        with patch('quality.aicc_session.protected_load',return_value=state),patch('playwright.sync_api.sync_playwright',return_value=self.manager):
            session=AiccSession(self.repo);session.open();self.context.set_storage_state.assert_not_called();self.context.add_init_script.assert_not_called();session.close()

    def test_closed_browser_protocol_error_reopens_and_restores(self):
        with patch('quality.collector.capture_admin_auth'),patch('quality.collector.restore_admin_auth'),patch('playwright.sync_api.sync_playwright',return_value=self.manager):
            session=AiccSession(self.repo);session.open(login=True);self.page.title.side_effect=RuntimeError('target closed')
            _,_,reused=session.open();self.assertFalse(reused);self.assertEqual(self.runtime.chromium.launch_persistent_context.call_count,2);session.close()

    def test_allganize_after_aicc_login_uses_one_runtime(self):
        collector=self.collector();admin_page=MagicMock();admin_page.url='https://hitele-admin.allganize.ai/agents';admin_context=MagicMock();admin_context.pages=[admin_page]
        self.runtime.chromium.launch_persistent_context.side_effect=[self.context,admin_context]
        with patch('quality.collector.capture_admin_auth'),patch('quality.collector.restore_admin_auth'),patch('playwright.sync_api.sync_playwright',return_value=self.manager),patch('quality.collector.selected_version',return_value='v9'):
            collector.perform_aicc('aicc_login',{})
            result=collector.perform('version',{});self.assertEqual(result['version'],'v9')
            self.manager.start.assert_called_once();self.manager.__enter__.assert_not_called();self.context.close.assert_not_called();admin_context.close.assert_called_once();collector.aicc_session.close()

    def test_disabled_download_has_specific_error_without_click(self):
        collector=self.collector();self.page.get_by_role.return_value.is_enabled.return_value=False
        with patch('quality.collector.capture_admin_auth'),patch('quality.collector.restore_admin_auth'),patch('playwright.sync_api.sync_playwright',return_value=self.manager),patch('quality.aicc_pages.collect',side_effect=ValueError('다운로드 비활성화')),self.assertRaisesRegex(ValueError,'비활성화'):
            collector.perform_aicc('aicc_download',{'day':(now().date()-timedelta(days=1)).isoformat(),'path':str(self.root/'result.csv')})
        self.page.get_by_role.return_value.click.assert_not_called();collector.aicc_session.close()

if __name__=='__main__':unittest.main()
