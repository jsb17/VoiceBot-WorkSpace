"""Observe login readiness and explicit first-party errors without forced clicks."""
import re,time
from urllib.parse import urlsplit

def check_failure(page,site):
    from .collector import LoginRequired
    if site!='aicc' or urlsplit(page.url).hostname!='account.lguplus.com':return
    error=page.get_by_text(re.compile(r'캡[챠차] 인증 요청에 실패')).first
    if error.count()==1 and error.is_visible():
        raise LoginRequired('U+ 사이트: 캡챠 인증 요청 실패로 사이트의 보안 인증이 완료되지 않았습니다. 서버 PC의 U+ Chrome 화면에서 인증 상태를 확인하세요. ID·비밀번호를 반복 제출하지 않고 중단했습니다.')

def ready_button(page,site,timeout=45):
    from .collector import LoginRequired
    button=page.get_by_role('button',name='로그인',exact=True)
    button.wait_for(state='visible',timeout=30000)
    end=time.monotonic()+timeout
    while time.monotonic()<end:
        check_failure(page,site)
        if button.is_enabled() and button.get_attribute('aria-disabled')!='true' and button.get_attribute('aria-busy')!='true':return button
        page.wait_for_timeout(250)
    raise LoginRequired(('U+ 사이트' if site=='aicc' else '보이스봇 사이트')+': 로그인 버튼이 활성화되지 않았습니다. 입력값 확인 또는 사이트의 보안 인증 준비가 끝나지 않아 계정을 제출하지 않았습니다.')
