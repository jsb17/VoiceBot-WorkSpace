import json,secrets,threading,time
from datetime import date,timedelta
import pytest
from customer_ai import report_db,chat_db,chat_answer,chat_service
from customer_ai.chat_db import ChatError
from customer_ai.chat_service import ChatService

def save(sample,day=None):
    value=sample.model_dump(mode='json')
    if day:value['date']=day;value['sources'][0]['published']=day
    report_db.save(value,replace=True)
    return report_db.read(value['date'])

def body(value,revision,**extra):
    return dict(date=value['date'],revision=revision,display_name='질문자',question='이 리포트의 핵심을 알려주세요',selected_text=value['summary'][0],request_id=secrets.token_hex(16),**extra)

def wait(service,result,day,owner='owner-a'):
    end=time.monotonic()+8
    while time.monotonic()<end:
        value=chat_db.read_thread(result['thread_id'],day,owner)
        if all(m['status'] not in ('queued','running') for m in value['messages']):return value
        time.sleep(.02)
    raise AssertionError('chat did not finish')

@pytest.fixture
def connected(monkeypatch):
    monkeypatch.setattr(chat_service,'get_secret',lambda:'synthetic-private-key')
    def complete(config,key,messages,json_output=False):
        data=json.loads(messages[-1]['content'])
        assert key=='synthetic-private-key'
        if 'source_catalog' not in data:return json.dumps({'needs_search':False,'queries':[]})
        ident=data['source_catalog'][0]['id']
        return json.dumps({'answer':'**핵심**\n- 리포트의 내용을 설명합니다. ['+ident+']','citation_ids':[ident]})
    monkeypatch.setattr(chat_answer,'complete',complete)

def test_context_full_report_selection_and_prior_turns_are_saved(sample,connected,monkeypatch):
    value,revision=save(sample);calls=[];original=chat_answer.complete
    def capture(*args,**kwargs):calls.append(json.loads(args[2][-1]['content']));return original(*args,**kwargs)
    monkeypatch.setattr(chat_answer,'complete',capture);service=ChatService()
    try:
        first=service.ask(body(value,revision),'owner-a');one=wait(service,first,value['date'])
        second=service.ask(body(value,revision,thread_id=first['thread_id']),'owner-a');two=wait(service,second,value['date'])
        assert len(two['messages'])==2 and all(m['status']=='complete' for m in two['messages'])
        assert calls[0]['report']['summary']==value['summary'];assert calls[0]['selected_text']==value['summary'][0]
        assert len(calls[2]['previous_conversation'])==1
        raw=json.dumps(two,ensure_ascii=False);assert 'synthetic-private-key' not in raw and 'report_payload' not in raw and 'owner-a' not in raw
        assert two['messages'][0]['sources'][0]['url']==value['sources'][0]['url'];assert 'excerpt' not in two['messages'][0]['sources'][0]
        assert two['thread']['day']==value['date'] and two['thread']['revision']==revision
    finally:service.close()

def test_dates_and_users_never_share_write_context(sample,connected):
    current,rev=save(sample);old,oldrev=save(sample,(date.fromisoformat(current['date'])-timedelta(days=1)).isoformat());service=ChatService()
    try:
        first=service.ask(body(old,oldrev),'owner-a');wait(service,first,old['date'])
        assert service.get('threads',{'date':[current['date']]},'owner-a')['threads']==[]
        with pytest.raises(ChatError):service.get('thread',{'date':[current['date']],'id':[first['thread_id']]},'owner-a')
        with pytest.raises(ChatError) as e:service.ask(body(current,rev,thread_id=first['thread_id']),'owner-a')
        assert e.value.status==409
        with pytest.raises(ChatError) as e:service.ask(body(old,oldrev,thread_id=first['thread_id']),'owner-b')
        assert e.value.status==403
        public=service.get('thread',{'date':[old['date']],'id':[first['thread_id']]},'owner-b');assert public['thread']['mine'] is False
        new=service.ask(body(current,rev),'owner-a');result=wait(service,new,current['date']);assert len(result['messages'])==1
    finally:service.close()

