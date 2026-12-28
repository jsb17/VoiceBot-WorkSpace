import json
from unittest.mock import Mock
import pytest
import report_api
from customer_ai import mailer,report_db


def account(**extra):
    return {**mailer.DEFAULTS,'sender':'fixture@naver.com','recipients':['one@lge.com'],**extra}


def test_naver_sender_and_valid_recipient_addresses_of_any_domain():
    value=mailer.validate(account(recipients=['ONE@LGE.COM','one@lge.com']))
    assert value['sender']=='fixture@naver.com' and value['username']=='fixture@naver.com'
    assert value['recipients']==['one@lge.com']
    for sender in ('x@gmail.com','x@lge.com','x@naver.com.attacker.invalid','Name <x@naver.com>'):
        with pytest.raises(ValueError):mailer.validate(account(sender=sender))
    for recipient in ('x@gmail.com','x@naver.com','x@example.org','x@sub.lge.com'):
        assert mailer.validate(account(recipients=[recipient]))['recipients']==[recipient]
    for recipient in ('not-an-email','x@@example.com','x@invalid','x@lge.com\nBcc:y@gmail.com'):
        with pytest.raises(ValueError):mailer.validate(account(recipients=[recipient]))


def test_api_cannot_override_naver_host_port_security():
    for patch in ({'host':'evil.invalid'},{'port':587},{'security':'starttls'},{'provider':'gmail'}):
        with pytest.raises(ValueError):mailer.validate(account(**patch))


def test_old_company_settings_migrate_disabled_and_do_not_use_old_secret(monkeypatch):
    report_db.save_state('mail-settings',{'enabled':True,'host':'old.internal','port':587,'security':'starttls','sender':'old@lge.com','username':'old','recipients':['one@lge.com']})
    getter=Mock(return_value='old-secret');monkeypatch.setattr(mailer,'get_secret',getter)
    result=mailer.Mailer().settings()
    assert result['provider']=='naver' and result['host']=='smtp.naver.com' and result['port']==465
    assert not result['enabled'] and not result['password_saved'] and result['sender']==''
    getter.assert_not_called()


def test_secrets_are_bound_to_naver_account(monkeypatch):
    getter=Mock(return_value='secret');setter=Mock()
    monkeypatch.setattr(mailer,'get_secret',getter);monkeypatch.setattr(mailer,'set_secret',setter)
    engine=mailer.Mailer();result=engine.save(account(password='fixture-app-password'))
    setter.assert_called_once_with('fixture-app-password','smtp-naver:fixture@naver.com')
    assert 'fixture-app-password' not in json.dumps(result)
    assert 'fixture-app-password' not in json.dumps(report_db.read_state('mail-settings'))
    engine.save(account(sender='other@naver.com',enabled=True))
    assert getter.call_args.args==('smtp-naver:other@naver.com',)


def test_tampered_invalid_recipient_never_reaches_smtp(sample,monkeypatch):
    send=Mock();monkeypatch.setattr(mailer,'transport',send)
    report_db.save_state('mail-settings',account(enabled=True,recipients=['one@lge.com','invalid-address']))
    mailer.Mailer().deliver(sample.model_dump(mode='json'),'fixture')
    send.assert_not_called()
    with pytest.raises(ValueError):mailer.build_message(sample.model_dump(mode='json'),'fixture@naver.com','invalid-address','<fixture@naver.com>')


def test_connection_check_authenticates_without_sending_or_saving(monkeypatch):
    smtp=Mock();connect=Mock(return_value=smtp);setter=Mock()
    monkeypatch.setattr(mailer,'transport',connect);monkeypatch.setattr(mailer,'set_secret',setter)
    result=mailer.Mailer().check(account(password='fixture-only'))
    assert result['ok'];smtp.send_message.assert_not_called();smtp.sendmail.assert_not_called()
    smtp.quit.assert_called_once();setter.assert_not_called()
    assert report_db.read_state('mail-settings') is None


def test_connection_error_does_not_expose_smtp_message(monkeypatch):
    import smtplib
    monkeypatch.setattr(mailer,'transport',Mock(side_effect=smtplib.SMTPAuthenticationError(535,b'private-password-response')))
    with pytest.raises(ValueError) as caught:mailer.Mailer().check(account(password='fixture-only'))
    assert 'private-password-response' not in str(caught.value)


def test_connection_api_is_server_only(monkeypatch):
    service=report_api.ReportService()
    with pytest.raises(report_api.ReportError):service.post('mail/check',account(password='fixture-only'),False)


def setup_real_test(monkeypatch,enabled=False):
    monkeypatch.setattr(mailer,'get_secret',lambda name:'fixture-app-password')
    report_db.save_state('mail-settings',account(enabled=enabled))
    today=mailer.now().date().isoformat()
    report_db.save({'date':today,'title':'가상 테스트 리포트','summary':['화면 검증용 가상 요약입니다.']})
    smtp=Mock();smtp.send_message.return_value={}
    connect=Mock(return_value=smtp);monkeypatch.setattr(mailer,'transport',connect)
    return mailer.Mailer(),smtp,connect


