"""Workspace feedback: employees submit; the server PC can only list entries."""
from datetime import datetime,timedelta,timezone
from pathlib import Path
import re
import hashlib
import sqlite3

KST=timezone(timedelta(hours=9))


class FeedbackError(ValueError):
    def __init__(self,message,status=400):super().__init__(message);self.status=status


class FeedbackStore:
    def __init__(self,path):self.path=Path(path)

    def connect(self):
        self.path.parent.mkdir(parents=True,exist_ok=True)
        db=sqlite3.connect(self.path,timeout=15)
        db.row_factory=sqlite3.Row
        db.execute('BEGIN IMMEDIATE')
        db.execute('''CREATE TABLE IF NOT EXISTS feedback(
            id INTEGER PRIMARY KEY,request_id TEXT UNIQUE NOT NULL,
            name TEXT NOT NULL,service_id TEXT NOT NULL,service_name TEXT NOT NULL,
            message TEXT NOT NULL,created_at TEXT NOT NULL)''')
        columns={r[1] for r in db.execute('PRAGMA table_info(feedback)')}
        for column,kind in {'read_at':'TEXT','email':"TEXT NOT NULL DEFAULT ''",'owner_hash':"TEXT NOT NULL DEFAULT ''",'completed_at':'TEXT','deleted_at':'TEXT','admin_note':"TEXT NOT NULL DEFAULT ''"}.items():
            if column not in columns:db.execute('ALTER TABLE feedback ADD COLUMN '+column+' '+kind)
        db.execute('''CREATE TABLE IF NOT EXISTS feedback_notifications(
            id INTEGER PRIMARY KEY CHECK(id=1),enabled INTEGER NOT NULL,recipient TEXT NOT NULL)''')
        db.execute('INSERT OR IGNORE INTO feedback_notifications VALUES(1,1,?)',('sebin1.jung@lge.com',))
        db.execute('''CREATE TABLE IF NOT EXISTS feedback_mail(
            feedback_id INTEGER PRIMARY KEY,status TEXT NOT NULL,message_id TEXT NOT NULL DEFAULT '',
            recipient TEXT NOT NULL DEFAULT '',updated_at TEXT NOT NULL,error TEXT NOT NULL DEFAULT '')''')
        db.execute('''CREATE TABLE IF NOT EXISTS feedback_completion_mail(
            feedback_id INTEGER PRIMARY KEY,status TEXT NOT NULL,message_id TEXT NOT NULL DEFAULT '',
            recipient TEXT NOT NULL DEFAULT '',updated_at TEXT NOT NULL,error TEXT NOT NULL DEFAULT '')''')
        if 'admin_note' not in {r[1] for r in db.execute('PRAGMA table_info(feedback_completion_mail)')}:
            db.execute("ALTER TABLE feedback_completion_mail ADD COLUMN admin_note TEXT NOT NULL DEFAULT ''")
        db.commit()
        return db

    def submit(self,body,is_admin,services,owner=None):
        if is_admin:raise FeedbackError('서버 PC 관리자는 피드백 조회만 가능합니다.',403)
        if not isinstance(body,dict):raise FeedbackError('의견 내용을 확인해 주세요.')
        owner_hash=self.owner_hash(owner);email=self.email_address(body.get('email',''))
        name=body.get('name','');message=body.get('message','');service=body.get('service_id','workspace');request_id=body.get('request_id','')
        if not isinstance(name,str) or len(name)>80 or '\x00' in name:raise FeedbackError('이름은 80자 이내로 입력해 주세요.')
        if not isinstance(message,str) or not 1<=len(message.strip())<=4000 or '\x00' in message:raise FeedbackError('의견은 1~4,000자로 입력해 주세요.')
        if not isinstance(request_id,str) or not re.fullmatch(r'[a-zA-Z0-9_-]{16,80}',request_id):raise FeedbackError('작성 요청을 새로 시작해 주세요.')
        labels={'workspace':'워크스페이스 전체',**{s['id']:s['name'] for s in services}}
        if not isinstance(service,str) or service not in labels:raise FeedbackError('서비스를 선택해 주세요.')
        db=self.connect()
        try:
            with db:
                inserted=db.execute('INSERT OR IGNORE INTO feedback(request_id,name,service_id,service_name,message,created_at,email,owner_hash) VALUES(?,?,?,?,?,?,?,?)',
                           (request_id,name.strip(),service,labels[service],message.strip(),datetime.now(KST).isoformat(),email,owner_hash))
                row=db.execute('SELECT id,owner_hash,deleted_at FROM feedback WHERE request_id=?',(request_id,)).fetchone()
                if row['owner_hash']!=owner_hash or row['deleted_at']:raise FeedbackError('작성 요청을 새로 시작해 주세요.',409)
                if inserted.rowcount and db.execute('SELECT enabled FROM feedback_notifications WHERE id=1').fetchone()[0]:
                    db.execute("INSERT INTO feedback_mail(feedback_id,status,updated_at) VALUES(?,'pending',?)",(row[0],datetime.now(KST).isoformat()))
            return {'ok':True,'id':row[0],'message':'의견을 전달했습니다. 감사합니다.'}
        finally:db.close()

    def list(self,is_admin,offset=0,limit=25,service_id='',status=''):
        if not is_admin:raise FeedbackError('피드백 내용은 서버 PC 관리자만 조회할 수 있습니다.',403)
        try:offset=int(offset);limit=int(limit)
        except (ValueError,TypeError):raise FeedbackError('목록 범위를 확인해 주세요.') from None
        if offset<0 or not 1<=limit<=100 or not isinstance(service_id,str) or len(service_id)>100:raise FeedbackError('목록 범위를 확인해 주세요.')
        clause=' WHERE f.deleted_at IS NULL'+(' AND f.service_id=?' if service_id else '');args=(service_id,) if service_id else ()
        if status not in ('','pending','completed'):raise FeedbackError('반영 상태를 확인해 주세요.')
        if status:clause+=' AND f.completed_at IS '+('NULL' if status=='pending' else 'NOT NULL')
        db=self.connect()
        try:
            total=db.execute('SELECT COUNT(*) FROM feedback f'+clause,args).fetchone()[0]
            rows=db.execute('SELECT f.id,f.name,f.email,f.service_id,f.service_name,f.message,f.created_at,f.read_at,f.completed_at,f.admin_note,c.status AS completion_mail_status,c.error AS completion_mail_error FROM feedback f LEFT JOIN feedback_completion_mail c ON c.feedback_id=f.id'+clause+' ORDER BY f.id DESC LIMIT ? OFFSET ?',(*args,limit,offset)).fetchall()
            unread=db.execute('SELECT COUNT(*) FROM feedback WHERE read_at IS NULL AND deleted_at IS NULL').fetchone()[0]
            latest=db.execute('SELECT status,updated_at,error FROM feedback_mail ORDER BY updated_at DESC,feedback_id DESC LIMIT 1').fetchone()
            setting=dict(db.execute('SELECT enabled,recipient FROM feedback_notifications WHERE id=1').fetchone());setting['enabled']=bool(setting['enabled'])
            unresolved=db.execute('SELECT COUNT(*) FROM feedback WHERE completed_at IS NULL AND deleted_at IS NULL').fetchone()[0]
            return {'total':total,'unread_total':unread,'unresolved_total':unresolved,'offset':offset,'limit':limit,'items':[dict(row) for row in rows],
                    'notification':setting,'latest_delivery':dict(latest) if latest else None}
        finally:db.close()

    def mark_read(self,body,is_admin):
        if not is_admin:raise FeedbackError('확인 처리는 서버 PC 관리자만 가능합니다.',403)
        ident=body.get('id')
        if type(ident) is not int or ident<1:raise FeedbackError('확인할 피드백을 선택하세요.')
        db=self.connect()
        try:
            with db:
                row=db.execute('SELECT id FROM feedback WHERE id=? AND deleted_at IS NULL',(ident,)).fetchone()
                if not row:raise FeedbackError('피드백을 찾을 수 없습니다.',404)
                db.execute('UPDATE feedback SET read_at=COALESCE(read_at,?) WHERE id=?',(datetime.now(KST).isoformat(),ident))
            return {'ok':True}
        finally:db.close()

    def save_notifications(self,body,is_admin):
        if not is_admin:raise FeedbackError('알림 설정은 서버 PC 관리자만 변경할 수 있습니다.',403)
        enabled=body.get('enabled');recipient=body.get('recipient','')
        if type(enabled) is not bool or not isinstance(recipient,str) or len(recipient)>254 or not re.fullmatch(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?\.[A-Za-z]{2,63}",recipient.strip()):
            raise FeedbackError('알림 사용 여부와 올바른 수신 메일 주소를 확인하세요.')
        db=self.connect()
        try:
            with db:
                db.execute('UPDATE feedback_notifications SET enabled=?,recipient=? WHERE id=1',(int(enabled),recipient.strip().casefold()))
                if not enabled:db.execute("UPDATE feedback_mail SET status='skipped',error='알림 OFF',updated_at=? WHERE status='pending'",(datetime.now(KST).isoformat(),))
            return {'ok':True}
        finally:db.close()


    @staticmethod
    def owner_hash(owner):
        if not isinstance(owner,str) or not 16<=len(owner)<=128:raise FeedbackError('작성자 브라우저 연결을 확인하세요.',403)
        return hashlib.sha256(owner.encode()).hexdigest()

    @staticmethod
    def email_address(value):
        if not isinstance(value,str) or len(value)>254 or not re.fullmatch(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?\.[A-Za-z]{2,63}",value.strip()):raise FeedbackError('본인의 올바른 메일 주소를 입력하세요.')
        return value.strip().casefold()

    def summary(self,is_admin):
        if not is_admin:return {'unresolved_total':0}
        db=self.connect()
        try:return {'unresolved_total':db.execute('SELECT COUNT(*) FROM feedback WHERE completed_at IS NULL AND deleted_at IS NULL').fetchone()[0]}
        finally:db.close()

    def own(self,owner,offset=0):
        owner_hash=self.owner_hash(owner)
        try:offset=int(offset)
        except (ValueError,TypeError):raise FeedbackError('목록 범위를 확인하세요.') from None
        if offset<0:raise FeedbackError('목록 범위를 확인하세요.')
        db=self.connect()
        try:
            rows=db.execute('SELECT id,email,service_name,message,created_at,completed_at,admin_note FROM feedback WHERE owner_hash=? AND deleted_at IS NULL ORDER BY id DESC LIMIT 25 OFFSET ?',(owner_hash,offset)).fetchall()
            total=db.execute('SELECT COUNT(*) FROM feedback WHERE owner_hash=? AND deleted_at IS NULL',(owner_hash,)).fetchone()[0]
            return {'total':total,'offset':offset,'limit':25,'items':[dict(r) for r in rows]}
        finally:db.close()

    def delete_own(self,body,owner,is_admin):
        if is_admin:raise FeedbackError('관리자는 작성자 의견을 삭제할 수 없습니다.',403)
        owner_hash=self.owner_hash(owner);ident=body.get('id')
        if type(ident) is not int or ident<1:raise FeedbackError('삭제할 의견을 선택하세요.')
        db=self.connect()
        try:
            with db:
                row=db.execute('SELECT id FROM feedback WHERE id=? AND owner_hash=? AND deleted_at IS NULL',(ident,owner_hash)).fetchone()
                if not row:raise FeedbackError('본인이 작성한 의견을 찾을 수 없습니다.',404)
                if db.execute("SELECT 1 FROM feedback_completion_mail WHERE feedback_id=? AND status='sending'",(ident,)).fetchone():raise FeedbackError('완료 메일 발송 중입니다. 잠시 후 삭제해 주세요.',409)
                stamp=datetime.now(KST).isoformat();db.execute('UPDATE feedback SET deleted_at=? WHERE id=?',(stamp,ident))
                for table in ('feedback_mail','feedback_completion_mail'):
                    db.execute('UPDATE '+table+" SET status='skipped',error='작성자 삭제',updated_at=? WHERE feedback_id=? AND status='pending'",(stamp,ident))
            return {'ok':True}
        finally:db.close()

    def complete(self,body,is_admin):
        if not is_admin:raise FeedbackError('반영 완료는 관리자만 처리할 수 있습니다.',403)
        ident=body.get('id');note=body.get('admin_note','');note_provided='admin_note' in body
        if type(ident) is not int or ident<1:raise FeedbackError('처리할 의견을 선택하세요.')
        if not isinstance(note,str) or len(note)>2000 or '\x00' in note:raise FeedbackError('관리자 의견은 2,000자 이내로 입력하세요.')
        note=note.strip()
        db=self.connect()
        try:
            with db:
                row=db.execute('SELECT email,completed_at,admin_note FROM feedback WHERE id=? AND deleted_at IS NULL',(ident,)).fetchone()
                if not row:raise FeedbackError('피드백을 찾을 수 없습니다.',404)
                if not note_provided:note=row['admin_note']
                previous=db.execute('SELECT status FROM feedback_completion_mail WHERE feedback_id=?',(ident,)).fetchone()
                # The queued note is immutable once an attempt is pending/in flight/sent.
                if previous and previous['status']!='failed':return {'ok':True,'mail_available':bool(row['email'])}
                if row['completed_at'] and not row['email']:return {'ok':True,'mail_available':False}
                stamp=datetime.now(KST).isoformat()
                db.execute('UPDATE feedback SET completed_at=COALESCE(completed_at,?),read_at=COALESCE(read_at,?),admin_note=? WHERE id=?',(stamp,stamp,note,ident))
                if row['email']:
                    db.execute("INSERT OR IGNORE INTO feedback_completion_mail(feedback_id,status,recipient,updated_at,admin_note) VALUES(?,'pending',?,?,?)",(ident,row['email'],stamp,note))
                    db.execute("UPDATE feedback_completion_mail SET status='pending',error='',updated_at=?,admin_note=? WHERE feedback_id=? AND status='failed'",(stamp,note,ident))
            return {'ok':True,'mail_available':bool(row['email'])}
        finally:db.close()
