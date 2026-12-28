from datetime import datetime
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock
import threading,json
import pytest
import report_api
from customer_ai import mailer,report_db,config

def account(**extra):
    return {**mailer.DEFAULTS,'sender':'fixture@naver.com','recipients':['one@lge.com'],**extra}

def test_employee_public_settings_never_read_credential_store(monkeypatch):
    report_db.save_state('mail-settings',account(send_time='10:15'))
    getter=Mock(side_effect=AssertionError('Public read must not access SMTP credentials'))
    monkeypatch.setattr(mailer,'get_secret',getter)
    service=report_api.ReportService();value=service.get('mail',{},False)
    assert value['effective_send_time']=='10:15' and value['sender']=='fixture@naver.com'
    assert set(value)=={'enabled','sender','recipients','send_time','effective_send_time','recipient_revision'}
    getter.assert_not_called()

def test_staff_and_admin_see_the_same_sender_time_and_recipient_list(monkeypatch):
    report_db.save_state('mail-settings',account(send_time='10:15',recipients=['one@lge.com','two@lge.com']))
    monkeypatch.setattr(mailer,'get_secret',lambda *a:None)
    service=report_api.ReportService()
    admin=service.get('mail',{},True);employee=service.get('mail',{},False)
    for field in ('sender','send_time','effective_send_time','recipients','enabled'):assert employee[field]==admin[field]
    with pytest.raises(report_api.ReportError) as exc:service.post('mail/test',{},False)
    assert exc.value.status==403

def test_employee_can_add_recipient_but_cannot_change_sender_or_schedule(monkeypatch):
    saved=account(send_time='11:00');report_db.save_state('mail-settings',saved)
    service=report_api.ReportService()
    code,value=service.post('mail/recipients',{'recipient':'TWO@LGE.COM'},False)
    assert code==200 and value['recipients']==['one@lge.com','two@lge.com']
    assert report_db.read_state('mail-settings')['send_time']=='11:00'
    code,value=service.post('mail/recipients',{'recipient':'x@gmail.com'},False)
    assert code==200 and 'x@gmail.com' in value['recipients']
    for body in ({'recipient':'x@lge.com','sender':'bad@naver.com'},{'recipient':'x@lge.com','send_time':'01:00'},{'recipient':'invalid-address'},{'recipient':'x@lge.com\r\nBcc:bad@gmail.com'}):
        with pytest.raises(report_api.ReportError):service.post('mail/recipients',body,False)
    for endpoint in ('mail','mail/check','mail/test','mail/retry'):
        with pytest.raises(report_api.ReportError) as exc:service.post(endpoint,{'sender':'bad@naver.com'},False)
        assert exc.value.status==403
    assert report_db.read_state('mail-settings')['sender']==saved['sender']

def test_parallel_additions_preserve_existing_settings_and_no_duplicate():
    report_db.save_state('mail-settings',account(send_time='10:15'))
    engine=mailer.Mailer()
    with ThreadPoolExecutor(max_workers=4) as pool:list(pool.map(lambda i:engine.add_recipient({'recipient':f'employee{i%6}@lge.com'}),range(12)))
    current=mailer.settings();assert len(current['recipients'])==7
    assert current['sender']=='fixture@naver.com' and current['send_time']=='10:15' and not current['enabled']

def test_admin_stale_save_does_not_drop_new_employee_registration(monkeypatch):
    engine=mailer.Mailer();report_db.save_state('mail-settings',account())
    old=engine.public_settings();engine.add_recipient({'recipient':'new@lge.com'})
    with pytest.raises(ValueError,match='다른 사용자'):engine.save({**account(), 'recipient_revision':old['recipient_revision']})
    assert 'new@lge.com' in mailer.settings()['recipients']

def test_mail_time_is_independent_and_old_settings_keep_previous_time(monkeypatch):
    settings=config.load_config();settings.update(notify_time='08:30',generate_time='08:00');config.save_config(settings)
    engine=mailer.Mailer();report_db.save_state('mail-settings',account())
    assert engine.public_settings()['effective_send_time']=='08:30'
    engine.save(account(send_time='10:15'))
    assert engine.public_settings()['effective_send_time']=='10:15'
    assert config.load_config()['notify_time']=='08:30' and config.load_config()['generate_time']=='08:00'
    for value in ('24:00','09:60','9:00',123,None):
        with pytest.raises(ValueError):mailer.validate(account(send_time=value))

def test_scheduler_honors_mail_time_instead_of_notification_time(monkeypatch):
    report_db.save_state('mail-settings',account(enabled=True,send_time='10:15'))
    current=datetime(2026,12,28,9,0,tzinfo=config.KST)
    monkeypatch.setattr(mailer,'now',lambda:current)
    monkeypatch.setattr(report_db,'read',lambda d:({'date':d},'revision'))
    engine=mailer.Mailer();finished=threading.Event();engine.deliver=Mock(side_effect=lambda *a:finished.set())
    engine.start_due({'notify_time':'08:30'});engine.deliver.assert_not_called()
    current=current.replace(hour=10,minute=15);engine.start_due({'notify_time':'08:30'});assert finished.wait(3)
