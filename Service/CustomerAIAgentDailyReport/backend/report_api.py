"""Shared report API. Viewing and editing stored reports requires only stdlib.

LLM/search/document dependencies are imported only for the requested operation.
API keys stay in the server's Windows credential store (or its environment).
"""
from datetime import date, timedelta
import hashlib
import json
from pathlib import Path
import secrets
import threading
import traceback
from urllib.parse import urlsplit, quote

from customer_ai.config import DEFAULTS, atomic_json, data_dir, get_secret, load_config, now, save_config, schedule_times, set_secret
from customer_ai import report_db
from customer_ai.generation_log import event
from customer_ai.prompts import DEFAULT_PROMPT, load_prompt, save_prompt

CONNECTION = ('provider','endpoint','deployment','api_version','openai_model')


class ReportError(Exception):
    def __init__(self, message, status=400):
        super().__init__('⛔ '+str(message).removeprefix('⛔').strip())
        self.status = status


def friendly(error):
    messages = {'AuthenticationError':'⛔ API 키 인증에 실패했습니다.',
                'PermissionDeniedError':'⛔ 이 배포에 대한 API 사용 권한이 없습니다.',
                'NotFoundError':'⛔ 엔드포인트·배포명·API 버전을 확인해 주세요.',
                'RateLimitError':'⛔ API 호출 한도 또는 할당량을 확인해 주세요.',
                'APITimeoutError':'⛔ API 응답 시간이 초과되었습니다.',
                'APIConnectionError':'⛔ API에 연결하지 못했습니다. 서버 PC의 네트워크를 확인해 주세요.',
                'Timeout':'⛔ 다른 리포트 생성 작업이 진행 중입니다.'}
    if isinstance(error, ModuleNotFoundError):
        return '⛔ Python 패키지가 필요합니다. 워크스페이스 가상환경에서 pip install -r requirements.txt를 실행해 주세요.'
    if type(error).__name__ in messages:
        return messages[type(error).__name__]
    return '⛔ '+str(error).removeprefix('⛔').strip()[:600] if isinstance(error, (ReportError, ValueError)) else '⛔ 처리하지 못했습니다. API 연결과 서버 로그를 확인해 주세요.'


