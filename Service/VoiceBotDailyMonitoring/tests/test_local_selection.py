from pathlib import Path
import json,tempfile,unittest,sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
from unittest.mock import MagicMock
from openpyxl import load_workbook
from quality.local_source import describe
from quality.analysis_view import cumulative
from quality.store import Repository
from quality.login_state import ready_button
from quality.admin_download import select_export_version
from fixtures import conversations

class SourceAndTrendTests(unittest.TestCase):
 def test_workbook_range_and_multiple_versions_are_kept(self):
  with tempfile.TemporaryDirectory() as tmp:
   path=conversations(Path(tmp)/'source.xlsx');book=load_workbook(path);ws=book['개요'];ws['A2']='2026-12-18 10:00:00';ws['D2']='v6';book.save(path);book.close()
   info=describe(path);self.assertEqual((info['day'],info['end_day'],info['version']),('2026-12-17','2026-12-18','all'))
 def test_manual_history_retains_reruns_and_orders_by_requested_axis(self):
  with tempfile.TemporaryDirectory() as tmp:
   repo=Repository(tmp)
   for ident,day,created,kind in [('first','2026-12-20','2026-12-28T10:00:00+09:00','manual'),('second','2026-12-19','2026-12-29T10:00:00+09:00','manual'),('rerun','2026-12-20','2026-12-30T10:00:00+09:00','manual'),('daily','2026-12-21','2026-12-31T10:00:00+09:00','daily')]:
    repo.execute('INSERT INTO runs(id,day,version,status,created_at,updated_at,total,source_total,analysis_kind,stats) VALUES(?,?,?,?,?,?,?,?,?,?)',(ident,day,'v9','complete',created,created,10,10,kind,json.dumps({'total':10,'bad':2})))
   history=cumulative(repo,scope='manual',order='history');by_day=cumulative(repo,scope='manual',order='day')
   self.assertEqual([d['id'] for d in history['days']],['first','second','rerun']);self.assertEqual([d['id'] for d in by_day['days']],['second','first','rerun'])
   self.assertTrue(all(d['versions']==['v9'] and d['bad_rate']==20 and d['analyzed_at'] for d in history['days']));self.assertEqual(len(cumulative(repo)['days']),1)
 def test_login_waits_for_button_instead_of_forcing_it(self):
  page=MagicMock();page.url='https://hitele-admin.allganize.ai/sign-in';button=page.get_by_role.return_value;button.is_enabled.side_effect=[False,True]
  self.assertIs(ready_button(page,'admin'),button);button.click.assert_not_called();page.wait_for_timeout.assert_called_once_with(250)
 def test_export_dialog_selects_exact_requested_version(self):
  page=MagicMock();dialog=MagicMock();control=MagicMock();option=MagicMock();page.get_by_role.side_effect=lambda role,**kwargs:option if role=='option' else dialog
  dialog.all.return_value=[dialog];dialog.is_visible.return_value=True;dialog.get_by_role.return_value.all.return_value=[control];control.is_visible.return_value=True;control.inner_text.return_value='버전'
  self.assertTrue(select_export_version(page,'v9'));page.get_by_role.assert_any_call('option',name='v9',exact=True);option.click.assert_called_once_with(timeout=10000)

if __name__=='__main__':unittest.main()
