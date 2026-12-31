"""Handle an AICC export across confirmations and download popup tabs."""
import re
import time

def receive_download(context,page,button,cancel=None,log=lambda *a,**k:None,timeout=90):
    result=[];watched=[];decided=set()
    def received(download):
        if not result:result.append(download)
    def js_dialog(dialog):
        text=dialog.message
        if dialog.type=='confirm' and '다운로드' in text and not re.search('약관|계약|서명',text):dialog.accept()
        elif dialog.type=='alert':dialog.dismiss()
        else:dialog.dismiss();log('aicc_dialog_requires_user',kind=dialog.type)
    def watch(target):
        watched.append(target);target.on('download',received);target.on('dialog',js_dialog)
    for target in context.pages:watch(target)
    context.on('page',watch)
    deadline=time.monotonic()+timeout
    try:
        button.click(timeout=30000)
        while time.monotonic()<deadline:
            if result:return result[0]
            if cancel and cancel.is_set():raise InterruptedError('U+ 사이트 다운로드를 취소했습니다.')
            live=[p for p in context.pages if not p.is_closed()]
            if not live:raise ValueError('U+ 사이트 다운로드 창이 종료되었습니다.')
            for target in live:
                dialogs=target.get_by_role('dialog')
                for dialog in dialogs.all():
                    if not dialog.is_visible():continue
                    if result:return result[0]
                    try:text=dialog.inner_text(timeout=1000)
                    except Exception as error:
                        if type(error).__name__!='TimeoutError':raise
                        # The reason modal can unmount between visibility and text reads.
                        if result:return result[0]
                        continue
                    if not re.search('다운로드|내려받기',text):continue
                    if re.search('이용약관|계약에 동의|전자서명',text):raise ValueError('U+ 사이트 다운로드 화면에서 추가 약관 확인이 필요합니다. 전용 Chrome에서 직접 확인하세요.')
                    if dialog.get_by_label(re.compile('비밀번호|인증번호')).count():raise ValueError('U+ 사이트 다운로드에 추가 비밀번호/인증번호 입력이 필요합니다. 전용 Chrome에서 확인하세요.')
                    reason=dialog.get_by_label(re.compile('(다운로드|열람).*(사유|목적)'))
                    if reason.count()!=1:
                        reason=dialog.get_by_placeholder(re.compile('사유|10자'))
                    if reason.count()!=1:
                        reason=dialog.get_by_role('textbox')
                    if reason.count()==1:reason.fill('보이스봇 대화 품질 검수를 위한 데이터 분석')
                    confirm=dialog.get_by_role('button',name='다운로드',exact=True)
                    if confirm.count()!=1:confirm=dialog.get_by_role('button',name=re.compile(r'^(내려받기|확인|다운로드 실행)$'))
                    key=text[:120]
                    if confirm.count()==1 and confirm.is_enabled() and key not in decided:
                        decided.add(key);log('aicc_export_confirmation',handled=True);confirm.click(timeout=5000,no_wait_after=True)
                        if result:return result[0]
                        break
            live[0].wait_for_timeout(250)
        raise ValueError('U+ 사이트 다운로드 요청 후 90초 안에 파일을 받지 못했습니다. 추가 확인창·다운로드 권한·처리 상태를 확인하세요.')
    finally:
        context.remove_listener('page',watch)
        for target in watched:
            target.remove_listener('download',received);target.remove_listener('dialog',js_dialog)
