import importlib.util
import json
from pathlib import Path
import sys,tempfile,unittest
from unittest.mock import MagicMock,patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
from quality import login_credentials as credentials,saved_login
from quality.store import Repository
from quality_api import QualityService,QualityError
from test_quality import FakeCollector


class SavedLoginTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.repo=Repository(Path(self.temp.name)/'db');self.saved={}
        self.load=patch('quality.login_credentials.protected_load',side_effect=lambda path:json.loads(json.dumps(self.saved)))
        def save(path,value):self.saved.clear();self.saved.update(json.loads(json.dumps(value)))
        self.save=patch('quality.login_credentials.protected_save',side_effect=save)
        self.load.start();self.save.start()
    def tearDown(self):self.load.stop();self.save.stop();self.temp.cleanup()
    def configure(self,site='admin',**extra):
        return credentials.save(self.repo,{'site':site,'enabled':True,'username':'fixture-user','password':'fixture-password','tenant':'hitele',**extra})
    def test_status_never_returns_password_and_blank_keeps_same_account(self):
        value=self.configure();self.assertNotIn('fixture-password',json.dumps(value));self.assertTrue(value['admin']['password_saved'])
        credentials.save(self.repo,{'site':'admin','enabled':True,'username':'fixture-user','password':''})
        self.assertEqual(credentials.for_login(self.repo,'admin')['password'],'fixture-password')
        with self.assertRaises(ValueError):credentials.save(self.repo,{'site':'admin','enabled':True,'username':'another','password':''})
    def test_off_delete_and_sites_are_isolated(self):
        self.configure();self.configure('aicc');credentials.save(self.repo,{'site':'admin','enabled':False,'username':'fixture-user','password':''})
        self.assertIsNone(credentials.for_login(self.repo,'admin'));self.assertIsNotNone(credentials.for_login(self.repo,'aicc'))
        credentials.delete(self.repo,'admin');self.assertFalse(credentials.status(self.repo)['admin']['password_saved']);self.assertTrue(credentials.status(self.repo)['aicc']['password_saved'])
    def test_bad_inputs_rejected(self):
        for body in ({'site':'foreign'},{'site':'admin','enabled':'on'},{'site':'admin','enabled':True,'username':'x'}, {'site':'aicc','enabled':False,'tenant':'../escape'}):
            with self.assertRaises(ValueError):credentials.save(self.repo,body)
    def test_only_one_submission_per_two_minutes(self):
        with patch('quality.login_credentials.time.monotonic',side_effect=[1000,1001,1121]):
            self.assertTrue(credentials.claim_attempt(self.repo,'admin'));self.assertFalse(credentials.claim_attempt(self.repo,'admin'));self.assertTrue(credentials.claim_attempt(self.repo,'admin'))
    def test_admin_enters_only_the_exact_site_form(self):
        self.configure();page=MagicMock();page.url='https://hitele-admin.allganize.ai/sign-in'
        self.assertTrue(saved_login.submit(self.repo,page,'admin'))
        page.locator.assert_any_call('#admin-id');page.locator.assert_any_call('#admin-password')
        page.get_by_role.assert_called_once_with('button',name='로그인',exact=True)
    def test_foreign_origin_and_http_never_receive_credentials(self):
        self.configure();self.configure('aicc')
        for site,url in (('admin','https://hitele-admin.allganize.ai.attacker.invalid/sign-in'),('admin','http://hitele-admin.allganize.ai/sign-in'),('aicc','https://other.lguplus.com/login')):
            page=MagicMock();page.url=url;self.assertFalse(saved_login.submit(self.repo,page,site));page.locator.assert_not_called();page.get_by_role.assert_not_called()
    def test_aicc_submits_to_observed_uid_form(self):
        self.configure('aicc');page=MagicMock();page.url='https://account.lguplus.com/login/email'
        self.assertTrue(saved_login.submit(self.repo,page,'aicc'))
        page.locator.assert_any_call('input[name="id"]');page.locator.assert_any_call('input[name="password"]')
    def test_aicc_tenant_selection_then_uid(self):
        self.configure('aicc');page=MagicMock();page.url='https://aicccloud.lguplus.co.kr/portal/login/tenants'
        def goto_uid(*a,**kw):page.url='https://account.lguplus.com/login/email'
        page.wait_for_url.side_effect=goto_uid
        self.assertTrue(saved_login.submit(self.repo,page,'aicc'))
        page.get_by_placeholder.assert_called_once_with('소속 코드를 입력하세요',exact=True)
        page.get_by_placeholder.return_value.fill.assert_called_once_with('hitele')
    def test_api_server_only_and_secrets_not_echoed(self):
        service=QualityService(self.repo.root,FakeCollector())
        try:
            with self.assertRaises(QualityError):service.get('credentials',{},False)
            with self.assertRaises(QualityError):service.post('credentials',{},False)
            result=service.post('credentials',{'site':'admin','enabled':True,'username':'fixture-user','password':'fixture-password'},True)
            self.assertNotIn('fixture-password',json.dumps(result));self.assertNotIn('fixture-password',json.dumps(service.get('credentials',{},True)))
            service.active={'id':'running'}
            with self.assertRaises(QualityError):service.post('credentials/delete',{'site':'admin'},True)
        finally:service.close()
    def test_http_handler_requires_both_loopback_host_and_source(self):
        root=Path(__file__).resolve().parents[3];spec=importlib.util.spec_from_file_location('credential_server_test',root/'server.py');server=importlib.util.module_from_spec(spec);spec.loader.exec_module(server)
        handler=server.Handler.__new__(server.Handler)
        for source,host,expected in (('127.0.0.1','localhost:8080',True),('127.0.0.1','127.0.0.1:8080',True),('127.0.0.1','10.166.102.176:8080',False),('10.166.102.176','localhost:8080',False),('10.166.102.200','localhost:8080',False)):
            handler.client_address=(source,123);handler.headers={'Host':host};self.assertEqual(handler.credentials_local(),expected)


if __name__=='__main__':unittest.main()
