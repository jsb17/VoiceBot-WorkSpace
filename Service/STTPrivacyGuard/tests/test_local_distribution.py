import sys,tempfile,time,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
from stt_api import PrivacyService,PrivacyError

class LocalDistributionTests(unittest.TestCase):
 def setUp(self):self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name);self.s=PrivacyService(self.root/'db')
 def tearDown(self):self.temp.cleanup()
 def wait(self,job):
  deadline=time.monotonic()+10
  while time.monotonic()<deadline:
   j=self.s.job('admin',job['id'])
   if j['status']!='running':break
   time.sleep(.02)
  self.assertEqual(j['status'],'complete',j.get('error'));return self.s.result('admin',j['id'])
 def test_employee_cannot_inspect_upload_or_read_history(self):
  for action,body in [('single',{'text':'test'}),('folder',{'source':str(self.root)}),('batch',{'source':'x'}),('uploads/start',{})]:
   with self.assertRaises(PrivacyError):self.s.post(action,body,'employee',False)
  with self.assertRaises(PrivacyError):self.s.get('history',{},'employee',False)
  with self.assertRaises(PrivacyError):self.s.post('uploads/start',{},'admin',True)
 def test_admin_single_document_path_and_template_path(self):
  text=self.root/'input.txt';text.write_text('연락처는 010-2345-6789입니다.',encoding='utf-8')
  data=self.wait(self.s.post('folder',{'source':str(text),'extensions':['.txt']},'admin',True));self.assertEqual(data['report']['total'],1);self.assertEqual(data['report']['completed'],1)
  raw=self.root/'template.csv';raw.write_text('상담내용\n연락처는 010-2345-6789입니다.',encoding='utf-8')
  data=self.wait(self.s.post('batch',{'source':str(raw)},'admin',True));self.assertEqual(len(data['results']),1);self.assertNotIn('010-2345-6789',data['results'][0]['output'])
if __name__=='__main__':unittest.main()
