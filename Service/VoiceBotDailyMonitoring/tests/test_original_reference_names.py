from pathlib import Path
import json,shutil,tempfile,threading,unittest
from unittest.mock import patch
from test_criteria_refresh import books,Collector
from quality.criteria_refresh import refresh,atomic_write
from quality.criteria_files import FILES,current_path,listing,safe_filename
from quality.documents import Criteria
from quality.store import Repository

class NamedCollector(Collector):
 def __init__(self,source,day='20261231'):super().__init__(source);self.day=day
 def call(self,kind,**kwargs):
  result=super().call(kind,**kwargs)
  if kind=='criteria_download':result['source_name']=('코드관리_유즈케이스_' if kwargs['criterion']=='usecase' else '코드관리_의도_세부 의도_')+self.day+'.xlsx'
  return result

class OriginalNamesTests(unittest.TestCase):
 def test_native_names_roll_over_without_reading_old_or_orphan_books(self):
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp);books(root/'db');books(root/'new',code='F011');repo=Repository(root/'db')
   first=refresh(repo,NamedCollector(root/'new'),threading.Event())
   for kind in FILES:
    path=current_path(repo.root,kind);self.assertIn('20261231',path.name);self.assertTrue(path.exists());self.assertFalse((repo.root/'eval/base_doc'/FILES[kind]).exists())
   books(root/'old',code='OLD');shutil.copyfile(root/'old/eval/base_doc'/FILES['usecase'],repo.root/'eval/base_doc/미완료 다운로드.xlsx')
   self.assertEqual(Criteria(repo.root).case_codes,{'F011'})
   refresh(repo,NamedCollector(root/'new','20270101'),threading.Event())
   self.assertTrue(all('20270101' in f['name'] and f['name'].endswith(f['source_name']) for f in listing(repo.root)['files'] if f['kind']))
   self.assertEqual(Criteria(repo.root).case_codes,{'F011'});self.assertTrue(listing(repo.root)['current_verified'])
 def test_failed_pair_commit_keeps_previous_native_pair_and_manifest(self):
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp);books(root/'db');books(root/'new');repo=Repository(root/'db');refresh(repo,NamedCollector(root/'new'),threading.Event())
   old={k:current_path(repo.root,k) for k in FILES};before={k:p.read_bytes() for k,p in old.items()}
   def locked(path,data):
    if Path(path).name=='코드관리_의도_세부 의도_20270101.xlsx':raise OSError('fixture locked')
    atomic_write(path,data)
   with patch('quality.criteria_refresh.atomic_write',side_effect=locked),self.assertRaises(OSError):refresh(repo,NamedCollector(root/'new','20270101'),threading.Event())
   self.assertEqual({k:current_path(repo.root,k) for k in FILES},old);self.assertEqual({k:p.read_bytes() for k,p in old.items()},before);self.assertTrue(listing(repo.root)['current_verified']);self.assertFalse((repo.root/'eval/base_doc/코드관리_유즈케이스_20270101.xlsx').exists())
 def test_filename_is_never_rewritten_and_paths_are_rejected(self):
  name='코드관리_의도_세부 의도_20261231.xlsx';self.assertEqual(safe_filename(name),name)
  for value in ('../escape.xlsx','C:\\escape.xlsx','folder/file.xlsx','name.xlsx:stream','CON.xlsx','bad.xlsx '):
   with self.assertRaises(ValueError):safe_filename(value)

if __name__=='__main__':unittest.main()
