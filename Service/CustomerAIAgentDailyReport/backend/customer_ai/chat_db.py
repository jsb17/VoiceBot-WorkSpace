"""Date/version-isolated shared Q&A with browser-owned write access."""
import json,secrets
from . import report_db
from .config import now

class ChatError(ValueError):
    def __init__(self,message,status=400):super().__init__(message);self.status=status

def _thread(row,owner):
    value=dict(row);value['mine']=value.pop('owner')==owner;value.pop('report_payload',None);return value

def list_threads(day,owner,offset=0):
    with report_db.connect() as db:
        db.row_factory=__import__('sqlite3').Row
        rows=db.execute('''SELECT t.id,t.day,t.revision,t.owner,t.display_name,t.created_at,t.updated_at,
          (SELECT count(*) FROM report_chat_turns m WHERE m.thread_id=t.id) AS turns,
          (SELECT substr(question,1,100) FROM report_chat_turns m WHERE m.thread_id=t.id ORDER BY rowid LIMIT 1) AS question
          FROM report_chat_threads t WHERE t.day=? ORDER BY t.updated_at DESC,t.rowid DESC LIMIT 20 OFFSET ?''',(day,offset)).fetchall()
        total=db.execute('SELECT count(*) FROM report_chat_threads WHERE day=?',(day,)).fetchone()[0]
    return {'threads':[_thread(r,owner) for r in rows],'total':total,'offset':offset}

def read_thread(ident,day,owner,internal=False):
    with report_db.connect() as db:
        db.row_factory=__import__('sqlite3').Row
        row=db.execute('SELECT * FROM report_chat_threads WHERE id=? AND day=?',(ident,day)).fetchone()
        if row is None:raise ChatError('해당 리포트 날짜의 질문방을 찾을 수 없습니다.',404)
        rows=db.execute('SELECT * FROM report_chat_turns WHERE thread_id=? ORDER BY rowid',(ident,)).fetchall()
    result={'thread':dict(row) if internal else _thread(row,owner),'messages':[]}
    for item in rows:
        value=dict(item);value.pop('owner');value.pop('request_id');value['sources']=json.loads(value['sources'])
        if not internal:value['sources']=[{k:s.get(k) for k in ('id','title','url','published','retrieved_at','kind')} for s in value['sources']]
        result['messages'].append(value)
    return result

def reserve(owner,body,report):
    stamp=now().isoformat()
    with report_db.connect() as db:
        db.row_factory=__import__('sqlite3').Row
        duplicate=db.execute('''SELECT m.id,m.thread_id,m.question,m.selected_text,t.day,t.revision
            FROM report_chat_turns m JOIN report_chat_threads t ON t.id=m.thread_id WHERE m.owner=? AND m.request_id=?''',(owner,body['request_id'])).fetchone()
        if duplicate:
            if any(duplicate[k]!=body[k] for k in ('question','selected_text','day','revision')):raise ChatError('이미 사용한 질문 요청입니다. 새 질문으로 전송하세요.',409)
            return dict(duplicate),False
        if db.execute("SELECT count(*) FROM report_chat_turns WHERE status IN ('queued','running')").fetchone()[0]>=8:raise ChatError('답변 요청이 많습니다. 잠시 후 다시 질문해 주세요.',429)
        if db.execute("SELECT count(*) FROM report_chat_turns WHERE owner=? AND status IN ('queued','running')",(owner,)).fetchone()[0]>=2:raise ChatError('진행 중인 답변을 받은 뒤 질문해 주세요.',429)
        ident=body.get('thread_id')
        if ident:
            thread=db.execute('SELECT * FROM report_chat_threads WHERE id=?',(ident,)).fetchone()
            if thread is None or thread['owner']!=owner:raise ChatError('다른 사용자의 질문방에는 이어서 질문할 수 없습니다. 새 대화를 시작하세요.',403)
            if (thread['day'],thread['revision'])!=(body['day'],body['revision']):raise ChatError('리포트 날짜·버전이 다릅니다. 이 리포트에서 새 대화를 시작하세요.',409)
            if db.execute("SELECT 1 FROM report_chat_turns WHERE thread_id=? AND status IN ('queued','running')",(ident,)).fetchone():raise ChatError('현재 답변을 기다려 주세요.',409)
            if db.execute('SELECT count(*) FROM report_chat_turns WHERE thread_id=?',(ident,)).fetchone()[0]>=20:raise ChatError('이 질문방은 20건까지 이어갈 수 있습니다. 새 대화를 시작하세요.',409)
        else:
            if not body['selected_text']:raise ChatError('리포트에서 궁금한 문장을 선택해 주세요.')
            ident=secrets.token_hex(16)
            db.execute('INSERT INTO report_chat_threads VALUES(?,?,?,?,?,?,?,?)',(ident,body['day'],body['revision'],owner,body['display_name'],report_db.encode(report),stamp,stamp))
        turn=secrets.token_hex(16)
        db.execute('''INSERT INTO report_chat_turns(id,thread_id,owner,request_id,display_name,selected_text,question,status,stage,created_at)
                      VALUES(?,?,?,?,?,?,?,'queued','답변 준비 중',?)''',(turn,ident,owner,body['request_id'],body['display_name'],body['selected_text'],body['question'],stamp))
        db.execute('UPDATE report_chat_threads SET updated_at=? WHERE id=?',(stamp,ident))
    return {'id':turn,'thread_id':ident},True

def update(ident,**fields):
    allowed={'status','stage','answer','sources','error','finished_at'}
    if not fields or not set(fields)<=allowed:raise ValueError('Invalid chat update')
    if 'sources' in fields:fields['sources']=report_db.encode(fields['sources'])
    with report_db.connect() as db:
        db.execute('UPDATE report_chat_turns SET '+','.join(k+'=?' for k in fields)+' WHERE id=?',(*fields.values(),ident))
        db.execute('UPDATE report_chat_threads SET updated_at=? WHERE id=(SELECT thread_id FROM report_chat_turns WHERE id=?)',(now().isoformat(),ident))

def recover():
    with report_db.connect() as db:db.execute("UPDATE report_chat_turns SET status='failed',stage='',error='서버가 재시작되어 답변 생성이 중단됐습니다. 질문을 다시 전송해 주세요.',finished_at=? WHERE status IN ('queued','running')",(now().isoformat(),))

def active_count():
    with report_db.connect() as db:return db.execute("SELECT count(*) FROM report_chat_turns WHERE status IN ('queued','running')").fetchone()[0]
