from datetime import datetime
from unittest.mock import Mock
import json
import smtplib
import threading

import pytest
import report_api
from customer_ai import config, mailer, report_db
from customer_ai.storage import save_report


def configured(monkeypatch):
    monkeypatch.setattr(mailer,'get_secret',lambda name:'smtp-test-password')
    value={**mailer.DEFAULTS,'enabled':True,'host':'smtp.naver.com','sender':'sender@naver.com',
           'username':'sender@naver.com','recipients':['one@lge.com','two@lge.com']}
    mailer.Mailer().save(value)
    return value


def deliveries():
    with report_db.connect() as db:
        mailer.delivery_schema(db)
        return db.execute('SELECT recipient,status FROM mail_deliveries ORDER BY recipient').fetchall()


def test_validation_deduplicates_and_rejects_injection():
    assert mailer.validate({**mailer.DEFAULTS,'recipients':['ONE@lge.com','one@lge.com']})['recipients']==['one@lge.com']
    for value in ({'sender':'x@example.com\nBcc:y@example.com'}, {'port':False},
                  {'security':'none'},{'host':'https://smtp.naver.com'},{'enabled':True},
                  {'recipients':['x@example.com\r\nBcc:y@example.com']}):
        with pytest.raises(ValueError):mailer.validate({**mailer.DEFAULTS,**value})


def test_secret_names_are_isolated_from_api_key(monkeypatch):
    monkeypatch.setenv('VOICEBOT_DAILY_REPORT_API_KEY','llm-only')
    monkeypatch.setenv('VOICEBOT_REPORT_SMTP_PASSWORD','smtp-only')
    assert config.get_secret()=='llm-only'
    assert config.get_secret('smtp')=='smtp-only'


def test_server_only_settings_and_no_secret_leak(monkeypatch):
    configured(monkeypatch)
    monkeypatch.setattr(report_api,'get_secret',lambda:'llm-test-secret')
    service=report_api.ReportService()
    employee=service.get('mail',{},False)
    assert employee['sender']=='sender@naver.com' and employee['recipients']==['one@lge.com','two@lge.com']
    assert not {'password_saved','secret_error','host','username','deliveries'}.intersection(employee)
    with pytest.raises(report_api.ReportError):service.post('mail',{},False)
    with pytest.raises(report_api.ReportError):service.post('mail/retry',{},False)
    public=json.dumps(service.status(False))
    assert 'smtp-test-password' not in public and 'one@lge.com' not in public
    assert service.status(False)['mail']['recipient_count']==2
    assert 'smtp-test-password' not in json.dumps(service.get('mail',{},True))


def test_individual_messages_concise_news_no_collection_info(sample):
    value=sample.model_dump(mode='json');value['summary']=['<script>bad()</script>']
    value['collection_notes']=['internal collection data']
    message=mailer.build_message(value,'sender@naver.com','one@lge.com','<test@example.com>')
    html=message.get_body(preferencelist=('html',)).get_content()
    assert message['To']=='one@lge.com' and message['Bcc'] is None
    assert 'internal collection data' not in html and '<script>' not in html
    assert '&lt;script&gt;' in html and sample.updates[0].detail in html
    assert sample.recommendations[0].action not in html
    assert str(sample.sources[0].url) in html


def test_disabled_no_delivery_and_success_only_once_per_day_even_new_revision(sample,monkeypatch):
    smtp=Mock();smtp.send_message.return_value={}
    send=Mock(return_value=smtp);monkeypatch.setattr(mailer,'transport',send)
    engine=mailer.Mailer();value=sample.model_dump(mode='json')
    engine.deliver(value,'v1');assert not send.called
    configured(monkeypatch)
    engine.deliver(value,'v1');engine.deliver(value,'v2')
    # A new engine simulates a restarted server. A new revision is not a resend.
    mailer.Mailer().deliver(value,'v3')
    assert smtp.send_message.call_count==1
    assert deliveries()==[('one@lge.com','sent'),('two@lge.com','sent')]
    assert smtp.send_message.call_args_list[0].kwargs['to_addrs']==['one@lge.com','two@lge.com']


