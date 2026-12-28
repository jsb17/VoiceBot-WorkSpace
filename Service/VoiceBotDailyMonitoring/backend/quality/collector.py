"""Dedicated persistent Edge profile; all browser calls stay on one worker thread."""
from concurrent.futures import Future
from datetime import date,timedelta
from pathlib import Path
import queue
import re
import threading
import time
import traceback
from urllib.parse import urlencode,urlsplit
from .store import SITE,atomic_json,now
from .documents import check_xlsx
from .aicc import AICC_SITE,AICC_PATH,aicc_url,read_aicc
from .aicc_session import AiccSession
from .aicc_download import receive_download
from .criteria_refresh import DOWNLOADS
from .admin_auth import capture as capture_admin_auth,restore as restore_admin_auth
from .saved_login import submit as submit_saved_login


class LoginRequired(ValueError):pass

def ready_aicc_download(page,button,cancel=None):
    """Wait for loading, then select the explicit table-header select-all control.

    Never select an arbitrary first conversation or fabricate an export.
    """
    button.wait_for(state='visible',timeout=30000)
    header=None
    deadline=time.monotonic()+30
    selected=False
    while time.monotonic()<deadline:
        if cancel and cancel.is_set():raise InterruptedError('AICC 수집을 취소했습니다.')
        if button.is_enabled():return {'selected_all':selected}
        if not selected:
            named=page.get_by_role('checkbox',name=re.compile(r'전체.*선택|모두.*선택|모든.*선택|select all',re.I))
            if named.count()==1:header=named
            else:
                candidate=page.get_by_role('columnheader').get_by_role('checkbox')
                header=candidate if candidate.count()==1 else None
            if header is not None and header.is_visible() and header.is_enabled():
                header.check(timeout=10000);selected=True
        page.wait_for_timeout(500)
    raise ValueError('AICC 조회 후에도 대화록 다운로드 버튼이 비활성화되어 있습니다. 조회된 상담이 없거나 전체 선택·다운로드 권한을 확인할 수 없습니다.')


def conversation_url(day,version='',end_day=None):
    day=date.fromisoformat(str(day)).isoformat();end=date.fromisoformat(str(end_day or day)).isoformat()
    if end<day:raise ValueError('종료일은 시작일 이후로 지정하세요.')
    parameters={'from':day,'to':end}
    if version:
        if not re.fullmatch(r'[A-Za-z0-9_.-]{1,40}',version):raise ValueError('보이스봇 버전 값을 확인하세요.')
        parameters['version']=version
    return SITE+'/conversations?'+urlencode(parameters)


def selected_version(page):
    selected=page.locator('[role="radio"][aria-checked="true"]')
    try:selected.first.wait_for(state='visible',timeout=30000)
    except Exception:
        if '/sign-in' in urlsplit(page.url).path:raise LoginRequired() from None
        raise ValueError('agents 화면에서 선택된 버전 버튼을 찾지 못했습니다. 관리자 사이트의 버전 선택 상태를 확인하세요. (현재 경로: '+urlsplit(page.url).path+')') from None
    values=[]
    for item in selected.all():
        if item.is_visible():
            name=(item.inner_text() or item.get_attribute('aria-label') or '').strip()
            if re.fullmatch(r'[A-Za-z0-9_.-]{1,40}',name):values.append(name)
    if len(values)!=1:raise ValueError('선택된 버전 radio 버튼을 하나로 식별할 수 없습니다. agents 화면과 선택 상태를 확인하세요.')
    return values[0]


