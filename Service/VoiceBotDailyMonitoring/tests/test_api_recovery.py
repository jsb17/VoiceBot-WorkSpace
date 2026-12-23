import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import httpx
from openai import RateLimitError,AuthenticationError,PermissionDeniedError
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
from quality.reviewer import Reviewer,Review
from quality.documents import Criteria,read_calls
from quality.api_errors import diagnostics,public_message,retry_seconds
from fixtures import criteria,conversations,result
from quality.rate_control import RateController

def error(cls,status=429,code='rate_limit_exceeded',headers=None):
    response=httpx.Response(status,headers=headers or {},request=httpx.Request('POST','https://example.invalid'))
    return cls('private provider message must not be logged',response=response,body={'error':{'code':code,'message':'private message','api-key':'DO-NOT-LOG'}})

class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name);criteria(self.root);self.criteria=Criteria(self.root);self.logs=[]
        self.r=Reviewer({'provider':'azure'},'test',self.criteria,'test',lambda e,**d:self.logs.append((e,d)));self.r.rate=RateController()
    def tearDown(self):self.temp.cleanup()
    def test_retry_after_ms_seconds_and_invalid(self):
        self.assertEqual(retry_seconds({'retry-after-ms':'1500'}),1.5);self.assertEqual(retry_seconds({'retry-after':'5'}),5);self.assertIsNone(retry_seconds({'retry-after':'bad'}));self.assertIsNone(retry_seconds({'retry-after':'nan'}))
    def test_rate_limit_retries_after_shared_cooldown(self):
        e=error(RateLimitError,headers={'retry-after':'2'})
        with patch.object(self.r,'wait_slot') as wait,patch.object(self.r,'complete',side_effect=[e,'ok']) as complete:
            self.assertEqual(self.r.request([],threading.Event()),'ok');self.assertEqual(complete.call_count,2);self.assertEqual(wait.call_count,2)
        self.assertGreater(self.r.cooldown_until,0);self.assertGreaterEqual(self.r.rate_spacing,10)
        self.assertTrue(any(e=='api_rate_wait' for e,d in self.logs))
    def test_bounded_retries_do_not_loop_forever(self):
        with patch.object(self.r,'wait_slot'),patch.object(self.r,'complete',side_effect=error(RateLimitError)) as complete,self.assertRaises(RateLimitError):self.r.request([],threading.Event())
        self.assertLessEqual(complete.call_count,9);self.assertGreaterEqual(complete.call_count,4)
    def test_hard_quota_and_wait_beyond_budget_are_not_retried(self):
        for e in (error(RateLimitError,code='insufficient_quota'),error(RateLimitError,headers={'retry-after':'901'})):
            with patch.object(self.r,'wait_slot'),patch.object(self.r,'complete',side_effect=e) as complete,self.assertRaises(RateLimitError):self.r.request([],threading.Event())
            self.assertEqual(complete.call_count,1)
    def test_authentication_and_permission_have_distinct_diagnostics(self):
        for cls,status in ((AuthenticationError,401),(PermissionDeniedError,403)):
            e=error(cls,status,code='access_denied');self.assertIn(str(status),public_message(e))
            with patch.object(self.r,'wait_slot'),patch.object(self.r,'complete',side_effect=e) as complete,self.assertRaises(cls):self.r.request([],threading.Event())
            self.assertEqual(complete.call_count,1)
    def test_cancel_interrupts_wait_without_request(self):
        self.r.cooldown_until=10**20;cancel=threading.Event();cancel.set()
        with patch.object(self.r,'complete') as complete,self.assertRaises(InterruptedError):self.r.request([],cancel)
        complete.assert_not_called()
    def test_temporary_server_error_has_one_retry(self):
        class ServerFailure(Exception):status_code=503
        cancel=threading.Event()
        with patch.object(self.r,'wait_slot'),patch.object(cancel,'wait',return_value=False),patch.object(self.r,'complete',side_effect=[ServerFailure(),'ok']) as complete:
            self.assertEqual(self.r.request([],cancel),'ok');self.assertEqual(complete.call_count,2)
    def test_diagnostics_never_include_message_body_or_secrets(self):
        d=diagnostics(error(RateLimitError,headers={'x-request-id':'safe-id','x-ratelimit-remaining-tokens':'0'}));self.assertEqual(d['http_status'],429);self.assertEqual(d['request_id'],'safe-id')
        for forbidden in ('DO-NOT-LOG','private message','example.invalid'):self.assertNotIn(forbidden,json.dumps(d))
    def test_repair_uses_actual_fields_without_weakening_validation(self):
        call=read_calls(conversations(self.root/'raw.xlsx'))['calls'][0];value=result(call,False);ref=next(r['id'] for r in self.criteria.core if '봇 처리' in r['fields']);value['evidence'][0].update(reference_id=ref,quote='존재하지 않는 규칙')
        parsed=Review(**value);hints=self.r.repair_hints(parsed,set(self.criteria.references));self.assertEqual(hints['invalid_evidence'][0]['evidence_index'],0)
        quotes=hints['invalid_evidence'][0]['allowed_field_quotes'];self.assertTrue(any(q['quote']=='고장 접수 의도를 수리로 분류한다' for q in quotes))
        from quality.reviewer import validate_result
        with self.assertRaises(ValueError):validate_result(parsed,call,self.criteria,set(self.criteria.references))

if __name__=='__main__':unittest.main()
