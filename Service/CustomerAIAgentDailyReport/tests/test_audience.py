from datetime import date,datetime,timezone
import json
import pytest
from customer_ai.audience import AudienceMetric,validate_metric,select_metrics,history
from customer_ai import report_db

DAY=date(2026,12,23)
def fixture(quote='테스트AI의 국내 가입자 수는 2026년 12월 20일 기준 120만명이다.'):
    source={'id':'M1','title':'Synthetic test only','url':'https://example.com/metrics','published':'2026-12-21','text':quote,'agent_names':['테스트AI']}
    metric={'agent':'테스트AI','metric':'subscribers','value':1200000,'observed_on':'2026-12-20','date_basis':'observation','scope':'국내','qualifier':'reported','source_id':'M1','evidence':quote}
    return source,metric

def test_grounded_count_unit_date_and_region():
    source,m=fixture();assert validate_metric(m,{'M1':source},{'테스트AI'},DAY).value==1200000
    for field,value in [('value',1200001),('scope','글로벌'),('observed_on','2026-12-19'),('agent','다른AI'),('source_id','bad')]:
        with pytest.raises(ValueError):validate_metric({**m,field:value},{'M1':source},{'테스트AI','다른AI'},DAY)
    with pytest.raises(ValueError):validate_metric({**m,'value':True},{'M1':source},{'테스트AI'},DAY)

@pytest.mark.parametrize('quote',['테스트AI의 국내 월간 활성 이용자 수(MAU)는 120만명이다.','테스트AI의 국내 다운로드 수는 120만명이다.','테스트AI의 국내 유료 가입자 수는 120만명이다.'])
def test_mau_downloads_and_paid_subscribers_are_not_total_members(quote):
    source,m=fixture(quote);m.update(date_basis='publication',observed_on=source['published'])
    with pytest.raises(ValueError):validate_metric(m,{'M1':source},{'테스트AI'},DAY)

def test_dau_requires_observation_date_not_publication_date():
    source,m=fixture('테스트AI의 국내 DAU는 12월 20일 기준 3만명이다.');m.update(metric='dau',value=30000)
    assert validate_metric(m,{'M1':source},{'테스트AI'},DAY).value==30000
    with pytest.raises(ValueError):validate_metric({**m,'date_basis':'publication','observed_on':source['published']},{'M1':source},{'테스트AI'},DAY)
    source,m=fixture('테스트AI의 국내 DAU는 3만명이다.');m.update(metric='dau',value=30000)
    with pytest.raises(ValueError):validate_metric(m,{'M1':source},{'테스트AI'},DAY)

def test_nearby_other_metric_does_not_validate_wrong_dau():
    source,m=fixture('테스트AI의 국내 가입자 수는 120만명, DAU는 12월 20일 기준 3만명이다.');m.update(metric='dau',value=1200000)
    with pytest.raises(ValueError):validate_metric(m,{'M1':source},{'테스트AI'},DAY)
    m['value']=30000;assert validate_metric(m,{'M1':source},{'테스트AI'},DAY).value==30000

def test_qualifiers_and_independent_metric_rejection():
    source,m=fixture('테스트AI의 국내 가입자 수는 12월 20일 기준 약 120만명이다.');m['qualifier']='approx'
    assert validate_metric(m,{'M1':source},{'테스트AI'},DAY).qualifier=='approx'
    valid,rejected=select_metrics([m,{**m,'value':999},m],{'M1':source},{'테스트AI'},DAY);assert len(valid)==1 and rejected==1

def test_history_deduplicates_revisions_and_filters_future_observations():
    source,m=fixture();report={'date':'2026-12-21','summary':['test'],'eligible_agents':['테스트AI'],'sources':[source],'audience_metrics':[m]}
    report_db.save(report);report_db.save({**report,'title':'revised'},replace=True)
    report_db.save({**report,'date':'2026-12-22'})
    rows=history(report_db,'2026-12-23')['points'];assert len(rows)==1;assert rows[0]['value']==1200000;assert rows[0]['source']['url']=='https://example.com/metrics'
    assert history(report_db,'2026-12-19')['points']==[]

def test_invalid_optional_metrics_do_not_trigger_second_llm_call(sample,monkeypatch):
    from customer_ai import llm
    source,m=fixture();sample.sources.append(__import__('customer_ai.models',fromlist=['Source']).Source(**source,retrieved_at=datetime.now(timezone.utc)))
    raw={'title':'synthetic','summary':['synthetic'],'updates':[],'responses':[],'recommendations':[],'audience_metrics':[{**m,'value':999}]}
    calls=[]
    monkeypatch.setattr(llm,'complete',lambda *a,**k:(calls.append(1) or json.dumps(raw)))
    report=llm.generate({},'synthetic',sample.sources,[],sample.date,'local');assert report.audience_metrics==[];assert len(calls)==1
