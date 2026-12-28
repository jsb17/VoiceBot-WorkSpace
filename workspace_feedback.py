"""Workspace feedback: employees submit; the server PC can only list entries."""
from datetime import datetime,timedelta,timezone
from pathlib import Path
import re
import sqlite3

KST=timezone(timedelta(hours=9))


class FeedbackError(ValueError):
    def __init__(self,message,status=400):super().__init__(message);self.status=status


class FeedbackStore:
    def __init__(self,path):self.path=Path(path)

    def connect(self):
        self.path.parent.mkdir(parents=True,exist_ok=True)
        db=sqlite3.connect(self.path,timeout=15)
        db.execute('''CREATE TABLE IF NOT EXISTS feedback(
            id INTEGER PRIMARY KEY,request_id TEXT UNIQUE NOT NULL,
            name TEXT NOT NULL,service_id TEXT NOT NULL,service_name TEXT NOT NULL,
            message TEXT NOT NULL,created_at TEXT NOT NULL)''')
        return db

    def submit(self,body,is_admin,services):
        if is_admin:raise FeedbackError('서버 PC 관리자는 피드백 조회만 가능합니다.',403)
        if not isinstance(body,dict):raise FeedbackError('의견 내용을 확인해 주세요.')
        name=body.get('name','');message=body.get('message','');service=body.get('service_id','workspace');request_id=body.get('request_id','')
        if not isinstance(name,str) or len(name)>80 or '\x00' in name:raise FeedbackError('이름은 80자 이내로 입력해 주세요.')
        if not isinstance(message,str) or not 1<=len(message.strip())<=4000 or '\x00' in message:raise FeedbackError('의견은 1~4,000자로 입력해 주세요.')
        if not isinstance(request_id,str) or not re.fullmatch(r'[a-zA-Z0-9_-]{16,80}',request_id):raise FeedbackError('작성 요청을 새로 시작해 주세요.')
        labels={'workspace':'워크스페이스 전체',**{s['id']:s['name'] for s in services}}
        if not isinstance(service,str) or service not in labels:raise FeedbackError('서비스를 선택해 주세요.')
        db=self.connect()
        try:
            with db:
                db.execute('INSERT OR IGNORE INTO feedback(request_id,name,service_id,service_name,message,created_at) VALUES(?,?,?,?,?,?)',
                           (request_id,name.strip(),service,labels[service],message.strip(),datetime.now(KST).isoformat()))
                row=db.execute('SELECT id FROM feedback WHERE request_id=?',(request_id,)).fetchone()
            return {'ok':True,'id':row[0],'message':'의견을 전달했습니다. 감사합니다.'}
        finally:db.close()

    def list(self,is_admin,offset=0,limit=25,service_id=''):
        if not is_admin:raise FeedbackError('피드백 내용은 서버 PC 관리자만 조회할 수 있습니다.',403)
        try:offset=int(offset);limit=int(limit)
        except (ValueError,TypeError):raise FeedbackError('목록 범위를 확인해 주세요.') from None
        if offset<0 or not 1<=limit<=100 or not isinstance(service_id,str) or len(service_id)>100:raise FeedbackError('목록 범위를 확인해 주세요.')
        clause=' WHERE service_id=?' if service_id else '';args=(service_id,) if service_id else ()
        db=self.connect()
        try:
            total=db.execute('SELECT COUNT(*) FROM feedback'+clause,args).fetchone()[0]
            rows=db.execute('SELECT id,name,service_id,service_name,message,created_at FROM feedback'+clause+' ORDER BY id DESC LIMIT ? OFFSET ?',(*args,limit,offset)).fetchall()
            return {'total':total,'offset':offset,'limit':limit,'items':[dict(zip(('id','name','service_id','service_name','message','created_at'),row)) for row in rows]}
        finally:db.close()
