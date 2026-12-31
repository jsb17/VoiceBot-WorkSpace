"""Bounded asynchronous report Q&A; configuration and keys match report generation."""
from datetime import date
import re,threading
from . import chat_db,report_db
from .chat_db import ChatError
from .config import get_secret,load_config,now
from .generation_log import event

class ChatService:
    def __init__(self):
        self.stop=threading.Event();self.slots=threading.BoundedSemaphore(2);chat_db.recover()

    def close(self):self.stop.set()

    def day(self,value):
        try:return date.fromisoformat(value).isoformat()
        except (ValueError,TypeError):raise ChatError('리포트 날짜를 확인해 주세요.') from None

    def get(self,path,query,owner):
        day=self.day(query.get('date',[''])[0])
        if path=='threads':
            try:offset=int(query.get('offset',['0'])[0])
            except ValueError:raise ChatError('질문 이력 위치를 확인해 주세요.') from None
            if not 0<=offset<=100000:raise ChatError('질문 이력 위치를 확인해 주세요.')
            return chat_db.list_threads(day,owner,offset)
        if path=='thread':return chat_db.read_thread(query.get('id',[''])[0],day,owner)
        raise ChatError('Not found',404)

    def ask(self,body,owner):
        if not isinstance(body,dict):raise ChatError('질문 요청 형식을 확인해 주세요.')
        value={'day':self.day(body.get('date'))}
        for key,limit in (('revision',64),('request_id',80),('display_name',60),('question',2000),('selected_text',4000)):
            item=body.get(key,'')
            if not isinstance(item,str) or len(item)>limit or '\x00' in item:raise ChatError('질문·선택 문장·표시이름의 길이와 형식을 확인해 주세요.')
            value[key]=item.strip()
        if not value['display_name'] or not value['question']:raise ChatError('표시이름과 질문을 입력해 주세요.')
        if not re.fullmatch(r'[0-9a-f]{64}',value['revision']) or not re.fullmatch(r'[A-Za-z0-9_-]{16,80}',value['request_id']):raise ChatError('리포트 버전 또는 질문 요청을 확인해 주세요.')
        ident=body.get('thread_id')
        if ident is not None and (not isinstance(ident,str) or not re.fullmatch(r'[0-9a-f]{32}',ident)):raise ChatError('질문방을 확인해 주세요.')
        value['thread_id']=ident
        report=report_db.read_revision(value['day'],value['revision'])
        if report is None:raise ChatError('선택한 리포트 버전을 찾을 수 없습니다. 리포트를 다시 열어 주세요.',404)
        key=get_secret()
        if not key:raise ChatError('공용 리포트 API 연결이 필요합니다.',503)
        config=load_config();receipt,created=chat_db.reserve(owner,value,report)
        if created:threading.Thread(target=self._run,args=(receipt,value,owner,config,key),daemon=True,name='report-chat-answer').start()
        return {'thread_id':receipt['thread_id'],'message_id':receipt['id'],'accepted':True}

    def _run(self,receipt,body,owner,config,key):
        acquired=False
        try:
            while not self.stop.is_set():
                if self.slots.acquire(timeout=.5):acquired=True;break
            if not acquired:raise ChatError('서버 종료로 답변이 중단됐습니다. 다시 질문해 주세요.')
            view=chat_db.read_thread(receipt['thread_id'],body['day'],owner,internal=True)
            turn=next(m for m in view['messages'] if m['id']==receipt['id'])
            previous=[m for m in view['messages'] if m['id']!=receipt['id']]
            from .chat_answer import respond
            def progress(stage):chat_db.update(receipt['id'],status='running',stage=stage)
            answer,sources=respond(config,key,__import__('json').loads(view['thread']['report_payload']),turn,previous,progress)
            chat_db.update(receipt['id'],status='complete',stage='',answer=answer,sources=sources,finished_at=now().isoformat())
            event('chat_answer_saved',thread_id=receipt['thread_id'],message_id=receipt['id'],date=body['day'],sources=len(sources))
        except Exception as error:
            from report_api import friendly
            try:chat_db.update(receipt['id'],status='failed',stage='',error=friendly(error),finished_at=now().isoformat())
            except Exception:pass
            event('chat_answer_failed',message_id=receipt['id'],error_type=type(error).__name__)
        finally:
            if acquired:self.slots.release()
