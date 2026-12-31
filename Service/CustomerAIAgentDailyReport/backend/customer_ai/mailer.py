"""Shared SMTP delivery. Secrets stay in the server credential store.

One grouped message for pending recipients; one automatic attempt per report date/recipient. A persisted
sending marker prevents restart/revision polling from resending uncertain mail.
"""
from email.message import EmailMessage
from datetime import datetime
from email.utils import format_datetime, make_msgid
from html import escape
import re
import hashlib
import json
import smtplib
import ssl
import threading

from . import report_db
from .config import get_secret, set_secret, load_config, now

DEFAULTS = dict(provider='naver',enabled=False, host='smtp.naver.com', port=465, security='ssl',
                sender='', username='', recipients=[], send_time='')
ADDRESS = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?\.[A-Za-z]{2,63}\Z")


def address(value):
    if not isinstance(value, str) or len(value)>254 or not ADDRESS.fullmatch(value.strip()):
        raise ValueError('올바른 메일 주소를 입력해 주세요.')
    return value.strip()


def naver_sender(value):
    value=address(value).casefold()
    if value.rsplit('@',1)[-1]!='naver.com':raise ValueError('발신 주소는 @naver.com 네이버 메일만 사용할 수 있습니다.')
    return value


def recipient_address(value):
    return address(value).casefold()


def secret_name(config):return 'smtp-naver:'+config['sender'].casefold()


def validate(value):
    result={key:value.get(key,default) for key,default in DEFAULTS.items()}
    if not isinstance(result['enabled'],bool):raise ValueError('메일 발송 ON/OFF를 확인해 주세요.')
    if result['provider']!='naver' or result['host']!='smtp.naver.com' or type(result['port']) is not int or result['port']!=465 or result['security']!='ssl':
        raise ValueError('네이버 SMTP(smtp.naver.com · 465 · SSL)만 사용할 수 있습니다.')
    if not isinstance(result['recipients'],list) or len(result['recipients'])>100:raise ValueError('수신자는 최대 100명까지 등록할 수 있습니다.')
    result['recipients']=list(dict.fromkeys(recipient_address(v) for v in result['recipients']))
    if not isinstance(result['send_time'],str) or result['send_time'] and not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d',result['send_time']):raise ValueError('메일 발송 시각은 HH:MM 형식의 한국시간으로 입력해 주세요.')
    if result['sender']:result['sender']=naver_sender(result['sender'])
    result['username']=result['sender']
    if result['enabled'] and (not result['sender'] or not result['recipients']):
        raise ValueError('메일 발송을 켜려면 발신 주소와 수신 메일 주소를 등록해 주세요.')
    return result


def settings():
    saved=report_db.read_state('mail-settings',{}) or {}
    value={key:saved.get(key,default) for key,default in DEFAULTS.items()}
    # A previous company/Gmail account must never be enabled against Naver.
    if saved.get('provider')!='naver':
        value.update(provider='naver',host='smtp.naver.com',port=465,security='ssl',enabled=False)
        try:value['sender']=naver_sender(value['sender'])
        except ValueError:value['sender']=''
    value['username']=value['sender']
    return value


def delivery_schema(db):
    db.execute('''CREATE TABLE IF NOT EXISTS mail_deliveries(
        day TEXT NOT NULL,recipient TEXT NOT NULL,revision TEXT NOT NULL,
        status TEXT NOT NULL,message_id TEXT NOT NULL,updated_at TEXT NOT NULL,
        error TEXT NOT NULL DEFAULT '',PRIMARY KEY(day,recipient))''')
    db.execute('''CREATE TABLE IF NOT EXISTS mail_test_deliveries(
        id TEXT PRIMARY KEY,recipient TEXT NOT NULL,sender TEXT NOT NULL,
        status TEXT NOT NULL,message_id TEXT NOT NULL,created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,error TEXT NOT NULL DEFAULT '')''')