def test_actual_test_button_sends_one_simple_mail_even_when_automatic_off(monkeypatch):
    engine,smtp,connect=setup_real_test(monkeypatch)
    result=engine.send_test({'recipient':'one@lge.com','request_id':'test-request-00000001'})
    assert result['ok'] and result['status']=='sent'
    smtp.send_message.assert_called_once()
    message=smtp.send_message.call_args.args[0]
    assert message['To']=='one@lge.com' and message['Cc'] is None and message['Bcc'] is None
    assert message['Subject'].startswith('[데일리 리포트] 고객 AI Agent 최근 소식') and '테스트' not in message['Subject'] and 'fixture-app-password' not in message.as_string()
    assert smtp.send_message.call_args.kwargs['to_addrs']==['one@lge.com']
    assert not engine.settings()['enabled']
    with report_db.connect() as db:
        assert db.execute('SELECT COUNT(*) FROM mail_deliveries').fetchone()[0]==0
        assert db.execute('SELECT COUNT(*) FROM mail_test_deliveries').fetchone()[0]==1


def test_repeated_test_request_checks_result_without_resending(monkeypatch):
    engine,smtp,_=setup_real_test(monkeypatch)
    body={'recipient':'one@lge.com','request_id':'test-request-00000002'}
    first=engine.send_test(body);second=engine.send_test(body)
    assert first==second and smtp.send_message.call_count==1


def test_test_send_rejects_outside_unregistered_and_invalid_request(monkeypatch):
    engine,_,connect=setup_real_test(monkeypatch)
    for body in ({'recipient':'outside@gmail.com','request_id':'test-request-00000003'},
                 {'recipient':'notregistered@lge.com','request_id':'test-request-00000003'},
                 {'recipient':'one@lge.com','request_id':'short'}):
        with pytest.raises(ValueError):engine.send_test(body)
    connect.assert_not_called()


def test_test_delivery_does_not_consume_daily_report_send(sample,monkeypatch):
    engine,smtp,_=setup_real_test(monkeypatch,enabled=True)
    engine.send_test({'recipient':'one@lge.com','request_id':'test-request-00000004'})
    engine.deliver(sample.model_dump(mode='json'),'revision')
    assert smtp.send_message.call_count==2
    with report_db.connect() as db:
        assert db.execute('SELECT COUNT(*) FROM mail_deliveries').fetchone()[0]==1
        assert db.execute('SELECT COUNT(*) FROM mail_test_deliveries').fetchone()[0]==1


def test_ambiguous_delivery_is_not_resent_and_error_is_sanitized(monkeypatch):
    engine,smtp,_=setup_real_test(monkeypatch)
    smtp.send_message.side_effect=ConnectionResetError('private-body-response')
    body={'recipient':'one@lge.com','request_id':'test-request-00000005'}
    value=engine.send_test(body)
    assert value['status']=='uncertain' and not value['ok']
    assert engine.send_test(body)['status']=='uncertain'
    assert smtp.send_message.call_count==1
    assert 'private-body-response' not in json.dumps(engine.settings())


def test_multiple_test_clicks_with_new_ids_are_throttled(monkeypatch):
    engine,smtp,_=setup_real_test(monkeypatch)
    engine.send_test({'recipient':'one@lge.com','request_id':'test-request-00000006'})
    with pytest.raises(ValueError,match='30초'):
        engine.send_test({'recipient':'one@lge.com','request_id':'test-request-00000007'})
    assert smtp.send_message.call_count==1


def test_test_api_server_only_and_saved_password_required(monkeypatch):
    service=report_api.ReportService()
    with pytest.raises(report_api.ReportError):service.post('mail/test',{'recipient':'one@lge.com','request_id':'test-request-00000008'},False)
    engine,_,connect=setup_real_test(monkeypatch)
    monkeypatch.setattr(mailer,'get_secret',lambda name:'')
    with pytest.raises(ValueError,match='비밀번호'):
        engine.send_test({'recipient':'one@lge.com','request_id':'test-request-00000008'})
    connect.assert_not_called()


def test_token_cannot_be_reused_for_another_recipient(monkeypatch):
    engine,smtp,_=setup_real_test(monkeypatch)
    report_db.save_state('mail-settings',account(recipients=['one@lge.com','two@lge.com']))
    engine.send_test({'recipient':'one@lge.com','request_id':'test-request-00000009'})
    with pytest.raises(ValueError,match='다릅니다'):
        engine.send_test({'recipient':'two@lge.com','request_id':'test-request-00000009'})
    assert smtp.send_message.call_count==1
