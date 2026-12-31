from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock
import threading,smtplib
from customer_ai import mailer,report_db

RECIPIENTS=['one@example.org','two@gmail.com','three@naver.com']
def configure(monkeypatch):
    value={**mailer.DEFAULTS,'enabled':True,'sender':'fixture@naver.com','recipients':RECIPIENTS}
    report_db.save_state('mail-settings',value)
    monkeypatch.setattr(mailer,'get_secret',lambda *a:'synthetic-secret')
    smtp=Mock();smtp.send_message.return_value={};connect=Mock(return_value=smtp)
    monkeypatch.setattr(mailer,'transport',connect)
    return value,smtp,connect

def rows():
    with report_db.connect() as db:
        return db.execute('SELECT recipient,status,message_id,error FROM mail_deliveries ORDER BY recipient').fetchall()

def test_one_message_connection_and_shared_message_id_for_all_recipients(sample,monkeypatch):
    _,smtp,connect=configure(monkeypatch)
    engine=mailer.Mailer();engine.deliver(sample.model_dump(mode='json'),'v1')
    connect.assert_called_once();smtp.send_message.assert_called_once()
    call=smtp.send_message.call_args
    assert call.kwargs['to_addrs']==RECIPIENTS
    assert not call.args[0]['To'].addresses
    assert str(call.args[0]['To'])=='undisclosed-recipients:;'
    assert call.args[0]['Bcc'] is None
    serialized=call.args[0].as_string()
    assert all(recipient not in serialized for recipient in RECIPIENTS)
    result=rows();assert all(status=='sent' for _,status,_,_ in result)
    assert len({message_id for _,_,message_id,_ in result})==1
    engine.deliver(sample.model_dump(mode='json'),'v2');assert smtp.send_message.call_count==1

def test_partial_refusal_records_only_rejected_recipient_and_retry_excludes_successes(sample,monkeypatch):
    _,smtp,_=configure(monkeypatch)
    smtp.send_message.return_value={RECIPIENTS[1]:(550,b'synthetic private server reply')}
    engine=mailer.Mailer();report=sample.model_dump(mode='json');engine.deliver(report,'v1')
    result={recipient:(status,error) for recipient,status,_,error in rows()}
    assert result[RECIPIENTS[0]][0]=='sent' and result[RECIPIENTS[2]][0]=='sent'
    assert result[RECIPIENTS[1]][0]=='failed'
    assert 'synthetic private' not in result[RECIPIENTS[1]][1]
    engine.start_due=Mock();engine.retry_failed()
    smtp.send_message.return_value={};engine.deliver(report,'v1')
    assert smtp.send_message.call_args.kwargs['to_addrs']==[RECIPIENTS[1]]
    assert all(status=='sent' for _,status,_,_ in rows())

def test_uncertain_group_is_not_automatically_repeated(sample,monkeypatch):
    _,smtp,_=configure(monkeypatch);smtp.send_message.side_effect=ConnectionResetError('private')
    engine=mailer.Mailer();report=sample.model_dump(mode='json')
    engine.deliver(report,'v1');engine.deliver(report,'v2')
    assert smtp.send_message.call_count==1
    assert all(status=='uncertain' for _,status,_,_ in rows())

def test_concurrent_workers_cannot_split_or_duplicate_same_day_group(sample,monkeypatch):
    _,smtp,_=configure(monkeypatch);report=sample.model_dump(mode='json')
    gate=threading.Barrier(2)
    def run(_):gate.wait();mailer.Mailer().deliver(report,'v1')
    with ThreadPoolExecutor(max_workers=2) as pool:list(pool.map(run,range(2)))
    assert smtp.send_message.call_count==1 and smtp.send_message.call_args.kwargs['to_addrs']==RECIPIENTS

def test_removal_and_off_during_connection_are_respected_before_single_submission(sample,monkeypatch):
    config,smtp,connect=configure(monkeypatch)
    def remove(*a):
        report_db.save_state('mail-settings',{**config,'recipients':RECIPIENTS[:2]});return smtp
    connect.side_effect=remove
    engine=mailer.Mailer();engine.deliver(sample.model_dump(mode='json'),'v1')
    assert smtp.send_message.call_args.kwargs['to_addrs']==RECIPIENTS[:2]
    assert RECIPIENTS[2] not in [row[0] for row in rows()]
    report_db.save_state('mail-settings',config)
    def stop(*a):report_db.save_state('mail-settings',{**config,'enabled':False});return smtp
    connect.side_effect=stop;engine.deliver(sample.model_dump(mode='json'),'v1')
    assert smtp.send_message.call_count==1 and RECIPIENTS[2] not in [row[0] for row in rows()]

def test_new_recipients_are_grouped_without_resending_today_successes(sample,monkeypatch):
    config,smtp,_=configure(monkeypatch);engine=mailer.Mailer();report=sample.model_dump(mode='json')
    engine.deliver(report,'v1')
    new=['four@example.org','five@example.org']
    report_db.save_state('mail-settings',{**config,'recipients':[*RECIPIENTS,*new]})
    engine.deliver(report,'v2')
    assert smtp.send_message.call_count==2 and smtp.send_message.call_args.kwargs['to_addrs']==new