class BrowserCollector:
    def __init__(self,repository):
        self.repo=repository;self.queue=queue.Queue(maxsize=8);self.stop=threading.Event();self.state={'status':'unverified','message':'최초 로그인 또는 연결 확인이 필요합니다.'}
        self.aicc_session=AiccSession(repository)
        self.lock=threading.Lock();self.thread=threading.Thread(target=self.worker,daemon=True,name='quality-admin-browser');self.thread.start()

    def status(self):
        with self.lock:return dict(self.state)

    def aicc_status(self):
        path=self.repo.root/'aicc-connection.json'
        if path.exists():
            import json
            return json.loads(path.read_text(encoding='utf-8'))
        return {'status':'unverified','message':'AICC 사이트 최초 로그인이 필요합니다.'}

    def update_aicc(self,**fields):atomic_json(self.repo.root/'aicc-connection.json',{**fields,'updated_at':now().isoformat()})

    def update(self,**fields):
        with self.lock:
            self.state.update(fields,updated_at=now().isoformat())
            atomic_json(self.repo.root/'connection.json',self.state)

    def submit(self,kind,**parameters):
        if kind=='login' and self.status()['status']=='login_open':raise ValueError('로그인 창이 이미 열려 있습니다. 서버 PC에서 로그인해 주세요.')
        future=Future()
        try:self.queue.put_nowait((kind,parameters,future))
        except queue.Full:raise ValueError('관리자 사이트 작업이 대기 중입니다. 잠시 후 다시 실행하세요.') from None
        return future

    def call(self,kind,**parameters):return self.submit(kind,**parameters).result(timeout=900 if kind in ('ensure_login','aicc_ensure_login') else 660 if kind in ('login','aicc_login') else 300 if kind in ('download','aicc_download','criteria_download') else 150)

    def close(self):
        self.stop.set()
        if threading.current_thread() is not self.thread:self.thread.join(timeout=5)

    def worker(self):
        try:
            while not self.stop.is_set():
                try:kind,parameters,future=self.queue.get(timeout=1)
                except queue.Empty:continue
                try:
                    self.phase='브라우저 준비'
                    future.set_result(self.perform(kind,parameters))
                except BaseException as error:
                    if isinstance(error,ValueError):message=str(error)[:500] or '관리자 사이트의 로그인 상태를 확인하지 못했습니다. 전용 Edge에서 재연결해 주세요.'
                    elif 'asyncio loop' in str(error):message='브라우저 엔진 중복 실행 오류입니다. 서버를 재시작한 뒤 다시 실행하세요.'
                    elif type(error).__name__=='TimeoutError':message=self.phase+' 단계에서 응답을 기다리다 중단되었습니다. 로그인·조회 결과·버튼 활성 상태를 확인하세요.'
                    elif type(error).__name__=='TargetClosedError':message='자동 수집용 Edge 창 또는 탭이 종료되었습니다. 로그인 연결로 복원 후 다시 실행하세요.'
                    else:message=self.phase+' 단계에서 '+type(error).__name__+' 오류가 발생했습니다. 서버 로그의 browser_failed 기록을 확인하세요.'
                    if kind.startswith('aicc_'):self.update_aicc(status='login_required' if isinstance(error,LoginRequired) else 'error',message='AICC: '+message)
                    else:self.update(status='login_required' if isinstance(error,LoginRequired) else 'error',message=message)
                    self.repo.log('browser_failed',kind=kind,error_type=type(error).__name__,phase=self.phase,frames=[f'{Path(frame.filename).name}:{frame.lineno}:{frame.name}' for frame in traceback.extract_tb(error.__traceback__)[-5:]])
                    future.set_exception(ValueError(message))
                finally:self.queue.task_done()
        finally:self.aicc_session.close()

    def perform(self,kind,parameters):
        if kind=='ensure_login':
            try:return self.perform('version',parameters)
            except LoginRequired:return self.perform('login',{**parameters,'allow_saved_login':False})
        if kind.startswith('aicc_'):return self.perform_aicc(kind,parameters)
        if not hasattr(self,'aicc_session'):self.aicc_session=AiccSession(self.repo)
        settings=self.repo.settings();profile=self.repo.root/'browser-profile'
        profile.mkdir(parents=True,exist_ok=True)
        self.update(status='login_open' if kind=='login' else 'connecting',message='서버 PC에 열린 Edge에서 직접 로그인하세요.' if kind=='login' else '관리자 사이트 연결 중')
        self.phase='보이스봇 관리자 Edge 실행'
        runtime=self.aicc_session.engine()
        context=runtime.chromium.launch_persistent_context(str(profile),channel=settings.get('browser_channel','msedge'),headless=False if kind=='login' else settings.get('headless',True),accept_downloads=True)
        try:
            try:restore_admin_auth(self.repo,context)
            except ValueError:
                if kind!='login':raise LoginRequired('관리자 사이트 재로그인이 필요합니다.') from None
            page=context.pages[0] if context.pages else context.new_page();page.set_default_timeout(30000)
            page.goto(SITE+'/agents',wait_until='domcontentloaded',timeout=60000)
            if '/sign-in' in urlsplit(page.url).path and parameters.get('allow_saved_login',True):
                self.phase='관리자 사이트 저장 계정 자동 로그인'
                try:submitted=submit_saved_login(self.repo,page,'admin')
                except Exception:submitted=False
                if submitted:
                    deadline=time.monotonic()+25
                    while time.monotonic()<deadline:
                        if self.stop.is_set():raise InterruptedError('로그인 작업을 종료했습니다.')
                        if urlsplit(page.url).hostname=='hitele-admin.allganize.ai' and '/sign-in' not in page.url:break
                        page.wait_for_timeout(500)
            if kind=='login':
                deadline=time.monotonic()+600
                while time.monotonic()<deadline:
                    if self.stop.is_set():raise InterruptedError('서버가 연결 작업을 종료했습니다.')
                    live=[candidate for candidate in context.pages if not candidate.is_closed()]
                    if not live:raise ValueError('로그인 창이 닫혔습니다. 다시 연결해 주세요.')
                    authenticated=next((candidate for candidate in reversed(live) if urlsplit(candidate.url).hostname=='hitele-admin.allganize.ai' and '/sign-in' not in candidate.url and candidate.locator('[role="radio"][aria-checked="true"]').count()),None)
                    if authenticated is not None:
                        page=authenticated;break
                    if page.is_closed():page=live[-1]
                    if urlsplit(page.url).hostname=='hitele-admin.allganize.ai' and urlsplit(page.url).path not in ('/agents','/sign-in') and '/sign-in' not in page.url:
                        page.goto(SITE+'/agents',wait_until='domcontentloaded',timeout=60000)
                    if urlsplit(page.url).hostname=='hitele-admin.allganize.ai' and '/sign-in' not in page.url and page.locator('[role="radio"][aria-checked="true"]').count():break
                    page.wait_for_timeout(1000)
                else:raise ValueError('로그인 대기 시간이 지났습니다. 다시 연결해 주세요.')
            if '/sign-in' in page.url or urlsplit(page.url).hostname!='hitele-admin.allganize.ai':raise LoginRequired()
            version=selected_version(page)
            capture_admin_auth(self.repo,context,page)
            self.update(status='connected',message='관리자 사이트 연결 확인',version=version,last_verified_at=now().isoformat())
            if kind in ('version','login'):return {'version':version,'checked_at':now().isoformat()}
            cancel=parameters.get('cancel')
            if cancel and cancel.is_set():raise InterruptedError('수집을 취소했습니다.')
            if kind=='criteria_download':
                criterion=parameters.get('criterion')
                if criterion not in DOWNLOADS:raise ValueError('기준 파일 종류를 확인하세요.')
                route,label=DOWNLOADS[criterion];url=SITE+route
                page.goto(url,wait_until='domcontentloaded',timeout=60000)
                if '/sign-in' in page.url or urlsplit(page.url).hostname!='hitele-admin.allganize.ai':raise LoginRequired()
                self.phase=label+' 다운로드'
                button=page.get_by_role('button',name=label,exact=True)
                button.wait_for(state='visible',timeout=30000)
                with page.expect_download(timeout=90000) as event:button.click()
                download=event.value
                if not download.suggested_filename.lower().endswith('.xlsx'):raise ValueError('기준 파일 다운로드가 XLSX 형식이 아닙니다.')
                path=Path(parameters['path']);path.parent.mkdir(parents=True,exist_ok=True);download.save_as(path)
                if download.failure():raise ValueError('기준 파일 다운로드에 실패했습니다.')
                check_xlsx(path)
                return {'path':str(path),'url':url,'downloaded_at':now().isoformat()}
            url=conversation_url(parameters['day'],parameters.get('version',''),parameters.get('end_day'))
            page.goto(url,wait_until='domcontentloaded',timeout=60000)
            if '/sign-in' in page.url:raise LoginRequired()
            self.phase='콜이력 엑셀 메뉴 클릭'
            page.get_by_role('button',name='엑셀',exact=True).click()
            button=page.get_by_role('button',name='내려받기',exact=True)
            button.wait_for(state='visible',timeout=30000)
            self.phase='콜이력 XLSX 다운로드'
            with page.expect_download(timeout=90000) as event:button.click()
            download=event.value
            if not download.suggested_filename.lower().endswith('.xlsx'):raise ValueError('사이트가 XLSX 대신 다른 형식을 반환했습니다.')
            path=Path(parameters['path']);path.parent.mkdir(parents=True,exist_ok=True)
            download.save_as(path)
            if download.failure():raise ValueError('상담 이력 다운로드에 실패했습니다.')
            check_xlsx(path)
            self.update(status='connected',message='상담 이력 다운로드 완료')
            return {'path':str(path),'url':url,'downloaded_at':now().isoformat()}
        finally:context.close()


    @staticmethod
    def validate_aicc_day(day):
        if day!=(now().date()-timedelta(days=1)).isoformat():raise ValueError('AICC 자동 다운로드는 yesterday(전날) 자료만 지원합니다. 과거 일자는 해당 날짜의 CSV를 직접 업로드하세요.')

    def perform_aicc(self,kind,parameters):
        if kind=='aicc_ensure_login':
            try:return self.perform_aicc('aicc_probe',parameters)
            except LoginRequired:return self.perform_aicc('aicc_login',{**parameters,'allow_saved_login':False})
            except ValueError as error:
                if str(error).startswith('저장된 AICC 인증 상태를 복원하지 못했습니다.'):
                    return self.perform_aicc('aicc_login',parameters)
                raise
        login=kind=='aicc_login'
        if not hasattr(self,'aicc_session'):self.aicc_session=AiccSession(self.repo)
        day=parameters.get('day',(now().date()-timedelta(days=1)).isoformat())
        if not login:self.validate_aicc_day(day)
        url=aicc_url(day,parameters.get('end_day'))
        self.update_aicc(status='login_open' if login else 'connecting',message='서버 PC의 AICC 전용 Edge에서 직접 로그인하세요. 완료 후에도 창을 닫지 마세요.' if login else 'AICC 로그인 창을 재사용해 대화록 연결 중')
        self.phase='AICC Edge 열기·인증 복원'
        context,page,reused=self.aicc_session.open(login=login)
        page.set_default_timeout(30000);page.goto(url,wait_until='domcontentloaded',timeout=60000)
        if ('/portal/login' in page.url or urlsplit(page.url).hostname!='aicccloud.lguplus.co.kr') and parameters.get('allow_saved_login',True):
            self.phase='AICC 저장 계정 자동 로그인'
            try:submitted=submit_saved_login(self.repo,page,'aicc')
            except Exception:submitted=False
            if submitted:
                deadline=time.monotonic()+25
                while time.monotonic()<deadline:
                    if self.stop.is_set():raise InterruptedError('로그인 작업을 종료했습니다.')
                    if urlsplit(page.url).hostname=='aicccloud.lguplus.co.kr' and '/portal/login' not in page.url:break
                    page.wait_for_timeout(500)
        if not login and ('/portal/login' in page.url or urlsplit(page.url).hostname!='aicccloud.lguplus.co.kr'):
            raise LoginRequired('AICC 로그인 인증이 필요합니다.')
        if login:
            deadline=time.monotonic()+600
            while time.monotonic()<deadline:
                if self.stop.is_set():raise InterruptedError('AICC 연결을 종료했습니다.')
                live=[candidate for candidate in context.pages if not candidate.is_closed()]
                if not live:raise ValueError('AICC 로그인 창이 닫혔습니다. 로그인 후 창을 유지해 주세요.')
                # SSO may finish in a new tab: retain the actual authenticated tab.
                selected=None
                for candidate in reversed(live):
                    location=urlsplit(candidate.url)
                    if location.hostname=='aicccloud.lguplus.co.kr' and location.path==AICC_PATH:
                        button=candidate.get_by_role('button',name='대화록 다운로드',exact=True)
                        if button.count() and button.is_visible():selected=candidate;break
                if selected is not None:
                    page=selected;self.aicc_session.select_page(page);break
                if page.is_closed():page=live[-1];self.aicc_session.select_page(page)
                location=urlsplit(page.url)
                if location.hostname=='aicccloud.lguplus.co.kr' and '/portal/login' not in location.path and location.path!=AICC_PATH:page.goto(url,wait_until='domcontentloaded',timeout=60000)
                page.wait_for_timeout(1000)
            else:raise ValueError('AICC 로그인 대기 시간(10분)이 지났습니다. 로그인 연결 버튼으로 다시 확인하세요.')
        self.phase='AICC 대화록 다운로드 버튼 확인'
        button=page.get_by_role('button',name='대화록 다운로드',exact=True)
        try:button.wait_for(state='visible',timeout=30000)
        except Exception:
            if '/portal/login' in page.url or urlsplit(page.url).hostname!='aicccloud.lguplus.co.kr':raise LoginRequired('AICC 전용 Edge의 로그인 상태를 확인하지 못했습니다. AICC 사이트 로그인 연결을 누르고, 완료 후 창을 유지해 주세요.') from None
            raise ValueError('AICC 화면에서 대화록 다운로드 버튼을 찾지 못했습니다. 접근 권한·조회 화면을 확인하세요.') from None
        self.aicc_session.capture(page)
        self.update_aicc(status='connected',message='AICC 연결 확인 · 인증 상태 보호 저장됨',last_verified_at=now().isoformat(),browser_reused=reused)
        self.repo.log('aicc_session_verified',kind=kind,browser_reused=reused,kept_open=True)
        if login or kind=='aicc_probe':return {'connected':True,'kept_open':True}
        if parameters.get('cancel') and parameters['cancel'].is_set():raise InterruptedError('수집을 취소했습니다.')
        self.phase='AICC 대화록 다운로드 클릭'
        self.repo.log('aicc_download_control',enabled=button.is_enabled(),matched_buttons=button.count())
        selection=ready_aicc_download(page,button,parameters.get('cancel'))
        self.repo.log('aicc_download_ready',**selection)
        download=receive_download(context,page,button,parameters.get('cancel'),self.repo.log)
        if not download.suggested_filename.lower().endswith('.csv'):raise ValueError('AICC가 CSV 대신 다른 형식을 반환했습니다.')
        path=Path(parameters['path']);path.parent.mkdir(parents=True,exist_ok=True);download.save_as(path)
        if download.failure():raise ValueError('AICC CSV 다운로드에 실패했습니다.')
        read_aicc(path);self.aicc_session.capture(page);self.update_aicc(status='connected',message='AICC CSV 다운로드 완료 · 인증 상태 보호 저장됨',last_verified_at=now().isoformat(),browser_reused=reused)
        return {'path':str(path),'url':url,'browser_reused':reused}
