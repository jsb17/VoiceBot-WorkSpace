"""Shared SMTP delivery. Secrets stay in the server credential store.

One automatic attempt per consultation report date and recipient. A persisted
sending marker prevents restart/revision polling from resending uncertain mail.
"""
from email.message import EmailMessage
from email.utils import format_datetime, make_msgid
from html import escape
import re
import smtplib
import ssl
import threading

from . import report_db
from .config import get_secret, set_secret, load_config, now

DEFAULTS = dict(enabled=False, host='', port=587, security='starttls',
                sender='', username='', recipients=[])
ADDRESS = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?\.[A-Za-z]{2,63}\Z")


def address(value):
    if not isinstance(value, str) or len(value)>254 or not ADDRESS.fullmatch(value.strip()):
        raise ValueError('올바른 메일 주소를 입력해 주세요.')
    return value.strip()


def validate(value):
    result={key:value.get(key,default) for key,default in DEFAULTS.items()}
    if not isinstance(result['enabled'],bool):raise ValueError('메일 발송 ON/OFF를 확인해 주세요.')
    for key in ('host','sender','username','security'):
        if not isinstance(result[key],str) or len(result[key])>254 or any(c in result[key] for c in '\r\n\x00'):
            raise ValueError('메일 서버 설정을 확인해 주세요.')
        result[key]=result[key].strip()
    if result['host'] and not re.fullmatch(r'[A-Za-z0-9.-]+',result['host']):
        raise ValueError('SMTP 서버에는 주소만 입력해 주세요. 예: smtp.example.com')
    if type(result['port']) is not int or not 1<=result['port']<=65535:raise ValueError('SMTP 포트는 1~65535 사이 숫자입니다.')
    if result['security'] not in ('starttls','ssl'):raise ValueError('STARTTLS 또는 SSL/TLS를 선택해 주세요.')
    if not isinstance(result['recipients'],list) or len(result['recipients'])>100:raise ValueError('수신자는 최대 100명까지 등록할 수 있습니다.')
    result['recipients']=list(dict.fromkeys(address(v).casefold() for v in result['recipients']))
    if result['sender']:result['sender']=address(result['sender'])
    if result['enabled'] and (not result['host'] or not result['sender'] or not result['recipients']):
        raise ValueError('메일 발송을 켜려면 SMTP 서버·발신 주소·수신자를 등록해 주세요.')
    return result


def settings():
    return {**DEFAULTS,**(report_db.read_state('mail-settings',{}) or {})}


def delivery_schema(db):
    db.execute('''CREATE TABLE IF NOT EXISTS mail_deliveries(
        day TEXT NOT NULL,recipient TEXT NOT NULL,revision TEXT NOT NULL,
        status TEXT NOT NULL,message_id TEXT NOT NULL,updated_at TEXT NOT NULL,
        error TEXT NOT NULL DEFAULT '',PRIMARY KEY(day,recipient))''')


def build_message(report, sender, recipient, message_id):
    """Render the saved report itself; no collection diagnostics or API data."""
    title=str(report.get('title') or '고객 AI Agent 리포트').replace('\r',' ').replace('\n',' ')
    day=str(report['date']);lines=[title,day,'','핵심 요약'];parts=[]
    def paragraph(text):
        lines.append(str(text));parts.append('<p>'+escape(str(text)).replace('\n','<br>')+'</p>')
    def heading(text):
        lines.extend(['',text]);parts.append('<h2>'+escape(text)+'</h2>')
    heading('핵심 요약')
    for text in report.get('summary',[]):paragraph(text)
    sources={v['id']:v for v in report.get('sources',[])}
    def citation(source_id):
        source=sources.get(source_id,{})
        url=str(source.get('url',''))
        if not url.lower().startswith(('https://','http://')):return
        label=str(source.get('title') or '출처')
        lines.append(label+': '+url)
        parts.append('<p><a href="'+escape(url,quote=True)+'">'+escape(label)+'</a></p>')
    for field,label in (('updates','고객 AI Agent 최근 소식'),('responses','타사 콜센터 대응 방식')):
        heading(label)
        entries=report.get(field,[])
        if not entries:paragraph('출처로 확인된 새 소식이 없습니다.')
        for item in entries:
            paragraph(' · '.join(str(item[k]) for k in ('company','title') if item.get(k)))
            for key in ('status','detail','change'):
                if item.get(key):paragraph(item[key])
            citation(item.get('source_id'))
    if report.get('recommendations'):
        heading('보이스봇 대응 시사점')
        for item in report['recommendations']:
            paragraph(' · '.join(str(item[k]) for k in ('priority','title') if item.get(k)))
            for key in ('action','voicebot_example','kpi'):
                if item.get(key):paragraph(item[key])
            for source_id in item.get('basis_ids',[]):citation(source_id)
    if report.get('agent_catalog'):
        heading('고객 AI Agent 목록')
        for item in report['agent_catalog']:
            paragraph(' · '.join(str(item[k]) for k in ('name','status','note') if item.get(k)))
    message=EmailMessage();message['Subject']=f'[보이스봇] {day} 고객 AI Agent 리포트'
    message['From']=sender;message['To']=recipient;message['Date']=format_datetime(now());message['Message-ID']=message_id
    message.set_content('\n'.join(lines))
    message.add_alternative('<!doctype html><html lang="ko"><body><main style="font-family:Arial,sans-serif;line-height:1.7;max-width:850px;margin:auto;color:#33243e"><h1>'+escape(title)+'</h1><p>'+escape(day)+'</p>'+''.join(parts)+'</main></body></html>',subtype='html')
    return message


