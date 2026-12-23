import http.cookiejar
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request,build_opener,HTTPCookieProcessor,ProxyHandler

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
from quality_api import QualityService
from fixtures import conversations,criteria,aicc_csv
from test_quality import FakeCollector

class QualityHttpTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name);criteria(self.root/'db');self.source=conversations(self.root/'source.xlsx')
        root=Path(__file__).resolve().parents[3];spec=importlib.util.spec_from_file_location('quality_http_test_server',root/'server.py');self.module=importlib.util.module_from_spec(spec);spec.loader.exec_module(self.module)
        self.service=QualityService(self.root/'db',FakeCollector());self.module.QUALITY_SERVICE=self.service;self.module.ALLOWED_HOSTS={'localhost'}
        self.secret=patch('quality_api.shared_connection',return_value=({'provider':'azure','deployment':'test'},'test-secret-do-not-return'));self.secret.start()
        self.server=self.module.ThreadingHTTPServer(('127.0.0.1',0),self.module.Handler);threading.Thread(target=self.server.serve_forever,daemon=True).start();self.base='http://localhost:'+str(self.server.server_port);self.client=build_opener(ProxyHandler({}),HTTPCookieProcessor(http.cookiejar.CookieJar()));self.csrf=self.get('/api/session')['csrf']
    def tearDown(self):self.server.shutdown();self.server.server_close();self.service.close();self.secret.stop();self.temp.cleanup()
    def get(self,path):
        with self.client.open(self.base+path) as r:return json.load(r)
    def post(self,path,body,csrf=True,content_type='application/json'):
        headers={'Origin':self.base,'Content-Type':content_type}
        if csrf:headers['X-CSRF-Token']=self.csrf
        request=Request(self.base+path,data=body if isinstance(body,bytes) else json.dumps(body).encode(),headers=headers)
        with self.client.open(request) as r:return json.load(r)
    def test_routes_registry_status_and_no_secret(self):
        self.assertIn('quality-monitor',{s['id'] for s in self.get('/api/services')})
        state=self.get('/quality-monitor/api/status');self.assertTrue(state['key_saved']);self.assertNotIn('test-secret',json.dumps(state))
        for route in ('dashboard','manual','runs','settings'):
            with self.client.open(self.base+'/quality-monitor/'+route) as response:self.assertEqual(response.status,200);self.assertIn('text/html',response.headers['Content-Type'])
    def test_csrf_import_download_and_remote_write_restriction(self):
        with self.assertRaises(HTTPError) as error:self.post('/quality-monitor/api/settings',{'schedule_enabled':False},csrf=False)
        self.assertEqual(error.exception.code,403)
        run=self.post('/quality-monitor/api/import?day=2026-12-17&version=v5',self.source.read_bytes(),content_type='application/octet-stream')
        with self.client.open(self.base+'/quality-monitor/api/download?kind=input&id='+run['id']) as response:self.assertEqual(response.read(),self.source.read_bytes());self.assertIn('attachment',response.headers['Content-Disposition'])
        with patch.object(self.module.Handler,'local_client',return_value=False):
            with self.assertRaises(HTTPError) as error:self.post('/quality-monitor/api/start',{'day':'2026-12-17','version':'v5'})
            self.assertEqual(error.exception.code,403)
        self.assertEqual(self.get('/quality-monitor/api/runs')['runs'][0]['total'],2)
    def test_ten_call_request_and_annotated_download(self):
        from quality.reviewer import Review,validate_result
        from fixtures import result
        from types import SimpleNamespace
        import time
        def factory(config,key,c,prompt,log):
            def review(call,cancel):
                value=result(call,False);value['evidence'][0]['reference_id']=next(r['id'] for r in c.core if '봇 처리' in r['fields'])
                return validate_result(Review(**value),call,c,set(c.references))
            return SimpleNamespace(review=review)
        self.service.reviewer_factory=factory
        imported=self.post('/quality-monitor/api/import?day=2026-12-17&version=v5',self.source.read_bytes(),content_type='application/octet-stream')
        started=self.post('/quality-monitor/api/start',{'day':'2026-12-17','version':'v5','mode':'review','source_run':imported['id'],'review_limit':10})
        self.assertEqual(started['review_limit'],10)
        deadline=time.monotonic()+10
        while self.service.active and time.monotonic()<deadline:time.sleep(.02)
        run=self.service.repo.run(started['id']);self.assertEqual(run['status'],'test_complete')
        with self.client.open(self.base+'/quality-monitor/api/download?kind=output&id='+run['id']) as response:self.assertEqual(response.read(2),b'PK')

    def test_browser_profile_not_downloadable(self):
        (self.service.repo.root/'browser-profile').mkdir();(self.service.repo.root/'browser-profile/cookies').write_text('private')
        with self.assertRaises(HTTPError):self.client.open(self.base+'/quality-monitor/api/download?kind=criterion&file=browser-profile%2Fcookies')
        with self.assertRaises(HTTPError):self.client.open(self.base+'/Service/VoiceBotDailyMonitoring/db/browser-profile/cookies')

    def test_aicc_upload_join_and_download_is_protected(self):
        run=self.post('/quality-monitor/api/import?day=2026-12-17&version=v5',self.source.read_bytes(),content_type='application/octet-stream')
        raw=aicc_csv(self.root/'aicc.csv').read_bytes()
        with self.assertRaises(HTTPError) as error:self.post('/quality-monitor/api/import-aicc?id='+run['id'],raw,csrf=False,content_type='application/octet-stream')
        self.assertEqual(error.exception.code,403)
        joined=self.post('/quality-monitor/api/import-aicc?id='+run['id'],raw,content_type='application/octet-stream');self.assertEqual(joined['status'],'joined');self.assertEqual(joined['join_stats']['matched_utterances'],4)
        with self.client.open(self.base+'/quality-monitor/api/download?kind=joined&id='+joined['id']) as response:self.assertEqual(response.read(2),b'PK')

if __name__=='__main__':unittest.main()
