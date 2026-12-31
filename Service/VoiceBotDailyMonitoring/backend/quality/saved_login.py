"""Submit stored credentials only to the observed, exact first-party forms.

Never handles CAPTCHA, OTP, password resets or consent. These remain manual.
"""
import re
from urllib.parse import urlsplit
from .login_credentials import for_login,claim_attempt
from .login_state import ready_button,check_failure


def _trusted(page,host):
    location=urlsplit(page.url)
    return location.scheme=='https' and location.hostname==host


def submit(repo,page,site):
    value=for_login(repo,site)
    if not value:return False
    if site=='admin':
        if not _trusted(page,'hitele-admin.allganize.ai') or '/sign-in' not in urlsplit(page.url).path:return False
        user=page.locator('#admin-id');password=page.locator('#admin-password')
    elif site=='aicc':
        if _trusted(page,'aicccloud.lguplus.co.kr') and urlsplit(page.url).path.startswith('/portal/login/tenants'):
            tenant=page.get_by_placeholder('소속 코드를 입력하세요',exact=True)
            if tenant.count() and tenant.is_visible():
                tenant.fill(value['tenant']);page.get_by_role('button',name='확인',exact=True).click()
            login=ready_button(page,site)
            login.click()
            page.wait_for_url(re.compile(r'^https://account\.lguplus\.com/login(?:[/?#]|$)'),timeout=60000)
        if not _trusted(page,'account.lguplus.com') or not urlsplit(page.url).path.startswith('/login'):return False
        user=page.locator('input[name="id"]');password=page.locator('input[name="password"]')
    else:return False
    user.wait_for(state='visible',timeout=30000);password.wait_for(state='visible',timeout=30000)
    # Revalidate immediately before entering credentials, even after redirects.
    expected='hitele-admin.allganize.ai' if site=='admin' else 'account.lguplus.com'
    if not _trusted(page,expected):return False
    check_failure(page,site)
    user.fill(value['username']);password.fill(value['password']);password.press('Tab')
    button=ready_button(page,site)
    if not _trusted(page,expected):return False
    if not claim_attempt(repo,site):return False
    button.click()
    return True


def complete_actor(repo,page):
    """Finish the observed existing-user picker after the shared account login."""
    if not _trusted(page,'hitele-admin.allganize.ai') or urlsplit(page.url).path!='/sign-in':return False
    user=page.locator('#admin-id')
    if user.count()==1 and user.is_visible():return False
    name=page.get_by_placeholder('이름',exact=True)
    register=page.get_by_role('button',name='등록',exact=True)
    if name.count()!=1 or not name.is_visible() or register.count()!=1 or not register.is_visible():return False
    value=for_login(repo,'admin') or {}
    actor=value.get('actor_name','').strip()
    if not actor:raise ValueError('보이스봇 사이트: ID·비밀번호 인증 후 사용자 이름 선택이 필요합니다. 서버 PC의 자동 로그인 설정에 로그인 사용자 이름을 저장하세요.')
    choice=page.get_by_role('button',name=actor,exact=True)
    if choice.count()!=1 or not choice.is_visible():raise ValueError('보이스봇 사이트: 저장된 사용자 이름을 기존 이름 목록에서 찾지 못했습니다. 자동 로그인 설정의 이름을 확인하세요.')
    # Select an already listed user; never type/register a new identity.
    choice.click(timeout=10000)
    page.wait_for_timeout(500)
    if not _trusted(page,'hitele-admin.allganize.ai'):raise ValueError('사용자 선택 중 다른 사이트로 이동하여 로그인을 중단했습니다.')
    if urlsplit(page.url).path=='/sign-in' and name.count()==1 and name.is_visible() and register.count()==1 and register.is_visible():register.click(timeout=10000)
    return True
