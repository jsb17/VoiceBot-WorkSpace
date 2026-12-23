"""Reuse the AICC tab, with Windows-user-protected restart state."""
import json
from urllib.parse import urlsplit
from .protected_session import save as protected_save,load as protected_load

ORIGIN='https://aicccloud.lguplus.co.kr'

def lgu_host(host):return host=='lguplus.co.kr' or host.endswith('.lguplus.co.kr')

def lgu_origin(origin):
    value=urlsplit(origin)
    return value.scheme=='https' and lgu_host(value.hostname or '')
class AiccSession:
    def __init__(self,repo):
        self.repo=repo;self.runtime=None;self.context=None;self.page=None;self.headed=False

    def engine(self):
        # All browser contexts on the collector thread must use this one runtime.
        # Starting a second sync_playwright while this one is alive fails.
        if self.runtime is None:
            from playwright.sync_api import sync_playwright
            self.runtime=sync_playwright().start()
        return self.runtime

    def open(self,login=False):
        # A visible login is needed if an automatic headless launch lacked auth.
        if self.context is not None:
            live=[page for page in self.context.pages if not page.is_closed()]
            if not live or login and not self.headed:self.close()
            else:
                if self.page is None or self.page.is_closed():self.page=live[-1]
                try:
                    self.page.title()  # Flush pending close events before reusing cached page state.
                    if login:self.page.bring_to_front()
                    return self.context,self.page,True
                except Exception:self.close()
        settings=self.repo.settings();profile=self.repo.root/'aicc-browser-profile';profile.mkdir(parents=True,exist_ok=True)
        self.engine();self.headed=login or not settings.get('headless',True)
        try:
            self.context=self.runtime.chromium.launch_persistent_context(str(profile),channel=settings.get('browser_channel','msedge'),headless=not self.headed,accept_downloads=True)
            if not login:self.restore()
            self.page=self.context.pages[0] if self.context.pages else self.context.new_page()
            return self.context,self.page,False
        except BaseException:self.close();raise

    def select_page(self,page):self.page=page

    @property
    def auth_path(self):return self.repo.root/'aicc-auth.dpapi'

    def capture(self,page):
        if urlsplit(page.url).scheme!='https' or urlsplit(page.url).hostname!='aicccloud.lguplus.co.kr':raise ValueError('AICC 인증 상태의 출처를 확인할 수 없습니다.')
        state=self.context.storage_state(indexed_db=True)
        session=page.evaluate('() => Object.fromEntries(Object.entries(sessionStorage))')
        if not isinstance(state,dict) or not isinstance(session,dict):raise ValueError('AICC 인증 상태를 읽지 못했습니다.')
        # Only this app's AICC origin, never unrelated SSO/browser profiles.
        cookies=[c for c in state.get('cookies',[]) if lgu_host(c.get('domain','').lstrip('.'))]
        origins=[o for o in state.get('origins',[]) if lgu_origin(o.get('origin',''))]
        protected_save(self.auth_path,{'origin':ORIGIN,'cookies':cookies,'origins':origins,'session':session})
        self.repo.log('aicc_auth_saved',cookie_count=len(cookies),storage_origin_count=len(origins),session_key_count=len(session))

    def restore(self):
        try:state=protected_load(self.auth_path)
        except Exception:raise ValueError('저장된 AICC 인증 상태를 복원하지 못했습니다. 현재 서버 Windows 계정에서 AICC 로그인 연결을 다시 진행하세요.') from None
        if not state:return
        if state.get('origin')!=ORIGIN:raise ValueError('AICC 인증 상태의 출처가 다릅니다.')
        cookies=[c for c in state.get('cookies',[]) if lgu_host(c.get('domain','').lstrip('.'))]
        origins=[o for o in state.get('origins',[]) if lgu_origin(o.get('origin',''))]
        if cookies or origins:self.context.set_storage_state({'cookies':cookies,'origins':origins})
        origins=[o for o in origins if o.get('origin')==ORIGIN]
        storage={str(item['name']):str(item['value']) for o in origins for item in o.get('localStorage',[])}
        payload=json.dumps({'origin':ORIGIN,'local':storage,'session':state.get('session',{})},ensure_ascii=True)
        self.context.add_init_script('''(() => { const saved='''+payload+'''; if(location.origin!==saved.origin)return;
          for(const [k,v] of Object.entries(saved.local))if(localStorage.getItem(k)===null)localStorage.setItem(k,v);
          for(const [k,v] of Object.entries(saved.session))if(sessionStorage.getItem(k)===null)sessionStorage.setItem(k,v);
        })();''')

    def close(self):
        context,runtime=self.context,self.runtime
        self.context=None;self.runtime=None;self.page=None
        try:
            if context is not None:context.close()
        except Exception:pass
        finally:
            if runtime is not None:
                try:runtime.stop()
                except Exception:pass