def transport(config,password):
    context=ssl.create_default_context()
    if config['security']=='ssl':
        smtp=smtplib.SMTP_SSL(config['host'],config['port'],timeout=30,context=context)
    else:
        smtp=smtplib.SMTP(config['host'],config['port'],timeout=30)
    try:
        smtp.ehlo()
        if config['security']=='starttls':smtp.starttls(context=context);smtp.ehlo()
        if config['username']:smtp.login(config['username'],password)
        return smtp
    except Exception:
        smtp.close();raise


def error_text(error):
    # SMTP responses may contain internal addresses or secrets. Never expose them.
    if isinstance(error,smtplib.SMTPAuthenticationError):return 'SMTP 인증에 실패했습니다. 계정·비밀번호 또는 회사 메일 정책을 확인해 주세요.'
    if isinstance(error,smtplib.SMTPRecipientsRefused):return '메일 서버가 수신 주소를 거부했습니다.'
    if isinstance(error,smtplib.SMTPSenderRefused):return '메일 서버가 발신 주소를 거부했습니다.'
    if isinstance(error,ssl.SSLError):return 'SMTP TLS 인증서 또는 보안 연결을 확인해 주세요.'
    return 'SMTP 서버 주소·포트·접속 권한과 네트워크를 확인해 주세요.'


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

    def settings(self):
        value=settings()
        try:password_saved=bool(get_secret('smtp'));secret_error=''
        except Exception:password_saved=False;secret_error='서버 PC의 SMTP 자격 증명을 확인해 주세요.'
        with report_db.connect() as db:
            delivery_schema(db)
            rows=db.execute('SELECT day,recipient,status,updated_at,error FROM mail_deliveries ORDER BY updated_at DESC LIMIT 100').fetchall()
        return {**value,'password_saved':password_saved,'secret_error':secret_error,
                'deliveries':[dict(zip(('day','recipient','status','updated_at','error'),r)) for r in rows]}

    def save(self,body):
        config=validate(body);password=body.get('password','')
        if not isinstance(password,str) or len(password)>4096:raise ValueError('SMTP 비밀번호를 확인해 주세요.')
        with self.settings_lock:
            if password:
                try:set_secret(password,'smtp')
                except Exception:raise ValueError('서버 PC의 자격 증명 저장소에 SMTP 비밀번호를 저장하지 못했습니다.') from None
            if config['enabled'] and config['username']:
                try:available=bool(get_secret('smtp'))
                except Exception:available=False
                if not available:raise ValueError('SMTP 로그인에 사용할 비밀번호를 입력해 주세요.')
            report_db.save_state('mail-settings',config)
        return self.settings()

    def start_due(self,schedule=None):
        config=settings();schedule=schedule or load_config();current=now()
        if not config['enabled'] or current.strftime('%H:%M')<schedule['notify_time']:return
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

    def deliver(self,report,revision):
        """Public for isolated tests; scheduler invokes only inside its single worker."""
        config=settings()
        if not config['enabled']:return
        for recipient in config['recipients']:
            # Recheck before each recipient: OFF/removal affects queued recipients.
            current=settings()
            if not current['enabled']:return
            if recipient not in current['recipients']:continue
            message_id=make_msgid(domain=config['sender'].split('@')[-1]);day=str(report['date'])
            with report_db.connect() as db:
                delivery_schema(db)
                inserted=db.execute('INSERT OR IGNORE INTO mail_deliveries(day,recipient,revision,status,message_id,updated_at) VALUES(?,?,?,?,?,?)',
                                    (day,recipient,revision,'sending',message_id,now().isoformat())).rowcount
            if not inserted:continue
            smtp=None;submitted=False;status='failed';error=''
            try:
                message=build_message(report,config['sender'],recipient,message_id)
                password=get_secret('smtp') if config['username'] else ''
                smtp=transport(config,password)
                submitted=True
                refused=smtp.send_message(message,from_addr=config['sender'],to_addrs=[recipient])
                if refused:raise smtplib.SMTPRecipientsRefused(refused)
                status='sent'
            except Exception as exc:
                known_refusal=isinstance(exc,(smtplib.SMTPRecipientsRefused,smtplib.SMTPSenderRefused,smtplib.SMTPDataError))
                status='uncertain' if submitted and not known_refusal else 'failed'
                error=error_text(exc)
                if status=='uncertain':error='발송 중 연결이 끊겨 수신 여부를 확인할 수 없습니다. 중복 방지를 위해 자동 재발송하지 않습니다.'
            finally:
                if smtp:
                    try:smtp.quit()
                    except Exception:smtp.close()
                with report_db.connect() as db:
                    db.execute('UPDATE mail_deliveries SET status=?,error=?,updated_at=? WHERE day=? AND recipient=?',
                               (status,error,now().isoformat(),day,recipient))
