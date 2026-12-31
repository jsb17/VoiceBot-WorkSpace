"""Current-user protected site credentials, never returned through the API."""
import threading
import time
import re
from .protected_session import save as protected_save,load as protected_load

SITES=('admin','aicc')
_lock=threading.RLock()
_attempts={}


def _read(repo):
    try:value=protected_load(repo.root/'site-credentials.dpapi') or {}
    except Exception:raise ValueError('서버 Windows 계정의 저장된 로그인 정보를 읽지 못했습니다.') from None
    if not isinstance(value,dict):raise ValueError('저장된 로그인 정보의 형식을 확인하세요.')
    return value


def status(repo):
    with _lock:
        value=_read(repo)
        return {site:{'enabled':bool(value.get(site,{}).get('enabled')),
                      'username':value.get(site,{}).get('username',''),
                      'tenant':value.get(site,{}).get('tenant','hitele' if site=='aicc' else ''),
                      'password_saved':bool(value.get(site,{}).get('password')),'actor_name':value.get(site,{}).get('actor_name','')} for site in SITES}


def save(repo,body):
    site=body.get('site')
    if site not in SITES:raise ValueError('로그인 사이트를 확인하세요.')
    enabled=body.get('enabled');username=body.get('username','');password=body.get('password','');tenant=body.get('tenant','hitele' if site=='aicc' else '')
    if not isinstance(enabled,bool):raise ValueError('자동 로그인 ON/OFF를 확인하세요.')
    if not isinstance(username,str) or len(username)>254 or any(c in username for c in '\r\n\x00'):raise ValueError('아이디를 확인하세요.')
    if not isinstance(password,str) or len(password)>512 or '\x00' in password:raise ValueError('비밀번호는 512자 이내로 입력하세요.')
    if site=='aicc' and (not isinstance(tenant,str) or not re.fullmatch(r'[a-zA-Z0-9_-]{1,100}',tenant)):raise ValueError('U+ 사이트 소속 코드를 확인하세요.')
    with _lock:
        value=_read(repo);old=value.get(site,{})
        actor=body.get('actor_name',old.get('actor_name','')) if site=='admin' else ''
        if not isinstance(actor,str) or len(actor)>80 or any(c in actor for c in '\r\n\x00'):raise ValueError('로그인 사용자 이름을 80자 이내로 입력하세요.')
        # A blank password retains the saved value only for the same account.
        password=password or (old.get('password','') if username.strip()==old.get('username','') else '')
        if enabled and (not username.strip() or not password):raise ValueError('자동 로그인을 켜려면 아이디·비밀번호를 입력하세요.')
        value[site]={'enabled':enabled,'username':username.strip(),'password':password,'tenant':tenant if site=='aicc' else '','actor_name':actor.strip()}
        try:protected_save(repo.root/'site-credentials.dpapi',value)
        except Exception:raise ValueError('로그인 정보를 서버 Windows 계정으로 보호 저장하지 못했습니다.') from None
        _attempts.pop((str(repo.root),site),None)
    return status(repo)


def delete(repo,site):
    if site not in SITES:raise ValueError('로그인 사이트를 확인하세요.')
    with _lock:
        value=_read(repo);value.pop(site,None)
        try:protected_save(repo.root/'site-credentials.dpapi',value)
        except Exception:raise ValueError('저장된 로그인 정보를 삭제하지 못했습니다.') from None
        _attempts.pop((str(repo.root),site),None)
    return status(repo)


def for_login(repo,site):
    with _lock:
        value=_read(repo).get(site,{})
        return dict(value) if value.get('enabled') and value.get('username') and value.get('password') else None


def claim_attempt(repo,site):
    """One form submission per site per two minutes, including failed logins."""
    with _lock:
        key=(str(repo.root),site);current=time.monotonic()
        if current-_attempts.get(key,-1000)<120:return False
        _attempts[key]=current;return True
