from datetime import datetime,timedelta,timezone
from unittest.mock import Mock
import pytest
from customer_ai import mailer,report_db
from customer_ai.summary_mail import build_test_summary,summary_items,report_url

def configure(monkeypatch,report=True):
    monkeypatch.setattr(mailer,'get_secret',lambda _: 'synthetic-app-password')
    report_db.save_state('mail-settings',{**mailer.DEFAULTS,'sender':'test@naver.com','recipients':['test@lge.com']})
    day=mailer.now().date().isoformat()
    value={'date':day,'title':'화면 확인용 가상 리포트','summary':['가상 요약 첫 번째 내용입니다.','가상 요약 두 번째 내용입니다.'],
           'updates':[{'detail':'NEVER_INCLUDE_FULL_UPDATE'}],'sources':[{'text':'NEVER_INCLUDE_SOURCE_TEXT'}],
           'recommendations':[{'action':'NEVER_INCLUDE_FULL_RECOMMENDATION'}]}
    if report:report_db.save(value)
    smtp=Mock();smtp.send_message.return_value={};connect=Mock(return_value=smtp);monkeypatch.setattr(mailer,'transport',connect)
    return mailer.Mailer(),value,smtp,connect

def test_today_summary_html_plaintext_font_and_service_link(monkeypatch):
    engine,report,smtp,_=configure(monkeypatch)
    from customer_ai import llm
    llm_call=Mock(side_effect=AssertionError('No model needed'));monkeypatch.setattr(llm,'complete',llm_call)
    result=engine.send_test({'recipient':'test@lge.com','request_id':'summary-test-00000001'});assert result['ok']
    message=smtp.send_message.call_args.args[0];plain=message.get_body(preferencelist=('plain',)).get_content();html=message.get_body(preferencelist=('html',)).get_content()
    assert report['date'] in message['Subject'] and '테스트' not in message['Subject']
    assert 'http://10.166.102.176:8080/customer-ai-report/report?date='+report['date'] in plain
    assert '맑은 고딕' in html and 'Malgun Gothic' in html and 'line-height:26px' in html
    assert '\n\n' in plain and '가상 요약 첫 번째 내용입니다.' in html
    assert all(text not in plain+html for text in ('NEVER_INCLUDE','synthetic-app-password'))
    assert not list(message.iter_attachments());llm_call.assert_not_called()

def test_missing_today_report_does_not_send_or_create_delivery_record(monkeypatch):
    engine,report,smtp,connect=configure(monkeypatch,False)
    yesterday=(mailer.now().date()-timedelta(days=1)).isoformat();report_db.save({**report,'date':yesterday})
    with pytest.raises(ValueError,match='오늘 리포트'):engine.send_test({'recipient':'test@lge.com','request_id':'summary-test-00000002'})
    connect.assert_not_called();smtp.send_message.assert_not_called()
    with report_db.connect() as db:
        mailer.delivery_schema(db);assert db.execute('SELECT COUNT(*) FROM mail_test_deliveries').fetchone()[0]==0

def test_empty_summary_blocks_smtp(monkeypatch):
    engine,report,_,connect=configure(monkeypatch,False);report_db.save({**report,'summary':[' ','']})
    with pytest.raises(ValueError,match='요약'):engine.send_test({'recipient':'test@lge.com','request_id':'summary-test-00000003'})
    connect.assert_not_called()

def test_summary_is_bounded_and_html_is_escaped(monkeypatch):
    _,report,_,_=configure(monkeypatch)
    report['title']='<script>do_not_run()</script>'
    report['summary']=['<img src=x onerror=alert(1)>','A'*600,'third','fourth']
    message=build_test_summary(report,'test@naver.com','test@lge.com','<test@naver.com>');html=message.get_body(preferencelist=('html',)).get_content()
    assert '<script>' not in html and '<img src=x' not in html and '&lt;img' in html
    assert len(summary_items(report))==3 and len(summary_items(report)[1])==320
    assert 'fourth' not in html and '…' in html

def test_url_uses_server_config_not_request_or_localhost(monkeypatch):
    monkeypatch.setenv('VOICEBOT_WORKSPACE_PUBLIC_URL','https://workspace.example.com')
    assert report_url('2026-12-24')=='https://workspace.example.com/customer-ai-report/report?date=2026-12-24'
    for base in ('javascript:alert(1)','http://localhost:8080','http://user:password@example.com','https://example.com?token=x'):
        monkeypatch.setenv('VOICEBOT_WORKSPACE_PUBLIC_URL',base)
        with pytest.raises(ValueError):report_url('2026-12-24')

def test_reading_today_uses_korean_calendar_day(monkeypatch):
    engine,report,smtp,_=configure(monkeypatch,False)
    korea_midnight=datetime(2026,12,24,0,3,tzinfo=timezone(timedelta(hours=9)))
    monkeypatch.setattr(mailer,'now',lambda:korea_midnight)
    report_db.save({**report,'date':'2026-12-24'})
    engine.send_test({'recipient':'test@lge.com','request_id':'summary-test-00000004'})
    assert '2026-12-24' in smtp.send_message.call_args.args[0]['Subject']
