"""New-feedback notifications using the existing SMTP account; no model calls."""
from contextlib import closing
from datetime import datetime
from email.message import EmailMessage
from email.utils import format_datetime,make_msgid
from html import escape
from pathlib import Path
import os,smtplib,sys,threading
from urllib.parse import urlsplit,urlunsplit
from workspace_feedback import KST


def feedback_url():
    parsed=urlsplit(os.getenv('VOICEBOT_WORKSPACE_PUBLIC_URL','http://10.166.102.176:8080').strip())
    if parsed.scheme not in ('http','https') or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError('워크스페이스 공유 주소를 확인하세요.')
    return urlunsplit((parsed.scheme,parsed.netloc,parsed.path.rstrip('/')+'/','feedback=1',''))


def build_message(snapshot,sender,message_id):
    count=snapshot['unread_total'];url=feedback_url()
    message=EmailMessage();message['Subject']=f'[워크스페이스 피드백] 미확인 {count}건'
    message['From']=sender;message['To']=snapshot['recipient'];message['Message-ID']=message_id;message['Date']=format_datetime(datetime.now(KST))
    parts=[];cards=[]
    for row in snapshot['items']:
        summary=' '.join(row['message'].split());summary=summary[:160]+('…' if len(summary)>160 else '')
        label=row['service_name']+' · '+(row.get('email') or row['name'] or '익명')
        parts.append(label+'\n'+summary)
        cards.append('<div style="margin:12px 0;padding:16px;border:1px solid #ead7df;border-radius:10px;background:#fff"><strong>'+escape(label)+'</strong><p style="margin:9px 0 0;line-height:1.8">'+escape(summary)+'</p></div>')
    message.set_content(f'확인하지 않은 피드백이 {count}건 있습니다.\n\n'+'\n\n'.join(parts)+f'\n\n피드백 확인: {url}\n워크스페이스에서 확인 완료를 누르면 미확인 건수에서 제외됩니다.')
    message.add_alternative('<html><body><div style="font-family:맑은 고딕,Malgun Gothic,Arial,sans-serif;color:#4b2333;max-width:660px;padding:24px;background:#fff7fa"><h2>미확인 피드백 '+str(count)+'건</h2><p>최근 미확인 의견을 최대 5건까지 요약했습니다.</p>'+''.join(cards)+'<a style="display:inline-block;padding:12px 18px;background:#a50034;color:white;text-decoration:none;border-radius:8px" href="'+escape(url,quote=True)+'">피드백 확인하기</a><p style="font-size:12px;color:#896672">워크스페이스에서 확인 완료를 누르면 미확인 건수에서 제외됩니다.</p></div></body></html>',subtype='html')
    return message


def build_completion_message(snapshot,sender,message_id):
    message=EmailMessage();message['Subject']='[보이스봇 워크스페이스] 피드백 반영 완료 안내'
    message['From']=sender;message['To']=snapshot['recipient'];message['Message-ID']=message_id;message['Date']=format_datetime(datetime.now(KST))
    text=' '.join(snapshot['message'].split());text=text[:160]+('…' if len(text)>160 else '')
    service=snapshot['service_name'];stamp=str(snapshot['completed_at']).replace('T',' ')[:16]
    note=snapshot.get('admin_note','').strip()
    plain_note='\n\n관리자 의견:\n'+note if note else ''
    html_note='<h3 style="font-size:15px;margin-top:22px">관리자 의견</h3><div style="white-space:pre-wrap;line-height:1.8;padding:16px;background:white;border:1px solid #ead7df;border-radius:10px">'+escape(note).replace('\n','<br>')+'</div>' if note else ''
    message.set_content(f'남겨 주신 피드백의 반영이 완료되었습니다.\n\n서비스: {service}\n의견: {text}\n반영 완료: {stamp}{plain_note}\n\n의견을 남겨 주셔서 감사합니다.')
    message.add_alternative('<html><body><div style="font-family:맑은 고딕,Malgun Gothic,Arial,sans-serif;color:#4b2333;max-width:660px;padding:24px;background:#fff7fa"><h2>피드백 반영이 완료되었습니다</h2><p>'+escape(service)+'</p><div style="padding:16px;background:white;border:1px solid #ead7df;border-radius:10px;line-height:1.8">'+escape(text)+'</div><p>반영 완료: '+escape(stamp)+'</p>'+html_note+'<p>의견을 남겨 주셔서 감사합니다.</p></div></body></html>',subtype='html')
    return message


def smtp_account():
    backend=Path(__file__).resolve().parent/'Service/CustomerAIAgentDailyReport/backend'
    if str(backend) not in sys.path:sys.path.insert(0,str(backend))
    from customer_ai.mailer import settings,secret_name,naver_sender,transport
    from customer_ai.config import get_secret
    config=settings();config['sender']=naver_sender(config['sender']);config['enabled']=False
    password=get_secret(secret_name(config))
    if not password:raise ValueError('발신 계정 비밀번호가 저장되어 있지 않습니다.')
    return config,password,transport


