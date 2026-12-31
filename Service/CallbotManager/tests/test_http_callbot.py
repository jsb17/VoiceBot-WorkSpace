import sys,importlib.util,tempfile,threading,json,http.cookiejar,unittest
from pathlib import Path
from urllib.request import build_opener,ProxyHandler,HTTPCookieProcessor,Request
from urllib.error import HTTPError
from test_callbot import Fake,CFG,CREDS,CallbotService

class HttpTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name);repo=Path(__file__).resolve().parents[3]
  spec=importlib.util.spec_from_file_location('callbot_http_fixture',repo/'server.py');self.module=importlib.util.module_from_spec(spec);spec.loader.exec_module(self.module)
  self.fake=Fake();self.service=CallbotService(self.root,self.fake);self.service.post('settings',{'servers':CFG},True,'fixture');self.module.CALLBOT_SERVICE=self.service
  self.module.ALLOWED_HOSTS={'localhost','127.0.0.1'}
  class Handler(self.module.Handler):
   def local_client(self):return self.headers.get('X-Fixture-Role')=='admin'
   def log_message(self,*args):pass
  self.http=self.module.ThreadingHTTPServer(('127.0.0.1',0),Handler);threading.Thread(target=self.http.serve_forever,daemon=True).start();self.base='http://localhost:'+str(self.http.server_port)
  self.client=build_opener(ProxyHandler({}),HTTPCookieProcessor(http.cookiejar.CookieJar()));self.csrf=self.get('/api/session')['csrf']
 def tearDown(self):self.http.shutdown();self.http.server_close();self.temp.cleanup()
 def get(self,path,admin=False):
  with self.client.open(Request(self.base+path,headers={'X-Fixture-Role':'admin' if admin else 'staff'})) as r:return json.load(r)
 def post(self,action,body,admin=True,csrf=True):
  headers={'Origin':self.base,'Content-Type':'application/json','X-Fixture-Role':'admin' if admin else 'staff'}
  if csrf:headers['X-CSRF-Token']=self.csrf
  with self.client.open(Request(self.base+'/callbot-manager/api/'+action,data=json.dumps(body).encode(),headers=headers)) as r:return json.load(r)
 def test_employee_cannot_send_ssh_requests_or_read_connection_settings(self):
  self.assertNotIn('host',self.get('/callbot-manager/api/status')['servers'][0])
  self.assertEqual(self.get('/callbot-manager/api/status',True)['servers'][0]['host'],CFG[0]['host'])
  for action in ('check','preview','apply','settings','host-key','trust-key'):
   with self.assertRaises(HTTPError) as e:self.post(action,{},admin=False)
   self.assertEqual(e.exception.code,403)
  with self.assertRaises(HTTPError) as e:self.post('preview',{'credentials':CREDS,'value':0},csrf=False)
  self.assertEqual(e.exception.code,403);self.assertFalse(self.fake.installs)
 def test_preview_apply_and_private_db_route(self):
  p=self.post('preview',{'credentials':CREDS,'value':0});self.assertFalse(self.fake.installs)
  self.post('apply',{'credentials':CREDS,'plan':p['plan']});self.assertEqual(self.fake.installs,[0,1])
  with self.assertRaises(HTTPError):self.get('/Service/CallbotManager/db/callbot.sqlite3',True)
if __name__=='__main__':unittest.main()
