from pathlib import Path
import json,sys,tempfile,unittest
from unittest.mock import MagicMock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
from quality_api import QualityService
from quality.analysis_view import selected_analysis,cumulative
from quality.plain_reasons import concise_bad,failure_reason,PROMPT_MARKER
from quality.conversation_view import compact
from quality.documents import read_calls,Criteria
from quality.workbook import write_review,stats_for
from quality.reviewer import Review,validate_result
from fixtures import conversations,criteria,result
from test_quality import FakeCollector

class AnalysisViewTests(unittest.TestCase):
 def test_ranked_counts_include_good_bad_and_actual_score_average(self):
  with tempfile.TemporaryDirectory() as folder:
   service=QualityService(folder,MagicMock());run=service.new_run('2026-12-23','v9');service.repo.update(run['id'],total=4,source_total=4)
   try:
    for ident,label,score,codes in [('a','GOOD',100,['A001','A001']),('b','BAD',20,['A001','A002']),('c','BAD',40,['A002'])]:
     payload={'status':'complete','label':label,'score':score,'usecases':codes,'issues':[{'category':'action','detail':'필수 안내 누락','as_is':'안내 없이 연결','expected':'먼저 안내','source_cell':'C4'}] if label=='BAD' else []}
     service.repo.execute('INSERT INTO judgments VALUES(?,?,?,?,?,?)',(run['id'],ident,ident,label,'complete',json.dumps(payload,ensure_ascii=False)))
    data=selected_analysis(service.repo,service.repo.run(run['id']));cases={r['code']:r for r in data['usecases']}
    self.assertEqual((cases['A001']['total'],cases['A001']['good'],cases['A001']['bad'],cases['A001']['average_score']),(2,1,1,60))
    self.assertEqual(cases['A002']['average_score'],30);self.assertEqual(data['unmapped'],1)
    self.assertEqual(data['low_score_issues'][0]['minimum_score'],20)
   finally:service.close()

 def test_daily_series_use_latest_version_run_and_distinct_bad_calls(self):
  with tempfile.TemporaryDirectory() as folder:
   service=QualityService(folder,MagicMock())
   try:
    for day,version,total,bad in [('2026-12-21','v9',100,20),('2026-12-21','v9',200,10),('2026-12-21','v10',50,5),('2026-12-22','v10',40,0)]:
     run=service.new_run(day,version);service.repo.update(run['id'],analysis_kind='daily',status='complete',total=total,stats=json.dumps({'total':total,'bad':bad}))
     for i in range(bad):
      payload={'usecases':['A001','A001'],'issues':[{'category':'action'},{'category':'action'},{'category':'flow'}]}
      service.repo.execute('INSERT INTO judgments VALUES(?,?,?,?,?,?)',(run['id'],str(i),str(i),'BAD','complete',json.dumps(payload)))
    data=cumulative(service.repo);first,last=data['days']
    self.assertEqual((first['total'],first['bad'],first['bad_rate']),(250,15,6))
    self.assertEqual(first['labels']['BAD-액션 오류/누락'],15);self.assertEqual(first['case_rates']['A001'],100)
    self.assertIsNone(last['case_rates']['A001']);self.assertIsNone(last['label_rates']['BAD-액션 오류/누락'])
    self.assertEqual(cumulative(service.repo,'v9')['days'][0]['total'],200)
   finally:service.close()

 def test_compact_dialog_keeps_every_turn_and_rich_corrections(self):
  with tempfile.TemporaryDirectory() as folder:
   root=Path(folder);criteria(root/'db');path=conversations(root/'calls.xlsx');parsed=read_calls(path);c=Criteria(root/'db');values=[]
   for i,call in enumerate(parsed['calls']):
    value=result(call,i==0);ref=next(r['id'] for r in c.core if '봇 처리' in r['fields']);value['evidence'][0]['reference_id']=ref
    for item in value['issues']+value['corrections']:item['reference_ids']=[ref]
    values.append(validate_result(Review(**value),call,c,set(c.references)))
   output=root/'out.xlsx';write_review(path,output,parsed,values,c.digest)
   data=compact(output,parsed['calls'][0],values[0])
   self.assertEqual([t['speaker'] for t in data['turns']],['고객','봇','액션'])
   state=data['turns'][0]['states'][0];self.assertTrue(any(r['strike'] for r in state['runs']));self.assertTrue(any(r['color']=='FFFF0000' for r in state['runs']))
   self.assertTrue(data['call_info']);self.assertTrue(data['feedback'])
   self.assertIn('세탁기가 고장났어요',data['explanation']);self.assertIn('필요한 동작',data['explanation'])
   self.assertNotIn('rows',data)

 def test_validation_explanation_does_not_invent_a_bad_label(self):
  call={'turns':[{'row':3,'speaker':'고객','text':'수리 접수해 주세요'}],'states':[]}
  for raw in ['판정 검증 실패: 액션 오류 유형은 action 지적에 대응해야 합니다.','evidence[0].quote: 인용문 불일치','issues[0].as_is 원문 불일치']:
   message=failure_reason(raw,call)
   self.assertIn('수리 접수해 주세요',message);self.assertIn('BAD라는 의미는 아닙니다',message);self.assertNotIn('action 지적',message);self.assertNotIn('evidence[',message)

 def test_prompt_migration_is_idempotent_and_archives_the_original(self):
  with tempfile.TemporaryDirectory() as folder:
   root=Path(folder);criteria(root);prompt=root/'eval/prompt/review.md';original=prompt.read_text(encoding='utf-8')
   service=QualityService(root,MagicMock());service.close();text=prompt.read_text(encoding='utf-8');self.assertIn(PROMPT_MARKER,text)
   service=QualityService(root,MagicMock());service.close();self.assertEqual(prompt.read_text(encoding='utf-8'),text)
   archives=list((prompt.parent/'archive').glob('before_plain_reasons_*'));self.assertEqual(len(archives),1);self.assertEqual(archives[0].read_text(encoding='utf-8'),original)

if __name__=='__main__':unittest.main()
