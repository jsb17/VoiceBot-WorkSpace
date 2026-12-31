import json,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import MagicMock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
from quality.overview_metrics import summary,for_run
from quality.analysis_view import selected_analysis,cumulative
from quality_api import QualityService
from fixtures import conversations
from openpyxl import load_workbook

class OverviewMetricsTests(unittest.TestCase):
 def test_exact_overview_values_include_missing_but_do_not_guess_turns(self):
  calls=[{'call_id':'a','metadata':{'턴 수':'2','종료':'상담사 연결','상담 유형':'수리','결과':'완료'}},{'call_id':'b','metadata':{'턴수':'6','종료':'보이는 ARS 연결','상담유형':'수리','결과':'완료'}},{'call_id':'c','metadata':{'턴 수':'','종료':'상담사 연결','결과':''}}]
  value=summary(calls)
  self.assertEqual(value['turns'],dict(measured=2,missing=1,average=4,minimum=dict(call_id='a',value=2),maximum=dict(call_id='b',value=6)))
  self.assertEqual(value['ending'][0],dict(label='상담사 연결',count=2,rate=66.67))
  self.assertEqual(sum(r['count'] for r in value['consultation']),3)
  self.assertEqual(value['result'][1]['label'],'미기재')
 def test_invalid_turn_numbers_are_excluded(self):
  for raw in ('-1','NaN','inf','3.5','두 번'):
   self.assertEqual(summary([{'call_id':'a','metadata':{'턴 수':raw}}])['turns']['measured'],0)
 def test_duplicate_issues_have_one_conversation_priority_card(self):
  with tempfile.TemporaryDirectory() as folder:
   service=QualityService(folder,MagicMock())
   try:
    run=service.new_run('2026-12-31','v9')
    for ident,score in [('a',60),('b',20)]:
     payload={'status':'complete','label':'BAD','score':score,'usecases':['A001'],'issues':[{'category':'flow','detail':'질문 반복','expected':'다음 안내','as_is':'재질문'},{'category':'action','detail':'연결 누락','expected':'상담사 연결','as_is':'종료'}]}
     service.repo.record(run['id'],dict(call_id=ident,sheet=ident),payload)
    value=selected_analysis(service.repo,service.repo.run(run['id']))
    self.assertEqual([r['call_id'] for r in value['call_priorities']],['b','a'])
    self.assertEqual(len(value['call_priorities'][0]['problems']),2)
    self.assertEqual(value['usecases'][0]['example_ids'],['a','b'])
   finally:service.close()
 def test_http_statistics_and_cumulative_use_same_overview_denominator(self):
  with tempfile.TemporaryDirectory() as folder:
   service=QualityService(folder,MagicMock())
   try:
    path=conversations(Path(folder)/'input/sample.xlsx');book=load_workbook(path);ws=book['개요'];ws['J1']='결과'
    for row,turn,ending,result in [(2,2,'상담사 연결','완료'),(3,4,'보이는 ARS 연결','미완료')]:ws.cell(row,5,turn);ws.cell(row,6,ending);ws.cell(row,7,'수리');ws.cell(row,10,result)
    book.save(path);book.close()
    run=service.new_run('2026-12-31','v9');service.repo.update(run['id'],input_path='input/sample.xlsx',status='complete',analysis_kind='daily',stats=json.dumps(dict(total=2,bad=1)),total=2)
    value=service.get('overview-statistics',{'id':[run['id']]},True)
    self.assertEqual(value['turns']['average'],3)
    series=cumulative(service.repo)['days'][0]
    self.assertEqual(series['ending_rates']['상담사 연결'],50)
    self.assertEqual(series['result_rates']['완료'],50)
    service.repo.update(run['id'],review_limit=1)
    self.assertEqual(for_run(service.repo,service.repo.run(run['id']))['total'],1)
   finally:service.close()
if __name__=='__main__':unittest.main()
