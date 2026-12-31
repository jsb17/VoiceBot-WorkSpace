from pathlib import Path
import sys,tempfile,unittest,json
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
from callbot_api import CallbotService
from callbot_ssh import changed,limit,Remote,SSHStepError
from types import SimpleNamespace
import re

RAW=b'; SAAS_CALLBOT_LIMIT=999\r\n[globals]\r\nSAAS_CALLBOT_LIMIT = 100 ; channels\r\nOTHER=321\r\n'
CFG=[{'name':'서버1','host':'server-one.test','port':22,'user':'operator'},{'name':'서버2','host':'server-two.test','port':22,'user':'operator'}]
CREDS=[{'ssh_password':'synthetic-password-not-real','root_password':''}]*2
class Fake:
 def __init__(self):self.files=[RAW,RAW];self.fail=None;self.rollbacks=[];self.installs=[];self.backups={};self.reloads=[]
 def __call__(self,server,secret,keys):
  test=self;i=next(i for i,s in enumerate(CFG) if s['host']==server['host'])
  class Remote:
   def close(self):pass
   def read(self):return test.files[i]
   def install(self,content,expected,backup):
    test.backups[backup,i]=test.files[i];test.files[i]=content;test.installs.append(i)
   def reload(self):
    test.reloads.append(i)
    if test.fail==i:test.fail=None;raise ValueError('synthetic reload failure')
   def restore(self,backup,old,new):
    if getattr(test,'rollback_fail',False):raise ValueError('synthetic rollback failure')
    test.files[i]=test.backups.get((backup,i),RAW);test.rollbacks.append(i)
  return Remote()
class CallbotTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.fake=Fake();self.s=CallbotService(self.temp.name,self.fake);self.s.post('settings',{'servers':CFG},True,'owner')
 def tearDown(self):self.temp.cleanup()
 def plan(self,value=0):return self.s.post('preview',{'credentials':CREDS,'value':value},True,'owner')
 def apply(self,plan,owner='owner'):return self.s.post('apply',{'credentials':CREDS,'plan':plan['plan']},True,owner)
 def test_byte_preservation_and_one_active_assignment(self):
  after=changed(RAW,0);self.assertEqual(limit(after),0);self.assertEqual(after,RAW.replace(b'= 100',b'= 0'))
  for raw in (b'; SAAS_CALLBOT_LIMIT=1',b'SAAS_CALLBOT_LIMIT=1\nSAAS_CALLBOT_LIMIT=2\n'):
   with self.assertRaises(ValueError):limit(raw)
 def test_preview_does_not_modify_and_apply_updates_both_servers(self):
  p=self.plan();self.assertFalse(self.fake.installs);self.assertEqual([x['before'] for x in p['servers']],[100,100]);self.apply(p)
  self.assertEqual([limit(x) for x in self.fake.files],[0,0]);self.assertEqual(self.fake.installs,[0,1]);self.assertEqual(self.s.status(True)['history'][0]['status'],'complete')
  with self.assertRaises(ValueError):self.apply(p)
 def test_second_server_failure_rolls_back_both_attempted_servers(self):
  p=self.plan(200);self.fake.fail=1
  with self.assertRaisesRegex(ValueError,'복구'):self.apply(p)
  self.assertEqual(self.fake.files,[RAW,RAW]);self.assertEqual(self.fake.rollbacks,[1,0]);self.assertEqual(self.s.status(True)['history'][0]['status'],'rolled_back')
 def test_unconfirmed_rollback_clears_cached_counts(self):
  p=self.plan(200);self.fake.fail=1;self.fake.rollback_fail=True
  with self.assertRaisesRegex(ValueError,'복구 확인'):self.apply(p)
  data=self.s.status(True);self.assertEqual(data['history'][0]['status'],'rollback_failed');self.assertNotIn('value',data['servers'][0])
 def test_changed_remote_file_or_wrong_owner_prevents_writes(self):
  p=self.plan();self.fake.files[1]=RAW+b'; external edit\n'
  with self.assertRaises(ValueError):self.apply(p)
  self.assertFalse(self.fake.installs)
  p=self.plan()
  with self.assertRaises(ValueError):self.apply(p,'other-browser')
  self.assertFalse(self.fake.installs)
 def test_invalid_values_and_remote_users_are_rejected(self):
  for value in (-1,True,1.5,'2',2147483648):
   with self.assertRaises(ValueError):self.plan(value)
  for action in ('check','preview','apply','settings','host-key','trust-key'):
   with self.assertRaises(PermissionError):self.s.post(action,{},False,'outsider')
 def test_passwords_are_not_persisted_or_returned(self):
  self.s.post('check',{'credentials':CREDS},True,'owner');self.plan(200)
  self.assertNotIn('synthetic-password',json.dumps(self.s.status(True)));self.assertNotIn(b'synthetic-password',self.s.path.read_bytes());self.assertNotIn('host',self.s.status(False)['servers'][0])
 def test_restart_marks_unfinished_changes_uncertain(self):
  self.s.record('채널수 변경','running',{})
  restored=CallbotService(self.temp.name,self.fake);self.assertEqual(restored.status(True)['history'][0]['status'],'uncertain')
 def test_auth_failure_identifies_server_and_is_saved_without_secret(self):
  from paramiko import AuthenticationException
  def factory(server,secret,keys):
   if server['host']==CFG[1]['host']:raise AuthenticationException('fixture-private-password')
   return self.fake(server,secret,keys)
  self.s.factory=factory
  with self.assertRaisesRegex(SSHStepError,'서버2.*SSH 인증'):self.s.post('check',{'credentials':CREDS},True,'owner')
  detail=self.s.status(True)['history'][0]['detail'];self.assertEqual(detail['server'],'서버2');self.assertEqual(detail['stage'],'SSH 인증');self.assertEqual(detail['code'],'ssh_auth');self.assertNotIn('fixture-private-password',json.dumps(detail));self.assertFalse(self.fake.installs)
 def test_config_failure_is_not_reported_as_bad_password(self):
  def factory(server,secret,keys):
   remote=self.fake(server,secret,keys)
   if server['host']==CFG[0]['host']:
    def read():raise SSHStepError('설정 항목 확인','활성 설정 항목이 2개입니다.','config_format')
    remote.read=read
   return remote
  self.s.factory=factory
  with self.assertRaisesRegex(SSHStepError,'서버1.*설정 항목'):self.s.post('check',{'credentials':CREDS},True,'owner')
  self.assertEqual(self.s.status(True)['history'][0]['detail']['code'],'config_format');self.assertFalse(self.fake.installs)