class FeedbackNotifier:
    def __init__(self,store,account=smtp_account):
        self.store=store;self.account=account;self.stop=threading.Event();self.lock=threading.Lock();self.thread=None

    def start(self):
        if self.thread and self.thread.is_alive():return
        with closing(self.store.connect()) as db, db:
            for table in ('feedback_mail','feedback_completion_mail'):
                db.execute("UPDATE "+table+" SET status='uncertain',error='서버 재시작 전 발송 결과를 확인할 수 없습니다.' WHERE status='sending'")
        self.thread=threading.Thread(target=self.run,daemon=True,name='workspace-feedback-mail');self.thread.start()

    def close(self):
        self.stop.set()
        if self.thread:self.thread.join(timeout=5)

    def run(self):
        while not self.stop.wait(3):
            try:self.deliver_pending();self.deliver_completions()
            except Exception as error:print('[feedback-mail] worker_error='+type(error).__name__,flush=True)

    def claim(self):
        db=self.store.connect()
        try:
            with db:
                db.execute('BEGIN IMMEDIATE')
                setting=db.execute('SELECT enabled,recipient FROM feedback_notifications WHERE id=1').fetchone()
                if not setting['enabled']:return None
                timestamp=datetime.now(KST).isoformat()
                db.execute("UPDATE feedback_mail SET status='skipped',updated_at=?,error='관리자 확인 완료' WHERE status='pending' AND feedback_id IN (SELECT id FROM feedback WHERE read_at IS NOT NULL OR deleted_at IS NOT NULL)",(timestamp,))
                rows=db.execute("SELECT feedback_id FROM feedback_mail WHERE status='pending' ORDER BY feedback_id LIMIT 100").fetchall()
                if not rows:return None
                ids=[r[0] for r in rows];message_id=make_msgid(domain='voicebot-workspace.local')
                db.executemany("UPDATE feedback_mail SET status='sending',message_id=?,recipient=?,updated_at=? WHERE feedback_id=? AND status='pending'",[(message_id,setting['recipient'],timestamp,i) for i in ids])
                count=db.execute('SELECT COUNT(*) FROM feedback WHERE read_at IS NULL AND deleted_at IS NULL').fetchone()[0]
                items=[dict(r) for r in db.execute('SELECT service_name,name,email,message FROM feedback WHERE read_at IS NULL AND deleted_at IS NULL ORDER BY id DESC LIMIT 5')]
                return {'ids':ids,'message_id':message_id,'recipient':setting['recipient'],'unread_total':count,'items':items}
        finally:db.close()

    def claim_completion(self):
        db=self.store.connect()
        try:
            with db:
                db.execute('BEGIN IMMEDIATE')
                row=db.execute("SELECT f.id,f.email,f.service_name,f.message,f.completed_at,c.admin_note FROM feedback_completion_mail c JOIN feedback f ON f.id=c.feedback_id WHERE c.status='pending' AND f.deleted_at IS NULL AND f.completed_at IS NOT NULL AND f.email!='' ORDER BY f.id LIMIT 1").fetchone()
                if not row:return None
                message_id=make_msgid(domain='voicebot-workspace.local')
                db.execute("UPDATE feedback_completion_mail SET status='sending',message_id=?,recipient=?,updated_at=? WHERE feedback_id=? AND status='pending'",(message_id,row['email'],datetime.now(KST).isoformat(),row['id']))
                return {**dict(row),'ids':[row['id']],'recipient':row['email'],'message_id':message_id}
        finally:db.close()

    def deliver_pending(self):self.deliver(self.claim,'feedback_mail',build_message)

    def deliver_completions(self):self.deliver(self.claim_completion,'feedback_completion_mail',build_completion_message)

    def deliver(self,claim,table,builder):
        if not self.lock.acquire(blocking=False):return
        try:
            snapshot=claim()
            if not snapshot:return
            smtp=None;submitted=False;status='failed';error=''
            try:
                config,password,transport=self.account();message=builder(snapshot,config['sender'],snapshot['message_id'])
                smtp=transport(config,password);submitted=True
                refused=smtp.send_message(message,from_addr=config['sender'],to_addrs=[snapshot['recipient']])
                if refused:raise smtplib.SMTPRecipientsRefused(refused)
                status='sent'
            except Exception as exc:
                known=isinstance(exc,(smtplib.SMTPRecipientsRefused,smtplib.SMTPSenderRefused,smtplib.SMTPDataError))
                status='uncertain' if submitted and not known else 'failed'
                error='발송 결과가 불확실하여 중복 방지를 위해 재발송하지 않습니다.' if status=='uncertain' else '발송에 실패했습니다. 기존 발신 계정·SMTP 연결·수신 주소를 확인하세요.'
            finally:
                if smtp:
                    try:smtp.quit()
                    except Exception:smtp.close()
            with closing(self.store.connect()) as db, db:
                db.executemany('UPDATE '+table+' SET status=?,error=?,updated_at=? WHERE feedback_id=? AND message_id=?',[(status,error,datetime.now(KST).isoformat(),i,snapshot['message_id']) for i in snapshot['ids']])
        finally:self.lock.release()
