from pathlib import Path
import importlib.util
import json
import sys,tempfile,threading,unittest
from http.cookiejar import CookieJar
from urllib.request import build_opener,ProxyHandler,HTTPCookieProcessor,Request
from urllib.error import HTTPError

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from workspace_feedback import FeedbackStore,FeedbackError

SERVICES=[{'id':'quality-monitor','name':'대화 품질 분석'}]
def body(ident='feedback-fixture-00000001',**extra):return {'request_id':ident,'name':'테스트 직원','service_id':'workspace','message':'테스트 의견입니다.',**extra}


class FeedbackTests(unittest.TestCase):
    def setUp(self):self.temp=tempfile.TemporaryDirectory();self.store=FeedbackStore(Path(self.temp.name)/'feedback.sqlite3')
    def tearDown(self):self.temp.cleanup()
    def test_employee_can_submit_but_not_read_and_admin_can_only_read(self):
        value=self.store.submit(body(),False,SERVICES);self.assertTrue(value['ok'])
        with self.assertRaises(FeedbackError):self.store.list(False)
        with self.assertRaises(FeedbackError):self.store.submit(body('feedback-fixture-00000002'),True,SERVICES)
        rows=self.store.list(True);self.assertEqual(rows['total'],1);self.assertEqual(rows['items'][0]['message'],'테스트 의견입니다.')
    def test_retried_submission_is_not_duplicated(self):
        self.assertEqual(self.store.submit(body(),False,SERVICES)['id'],self.store.submit(body(),False,SERVICES)['id']);self.assertEqual(self.store.list(True)['total'],1)
    def test_validation_and_filters(self):
        for patch in ({'message':'  '},{'message':'a'*4001},{'name':'a'*81},{'service_id':'unknown'},{'request_id':'short'}):
            with self.assertRaises(FeedbackError):self.store.submit(body(**patch),False,SERVICES)
        self.store.submit(body(service_id='quality-monitor'),False,SERVICES)
        self.assertEqual(self.store.list(True,service_id='quality-monitor')['total'],1)
        self.assertEqual(self.store.list(True,service_id="' OR 1=1 --")['total'],0)
        with self.assertRaises(FeedbackError):self.store.list(True,limit=1000)
    def test_html_is_plain_stored_text_and_order_is_latest_first(self):
        self.store.submit(body(message='<script>fixture()</script>'),False,SERVICES)
        self.store.submit(body('feedback-fixture-00000002',name='',message='두 번째'),False,SERVICES)
        rows=self.store.list(True)['items'];self.assertEqual(rows[0]['message'],'두 번째');self.assertEqual(rows[1]['message'],'<script>fixture()</script>')


class FeedbackHTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec=importlib.util.spec_from_file_location('feedback_http_server',ROOT/'server.py');cls.module=importlib.util.module_from_spec(spec);spec.loader.exec_module(cls.module)
        cls.temp=tempfile.TemporaryDirectory();cls.module.FEEDBACK_STORE=FeedbackStore(Path(cls.temp.name)/'feedback.sqlite3');cls.module.ALLOWED_HOSTS={'127.0.0.1','localhost'}
        class TestHandler(cls.module.Handler):
            # Isolated test harness only. Production derives this from TCP source.
            def local_client(self):return self.headers.get('X-Fixture-Role')=='admin'
            def log_message(self,*args):pass
        cls.http=cls.module.ThreadingHTTPServer(('127.0.0.1',0),TestHandler);cls.thread=threading.Thread(target=cls.http.serve_forever,daemon=True);cls.thread.start();cls.base='http://127.0.0.1:'+str(cls.http.server_port)
        cls.op=build_opener(ProxyHandler({}),HTTPCookieProcessor(CookieJar()))
    @classmethod
    def tearDownClass(cls):cls.http.shutdown();cls.http.server_close();cls.thread.join(2);cls.temp.cleanup()
    def call(self,path,body=None,admin=False,csrf=True,origin=None):
        headers={'X-Fixture-Role':'admin' if admin else 'employee'};data=None
        if body is not None:
            with self.op.open(self.base+'/api/session',timeout=5) as r:session=json.load(r)
            headers.update({'Origin':origin or self.base,'Content-Type':'application/json'})
            if csrf:headers['X-CSRF-Token']=session['csrf']
            data=json.dumps(body).encode()
        req=Request(self.base+path,data=data,headers=headers)
        with self.op.open(req,timeout=5) as r:return r.status,json.load(r)
    def test_roles_csrf_and_private_storage(self):
        self.assertTrue(self.call('/api/feedback/session')[1]['can_submit']);self.assertFalse(self.call('/api/feedback/session')[1]['can_view'])
        self.assertTrue(self.call('/api/feedback/session',admin=True)[1]['can_view'])
        for patch in ({'csrf':False},{'origin':'http://invalid.example'}):
            with self.assertRaises(HTTPError) as error:self.call('/api/feedback',body(),**patch)
            self.assertEqual(error.exception.code,403)
        self.assertEqual(self.call('/api/feedback',body())[0],201)
        with self.assertRaises(HTTPError) as error:self.call('/api/feedback?admin=true')
        self.assertEqual(error.exception.code,403)
        with self.assertRaises(HTTPError) as error:self.call('/api/feedback',body('feedback-fixture-00000002'),admin=True)
        self.assertEqual(error.exception.code,403)
        rows=self.call('/api/feedback',admin=True)[1];self.assertEqual(rows['total'],1)
        with self.assertRaises(HTTPError) as error:self.call('/db/feedback.sqlite3')
        self.assertEqual(error.exception.code,404)


if __name__=='__main__':unittest.main()