def build_message(report,sender,recipient,message_id):
    from .summary_mail import build_summary_message
    recipients=[recipient_address(value) for value in (recipient if isinstance(recipient,list) else [recipient])]
    recipients=list(dict.fromkeys(recipients))
    if not recipients:raise ValueError('수신 메일 주소를 등록해 주세요.')
    message=build_summary_message(report,naver_sender(sender),recipients[0],message_id)
    # BCC semantics: explicit SMTP envelope targets, no recipient list in wire headers.
    # smtplib.send_message receives to_addrs separately; no Bcc header is needed.
    message.replace_header('To',recipients[0] if len(recipients)==1 else 'undisclosed-recipients:;')
    return message


def transport(config,password):
    config=validate(config)
    if not config['sender'] or not password:raise ValueError('네이버 주소와 애플리케이션 비밀번호를 입력해 주세요.')
    smtp=smtplib.SMTP_SSL('smtp.naver.com',465,timeout=30,context=ssl.create_default_context())
    try:
        smtp.ehlo();smtp.login(config['username'],password)
        return smtp
    except Exception:
        smtp.close();raise


def error_text(error):
    # SMTP responses may contain internal addresses or secrets. Never expose them.
    if isinstance(error,smtplib.SMTPAuthenticationError):return '네이버 인증에 실패했습니다. SMTP 사용 설정·2단계 인증·애플리케이션 비밀번호를 확인해 주세요.'
    if isinstance(error,smtplib.SMTPRecipientsRefused):return '메일 서버가 수신 주소를 거부했습니다.'
    if isinstance(error,smtplib.SMTPSenderRefused):return '메일 서버가 발신 주소를 거부했습니다.'
    if isinstance(error,ssl.SSLError):return 'SMTP TLS 인증서 또는 보안 연결을 확인해 주세요.'
    return '네이버 SMTP에 연결하지 못했습니다. 서버 PC의 네트워크와 465 포트 접속 허용 상태를 확인해 주세요.'


