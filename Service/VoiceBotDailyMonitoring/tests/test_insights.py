from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
from quality.documents import Criteria,read_calls
from quality.reviewer import Review,validate_result
from quality.insight_schema import ANALYSIS_SCHEMA
from quality.insights import build_insights,version_comparison
from quality.store import Repository
from fixtures import conversations,criteria,result

class InsightsTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.calls=read_calls(conversations(self.root/'calls.xlsx'))['calls'];criteria(self.root/'db');self.criteria=Criteria(self.root/'db');self.repo=Repository(self.root/'db')
        self.ref=next(r['id'] for r in self.criteria.core if '봇 처리' in r['fields'])
    def tearDown(self):self.temp.cleanup()
    def value(self,bad=True):
        v=result(self.calls[0],bad);v['evidence'][0]['reference_id']=self.ref
        for i in v['issues']+v['corrections']:i['reference_ids']=[self.ref]
        return v
    def validate(self,v):return validate_result(Review(**v),self.calls[0],self.criteria,set(self.criteria.references))
    def run_record(self,ident='current',version='v5',day='2026-12-17',created='1',prompt='p',criterion='c'):
        self.repo.execute('INSERT INTO runs(id,day,version,status,created_at,updated_at,criteria_hash,prompt_hash) VALUES(?,?,?,?,?,?,?,?)',(ident,day,version,'complete',created,created,criterion,prompt));return self.repo.run(ident)
    def test_strict_schema_required_fields(self):
        schema=Review.model_json_schema()
        for obj in [schema]+list(schema['$defs'].values()):
            if obj.get('type')=='object':
                self.assertEqual(set(obj.get('required',[])),set(obj['properties']))
                self.assertFalse(obj['additionalProperties'])
    def test_grounded_product_and_forged_evidence(self):
        v=self.value();v['analysis']['product']={'value':'세탁기','evidence':[{'cell':'C3','quote':'세탁기'}]}
        self.assertEqual(self.validate(v)['analysis']['product']['value'],'세탁기')
        for change in [{'value':'냉장고','evidence':[]},{'value':'냉장고','evidence':[{'cell':'C3','quote':'냉장고'}]}]:
            v['analysis']['product']=change
            with self.assertRaises(ValueError):self.validate(v)
    def test_exact_issue_index_correspondence(self):
        for details in ([],self.value()['analysis']['issue_details']*2):
            v=self.value();v['analysis']['issue_details']=details
            with self.assertRaises(ValueError):self.validate(v)
    def test_outcome_and_action_subtypes_need_support(self):
        v=self.value();v['analysis']['outcome']['status']='resolved'
        with self.assertRaises(ValueError):self.validate(v)
        v=self.value();v['analysis']['issue_details'][0]['subtype']='wrong_dnis'
        with self.assertRaises(ValueError):self.validate(v)
    def test_repetition_not_invented_from_single_customer_turn(self):
        v=self.value();v['analysis']['friction']=[{'kind':'customer_repetition','stage':'intent','reason':'반복','evidence':[{'cell':'C3','quote':'세탁기'},{'cell':'C4','quote':'구매 상담'}]}]
        with self.assertRaises(ValueError):self.validate(v)
        v['analysis']['friction'][0]['kind']='answered_question_repeated'
        with self.assertRaises(ValueError):self.validate(v)
    def test_coverage_dedup_denominator_and_first_problem(self):
        run=self.run_record();v=self.validate(self.value());v['usecases']*=2
        self.repo.record(run['id'],self.calls[0],v)
        legacy={'label':'GOOD','status':'complete','confidence':70,'score':100,'usecases':['F010']}
        self.repo.record(run['id'],self.calls[1],legacy)
        data=build_insights(self.repo,run)
        self.assertEqual(data['coverage'],{'evaluated':2,'detailed':1,'legacy':1,'low_confidence':1})
        self.assertEqual((data['usecases'][0]['total'],data['usecases'][0]['bad_rate'],data['usecases'][0]['direct_issue_calls']),(2,50,1))
        self.assertEqual(data['first_problem_turns'],[{'label':'1턴','count':1}])
        self.assertEqual(data['subtypes'],[{'name':'intent_misclassification','calls':1,'issues':1}])
        self.assertEqual(data['unknown_product_calls'],1);self.assertEqual(data['timing']['latency_status'],'unverified')
        self.assertNotIn('response_latency_ms',data['timing'])
    def test_patterns_distinguish_expected_correction(self):
        run=self.run_record();v=self.validate(self.value());self.repo.record(run['id'],self.calls[0],v)
        other=deepcopy(v);other['corrections'][0]['new']='다른 기대값';call=deepcopy(self.calls[0]);call['call_id']='other';self.repo.record(run['id'],call,other)
        data=build_insights(self.repo,run);self.assertEqual(data['pattern_count'],2)
        self.assertEqual([r['affected_calls'] for r in data['priorities']],[1,1])
    def test_technical_failure_not_analytic_bad(self):
        run=self.run_record();self.repo.record(run['id'],self.calls[0],{'status':'failed','label':'','confidence':0});self.repo.record(run['id'],self.calls[1],{'status':'complete','label':'에러','confidence':100})
        data=build_insights(self.repo,run);self.assertEqual(data['coverage']['evaluated'],0);self.assertEqual(data['priorities'],[])
    def test_versions_latest_rerun_same_hash_and_common_usecase(self):
        v=self.validate(self.value());old=self.run_record('old','v4',created='1');self.repo.record('old',self.calls[0],v)
        newer=self.run_record('newer','v4',created='2');good=deepcopy(v);good['label']='GOOD';self.repo.record('newer',self.calls[0],good)
        incompatible=self.run_record('different','v3',prompt='other');self.repo.record('different',self.calls[0],v)
        current=self.run_record('current','v5',created='3');self.repo.record('current',self.calls[0],v)
        future=self.run_record('future','v2',day='2026-12-18');self.repo.record('future',self.calls[0],v)
        d=version_comparison(self.repo,current);self.assertEqual({r['version'] for r in d['rows']},{'v4','v5'})
        self.assertEqual(d['deltas'][0]['delta_pp'],100);self.assertTrue(d['deltas'][0]['small_sample']);self.assertEqual(d['deltas'][0]['other_total'],1)
    def test_legacy_no_hash_does_not_claim_comparison(self):
        run=self.run_record(criterion='');self.assertEqual(version_comparison(self.repo,run)['rows'],[])

    def test_workbook_has_readable_analysis_without_json_and_db_keeps_structure(self):
        from quality.workbook import write_review
        from openpyxl import load_workbook
        source=self.root/'calls.xlsx';parsed=read_calls(source);target=self.root/'reviewed.xlsx';value=self.validate(self.value())
        second=result(self.calls[1],False);second['evidence'][0]['reference_id']=self.ref
        second=validate_result(Review(**second),self.calls[1],self.criteria,set(self.criteria.references))
        write_review(source,target,parsed,[value,second],self.criteria.digest)
        book=load_workbook(target,read_only=True)
        try:
            cells=[str(c.value) for row in book['call-1'] for c in row if c.value is not None]
            self.assertFalse(any('품질개선 분석 JSON' in s or s.startswith('{"schema":') for s in cells))
            self.assertTrue(any('수리 접수 의도로 전환' in s for s in cells))
            run=self.run_record();self.repo.record(run['id'],self.calls[0],value)
            stored=json.loads(self.repo.query('SELECT payload FROM judgments WHERE run_id=?',(run['id'],))[0]['payload'])
            self.assertEqual(stored['analysis']['issue_details'][0]['improvement'],'수리 접수 의도로 전환')
        finally:book.close()

if __name__=='__main__':unittest.main()
