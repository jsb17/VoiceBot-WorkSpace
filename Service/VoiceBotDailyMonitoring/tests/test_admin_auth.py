from pathlib import Path
import sys,tempfile,threading,unittest
from unittest.mock import MagicMock,patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
from quality import admin_auth
from quality.collector import BrowserCollector,LoginRequired
from quality.store import Repository


class AdminAuthTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.repo=Repository(Path(self.temp.name)/'db');self.context=MagicMock();self.page=MagicMock();self.page.url=admin_auth.ORIGIN+'/agents'
    def tearDown(self):self.temp.cleanup()
    def test_capture_only_dedicated_site_state(self):
        self.context.storage_state.return_value={'cookies':[{'domain':'.allganize.ai','name':'allowed'},{'domain':'evil.allganize.ai','name':'not-allowed'},{'domain':'other.invalid','name':'unrelated'}], 'origins':[{'origin':admin_auth.ORIGIN,'localStorage':[]},{'origin':'https://other.invalid','localStorage':[]}]};self.page.evaluate.return_value={'session-only':'protected'}
        with patch('quality.admin_auth.protected_save') as save:
            admin_auth.capture(self.repo,self.context,self.page)
        path,value=save.call_args.args;self.assertEqual(path.name,'admin-auth.dpapi');self.assertEqual(len(value['cookies']),1);self.assertEqual(len(value['origins']),1);self.assertEqual(value['session'],{'session-only':'protected'})
    def test_capture_rejects_foreign_login_page(self):
        self.page.url='https://other.invalid'
        with self.assertRaises(ValueError):admin_auth.capture(self.repo,self.context,self.page)
    def test_restore_filters_origins_and_guards_session_script(self):
        state={'origin':admin_auth.ORIGIN,'cookies':[{'domain':'other.invalid','value':'foreign-secret'}],'origins':[{'origin':admin_auth.ORIGIN,'localStorage':[{'name':'key','value':'protected-local'}]},{'origin':'https://other.invalid','localStorage':[{'name':'other','value':'foreign-secret'}]}],'session':{'key':'protected-session'}}
        with patch('quality.admin_auth.protected_load',return_value=state):admin_auth.restore(self.repo,self.context)
        value=self.context.set_storage_state.call_args.args[0];self.assertEqual(value['cookies'],[])
        script=self.context.add_init_script.call_args.args[0];self.assertIn('location.origin!==saved.origin',script);self.assertIn('protected-session',script);self.assertNotIn('foreign-secret',script)
    def test_manual_login_is_opened_only_when_session_expired(self):
        collector=BrowserCollector.__new__(BrowserCollector);original=BrowserCollector.perform
        def execute(kind,args):
            if kind=='version':raise LoginRequired()
            return {'version':'v9'}
        collector.perform=MagicMock(side_effect=execute)
        self.assertEqual(original(collector,'ensure_login',{})['version'],'v9')
        self.assertEqual([c.args[0] for c in collector.perform.call_args_list],['version','login'])
        collector.perform=MagicMock(return_value={'version':'v9'})
        original(collector,'ensure_login',{});collector.perform.assert_called_once_with('version',{})
    def test_other_browser_errors_do_not_open_login(self):
        collector=BrowserCollector.__new__(BrowserCollector);collector.perform=MagicMock(side_effect=ValueError('button changed'))
        with self.assertRaisesRegex(ValueError,'button changed'):BrowserCollector.perform(collector,'ensure_login',{})
        self.assertEqual(collector.perform.call_count,1)
    def test_aicc_session_expiry_opens_login_and_probe_does_not_download(self):
        collector=BrowserCollector.__new__(BrowserCollector)
        collector.perform_aicc=MagicMock(side_effect=[LoginRequired(),{'connected':True}])
        self.assertTrue(BrowserCollector.perform_aicc(collector,'aicc_ensure_login',{})['connected'])
        self.assertEqual([c.args[0] for c in collector.perform_aicc.call_args_list],['aicc_probe','aicc_login'])
