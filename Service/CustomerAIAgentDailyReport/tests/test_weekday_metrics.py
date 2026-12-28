from datetime import datetime,date
from unittest.mock import Mock
import json
import pytest
import report_api
from customer_ai.config import KST
from customer_ai.audience import validate_metric
from customer_ai import mailer

@pytest.mark.parametrize('day',[26,27])
def test_weekend_skips_generation_and_automatic_mail(day,monkeypatch):
    monkeypatch.setattr(report_api,'now',lambda:datetime(2026,12,day,12,tzinfo=KST))
    service=report_api.ReportService();service.mailer.start_due=Mock();service.begin=Mock()
    monkeypatch.setattr(report_api,'load_config',lambda:{'auto_generate_enabled':True,'generate_time':'00:01'})
    service.tick();service.begin.assert_not_called();service.mailer.start_due.assert_not_called()

@pytest.mark.parametrize('day',[21,22,23,24,25])
def test_all_five_weekdays_still_schedule(day,monkeypatch):
    monkeypatch.setattr(report_api,'now',lambda:datetime(2026,12,day,12,tzinfo=KST))
    service=report_api.ReportService();service.mailer.start_due=Mock();service.begin=Mock();service.read=lambda d:(None,None)
    monkeypatch.setattr(report_api,'load_config',lambda:{'auto_generate_enabled':True,'generate_time':'00:01'})
    monkeypatch.setattr(report_api,'get_secret',lambda:'synthetic-key')
    service.tick();service.begin.assert_called_once();service.mailer.start_due.assert_called_once()

def test_mailer_itself_blocks_weekend_before_delivery(monkeypatch):
    monkeypatch.setattr(mailer,'now',lambda:datetime(2026,12,26,12,tzinfo=KST))
    monkeypatch.setattr(mailer,'settings',lambda:{'enabled':True})
    monkeypatch.setattr(mailer,'validate',lambda c:c)
    read=Mock(side_effect=AssertionError('Weekend must not read/send today report'))
    monkeypatch.setattr(mailer.report_db,'read',read)
    mailer.Mailer().start_due({'notify_time':'00:01'});read.assert_not_called()

@pytest.mark.parametrize('metric,label,value,unit',[
 ('installations','앱 설치자 수',1750000,'명'),('downloads','다운로드 수',1750000,'회'),
 ('wau','주간 사용자',1750000,'명'),('mau','월간 활성 이용자',1750000,'명'),
 ('dau','일간 사용자',1750000,'명')])
def test_each_metric_keeps_its_own_unit_and_date(metric,label,value,unit):
    quote=f'테스트AI의 국내 {label}는 이달 7일 기준 175만{unit}이다.'
    s={'text':quote,'published':'2026-12-08'}
    m={'agent':'테스트AI','metric':metric,'value':value,'unit':unit,'scope':'국내','observed_on':'2026-12-07','source_id':'S1','evidence':quote}
    assert validate_metric(m,{'S1':s},{'테스트AI'},date(2026,12,28)).value==value
    with pytest.raises(ValueError):validate_metric({**m,'metric':'subscribers'}, {'S1':s},{'테스트AI'},date(2026,12,28))

def test_compound_korean_counts_and_previous_month():
    quote='테스트AI 국내 일간 사용자는 지난달 2일 기준 2만3000명이다.'
    m={'agent':'테스트AI','metric':'dau','value':23000,'scope':'국내','observed_on':'2026-11-02','source_id':'S1','evidence':quote}
    assert validate_metric(m,{'S1':{'text':quote,'published':'2026-12-08'}},{'테스트AI'},date(2026,12,28)).value==23000

def test_separate_extraction_rejects_hallucinated_count_without_failing_news(monkeypatch):
    from customer_ai import llm
    from customer_ai.models import Source
    from customer_ai.audience_extraction import extract_metrics
    quote='테스트AI 국내 DAU는 12월 20일 기준 3만명이다.'
    source=Source(id='S1',title='synthetic',url='https://example.com/a',published=date(2026,12,21),retrieved_at=datetime(2026,12,28,tzinfo=KST),text=quote,agent_names=['테스트AI'])
    metric={'agent':'테스트AI','metric':'dau','value':30000,'scope':'국내','observed_on':'2026-12-20','source_id':'S1','evidence':quote}
    monkeypatch.setattr(llm,'complete',lambda *a,**kw:json.dumps({'audience_metrics':[metric,{**metric,'value':999999}]}))
    assert len(extract_metrics({},'synthetic',[source],date(2026,12,28)))==1
    monkeypatch.setattr(llm,'complete',Mock(side_effect=TimeoutError()))
    assert extract_metrics({},'synthetic',[source],date(2026,12,28))==[]