def test_off_after_batch_submission_prevents_later_batches(sample,monkeypatch):
    value=configured(monkeypatch);smtp=Mock()
    def stop(*a,**k):report_db.save_state('mail-settings',{**value,'enabled':False});return {}
    smtp.send_message.side_effect=stop;monkeypatch.setattr(mailer,'transport',lambda *a:smtp)
    mailer.Mailer().deliver(sample.model_dump(mode='json'),'revision')
    assert smtp.send_message.call_count==1


def test_failures_and_unknown_are_persisted_no_automatic_resend(sample,monkeypatch):
    configured(monkeypatch);smtp=Mock()
    smtp.send_message.side_effect=ConnectionResetError('private-response-must-not-leak')
    monkeypatch.setattr(mailer,'transport',lambda *a:smtp)
    engine=mailer.Mailer();value=sample.model_dump(mode='json')
    engine.deliver(value,'v1');engine.deliver(value,'v1')
    assert smtp.send_message.call_count==1
    assert all(status=='uncertain' for _,status in deliveries())
    assert 'private-response' not in json.dumps(engine.settings())
    monkeypatch.setattr(engine,'start_due',Mock());engine.retry_failed()
    assert len(deliveries())==2 # Unknown deliveries cannot be automatically retried.


def test_auth_failure_can_be_explicitly_retried_without_duplicate_success(sample,monkeypatch):
    configured(monkeypatch)
    fail=Mock(side_effect=smtplib.SMTPAuthenticationError(535,b'secret-server-text'))
    monkeypatch.setattr(mailer,'transport',fail)
    engine=mailer.Mailer();engine.deliver(sample.model_dump(mode='json'),'v1')
    assert all(status=='failed' for _,status in deliveries())
    monkeypatch.setattr(engine,'start_due',Mock());engine.retry_failed();assert deliveries()==[]


def test_scheduler_waits_for_publish_and_only_today(sample,monkeypatch):
    configured(monkeypatch);save_report(sample)
    current=sample.generated_at.replace(hour=8,minute=59)
    monkeypatch.setattr(mailer,'now',lambda:current)
    engine=mailer.Mailer();engine.deliver=Mock()
    engine.start_due({'notify_time':'09:00'});assert not engine.deliver.called
    current=current.replace(hour=9,minute=0)
    finished=threading.Event()
    engine.deliver=Mock(side_effect=lambda *a:finished.set())
    engine.start_due({'notify_time':'09:00'});assert finished.wait(3)


def test_mail_runs_even_auto_generation_is_off(monkeypatch):
    monkeypatch.setattr(report_api,'get_secret',lambda:'')
    service=report_api.ReportService();service.mailer.start_due=Mock()
    service.tick();service.mailer.start_due.assert_called_once()


def test_naver_uses_verified_ssl_and_never_falls_back(monkeypatch):
    smtp=Mock();ssl_connect=Mock(return_value=smtp);insecure_connect=Mock()
    monkeypatch.setattr(smtplib,'SMTP_SSL',ssl_connect);monkeypatch.setattr(smtplib,'SMTP',insecure_connect)
    value={**mailer.DEFAULTS,'sender':'sender@naver.com'}
    assert mailer.transport(value,'password') is smtp
    assert ssl_connect.call_args.args==('smtp.naver.com',465)
    assert ssl_connect.call_args.kwargs['context'].check_hostname
    smtp.login.assert_called_once_with('sender@naver.com','password');insecure_connect.assert_not_called()
    ssl_connect.side_effect=OSError('blocked')
    with pytest.raises(OSError):mailer.transport(value,'password')
    insecure_connect.assert_not_called()


def test_password_stored_in_keyring_not_settings_or_database(monkeypatch):
    setter=Mock();monkeypatch.setattr(mailer,'set_secret',setter)
    monkeypatch.setattr(mailer,'get_secret',lambda name:'stored')
    value={**mailer.DEFAULTS,'sender':'sender@naver.com','password':'test-smtp-secret'}
    engine=mailer.Mailer();engine.save(value)
    setter.assert_called_once_with('test-smtp-secret','smtp-naver:sender@naver.com')
    assert 'test-smtp-secret' not in json.dumps(report_db.read_state('mail-settings'))
    assert 'test-smtp-secret' not in json.dumps(engine.settings())
