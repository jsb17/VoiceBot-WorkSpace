import json,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import MagicMock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
from quality_api import QualityService
from quality.archive_analysis import archive_days
class ArchiveTests(unittest.TestCase):
 def test_selected_daily_runs_and_judgments_are_recoverable_and_manual_is_kept(self):
  with tempfile.TemporaryDirectory() as folder:
   service=QualityService(folder,MagicMock())
   try:
    ids=[]
    for day,kind in [('2026-12-17','legacy'),('2026-12-21','daily'),('2026-12-17','manual'),('2026-12-22','daily')]:
     run=service.new_run(day,'v9');service.repo.update(run['id'],status='complete',analysis_kind=kind);ids.append(run['id']);service.repo.record(run['id'],dict(call_id='test',sheet='test'),dict(status='complete',label='GOOD'))
    self.assertEqual(archive_days(service.repo.path,['2026-12-17','2026-12-21']),2)
    self.assertEqual({r['id'] for r in service.repo.query('SELECT id FROM runs')},set(ids[2:]))
    archive=service.repo.query('SELECT * FROM archived_daily_analyses');self.assertEqual(len(archive),2)
    self.assertEqual(json.loads(archive[0]['judgments'])[0]['call_id'],'test')
    self.assertEqual(archive_days(service.repo.path,['2026-12-17','2026-12-21']),0)
   finally:service.close()
if __name__=='__main__':unittest.main()
