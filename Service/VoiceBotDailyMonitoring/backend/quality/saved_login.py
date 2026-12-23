"""Submit stored credentials only to the observed, exact first-party forms.

Never handles CAPTCHA, OTP, password resets or consent. These remain manual.
"""
import re
from urllib.parse import urlsplit
from .login_credentials import for_login,claim_attempt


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
            login=page.get_by_role('button',name='로그인',exact=True)
            login.wait_for(state='visible',timeout=30000)
            login.click()
            page.wait_for_url(re.compile(r'^https://account\.lguplus\.com/login(?:[/?#]|$)'),timeout=60000)
        if not _trusted(page,'account.lguplus.com') or not urlsplit(page.url).path.startswith('/login'):return False
        user=page.locator('input[name="id"]');password=page.locator('input[name="password"]')
    else:return False
    user.wait_for(state='visible',timeout=30000);password.wait_for(state='visible',timeout=30000)
    # Revalidate immediately before entering credentials, even after redirects.
    expected='hitele-admin.allganize.ai' if site=='admin' else 'account.lguplus.com'
    if not _trusted(page,expected):return False
    if not claim_attempt(repo,site):return False
    user.fill(value['username']);password.fill(value['password'])
    page.get_by_role('button',name='로그인',exact=True).click()
    return True
