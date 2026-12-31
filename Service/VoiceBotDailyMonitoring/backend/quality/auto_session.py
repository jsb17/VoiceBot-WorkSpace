"""Bounded first-party session recovery; no manual login fallback in scheduled jobs."""
import time
import re
from urllib.parse import urlsplit
from .saved_login import submit,complete_actor


def ensure(repo,page,site,target,stop,timeout=75,cancel=None):
    from .collector import LoginRequired
    deadline=time.monotonic()+timeout;attempted=False;navigated=False;actor_completed=False
    label='보이스봇 사이트' if site=='admin' else 'U+ 사이트'
    host='hitele-admin.allganize.ai' if site=='admin' else 'aicccloud.lguplus.co.kr'
    while time.monotonic()<deadline:
        if stop.is_set() or cancel and cancel.is_set():raise InterruptedError('자동 로그인을 중단했습니다.')
        location=urlsplit(page.url)
        login=(location.hostname==host and ('/sign-in' in location.path if site=='admin' else '/portal/login' in location.path)) or (site=='aicc' and location.hostname=='account.lguplus.com' and location.path.startswith('/login'))
        if login:
            from .login_state import check_failure
            check_failure(page,site)
            if site=='admin' and not actor_completed and complete_actor(repo,page):
                actor_completed=True;continue
            if not attempted:
                attempted=True
                if not submit(repo,page,site):
                    raise LoginRequired(label+': 자동 로그인 계정이 없거나 재시도 대기 중입니다. 자동 로그인 설정을 확인하세요.')
        elif location.scheme=='https' and location.hostname==host:
            if site=='admin':
                ready=page.locator('[role="radio"][aria-checked="true"]')
            else:
                if location.path!='/portal/callagent/monitoring/all-conversations' and not navigated:
                    page.goto(target,wait_until='domcontentloaded',timeout=60000);navigated=True;continue
                ready=page.get_by_role('button',name='대화록 다운로드',exact=True)
            if ready.count() and ready.first.is_visible():return
        page.wait_for_timeout(500)
    step='사용자 이름 등록 후 화면 이동' if actor_completed else 'ID·비밀번호 제출 후 인증 응답' if attempted else '로그인 화면 준비'
    raise LoginRequired(label+': '+step+' 시간이 초과되었습니다. 추가 인증 또는 사이트 응답 상태를 확인하세요.')