class ReportService:
    def __init__(self):
        self.lock = threading.RLock()
        self.export_lock = threading.Lock()
        self.stop = threading.Event()
        self.job = {'status':'idle'}
        self.validation = None
        self.secret_state = None
        self.export_cache = {}
        self.schedule_attempt = None
        self.schedule_day = None
        self.schedule_error = ''
        self.chat_service = None
        from customer_ai.mailer import Mailer
        self.mailer = Mailer()
        self.job = report_db.read_state('job', {'status':'idle'})
        if self.job.get('status') == 'running':
            self.job.update(status='failed', error='서버가 재시작되어 작업이 중단됐습니다. 다시 생성해 주세요.')
            report_db.save_state('job', self.job)

    def start_scheduler(self):
        self.thread = threading.Thread(target=self._schedule, daemon=True, name='daily-report-scheduler')
        self.thread.start()

    def close(self):
        self.stop.set()
        if self.chat_service:self.chat_service.close()

    def chat(self):
        with self.lock:
            if self.chat_service is None:
                from customer_ai.chat_service import ChatService
                self.chat_service=ChatService()
            return self.chat_service

    def dates(self):
        return [day for day, _ in report_db.index()]

    def read(self, day):
        try: day = date.fromisoformat(day).isoformat()
        except (ValueError,TypeError): raise ReportError('올바른 리포트 날짜를 선택해 주세요.') from None
        return report_db.read(day)

    def key_state(self, refresh=False):
        if refresh or self.secret_state is None:
            try: self.secret_state={'saved':bool(get_secret()),'error':''}
            except Exception: self.secret_state={'saved':False,'error':'서버 PC의 키 저장소를 읽지 못했습니다. Python 패키지와 Windows 자격 증명을 확인해 주세요.'}
        return self.secret_state

    def settings(self):
        config=load_config()
        return {k:config[k] for k in (*CONNECTION,'notify_time','generate_time','auto_generate_enabled')}

    def status(self, local):
        dates=self.dates()
        version=hashlib.sha256(json.dumps(report_db.index()).encode()).hexdigest()
        with self.lock: job=dict(self.job)
        return {'today':now().date().isoformat(),'server_time':now().isoformat(),'dates':dates,
                'reports_revision':version,'settings':self.settings(),'key_saved':self.key_state()['saved'],
                'key_storage_error':self.key_state()['error'],'can_configure':local,'job':job,
                'chat_active':__import__('customer_ai.chat_db',fromlist=['active_count']).active_count() if self.chat_service else 0,
                'mail_provider':'naver','test_mail_summary_ready':True,'mail_content_version':2,'mail':self.mailer.summary(),'schedule_error':self.schedule_error,'today_revision':self.read(now().date().isoformat())[1]}

    def notifications(self):
        dates=self.dates()
        if not dates:return {'latest':None}
        day=dates[0];report,revision=self.read(day)
        current=now();today=current.date().isoformat();config=load_config()
        ready=day<today or day==today and current.strftime('%H:%M')>=config['notify_time']
        return {'latest':{'date':day,'revision':revision,'title':report['title'],'ready':ready}}

    def get(self, path, query, local):
        if path=='mail':
            return self.mailer.settings() if local else self.mailer.public_settings()
        if path=='status': return self.status(local)
        if path=='notifications': return self.notifications()
        if path=='audience':
            from customer_ai.audience import history
            day=query.get('date',[now().date().isoformat()])[0]
            try:date.fromisoformat(day);days=int(query.get('days',['90'])[0])
            except (TypeError,ValueError):raise ReportError('지표 조회 날짜와 기간을 확인하세요.') from None
            if days not in (30,90,365):raise ReportError('지표 조회 기간을 확인하세요.')
            return history(report_db,day,days)
        if path=='report':
            report,digest=self.read(query.get('date',[now().date().isoformat()])[0])
            if report:
                # Sources remain fully stored for validation/exports; the UI needs citations only.
                report={**report,'collection_notes':report_db.visible_notes(report.get('collection_notes',[])),'sources':[{k:v for k,v in source.items() if k!='text'} for source in report.get('sources',[])]}
            return {'report':report,'revision':digest}
        if path=='prompt': return {'text':load_prompt(),'default_text':DEFAULT_PROMPT}
        raise ReportError('Not found',404)

    def export(self, query):
        day=query.get('date',[''])[0]
        extension=query.get('format',[''])[0]
        if extension not in ('docx','pdf'): raise ReportError('지원하지 않는 문서 형식입니다.')
        value,digest=self.read(day)
        if not value: raise ReportError('해당 날짜의 리포트가 없습니다.',404)
        with self.export_lock:
            key=(digest,extension)
            if key not in self.export_cache:
                from customer_ai.models import Report
                report=Report.model_validate(value)
                from customer_ai.exports import to_docx, to_pdf
                content=to_docx(report) if extension=='docx' else to_pdf(report)
                if len(self.export_cache)>=12: self.export_cache.pop(next(iter(self.export_cache)))
                self.export_cache[key]=content
            content=self.export_cache[key]
        filename=f'고객_AI_Agent_리포트_{day}.{extension}'
        mime={'docx':'application/vnd.openxmlformats-officedocument.wordprocessingml.document','pdf':'application/pdf'}[extension]
        return content,mime,{'Content-Disposition':f'attachment; filename="customer-ai-report-{day}.{extension}"; filename*=UTF-8\'\''+quote(filename,safe='')}

    def connection(self, value):
        if not isinstance(value,dict): raise ReportError('⛔ 연결 설정을 확인해 주세요.')
        config=load_config()
        for key in CONNECTION:
            item=value.get(key,config[key])
            if not isinstance(item,str) or len(item)>1000: raise ReportError('⛔ 연결 설정 값이 올바르지 않습니다.')
            config[key]=item.strip()
        if config['provider'] not in ('azure','openai'): raise ReportError('⛔ API 제공자를 확인해 주세요.')
        if config['provider']=='azure':
            parsed=urlsplit(config['endpoint'])
            if parsed.scheme!='https' or not parsed.hostname or parsed.username or parsed.password:
                raise ReportError('⛔ Azure endpoint는 HTTPS 주소로 입력해 주세요.')
            if not config['deployment'] or not config['api_version']: raise ReportError('⛔ 배포명과 API 버전을 입력해 주세요.')
        elif not config['openai_model']: raise ReportError('⛔ 모델 이름을 입력해 주세요.')
        return config

    def fingerprint(self, config, key):
        return hashlib.sha256((json.dumps({k:config[k] for k in CONNECTION},sort_keys=True)+key).encode()).hexdigest()

    def post(self, path, body, local):
        if not isinstance(body,dict): raise ReportError('⛔ 요청 형식을 확인해 주세요.')
        if path=='mail/recipients':
            try:return 200,self.mailer.add_recipient(body)
            except ValueError as error:raise ReportError(str(error)) from None
        if path=='mail/test':
            if not local:raise ReportError('테스트 메일은 서버 PC에서 발송해 주세요.',403)
            try:return 200,self.mailer.send_test(body)
            except ValueError as error:raise ReportError(str(error)) from None
        if path=='mail/check':
            if not local: raise ReportError('네이버 연결 확인은 서버 PC에서 실행해 주세요.',403)
            try:return 200,self.mailer.check(body)
            except ValueError as error:raise ReportError(str(error)) from None
        if path=='mail/retry':
            if not local: raise ReportError('메일 발송 재시도는 서버 PC에서 실행해 주세요.',403)
            try:self.mailer.retry_failed()
            except ValueError as error:raise ReportError(str(error)) from None
            return 202,{'ok':True}
        if path=='mail':
            if not local: raise ReportError('메일 설정은 서버 PC에서 변경해 주세요.',403)
            try: result=self.mailer.save(body)
            except ValueError as error: raise ReportError(str(error)) from None
            return 200,result
        if path.startswith('connection/') or path=='schedule':
            if not local: raise ReportError('⛔ 공용 API 연결과 예약 설정은 서버 PC에서 변경해 주세요.',403)
        if path in ('connection/validate','connection/save'):
            config=self.connection(body.get('settings',{}))
            key=body.get('api_key','')
            if not isinstance(key,str) or len(key)>4096: raise ReportError('⛔ API 키 값을 확인해 주세요.')
            key=key.strip() or get_secret()
            if not key: raise ReportError('⛔ API 키를 입력해 주세요.')
            digest=self.fingerprint(config,key)
            if path.endswith('validate'):
                from customer_ai.llm import validate_key
                validate_key(config,key)
                self.validation=digest
                return 200,{'ok':True,'message':'✅ API가 정상적으로 연결 되었습니다.'}
            if self.validation!=digest: raise ReportError('⛔ 변경한 연결 설정으로 먼저 연결 확인을 실행해 주세요.')
            if body.get('api_key','').strip(): set_secret(key)
            save_config(config)
            self.key_state(refresh=True)
            return 200,{'ok':True,'message':'✅ API 연결 정보를 저장했습니다.','status':self.status(local)}
        if path=='schedule':
            enabled=body.get('enabled')
            if not isinstance(enabled,bool): raise ReportError('⛔ 예약 생성 사용 여부를 확인해 주세요.')
            if enabled and not get_secret(): raise ReportError('⛔ 예약 생성 전에 공용 API 키를 저장해 주세요.')
            notify,prepare=schedule_times(body.get('notify_time','09:00'))
            config=load_config();config.update(auto_generate_enabled=enabled,notify_time=notify,generate_time=prepare)
            save_config(config)
            return 200,{'ok':True,'status':self.status(local)}
        if path=='prompt':
            text=body.get('text')
            if not isinstance(text,str): raise ReportError('⛔ 프롬프트를 입력해 주세요.')
            with self.lock: save_prompt(text)
            return 200,{'ok':True,'text':text.strip()}
        if path=='generate':
            force=body.get('force',True)
            if not isinstance(force,bool): raise ReportError('⛔ 생성 요청 형식을 확인해 주세요.')
            key=get_secret()
            if not key: raise ReportError('⛔ 서버 PC에서 공용 API 키를 먼저 저장해 주세요.')
            self.begin(load_config(),key,force)
            return 202,{'ok':True,'job':dict(self.job)}
        raise ReportError('Not found',404)

    def begin(self, config, key, force):
        with self.lock:
            if self.job.get('status')=='running': raise ReportError('이미 리포트를 생성하고 있습니다.',409)
            self.job={'id':secrets.token_hex(12),'status':'running','started_at':now().isoformat(),
                      'phase':'자료 수집 및 AI 분석 중','date':now().date().isoformat()}
            report_db.save_state('job',self.job)
            event('generation_started', job_id=self.job['id'], date=self.job['date'], force=force)
            threading.Thread(target=self._generate,args=(dict(config),key,force),daemon=True,name='daily-report-generation').start()

    def _generate(self, config, key, force):
        try:
            from customer_ai.service import build_daily
            report=build_daily(config,key,force=force)
            event('generation_saved', job_id=self.job['id'], date=str(report.date))
            with self.lock: self.job.update(status='succeeded',date=str(report.date),completed_at=now().isoformat(),phase='저장 완료')
        except Exception as error:
            event('generation_failed', job_id=self.job['id'], error_type=type(error).__name__, issues=getattr(error,'issues',[]), frames=[{'file':Path(f.filename).name,'line':f.lineno,'function':f.name} for f in traceback.extract_tb(error.__traceback__)[-8:]])
            with self.lock: self.job.update(status='failed',error=friendly(error),completed_at=now().isoformat())
        finally:
            with self.lock: report_db.save_state('job',self.job)

    def tick(self):
        config=load_config()
        if now().weekday()>=5:return
        self.mailer.start_due(config)
        if not config.get('auto_generate_enabled'): return
        current=now();day=current.date().isoformat()
        if current.strftime('%H:%M')<config['generate_time'] or self.schedule_day==day: return
        if self.read(day)[0]: self.schedule_day=day;self.schedule_error='';return
        if self.schedule_attempt and current-self.schedule_attempt<timedelta(minutes=5): return
        with self.lock:
            if self.job.get('status')=='running': return
        self.schedule_attempt=current
        key=get_secret()
        if not key: raise ReportError('예약 생성용 공용 API 키가 없습니다.')
        self.begin(config,key,False)

    def _schedule(self):
        while not self.stop.wait(20):
            try: self.tick()
            except Exception as error: self.schedule_error=friendly(error)
