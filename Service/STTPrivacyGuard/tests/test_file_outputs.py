import sys,tempfile,time,unittest,zipfile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
from stt_api import PrivacyService,PrivacyError,protected_write
from guard.documents import SUPPORTED
from docx import Document
from openpyxl import Workbook

class FileOutputTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name);self.service=PrivacyService(self.root/'db')
  self.source=self.root/'source';self.source.mkdir();self.owner='browser'
  (self.source/'sample.txt').write_text('연락처는 010-2345-6789입니다.',encoding='utf-8')
  (self.source/'sample.csv').write_text('상담내용\n이름은 홍길동입니다.',encoding='utf-8')
  doc=Document();doc.add_paragraph('연락처는 010-2345-6789입니다.');doc.save(self.source/'sample.docx')
  book=Workbook();book.active.append(['상담내용']);book.active.append(['이름은 홍길동입니다.']);book.save(self.source/'sample.xlsx');book.close()
 def tearDown(self):self.temp.cleanup()
 def run_folder(self):
  job=self.service.post('folder',{'source':str(self.source),'extensions':['.txt']},self.owner,True)
  deadline=time.monotonic()+20
  while self.service.job(self.owner,job['id'])['status']=='running' and time.monotonic()<deadline:time.sleep(.02)
  self.assertEqual(self.service.job(self.owner,job['id'])['status'],'complete')
  return job,self.service.result(self.owner,job['id'])
 def test_all_four_formats_are_always_scanned_despite_legacy_selection(self):
  protected_write(self.service.owner_root(self.owner)/'document-settings.protected.json',{'extensions':['.txt'],'recursive':True,'first_row_header':True,'source':'','output':''})
  self.assertEqual(set(self.service.get('preferences',{},self.owner,True)['settings']['extensions']),SUPPORTED)
  saved=self.service.post('preferences',{'settings':{'extensions':[]}},self.owner,True)
  self.assertEqual(set(saved['settings']['extensions']),SUPPORTED)
  job,result=self.run_folder();self.assertEqual(result['report']['total'],4);self.assertEqual(result['report']['completed'],4)
  self.assertEqual(set(result['report']['extensions']),SUPPORTED)
 def test_result_listing_and_zip_contain_only_masked_documents(self):
  job,result=self.run_folder();artifacts=self.service.job_root(self.owner,job['id'])/'artifacts'
  expected={result['folder']+'/'+r['output'] for r in result['report']['results'] if r['output']}
  response=self.service.get('result',{'id':[job['id']]},self.owner,True)['result']
  self.assertEqual({f['name'] for f in response['files']},expected)
  # An earlier cached archive must not be reused after narrowing downloads.
  old_zip=artifacts.parent/'STT_검사결과.zip'
  with zipfile.ZipFile(old_zip,'w') as archive:archive.writestr('legacy_report.json','synthetic')
  path,_,_=self.service.download({'id':[job['id']],'kind':['zip']},self.owner)
  self.assertNotEqual(path,old_zip)
  with zipfile.ZipFile(path) as archive:self.assertEqual(set(archive.namelist()),expected)
  for name in expected:
   path,_,_=self.service.download({'id':[job['id']],'file':[name]},self.owner);self.assertTrue(path.exists())
  extras=[p.relative_to(artifacts).as_posix() for p in artifacts.rglob('*') if p.is_file() and p.relative_to(artifacts).as_posix() not in expected]
  self.assertTrue(extras)
  for name in extras:
   with self.assertRaises(PrivacyError):self.service.download({'id':[job['id']],'file':[name]},self.owner)
 def test_missing_or_unsafe_outputs_are_not_downloadable(self):
  artifacts=self.root/'artifacts';artifacts.mkdir();outside=self.root/'outside.txt';outside.write_text('synthetic',encoding='utf-8')
  for name in ('../outside.txt',str(outside),'missing.txt'):
   result={'folder':'','report':{'results':[{'output':name}]}}
   self.assertEqual(self.service.masked_result_paths(result,artifacts),[])

if __name__=='__main__':unittest.main()
