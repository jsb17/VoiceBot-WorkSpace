"""LAN settings editor. Python standard library only."""
import argparse
import hashlib
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import secrets
import socket
import threading
import time
import mimetypes
import os
from urllib.parse import urlsplit, quote, parse_qs
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent/"Service"/"SettingValue"/"backend"))
from workbook_store import WorkbookRepository, SaveError
from settings_data import FILENAME
sys.path.insert(0,str(Path(__file__).resolve().parent))
from workspace_feedback import FeedbackStore,FeedbackError
from workspace_feedback_mail import FeedbackNotifier

ROOT=Path(__file__).resolve().parent
FEEDBACK_STORE=FeedbackStore(ROOT/'db/feedback.sqlite3')
FEEDBACK_NOTIFIER=FeedbackNotifier(FEEDBACK_STORE)
REPOSITORY=None
REPORT_SERVICE=None
REPORT_SERVICE_LOCK=threading.Lock()
ALLOWED_HOSTS=set()
SESSIONS={}
SESSION_LOCK=threading.Lock()
RELOAD_ENABLED=os.environ.get('VOICEBOT_WORKSPACE_WORKER')=='1'
RELOAD_INSTANCE=secrets.token_hex(16)


def reload_status():
    try:
        state=json.loads((ROOT/'.workspace-dev/status.json').read_text(encoding='utf-8'))
    except (OSError,ValueError):
        state={'version':'initial','building':False,'error':''}
    return {**state,'version':str(state.get('version',''))+':'+RELOAD_INSTANCE}



def report_service():
    global REPORT_SERVICE
    with REPORT_SERVICE_LOCK:
        if REPORT_SERVICE is None:
            backend=ROOT/'Service'/'CustomerAIAgentDailyReport'/'backend'
            if str(backend) not in sys.path:sys.path.insert(0,str(backend))
            from report_api import ReportService
            REPORT_SERVICE=ReportService()
        return REPORT_SERVICE


STT_SERVICE=None
STT_SERVICE_LOCK=threading.Lock()
def privacy_service():
    global STT_SERVICE
    with STT_SERVICE_LOCK:
        if STT_SERVICE is None:
            backend=ROOT/'Service'/'STTPrivacyGuard'/'backend'
            if str(backend) not in sys.path:sys.path.insert(0,str(backend))
            from stt_api import PrivacyService
            STT_SERVICE=PrivacyService()
        return STT_SERVICE


QUALITY_SERVICE=None
QUALITY_SERVICE_LOCK=threading.Lock()
def quality_service():
    global QUALITY_SERVICE
    with QUALITY_SERVICE_LOCK:
        if QUALITY_SERVICE is None:
            backend=ROOT/'Service'/'VoiceBotDailyMonitoring'/'backend'
            if str(backend) not in sys.path:sys.path.insert(0,str(backend))
            from quality_api import QualityService
            QUALITY_SERVICE=QualityService()
        return QUALITY_SERVICE


CALLBOT_SERVICE=None
CALLBOT_SERVICE_LOCK=threading.Lock()
def callbot_service():
    global CALLBOT_SERVICE
    with CALLBOT_SERVICE_LOCK:
        if CALLBOT_SERVICE is None:
            backend=ROOT/'Service'/'CallbotManager'/'backend'
            if str(backend) not in sys.path:sys.path.insert(0,str(backend))
            from callbot_api import CallbotService
            CALLBOT_SERVICE=CallbotService()
        return CALLBOT_SERVICE


_LAN_CACHE=[]
_LAN_CACHE_UNTIL=0
_LAN_LOCK=threading.Lock()
def lan_addresses():
    global _LAN_CACHE,_LAN_CACHE_UNTIL
    with _LAN_LOCK:
        if time.monotonic()<_LAN_CACHE_UNTIL:return list(_LAN_CACHE)
        try:
            _LAN_CACHE=sorted({item[4][0] for item in socket.getaddrinfo(socket.gethostname(),None,socket.AF_INET) if not item[4][0].startswith('127.')})
        except OSError:_LAN_CACHE=[]
        _LAN_CACHE_UNTIL=time.monotonic()+30
        return list(_LAN_CACHE)


