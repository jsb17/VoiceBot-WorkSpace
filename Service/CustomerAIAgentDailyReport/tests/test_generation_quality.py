import json
import pytest
from customer_ai import llm
from customer_ai.config import data_dir


def test_schema_and_source_constraints_are_sent_before_first_attempt(sample, monkeypatch):
    received=[]
    def complete(config,key,messages,**kwargs):
        received.extend(messages)
        return json.dumps(sample.model_dump(mode='json'))
    monkeypatch.setattr(llm,'complete',complete)
    result=llm.generate({},'never-log-this-key',sample.sources,[],sample.date,'local')
    schema=json.loads(received[1]['content'].split('JSON_SCHEMA:\n')[1])
    assert schema['$defs']['GeneratedFact']['properties']['evidence']['maxLength']==160
    assert schema['$defs']['GeneratedRecommendation']['properties']['action']['maxLength']==240
    context=json.loads(received[2]['content'])
    assert context['sources'][0]['updates_allowed_companies']==sample.sources[0].agent_names
    assert result.title==sample.title
    log=(data_dir()/'logs/generation.log').read_text(encoding='utf-8')
    assert 'validation_passed' in log and 'never-log-this-key' not in log
    assert sample.sources[0].text not in log


def test_semantic_failure_is_repaired_with_specific_item(sample, monkeypatch):
    bad=sample.model_dump(mode='json');bad['updates'][0]['evidence']='Not in the source document.'
    received=[]
    def complete(config,key,messages,**kwargs):
        received.append(list(messages))
        return json.dumps(bad if len(received)==1 else sample.model_dump(mode='json'))
    monkeypatch.setattr(llm,'complete',complete)
    result=llm.generate({},'fake',sample.sources,[],sample.date,'local')
    assert len(received)==2 and result.updates[0].evidence==sample.updates[0].evidence
    assert 'updates[0]' in received[1][-1]['content']
    assert '출처 원문' in received[1][-1]['content']


def test_failed_repair_preserves_precise_field_and_redacts_input(sample, monkeypatch):
    bad=sample.model_dump(mode='json');bad['recommendations'][0]['action']='sensitive-model-text'*40
    monkeypatch.setattr(llm,'complete',lambda *a,**k:json.dumps(bad))
    with pytest.raises(llm.GenerationValidationError) as error:
        llm.generate({},'secret-test-key',sample.sources,[],sample.date,'local')
    assert error.value.issues[0]['field']=='recommendations.0.action'
    assert 'recommendations.0.action' in str(error.value)
    log=(data_dir()/'logs/generation.log').read_text(encoding='utf-8')
    assert log.count('validation_failed')==2
    assert 'sensitive-model-text' not in log and 'secret-test-key' not in log
    assert 'input' not in log


def test_bad_json_gets_repair_instead_of_crash(sample, monkeypatch):
    replies=iter(['{"title":',json.dumps(sample.model_dump(mode='json'))])
    monkeypatch.setattr(llm,'complete',lambda *a,**k:next(replies))
    assert llm.generate({},'fake',sample.sources,[],sample.date,'local').title==sample.title


def test_old_sources_are_explicitly_background_only(sample, monkeypatch):
    from datetime import timedelta
    source=sample.sources[0].model_copy(update={'published':sample.date-timedelta(days=10)})
    captured=[]
    def complete(config,key,messages,**kwargs):
        captured.append(json.loads(messages[2]['content']))
        return json.dumps({'title':'No recent facts','summary':['No recent facts verified'],
                           'updates':[],'responses':[],'recommendations':[]})
    monkeypatch.setattr(llm,'complete',complete)
    llm.generate({},'fake',[source],[],sample.date,'local')
    item=captured[0]['sources'][0]
    assert item['updates_allowed_companies']==[] and item['allowed_fact_statuses']==['배경']
