from pathlib import Path
from types import SimpleNamespace
import sys,tempfile,threading,time,unittest,json
from unittest.mock import Mock,patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
from quality.rate_control import RateController,RateWaitBudgetError,shared_controller
from quality.reviewer import Reviewer
from quality.api_errors import diagnostics
from quality_api import QualityService
from quality.store import Repository
from fixtures import criteria
from test_api_recovery import error
from openai import RateLimitError
from test_quality import FakeCollector


class RateTests(unittest.TestCase):
    def test_same_deployment_shares_pacing_and_different_deployments_do_not(self):
        a=shared_controller({'provider':'azure','endpoint':'fixture','deployment':'one'});b=shared_controller({'provider':'azure','endpoint':'fixture','deployment':'one'})
        self.assertIs(a,b);self.assertIsNot(a,shared_controller({'provider':'azure','endpoint':'fixture','deployment':'two'}))
    def test_serializes_workers_without_losing_cancellation(self):
        rate=RateController();cancel=threading.Event();entered=threading.Event();release=threading.Event();second=threading.Event()
        def first():
            with rate.serial(cancel):entered.set();release.wait(3)
        thread=threading.Thread(target=first);thread.start();self.assertTrue(entered.wait(1))
        def other():
            try:
                with rate.serial(cancel):second.set()
            except InterruptedError:pass
        waiting=threading.Thread(target=other);waiting.start();cancel.set();waiting.join(1);self.assertFalse(waiting.is_alive());self.assertFalse(second.is_set());release.set();thread.join(1)
    def test_repeated_identical_retry_after_increases_pause_and_spacing(self):
        rate=RateController();delays=[rate.limited(9) for _ in range(4)]
        self.assertEqual(delays,[15,30,60,120]);self.assertGreaterEqual(rate.spacing,30)
        previous=rate.spacing;rate.succeeded({},None);self.assertGreaterEqual(rate.spacing,previous*.98)
    def test_provider_wait_never_shortened_and_extreme_wait_not_block_forever(self):
        rate=RateController();self.assertGreaterEqual(rate.limited(121),121)
        rate.limited(1000)
        with self.assertRaises(RateWaitBudgetError):rate.wait(threading.Event())
    def test_success_tokens_and_limits_drive_spacing(self):
        rate=RateController();rate.succeeded({'x-ratelimit-limit-tokens':'60000','x-ratelimit-limit-requests':'60'},SimpleNamespace(total_tokens=30000))
        self.assertGreaterEqual(rate.spacing,33)
        self.assertGreater(rate.next_request_at,time.monotonic())
    def test_retry_recovers_after_more_than_old_three_retries(self):
        with tempfile.TemporaryDirectory() as folder:
            criteria(Path(folder));from quality.documents import Criteria
            reviewer=Reviewer({'provider':'azure'},'fixture',Criteria(folder),'test',lambda *a,**k:None);reviewer.rate=RateController()
            with patch.object(reviewer,'wait_slot'),patch.object(reviewer,'complete',side_effect=[error(RateLimitError)]*4+['valid-result']) as complete:
                self.assertEqual(reviewer.request([],threading.Event()),'valid-result');self.assertEqual(complete.call_count,5)
    def test_success_headers_are_observed_without_logging_content(self):
        with tempfile.TemporaryDirectory() as folder:
            criteria(Path(folder));from quality.documents import Criteria
            events=[];reviewer=Reviewer({'provider':'azure','endpoint':'https://fixture.invalid','api_version':'test','deployment':'fixture'},'fixture',Criteria(folder),'test',lambda e,**d:events.append((e,d)));reviewer.rate=RateController()
            response=SimpleNamespace(usage=SimpleNamespace(total_tokens=30000,prompt_tokens=29000,completion_tokens=1000),choices=[SimpleNamespace(finish_reason='stop',message=SimpleNamespace(refusal=None,content='private model content'))])
            client=Mock();raw=client.chat.completions.with_raw_response.create.return_value;raw.parse.return_value=response;raw.headers={'x-ratelimit-limit-tokens':'60000'}
            with patch('quality.reviewer.AzureOpenAI',return_value=client):self.assertEqual(reviewer.complete([]),'private model content')
            self.assertGreaterEqual(reviewer.rate.spacing,33);self.assertNotIn('private model content',json.dumps(events));client.close.assert_called_once()
    def test_limit_classification_logs_no_provider_message(self):
        err=error(RateLimitError);err.body={'type':'tokens','code':'rate_limit_exceeded','message':'secret input must not persist'}
        value=diagnostics(err);self.assertEqual(value['limit_kind'],'tokens');self.assertNotIn('secret input',json.dumps(value))
    def test_waiting_status_visible_only_for_active_run(self):
        with tempfile.TemporaryDirectory() as folder:
            service=QualityService(Path(folder),FakeCollector());service.active='active'
            try:
                service.log('api_rate_wait',run_id='active',retry_attempt=1,wait_seconds=30)
                self.assertGreaterEqual(service.wait_status()['remaining_seconds'],29)
                service.log('api_request_ready',run_id='active');self.assertIsNone(service.wait_status())
                service.log('api_rate_wait',run_id='active',retry_attempt=1,wait_seconds=30);service.active=None;self.assertIsNone(service.wait_status())
            finally:service.close()


if __name__=='__main__':unittest.main()
