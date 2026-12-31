from pathlib import Path
import csv,io,sys,tempfile,unittest,threading
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
from quality.aicc_pages import collect,Pager as BrowserPager
from unittest.mock import MagicMock
def content(ids):
 s=io.StringIO(newline='');w=csv.writer(s);w.writerow(['대화ID','화자','시작 일시','종료 일시','발화'])
 for ident in ids:w.writerow([ident,'고객','2026-12-29 10:00:00','2026-12-29 10:00:01','테스트 발화'])
 return s.getvalue().encode('utf-8-sig')
class Pager:
 def __init__(self,pages):self.pages=pages;self.index=0;self.selected=0;self.cleared=0;self.size=False
 def size100(self):self.size=True
 def select(self):self.selected+=1;return object()
 def clear(self):self.cleared+=1
 def next(self,count):self.index+=1;return self.index<len(self.pages)
 def download(self,*args):
  data=self.pages[self.index]
  class File:
   suggested_filename='대화록.csv'
   def save_as(self,path):path.write_bytes(data)
   def failure(self):return None
  return File()
class PageCollectionTests(unittest.TestCase):
 def test_pages_merge_and_exact_cross_page_duplicates_are_removed(self):
  with tempfile.TemporaryDirectory() as folder:
   p=Pager([content(['a','b']),content(['b','c'])]);target=Path(folder)/'all.csv'
   result=collect(None,None,target,threading.Event(),lambda *a,**kw:None,p,p.download)
   self.assertTrue(p.size);self.assertEqual(p.selected,p.cleared);self.assertEqual(result,{'pages':2,'conversations':3,'rows':3})
   with target.open(encoding='utf-8-sig',newline='') as f:self.assertEqual([r['대화ID'] for r in csv.DictReader(f)],['a','b','c'])
 def test_repeated_page_does_not_publish_partial_result(self):
  with tempfile.TemporaryDirectory() as folder:
   target=Path(folder)/'all.csv';target.write_bytes(b'previous');p=Pager([content(['a']),content(['a'])])
   with self.assertRaisesRegex(ValueError,'반복'):collect(None,None,target,threading.Event(),lambda *a,**kw:None,p,p.download)
   self.assertEqual(target.read_bytes(),b'previous')
 def test_mid_traversal_failure_keeps_final_file_absent(self):
  with tempfile.TemporaryDirectory() as folder:
   target=Path(folder)/'all.csv';p=Pager([content(['a']),b'wrong columns'])
   with self.assertRaises(ValueError):collect(None,None,target,threading.Event(),lambda *a,**kw:None,p,p.download)
   self.assertFalse(target.exists())
 def test_cancel_does_not_publish_partial_csv(self):
  with tempfile.TemporaryDirectory() as folder:
   p=Pager([content(['a'])]);cancel=threading.Event();cancel.set();target=Path(folder)/'all.csv'
   with self.assertRaises(InterruptedError):collect(None,None,target,cancel,lambda *a,**kw:None,p,p.download)
   self.assertFalse(target.exists())
class PaginationControlTests(unittest.TestCase):
 def test_selection_waits_for_closing_download_modal(self):
  page=MagicMock();pager=BrowserPager(page);header=MagicMock();header.is_visible.return_value=True
  page.get_by_role.return_value.get_by_role.return_value.all.side_effect=[[],[header]]
  self.assertIs(pager.header(),header);page.wait_for_timeout.assert_called_once_with(250)
 def test_next_is_scoped_to_page_size_footer(self):
  page=MagicMock();pager=BrowserPager(page);pager.anchor=MagicMock();scope=pager.anchor.locator.return_value
  button=MagicMock();button.is_visible.return_value=True;button.is_enabled.return_value=True;button.get_attribute.return_value=None
  scope.get_by_role.return_value.all.return_value=[button];pager.signature=MagicMock(return_value='old');pager.settle=MagicMock()
  self.assertTrue(pager.next(100));button.click.assert_called_once();page.get_by_role.assert_not_called();pager.settle.assert_called_once_with('old')
  pattern=scope.get_by_role.call_args.kwargs['name'];self.assertIsNone(pattern.fullmatch('»'));self.assertIsNone(pattern.fullmatch('>>'))
 def test_unlabelled_right_icon_is_scoped_to_footer(self):
  page=MagicMock();pager=BrowserPager(page);pager.anchor=MagicMock();scope=pager.anchor.locator.return_value;scope.get_by_role.return_value.all.return_value=[]
  button=MagicMock();button.is_visible.return_value=True;button.is_enabled.return_value=True;button.inner_text.return_value='';button.get_attribute.return_value=None
  scope.locator.return_value.all.return_value=[button];pager.signature=MagicMock(return_value='old');pager.settle=MagicMock()
  self.assertTrue(pager.next(100));button.click.assert_called_once();page.locator.assert_not_called()
 def test_disabled_next_is_explicit_end(self):
  page=MagicMock();pager=BrowserPager(page);pager.anchor=MagicMock();button=MagicMock();button.is_visible.return_value=True;button.is_enabled.return_value=False
  pager.anchor.locator.return_value.get_by_role.return_value.all.return_value=[button]
  self.assertFalse(pager.next(8));button.click.assert_not_called()
if __name__=='__main__':unittest.main()