class RootProtocolTests(unittest.TestCase):
 def run_prompt(self,prompt):
  class Channel:
   def __init__(self):self.blocks=[prompt];self.sent=[];self.closed=False
   def recv_ready(self):return bool(self.blocks)
   def recv(self,n):return self.blocks.pop(0)
   def recv_stderr_ready(self):return False
   def exit_status_ready(self):return False
   def sendall(self,data):self.sent.append(data);self.blocks.append(self.finish)
   def close(self):self.closed=True
  channel=Channel();commands=[]
  def execute(command,**kw):
   commands.append(command);begin=re.search(r'VB_[0-9a-f]+_BEGIN',command).group();end=begin.replace('_BEGIN','_END');channel.finish=('\n'+begin+'\n0\n'+end+':0\n').encode();return None,SimpleNamespace(channel=channel),None
  remote=Remote.__new__(Remote);remote.server={'user':'operator'};remote.credentials={'root_password':'fixture-root-only'};remote.client=SimpleNamespace(exec_command=execute)
  self.assertEqual(remote.run('id -u',timeout=1).strip(),b'0');self.assertEqual(channel.sent,[b'fixture-root-only\n']);self.assertNotIn('fixture-root-only',commands[0]);self.assertTrue(channel.closed)
 def test_su_password_uses_stdin_only_after_password_prompt(self):self.run_prompt(b'Password: ')
 def test_korean_and_named_root_password_prompts(self):
  for prompt in ('암호: ','비밀번호: ','Password for root: '):
   with self.subTest(prompt=prompt):self.run_prompt(prompt.encode())
 def test_password_change_prompt_does_not_receive_a_password(self):
  class Channel:
   sent=[]
   def recv_ready(self):return True
   def recv(self,n):return b'New password: '
   def recv_stderr_ready(self):return False
   def sendall(self,data):self.sent.append(data)
   def close(self):pass
  channel=Channel();remote=Remote.__new__(Remote);remote.server={'user':'operator'};remote.credentials={'root_password':'never-send'};remote.client=SimpleNamespace(exec_command=lambda *a,**kw:(None,SimpleNamespace(channel=channel),None))
  with self.assertRaisesRegex(SSHStepError,'비밀번호 변경'):remote.run('id -u',timeout=1)
  self.assertEqual(channel.sent,[])
if __name__=='__main__':unittest.main()
