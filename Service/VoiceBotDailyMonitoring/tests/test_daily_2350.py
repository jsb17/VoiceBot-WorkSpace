from datetime import datetime
from pathlib import Path
import sys,tempfile,threading,unittest
from unittest.mock import MagicMock,patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
from quality.auto_session import ensure
from quality.collector import LoginRequired
from quality.aicc import aicc_url
from quality.store import Repository,KST,atomic_json
from quality_api import QualityService

class AutomaticFlowTests(unittest.TestCase):
 def test_uplus_inclusive_range_uses_next_day_upper_bound(self):
  self.assertTrue(aicc_url('2026-12-01').endswith('preset=custom&startDate=2026-12-01&endDate=2026-12-02'))
  self.assertTrue(aicc_url('2026-12-01','2026-12-31').endswith('endDate=2027-01-01'))
  for start,end in [('2026-12-02','2026-12-01'),('2026-12-01','2027-01-01')]:
   with self.assertRaises(ValueError):aicc_url(start,end)
 def test_delayed_admin_login_redirect_is_recovered_once(self):
  page=MagicMock();page.url='https://hitele-admin.allganize.ai/agents'
  ready=page.locator.return_value;ready.count.return_value=0
  def step(_):
   if not ready.count.return_value:page.url='https://hitele-admin.allganize.ai/sign-in'
  page.wait_for_timeout.side_effect=step
  def login(*_):page.url='https://hitele-admin.allganize.ai/agents';ready.count.return_value=1;return True
  with patch('quality.auto_session.submit',side_effect=login) as submit:
   ensure(object(),page,'admin',page.url,threading.Event());submit.assert_called_once()
 def test_missing_credentials_fails_without_manual_browser_or_download(self):
  page=MagicMock();page.url='https://account.lguplus.com/login'
  with patch('quality.auto_session.submit',return_value=False),self.assertRaisesRegex(LoginRequired,'자동 로그인 계정'):
   ensure(object(),page,'aicc','https://aicccloud.lguplus.co.kr/portal/callagent/monitoring/all-conversations',threading.Event())
  page.get_by_role.assert_not_called()
 def test_cancelled_login_does_not_submit(self):
  cancel=threading.Event();cancel.set();page=MagicMock()
  with patch('quality.auto_session.submit') as submit,self.assertRaises(InterruptedError):ensure(object(),page,'admin','',cancel)
  submit.assert_not_called()
 def test_old_midnight_failure_is_not_reported_as_todays_new_schedule(self):
  with tempfile.TemporaryDirectory() as folder:
   s=QualityService(folder,collector=MagicMock(),clock=lambda:datetime(2026,12,29,15,0,tzinfo=KST))
   s.repo.execute("INSERT INTO tasks VALUES(?,'pipeline','failed','old midnight error')",('2026-12-29',))
   status=s.daily_status();self.assertEqual(status['state'],'waiting');self.assertIn('23:50',status['reason']);s.close()
 def test_schedule_defers_busy_work_and_reserves_across_restart(self):
  with tempfile.TemporaryDirectory() as folder:
   s=QualityService(folder,collector=MagicMock(),clock=lambda:datetime(2026,12,29,23,50,tzinfo=KST))
   settings=s.repo.settings();settings.update(schedule_enabled=True,schedule_start_date='2026-12-01');atomic_json(s.repo.root/'settings.json',settings)
   with patch.object(s,'retry_daily',return_value={'id':'fixture'}) as run:
    s.active='busy';s.tick();run.assert_not_called();s.active=None;s.tick();s.tick();run.assert_called_once()
    # A new service instance honors the persisted reservation.
    other=QualityService(folder,collector=MagicMock(),clock=s.clock)
    with patch.object(other,'retry_daily') as again:other.tick();again.assert_not_called()
    other.close()
   s.close()

if __name__=='__main__':unittest.main()