class Handler(BaseHTTPRequestHandler):
    def send(self,status,value,content_type='application/json; charset=utf-8',extra=None):
        body=value if isinstance(value,bytes) else json.dumps(value,ensure_ascii=False).encode()
        self.send_response(status)
        for key,item in {'Content-Type':content_type,'Content-Length':str(len(body)),'Cache-Control':'no-store','X-Content-Type-Options':'nosniff','Referrer-Policy':'same-origin','X-Frame-Options':'DENY',**(extra or {})}.items():
            self.send_header(key,item)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError,ConnectionResetError,ConnectionAbortedError):
            pass

    def host_allowed(self):
        try:
            host=urlsplit('http://'+self.headers.get('Host',''))
            return host.hostname in ALLOWED_HOSTS and (host.port or 80)==self.server.server_port
        except ValueError:
            return False

    def session(self):
        try:
            cookies=SimpleCookie(self.headers.get('Cookie',''))
            sid=cookies['settings_editor'].value if 'settings_editor' in cookies else None
        except Exception:
            sid=None
        with SESSION_LOCK:
            value=SESSIONS.get(sid)
            return (sid,value) if value and value['expires']>time.time() else (None,None)

    def local_client(self):
        return self.client_address[0] in {'127.0.0.1','::1'} or self.client_address[0] in lan_addresses()

    def credentials_local(self):
        return self.client_address[0] in {'127.0.0.1','::1'} and urlsplit('http://'+self.headers.get('Host','')).hostname in {'localhost','127.0.0.1','::1'}

    def report_failure(self,error):
        try:
            from report_api import friendly
            message=friendly(error)
        except ImportError:
            message='리포트 서비스를 불러오지 못했습니다. 서비스 파일과 Python 패키지를 확인해 주세요.'
        status=getattr(error,'status',503 if isinstance(error,(ModuleNotFoundError,OSError)) else 400)
        self.send(status,{'error':message})

    def privacy_owner(self):
        try:
            cookies=SimpleCookie(self.headers.get('Cookie',''))
            token=cookies['stt_browser'].value if 'stt_browser' in cookies else ''
        except Exception:token=''
        if len(token)==64 and all(c in '0123456789abcdef' for c in token):
            return token,{}
        token=secrets.token_hex(32)
        return token,{'Set-Cookie':f'stt_browser={token}; Path=/stt-privacy; HttpOnly; SameSite=Strict; Max-Age=31536000'}

    def privacy_failure(self,error,extra=None):
        known=isinstance(error,(ValueError,PermissionError))
        status=getattr(error,'status',403 if isinstance(error,PermissionError) else 400 if known else 503)
        message=str(error)[:800] if known else '검사 서비스를 처리하지 못했습니다. 서버 패키지·파일 형식·권한을 확인하세요.'
        self.send(status,{'error':message},extra=extra)

    def feedback_admin(self):
        # A query parameter can only lower the server PC's feedback privileges.
        return self.local_client() and parse_qs(urlsplit(self.path).query).get('feedback_mode',[''])[0]!='user'

    def feedback_owner(self):
        try:
            cookie=SimpleCookie(self.headers.get('Cookie',''));token=cookie['feedback_browser'].value if 'feedback_browser' in cookie else ''
        except Exception:token=''
        if len(token)==64 and all(c in '0123456789abcdef' for c in token):return token,{}
        token=secrets.token_hex(32)
        return token,{'Set-Cookie':f'feedback_browser={token}; Path=/api/feedback; HttpOnly; SameSite=Strict; Max-Age=31536000'}

    def report_chat_owner(self):
        try:
            cookie=SimpleCookie(self.headers.get('Cookie',''));token=cookie['report_chat_browser'].value if 'report_chat_browser' in cookie else ''
        except Exception:token=''
        headers={}
        if len(token)!=64 or any(c not in '0123456789abcdef' for c in token):
            token=secrets.token_hex(32)
            headers={'Set-Cookie':f'report_chat_browser={token}; Path=/customer-ai-report; HttpOnly; SameSite=Strict; Max-Age=31536000'}
        return hashlib.sha256(token.encode()).hexdigest(),headers

    def feedback_failure(self,error,extra=None):
        status=error.status if isinstance(error,FeedbackError) else 503
        message=str(error) if isinstance(error,FeedbackError) else '피드백을 처리하지 못했습니다. 잠시 후 다시 시도해 주세요.'
        self.send(status,{'error':message},extra=extra)

    def send_download(self,path,mime,filename,extra=None):
        with path.open('rb') as stream:
            self.send_response(200)
            headers={'Content-Type':mime,'Content-Length':str(path.stat().st_size),'Cache-Control':'no-store',
                     'X-Content-Type-Options':'nosniff','Content-Disposition':"attachment; filename=\"stt-result"+path.suffix+"\"; filename*=UTF-8''"+quote(filename,safe=''),**(extra or {})}
            for name,value in headers.items():self.send_header(name,value)
            self.end_headers()
            try:
                while chunk:=stream.read(1024*1024):self.wfile.write(chunk)
            except (BrokenPipeError,ConnectionResetError,ConnectionAbortedError):pass

    def do_GET(self):
        if not self.host_allowed():
            self.send(421,{'error':'서버가 안내한 IP 주소 또는 허용된 호스트 이름으로 접속해 주세요.'});return
        path=urlsplit(self.path).path
        if RELOAD_ENABLED and path=='/__workspace/status':
            self.send(200,reload_status());return
        if RELOAD_ENABLED and path=='/__workspace/reload.js':
            script=(ROOT/'dev_reload.js').read_text(encoding='utf-8').replace('__BOOT_VERSION__',json.dumps(reload_status()['version']))
            self.send(200,script.encode('utf-8'),'text/javascript; charset=utf-8');return
        if path=='/api/feedback/session':
            admin=self.feedback_admin();_,headers=self.feedback_owner();self.send(200,{'ready':True,'can_view':admin,'can_submit':not admin,**FEEDBACK_STORE.summary(admin)},extra=headers);return
        if path=='/api/feedback':
            try:
                query=parse_qs(urlsplit(self.path).query)
                owner,headers=self.feedback_owner();admin=self.feedback_admin()
                value=FEEDBACK_STORE.list(True,query.get('offset',[0])[0],query.get('limit',[25])[0],query.get('service_id',[''])[0],query.get('status',[''])[0]) if admin else FEEDBACK_STORE.own(owner,query.get('offset',[0])[0])
                self.send(200,value,extra=headers)
            except Exception as error:self.feedback_failure(error)
            return
        if path.startswith('/callbot-manager/api/'):
            if path=='/callbot-manager/api/status':
                try:self.send(200,callbot_service().status(self.local_client()))
                except Exception:self.send(503,{'error':'채널 관리 서비스를 불러오지 못했습니다.'})
            else:self.send(404,{'error':'Not found'})
            return
        if path.startswith('/quality-monitor/api/'):
            try:
                service=quality_service();action=path.removeprefix('/quality-monitor/api/');query=parse_qs(urlsplit(self.path).query)
                if action=='credentials' and not self.credentials_local():raise PermissionError('로그인 정보는 서버 PC의 http://localhost:8080 화면에서만 확인·저장할 수 있습니다.')
                if action=='download':
                    if query.get('preview',[''])[0]=='1' and not self.local_client():raise PermissionError('임시 테스트 결과는 관리자만 확인할 수 있습니다.')
                    self.send_download(*service.download(query))
                else:self.send(200,service.get(action,query,self.local_client()))
            except Exception as error:self.privacy_failure(error)
            return
        if path.startswith('/stt-privacy/api/'):
            owner,headers=self.privacy_owner()
            try:
                service=privacy_service();action=path.removeprefix('/stt-privacy/api/');query=parse_qs(urlsplit(self.path).query)
                if not self.local_client() and action not in ('status','download'):raise PermissionError('직원은 배포용 프로그램을 사용하세요.')
                if action=='download' and not self.local_client() and query.get('kind',[''])[0]!='installer':raise PermissionError('웹 검사 결과는 서버 PC에서만 조회하세요.')
                if action=='download':self.send_download(*service.download(query,owner),extra=headers)
                else:self.send(200,service.get(action,query,owner,self.local_client()),extra=headers)
            except Exception as error:self.privacy_failure(error,headers)
            return
        if path.startswith('/customer-ai-report/api/'):
            try:
                service=report_service()
                action=path.removeprefix('/customer-ai-report/api/')
                query=parse_qs(urlsplit(self.path).query)
                if action.startswith('chat/'):
                    owner,headers=self.report_chat_owner()
                    self.send(200,service.chat().get(action.removeprefix('chat/'),query,owner),extra=headers)
                elif action=='export':
                    content,mime,headers=service.export(query)
                    self.send(200,content,mime,extra=headers)
                else:self.send(200,service.get(action,query,self.local_client()))
            except Exception as error:self.report_failure(error)
            return
        if path=='/api/session':path='/setting-value/api/session'
        if path=='/api/services':
            self.send(200,json.loads((ROOT/'services.json').read_text(encoding='utf-8')));return
        if path=='/api/check':
            self.send(200,{'ok':True});return
        if path.startswith('/setting-value/api/'):
            path=path.removeprefix('/setting-value')
        elif path.startswith('/assets/'):
            asset=(ROOT/'dist'/path.lstrip('/')).resolve()
            if not asset.is_relative_to((ROOT/'dist/assets').resolve()) or not asset.is_file():
                self.send(404,{'error':'Not found'});return
            content_type=mimetypes.guess_type(asset.name)[0] or 'application/octet-stream'
            if asset.suffix=='.js':content_type='text/javascript'
            self.send(200,asset.read_bytes(),content_type);return
        elif path in ('/callbot-manager','/callbot-manager/','/callbot-manager/channels','/gscs-timeout','/gscs-timeout/','/quality-monitor','/quality-monitor/','/quality-monitor/dashboard','/quality-monitor/runs','/quality-monitor/manual','/quality-monitor/settings','/stt-privacy','/stt-privacy/','/stt-privacy/single','/stt-privacy/batch','/stt-privacy/folder','/stt-privacy/master','/stt-privacy/simulation','/stt-privacy/history','/stt-privacy/help','/','/setting-value','/setting-value/','/setting-value/current','/setting-value/history','/setting-value/definitions','/customer-ai-report','/customer-ai-report/','/customer-ai-report/report','/customer-ai-report/connection','/customer-ai-report/prompt','/customer-ai-report/guide'):
            body=(ROOT/'dist/index.html').read_bytes()
            if RELOAD_ENABLED:
                body=body.replace(b'</body>',b'<script defer src="/__workspace/reload.js"></script></body>',1)
            self.send(200,body,'text/html; charset=utf-8');return
        else:
            self.send(404,{'error':'Not found'});return
        if path=='/api/settings':
            try:
                self.send(200,REPOSITORY.snapshot())
            except Exception:
                self.send(503,{'error':'원본 엑셀을 읽지 못했습니다. 파일 위치와 저장 상태를 확인해 주세요.'})
        elif path=='/api/workbook':
            try:
                filename,raw=REPOSITORY.download()
                self.send(200,raw,'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                          extra={'Content-Disposition':"attachment; filename=\"environment-settings.xlsx\"; filename*=UTF-8''"+quote(filename,safe='')})
            except Exception:
                self.send(503,{'error':'엑셀을 다운로드하지 못했습니다. 기준 파일의 위치와 저장 상태를 확인해 주세요.'})
        elif path=='/api/session':
            sid,value=self.session()
            if value is None:
                sid=secrets.token_urlsafe(32)
                value={'csrf':secrets.token_urlsafe(32),'expires':time.time()+43200}
                with SESSION_LOCK:
                    for old in [key for key,item in SESSIONS.items() if item['expires']<=time.time()]:
                        SESSIONS.pop(old,None)
                    if len(SESSIONS)>=2048:
                        SESSIONS.pop(next(iter(SESSIONS)))
                    SESSIONS[sid]=value
            self.send(200,{'csrf':value['csrf']},extra={'Set-Cookie':f'settings_editor={sid}; Path=/; HttpOnly; SameSite=Strict'})
        elif path=='/api/check':
            self.send(200,{'ok':True})
        else:
            self.send(404,{'error':'Not found'})

    def do_POST(self):
        route=urlsplit(self.path).path
        daily=route.startswith('/customer-ai-report/api/')
        privacy=route.startswith('/stt-privacy/api/')
        quality=route.startswith('/quality-monitor/api/')
        callbot=route.startswith('/callbot-manager/api/')
        feedback=route in ('/api/feedback','/api/feedback/read','/api/feedback/notifications','/api/feedback/delete','/api/feedback/complete')
        if route!='/setting-value/api/settings' and not daily and not privacy and not quality and not feedback and not callbot:
            self.send(404,{'error':'Not found'});return
        if not self.host_allowed() or self.headers.get('Origin')!='http://'+self.headers.get('Host',''):
            self.send(403,{'error':'저장 요청의 출처를 확인할 수 없습니다.'});return
        _,session=self.session()
        if not session or not secrets.compare_digest(self.headers.get('X-CSRF-Token',''),session['csrf']):
            self.send(403,{'error':'편집 연결이 만료됐습니다. 페이지를 새로고침해 주세요.'});return
        if callbot:
            if not self.local_client():self.send(403,{'error':'서버 PC 관리자만 SSH 연결 및 채널수 변경을 사용할 수 있습니다.'});return
            try:
                length=int(self.headers.get('Content-Length','0'))
                if not 0<length<=16384 or self.headers.get_content_type()!='application/json':raise ValueError('요청 형식·크기를 확인하세요.')
                body=json.loads(self.rfile.read(length))
                value=callbot_service().post(route.removeprefix('/callbot-manager/api/'),body,True,hashlib.sha256(session['csrf'].encode()).hexdigest())
                self.send(200,value)
            except Exception as error:
                from callbot_api import friendly
                self.send(403 if isinstance(error,PermissionError) else 400,{'error':friendly(error)})
            return
        if feedback:
            owner,headers=self.feedback_owner();admin=self.feedback_admin()
            try:
                length=int(self.headers.get('Content-Length','0'))
                if not 0<length<=32768 or self.headers.get_content_type()!='application/json':raise FeedbackError('의견 요청의 형식·크기를 확인해 주세요.')
                try:body=json.loads(self.rfile.read(length))
                except (ValueError,UnicodeDecodeError):raise FeedbackError('의견 요청의 JSON 형식을 확인해 주세요.') from None
                if not isinstance(body,dict):raise FeedbackError('요청 형식을 확인하세요.')
                if route=='/api/feedback/read':self.send(200,FEEDBACK_STORE.mark_read(body,admin),extra=headers)
                elif route=='/api/feedback/notifications':self.send(200,FEEDBACK_STORE.save_notifications(body,admin),extra=headers)
                elif route=='/api/feedback/delete':self.send(200,FEEDBACK_STORE.delete_own(body,owner,admin),extra=headers)
                elif route=='/api/feedback/complete':self.send(200,FEEDBACK_STORE.complete(body,admin),extra=headers)
                else:
                    services=json.loads((ROOT/'services.json').read_text(encoding='utf-8'))
                    self.send(201,FEEDBACK_STORE.submit(body,admin,services,owner=owner),extra=headers)
            except Exception as error:self.feedback_failure(error,headers)
            return
        if quality:
            try:
                service=quality_service();action=route.removeprefix('/quality-monitor/api/');length=int(self.headers.get('Content-Length','0'))
                if action.startswith('credentials') and not self.credentials_local():raise PermissionError('로그인 정보는 서버 PC의 http://localhost:8080 화면에서만 확인·저장할 수 있습니다.')
                if action in ('import','import-aicc'):
                    if not self.local_client():raise PermissionError('원본 업로드는 서버 PC에서 진행하세요.')
                    if self.headers.get_content_type()!='application/octet-stream':raise ValueError('XLSX 업로드 형식을 확인하세요.')
                    query=parse_qs(urlsplit(self.path).query)
                    result=service.import_aicc(query.get('id',[''])[0],length,self.rfile) if action=='import-aicc' else service.import_file(query.get('day',[''])[0],query.get('version',[''])[0],length,self.rfile)
                else:
                    if not 0<length<=524288 or self.headers.get_content_type()!='application/json':raise ValueError('요청 크기 또는 형식을 확인하세요.')
                    result=service.post(action,json.loads(self.rfile.read(length)),self.local_client())
                self.send(200,result)
            except Exception as error:self.privacy_failure(error)
            return
        if privacy:
            owner,headers=self.privacy_owner()
            try:
                length=int(self.headers.get('Content-Length','0'))
                service=privacy_service();action=route.removeprefix('/stt-privacy/api/')
                if not self.local_client():raise PermissionError('직원은 배포용 프로그램을 내려받아 사용하세요.')
                if action=='upload' or action.startswith('uploads/'):raise PermissionError('파일 업로드 기능은 사용하지 않습니다.')
                if action=='upload':
                    query=parse_qs(urlsplit(self.path).query)
                    if self.headers.get_content_type()!='application/octet-stream':raise ValueError('파일 업로드 형식을 확인하세요.')
                    value=service.upload_file(owner,query.get('id',[''])[0],query.get('name',[''])[0],length,self.rfile)
                else:
                    if not 0<length<=524288 or self.headers.get_content_type()!='application/json':raise ValueError('요청 크기 또는 형식을 확인하세요.')
                    payload=json.loads(self.rfile.read(length));value=service.post(action,payload,owner,self.local_client())
                self.send(200,value,extra=headers)
            except Exception as error:self.privacy_failure(error,headers)
            return
        try:
            length=int(self.headers.get('Content-Length','0'))
            if length<=0 or length>262144 or self.headers.get_content_type()!='application/json':
                raise SaveError('저장 요청 크기 또는 형식을 확인해 주세요.')
            payload=json.loads(self.rfile.read(length))
            if daily:
                action=route.removeprefix('/customer-ai-report/api/')
                service=report_service()
                if action=='chat/ask':
                    try:
                        owner,headers=self.report_chat_owner()
                        self.send(202,service.chat().ask(payload,owner),extra=headers)
                    except Exception as error:self.report_failure(error)
                    return
                # Ordinary mail viewing/subscription must work through the shared LAN URL.
                # Only credential entry/change/check retains the loopback Host restriction.
                if not self.credentials_local():
                    if action=='mail/check':
                        self.send(403,{'error':'⛔ 발신 계정 인증은 관리자 PC에서만 확인할 수 있습니다.'});return
                    if action=='mail' and isinstance(payload,dict):
                        current=service.mailer.public_settings()
                        sender=payload.get('sender',current['sender'])
                        if payload.get('password') or sender!=current['sender']:
                            self.send(403,{'error':'⛔ 발신 계정·비밀번호 변경은 관리자 PC의 로컬 화면에서만 가능합니다.'});return
                status,result=service.post(action,payload,self.local_client())
                self.send(status,result)
            else:self.send(200,REPOSITORY.save(payload))
        except SaveError as exc:
            self.send(exc.status,{'error':str(exc)})
        except (json.JSONDecodeError,UnicodeDecodeError,ValueError):
            self.send(400,{'error':'저장 요청을 읽을 수 없습니다.'})
        except Exception as error:
            if daily:self.report_failure(error)
            else:self.send(503,{'error':'엑셀 저장을 완료하지 못했습니다. 파일 경로, 잠금 상태와 쓰기 권한을 확인해 주세요.'})

    def log_message(self,format,*args):
        if not urlsplit(self.path).path.startswith(('/stt-privacy/api/','/quality-monitor/api/','/callbot-manager/api/')) and urlsplit(self.path).path not in ('/setting-value/api/settings','/setting-value/api/session','/__workspace/status','/api/check','/api/session','/customer-ai-report/api/status','/customer-ai-report/api/report','/customer-ai-report/api/notifications'):
            print(f'{self.client_address[0]} {self.command} {urlsplit(self.path).path}',flush=True)


def main():
    global REPOSITORY,ALLOWED_HOSTS
    parser=argparse.ArgumentParser(description='VoiceBot integrated workspace')
    parser.add_argument('--port',type=int,default=8080)
    parser.add_argument('--workbook',type=Path)
    parser.add_argument('--allow-host',action='append',default=[])
    args=parser.parse_args()
    config_path=ROOT/'Service'/'SettingValue'/'data-source.json'
    config=json.loads(config_path.read_text(encoding='utf-8')) if config_path.exists() else {}
    path=args.workbook or Path(config.get('workbook_path') or 'db/'+FILENAME)
    if not path.is_absolute():
        path=ROOT/'Service'/'SettingValue'/path
    REPOSITORY=WorkbookRepository(path,ROOT/'Service'/'SettingValue'/'db'/'backups')
    try:
        REPOSITORY.snapshot()
    except Exception:
        parser.exit(1,'Cannot read workbook. Check --workbook or data-source.json.\n')
    addresses=lan_addresses()
    ALLOWED_HOSTS={host.lower() for host in ('localhost','127.0.0.1',socket.gethostname(),*addresses,'10.166.102.176',*args.allow_host)}
    try:
        server=ThreadingHTTPServer(('0.0.0.0',args.port),Handler)
    except OSError as exc:
        parser.exit(1,f'Cannot start server: {exc}\n')
    try:FEEDBACK_NOTIFIER.start()
    except Exception as error:print('Feedback mail unavailable: '+type(error).__name__,flush=True)
    try:report_service().start_scheduler()
    except Exception as error:print('Daily report scheduler unavailable: '+type(error).__name__,flush=True)
    try:quality_service().start_scheduler()
    except Exception as error:print('Quality scheduler unavailable: '+type(error).__name__,flush=True)
    print(f'Local: http://localhost:{args.port}',flush=True)
    for address in addresses:
        print(f'LAN:   http://{address}:{args.port}',flush=True)
    print('Workbook: '+str(REPOSITORY.path),flush=True)
    print('Close the workbook in Excel before saving changes through this website.',flush=True)
    print('Press Ctrl+C to stop.',flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        FEEDBACK_NOTIFIER.close()
        if REPORT_SERVICE is not None:REPORT_SERVICE.close()
        if QUALITY_SERVICE is not None:QUALITY_SERVICE.close()


if __name__=='__main__':
    if '--no-reload' in sys.argv:
        sys.argv.remove('--no-reload')
        main()
    elif RELOAD_ENABLED or '--help' in sys.argv or '-h' in sys.argv:
        main()
    else:
        from dev_runtime import run
        run()