class Mailer:
    def __init__(self):self.lock=threading.Lock();self.settings_lock=threading.Lock()

    def summary(self):
        value=settings()
        with report_db.connect() as db:
            delivery_schema(db)
            rows=db.execute('SELECT status,COUNT(*) FROM mail_deliveries WHERE day=? GROUP BY status',(now().date().isoformat(),)).fetchall()
        counts=dict(rows)
        return {'enabled':value['enabled'],'recipient_count':len(value['recipients']),
                'sent':counts.get('sent',0),'failed':counts.get('failed',0),
                'uncertain':counts.get('uncertain',0)+counts.get('sending',0)}

    def public_settings(self):
        value=settings()
        return {key:value[key] for key in ('enabled','sender','recipients','send_time')} | {
            'effective_send_time':value['send_time'] or load_config()['notify_time'],
            'recipient_revision':hashlib.sha256(json.dumps(value['recipients'],ensure_ascii=False).encode()).hexdigest()}

    def add_recipient(self,body):
        if not isinstance(body,dict) or set(body)!={'recipient'}:raise ValueError('수신 메일 주소만 추가할 수 있습니다.')
        recipient=recipient_address(body['recipient'])
        with self.settings_lock:
            current=settings()
            if recipient not in current['recipients']:
                if len(current['recipients'])>=100:raise ValueError('수신자는 최대 100명까지 등록할 수 있습니다.')
                # Preserve every unrelated setting and the sender credential binding.
                current['recipients']=[*current['recipients'],recipient]
                report_db.save_state('mail-settings',validate(current))
        return self.public_settings()

    def settings(self):
        value=settings()
        try:password_saved=bool(value['sender'] and get_secret(secret_name(value)));secret_error=''
        except Exception:password_saved=False;secret_error='서버 PC의 SMTP 자격 증명을 확인해 주세요.'
        with report_db.connect() as db:
            delivery_schema(db)
            rows=db.execute('SELECT day,recipient,status,updated_at,error FROM mail_deliveries ORDER BY updated_at DESC LIMIT 100').fetchall()
            tests=db.execute('SELECT id,recipient,status,updated_at,error FROM mail_test_deliveries ORDER BY updated_at DESC LIMIT 20').fetchall()
        try:validate(value);policy_error=''
        except ValueError as error:policy_error=str(error)
        return {**value,**self.public_settings(),'password_saved':password_saved,'secret_error':secret_error,'policy_error':policy_error,
                'test_deliveries':[dict(zip(('id','recipient','status','updated_at','error'),r)) for r in tests],
                'deliveries':[dict(zip(('day','recipient','status','updated_at','error'),r)) for r in rows]}

    def save(self,body):
        config=validate(body);password=body.get('password','')
        if not isinstance(password,str) or len(password)>4096:raise ValueError('SMTP 비밀번호를 확인해 주세요.')
        with self.settings_lock:
            expected=body.get('recipient_revision')
            if expected is not None and expected!=self.public_settings()['recipient_revision']:raise ValueError('다른 사용자가 수신 목록을 변경했습니다. 메일 설정을 다시 열어 최신 목록을 확인한 뒤 저장해 주세요.')
            if password:
                if not config['sender']:raise ValueError('네이버 발신 주소를 먼저 입력해 주세요.')
                try:set_secret(password.strip(),secret_name(config))
                except Exception:raise ValueError('서버 PC의 자격 증명 저장소에 SMTP 비밀번호를 저장하지 못했습니다.') from None
            if config['enabled'] and config['username']:
                try:available=bool(get_secret(secret_name(config)))
                except Exception:available=False
                if not available:raise ValueError('네이버 애플리케이션 비밀번호를 입력해 주세요.')
            report_db.save_state('mail-settings',config)
        return self.settings()

    def check(self,body):
        config=validate({**body,'enabled':False})
        if not config['sender']:raise ValueError('네이버 발신 주소를 입력해 주세요.')
        password=body.get('password','')
        if not isinstance(password,str) or len(password)>4096:raise ValueError('애플리케이션 비밀번호를 확인해 주세요.')
        try:
            password=password.strip() or get_secret(secret_name(config))
            smtp=transport(config,password)
        except ValueError:raise
        except Exception as error:raise ValueError(error_text(error)) from None
        try:smtp.quit()
        except Exception:smtp.close()
        return {'ok':True,'message':'네이버 인증에 성공했습니다. 메일은 발송하지 않았습니다.'}

    @staticmethod
    def test_result(row):
        ident,recipient,sender,status,_,_,_,error=row
        message={'sent':f'{recipient} 앞으로 테스트 메일 1통을 SMTP 서버에 접수했습니다. 수신함·스팸함을 확인하세요.',
                 'sending':'테스트 메일이 발송 중이거나 결과 확인이 필요합니다. 같은 요청을 다시 발송하지 않았습니다.',
                 'uncertain':'수신 여부를 확인할 수 없습니다. 중복 방지를 위해 다시 발송하지 않았습니다. 수신함을 먼저 확인하세요.'}.get(status,error or '테스트 메일 발송에 실패했습니다.')
        return {'ok':status=='sent','status':status,'id':ident,'recipient':recipient,'message':message}

    def send_test(self,body):
        config=validate({**settings(),'enabled':False})
        recipient=recipient_address(body.get('recipient',''))
        if recipient not in config['recipients']:raise ValueError('저장된 수신자 중 한 명을 선택해 주세요.')
        if not config['sender']:raise ValueError('네이버 발신 계정을 먼저 저장해 주세요.')
        ident=body.get('request_id','')
        if not isinstance(ident,str) or not re.fullmatch(r'[A-Za-z0-9_-]{16,80}',ident):raise ValueError('테스트 요청을 새로 시작해 주세요.')
        with report_db.connect() as db:
            delivery_schema(db)
            previous=db.execute('SELECT * FROM mail_test_deliveries WHERE id=?',(ident,)).fetchone()
        if previous:
            if previous[1]!=recipient or previous[2]!=config['sender']:raise ValueError('기존 테스트 요청의 발신·수신 계정이 다릅니다.')
            return self.test_result(previous)
        if not self.lock.acquire(blocking=False):raise ValueError('다른 메일을 발송 중입니다. 잠시 후 다시 시도해 주세요.')
        try:
            from .summary_mail import build_test_summary,summary_items
            timestamp=now();today=timestamp.date().isoformat()
            report,_=report_db.read(today)
            if not report or str(report.get('date'))!=today:raise ValueError('오늘 리포트가 없습니다. 오늘 리포트를 먼저 생성한 뒤 테스트 메일을 보내 주세요.')
            summary_items(report)
            message_id=make_msgid(domain='naver.com')
            message=build_test_summary(report,config['sender'],recipient,message_id)
            try:password=get_secret(secret_name(config))
            except Exception:raise ValueError('서버 PC의 네이버 앱 비밀번호 저장소를 확인해 주세요.') from None
            if not password:raise ValueError('네이버 앱 비밀번호를 먼저 보호 저장해 주세요.')
            with report_db.connect() as db:
                delivery_schema(db)
                recent=db.execute('SELECT created_at FROM mail_test_deliveries WHERE sender=? ORDER BY created_at DESC LIMIT 1',(config['sender'],)).fetchone()
                if recent and (timestamp-datetime.fromisoformat(recent[0])).total_seconds()<30:
                    raise ValueError('테스트 메일은 30초 간격으로 보낼 수 있습니다. 잠시 후 다시 시도해 주세요.')
                inserted=db.execute('INSERT OR IGNORE INTO mail_test_deliveries VALUES(?,?,?,?,?,?,?,?)',
                                    (ident,recipient,config['sender'],'sending',message_id,timestamp.isoformat(),timestamp.isoformat(),'' )).rowcount
                if not inserted:
                    return self.test_result(db.execute('SELECT * FROM mail_test_deliveries WHERE id=?',(ident,)).fetchone())
            smtp=None;submitted=False;status='failed';error=''
            try:
                smtp=transport(config,password);submitted=True
                refused=smtp.send_message(message,from_addr=config['sender'],to_addrs=[recipient])
                if refused:raise smtplib.SMTPRecipientsRefused(refused)
                status='sent'
            except Exception as exc:
                known=isinstance(exc,(smtplib.SMTPRecipientsRefused,smtplib.SMTPSenderRefused,smtplib.SMTPDataError))
                status='uncertain' if submitted and not known else 'failed';error=error_text(exc)
                if status=='uncertain':error='발송 중 연결이 끊겨 수신 여부를 확인할 수 없습니다. 수신함을 먼저 확인하세요.'
            finally:
                if smtp:
                    try:smtp.quit()
                    except Exception:smtp.close()
                with report_db.connect() as db:
                    db.execute('UPDATE mail_test_deliveries SET status=?,error=?,updated_at=? WHERE id=?',(status,error,now().isoformat(),ident))
            with report_db.connect() as db:return self.test_result(db.execute('SELECT * FROM mail_test_deliveries WHERE id=?',(ident,)).fetchone())
        finally:self.lock.release()

    def start_due(self,schedule=None):
        try:config=validate(settings())
        except ValueError:return
        schedule=schedule or load_config();current=now()
        if current.weekday()>=5:return
        if not config['enabled'] or current.strftime('%H:%M')<(config['send_time'] or schedule['notify_time']):return
        day=current.date().isoformat();report,revision=report_db.read(day)
        if not report:return
        if not self.lock.acquire(blocking=False):return
        def worker():
            try:self.deliver(report,revision)
            finally:self.lock.release()
        try:threading.Thread(target=worker,daemon=True,name='daily-report-mail').start()
        except Exception:self.lock.release();raise

    def retry_failed(self):
        if not settings()['enabled']:raise ValueError('메일 발송을 먼저 켜고 저장해 주세요.')
        if not self.lock.acquire(blocking=False):raise ValueError('메일 발송 중입니다. 잠시 후 다시 시도해 주세요.')
        try:
            with report_db.connect() as db:
                delivery_schema(db)
                db.execute("DELETE FROM mail_deliveries WHERE day=? AND status='failed'",(now().date().isoformat(),))
        finally:self.lock.release()
        self.start_due()

    def release_claims(self,day,message_id,recipients):
        # Only release this attempt's rows before SMTP submission; never delete final history.
        if not recipients:return
        with report_db.connect() as db:
            db.executemany("DELETE FROM mail_deliveries WHERE day=? AND recipient=? AND message_id=? AND status='sending'",
                           [(day,recipient,message_id) for recipient in recipients])

    def deliver(self,report,revision):
        """One message/SMTP submission for all recipients not yet attempted today."""
        try:config=validate(settings())
        except ValueError:return
        if not config['enabled'] or now().weekday()>=5:return
        day=str(report['date']);message_id=make_msgid(domain=config['sender'].split('@')[-1])
        pending=[]
        # connect() holds BEGIN IMMEDIATE: concurrent workers cannot split/duplicate this batch.
        with report_db.connect() as db:
            delivery_schema(db)
            for recipient in config['recipients']:
                if db.execute('INSERT OR IGNORE INTO mail_deliveries(day,recipient,revision,status,message_id,updated_at) VALUES(?,?,?,?,?,?)',
                              (day,recipient,revision,'sending',message_id,now().isoformat())).rowcount:
                    pending.append(recipient)
        if not pending:return
        smtp=None;submitted=False;outcomes={}
        try:
            current=validate(settings())
            if not current['enabled'] or current['sender']!=config['sender']:
                self.release_claims(day,message_id,pending);pending=[];return
            active=[recipient for recipient in pending if recipient in current['recipients']]
            self.release_claims(day,message_id,[recipient for recipient in pending if recipient not in active]);pending=active
            if not pending:return
            password=get_secret(secret_name(config));smtp=transport(config,password)
            # Respect OFF/removals while connecting, immediately before the single submission.
            current=validate(settings())
            if not current['enabled'] or current['sender']!=config['sender'] or now().weekday()>=5:
                self.release_claims(day,message_id,pending);pending=[];return
            active=[recipient for recipient in pending if recipient in current['recipients']]
            self.release_claims(day,message_id,[recipient for recipient in pending if recipient not in active]);pending=active
            if not pending:return
            message=build_message(report,config['sender'],pending,message_id)
            submitted=True
            refused=smtp.send_message(message,from_addr=config['sender'],to_addrs=pending)
            if not isinstance(refused,dict):raise TypeError('Unexpected SMTP result')
            refused={str(recipient).casefold():reason for recipient,reason in refused.items()}
            for recipient in pending:
                outcomes[recipient]=('failed',error_text(smtplib.SMTPRecipientsRefused({recipient:refused[recipient]}))) if recipient in refused else ('sent','')
        except Exception as exc:
            known=isinstance(exc,(smtplib.SMTPRecipientsRefused,smtplib.SMTPSenderRefused,smtplib.SMTPDataError))
            status='uncertain' if submitted and not known else 'failed'
            error=error_text(exc)
            if status=='uncertain':error='발송 중 연결이 끊겨 수신 여부를 확인할 수 없습니다. 중복 방지를 위해 자동 재발송하지 않습니다.'
            outcomes={recipient:(status,error) for recipient in pending}
        finally:
            if smtp:
                try:smtp.quit()
                except Exception:smtp.close()
            if outcomes:
                with report_db.connect() as db:
                    timestamp=now().isoformat()
                    for recipient,(status,error) in outcomes.items():
                        db.execute("UPDATE mail_deliveries SET status=?,error=?,updated_at=? WHERE day=? AND recipient=? AND message_id=? AND status='sending'",
                                   (status,error,timestamp,day,recipient,message_id))