def test_revision_pins_report_even_after_regeneration(sample,connected):
    value,revision=save(sample);service=ChatService()
    try:
        first=service.ask(body(value,revision),'owner-a');wait(service,first,value['date'])
        changed={**value,'summary':['새 리포트 요약']};report_db.save(changed,replace=True);_,newrev=report_db.read(value['date'])
        with pytest.raises(ChatError):service.ask(body(changed,newrev,thread_id=first['thread_id']),'owner-a')
        internal=chat_db.read_thread(first['thread_id'],value['date'],'owner-a',internal=True)
        assert json.loads(internal['thread']['report_payload'])['summary']==value['summary']
        assert report_db.read_revision(value['date'],revision)['summary']==value['summary']
    finally:service.close()

def test_idempotency_avoids_duplicate_model_work(sample,connected,monkeypatch):
    value,rev=save(sample);gate=threading.Event();original=chat_answer.respond;calls=[]
    def blocked(*args):calls.append(1);gate.wait(3);return original(*args)
    monkeypatch.setattr(chat_answer,'respond',blocked);service=ChatService();request=body(value,rev)
    try:
        first=service.ask(request,'owner-a');second=service.ask(request,'owner-a');assert first==second
        with pytest.raises(ChatError):service.ask({**request,'question':'다른 질문'},'owner-a')
        gate.set();result=wait(service,first,value['date']);assert len(result['messages'])==1 and len(calls)==1
    finally:gate.set();service.close()

def test_model_failure_is_persisted_without_losing_question(sample,connected,monkeypatch):
    value,rev=save(sample);monkeypatch.setattr(chat_answer,'complete',lambda *a,**k:'not JSON');service=ChatService()
    try:
        result=service.ask(body(value,rev),'owner-a');view=wait(service,result,value['date'])
        assert view['messages'][0]['status']=='failed' and view['messages'][0]['question']
        assert '형식' in view['messages'][0]['error']
    finally:service.close()

def test_search_uses_existing_collector_and_returns_verified_links(sample,monkeypatch):
    from customer_ai import collector
    value,rev=save(sample);searches=[];contexts=[];url='https://example.com/new-news';ident=chat_answer.source_id(url)
    newsource=sample.sources[0].model_copy(update={'url':__import__('pydantic').HttpUrl(url),'text':'새 자료의 실제 본문 내용입니다.','title':'새 기사'})
    monkeypatch.setattr(collector,'search_queries',lambda q,n:searches.extend(q) or {q[0]:[url]})
    monkeypatch.setattr(collector,'fetch_sources',lambda urls,day,notes:[newsource])
    def llm(config,key,messages,json_output=False):
        data=json.loads(messages[-1]['content']);contexts.append(data)
        return json.dumps({'needs_search':True,'queries':['테스트 에이전트 최근 동향']}) if 'source_catalog' not in data else json.dumps({'answer':'새 자료에 따르면 다음과 같습니다. ['+ident+']','citation_ids':[ident]})
    monkeypatch.setattr(chat_answer,'complete',llm)
    answer,refs=chat_answer.respond({},'key',value,{'selected_text':'선택 문장','question':'최근 상황은?'},[],lambda s:None)
    assert searches and refs[0]['url']==url and refs[0]['kind']=='search';assert contexts[1]['search_performed']

def test_fake_citations_are_not_saved_as_answers(sample,monkeypatch):
    value,_=save(sample);responses=iter([json.dumps({'needs_search':False}),json.dumps({'answer':'근거 없음','citation_ids':['Ldeadbeef00']})]);monkeypatch.setattr(chat_answer,'complete',lambda *a,**kw:next(responses))
    with pytest.raises(ValueError,match='출처'):chat_answer.respond({},'key',value,{'question':'질문','selected_text':'선택'},[],lambda s:None)

def test_restart_marks_pending_answers_and_keeps_completed_history(sample,connected):
    value,rev=save(sample);request=body(value,rev);request.update(day=request.pop('date'))
    receipt,_=chat_db.reserve('owner-a',request,value);service=ChatService()
    try:
        view=chat_db.read_thread(receipt['thread_id'],value['date'],'owner-a');assert view['messages'][0]['status']=='failed';assert '재시작' in view['messages'][0]['error']
    finally:service.close()
