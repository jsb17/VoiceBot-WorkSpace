"""Wait for an actionable export control; never force-click or change filters."""
import time
import re
from urllib.parse import urlsplit


class ExportStateError(ValueError):pass

def select_export_version(page,version,log=lambda *a,**k:None):
    """Select the requested version in the export dialog, independently of URL filters."""
    page.get_by_role('dialog').first.wait_for(state='visible',timeout=15000)
    dialogs=[d for d in page.get_by_role('dialog').all() if d.is_visible()]
    controls=[c for d in dialogs for c in d.get_by_role('combobox').all() if c.is_visible()]
    if not controls:return False  # Older export forms have no separate version selector.
    if len(controls)!=1:raise ExportStateError('엑셀 팝업의 버전 선택 항목이 여러 개여서 요청 버전을 선택하지 못했습니다.')
    wanted=version if version and version!='all' else '전체';control=controls[0]
    if control.inner_text().strip()==wanted:return True
    control.click(timeout=10000)
    option=page.get_by_role('option',name=wanted,exact=True)
    try:option.wait_for(state='visible',timeout=20000)
    except Exception:raise ExportStateError('엑셀 팝업에 요청한 '+wanted+' 버전이 없습니다. 상담 날짜와 보이스봇 버전을 확인하세요.') from None
    option.click(timeout=10000);log('admin_export_version_selected',version=wanted)
    return True


def _cancelled(cancel):
    if cancel and cancel.is_set():raise InterruptedError('콜이력 다운로드를 취소했습니다.')


def _authenticated(page, login_error):
    url=urlsplit(page.url)
    if url.hostname!='hitele-admin.allganize.ai' or '/sign-in' in url.path:
        raise login_error('콜이력 조회 중 로그인이 만료되었습니다. 보이스봇 사이트 연결을 확인하세요.')


def complete_export_reason(dialog, log):
    """Fill only an explicitly labelled export purpose, never arbitrary text fields."""
    field=dialog.get_by_label(re.compile(r'(?:다운로드|내려받기|엑셀).*(?:사유|목적)|^(?:사유|목적)$'))
    if field.count()!=1:field=dialog.get_by_placeholder(re.compile(r'사유|목적'))
    if field.count()!=1 or not field.is_visible() or not field.is_enabled():return False
    if field.get_attribute('type')=='password':return False
    if not field.input_value().strip():
        field.fill('보이스봇 대화 품질 검수를 위한 데이터 분석',timeout=5000)
        log('admin_export_reason_completed',filled=True)
        return True
    return False


def export_form_state(dialog):
    """Counts and element states only; never log values, labels or conversation text."""
    fields=dialog.locator('input, textarea, select, [role="combobox"], [role="checkbox"]')
    counts={'required_empty':0,'checkboxes':0,'checked':0,'selects':0}
    for field in fields.all():
        kind=field.get_attribute('type');role=field.get_attribute('role')
        if kind=='checkbox' or role=='checkbox':
            counts['checkboxes']+=1
            if field.is_checked():counts['checked']+=1
        if role=='combobox':counts['selects']+=1
        if field.get_attribute('required') is not None or field.get_attribute('aria-required')=='true':
            try:
                if not field.input_value().strip():counts['required_empty']+=1
            except Exception:pass
    return counts


def wait_export_button(page, name, *, cancel=None, log=lambda *a,**k:None,
                       login_error=ExportStateError, timeout=45):
    deadline=time.monotonic()+timeout;state={'visible':0,'enabled':False,'actionable':False};previous=None;forms={}
    while time.monotonic()<deadline:
        _cancelled(cancel);_authenticated(page,login_error)
        # Prefer the live export dialog, excluding hidden dialogs and buttons.
        dialogs=[d for d in page.get_by_role('dialog').all() if d.is_visible()]
        if name=='내려받기':
            for dialog in dialogs:
                if dialog.get_by_role('button',name=name,exact=True).count():
                    complete_export_reason(dialog,log);forms=export_form_state(dialog)
        candidates=[b for d in dialogs for b in d.get_by_role('button',name=name,exact=True).all() if b.is_visible()]
        if not candidates:candidates=[b for b in page.get_by_role('button',name=name,exact=True).all() if b.is_visible()]
        state={'visible':len(candidates),'enabled':False,'actionable':False}
        if len(candidates)>1:
            log('admin_export_not_ready',control=name,reason='ambiguous_visible_controls',**state)
            raise ExportStateError(name+' 버튼이 여러 개 표시되어 다운로드 대상을 특정하지 못했습니다. 보이스봇 사이트 팝업 구성을 확인하세요.')
        if candidates:
            button=candidates[0]
            state['enabled']=button.is_enabled() and button.get_attribute('aria-disabled')!='true' and button.get_attribute('aria-busy')!='true'
            if state['enabled']:
                try:
                    # trial checks overlay, animation and hit target without sending an export.
                    button.click(trial=True,timeout=1000)
                    state['actionable']=True
                    log('admin_export_control_ready',control=name,**state)
                    return button
                except Exception as error:
                    if type(error).__name__!='TimeoutError':raise
        current=tuple(state.values())
        if current!=previous:log('admin_export_wait',control=name,**state);previous=current
        page.wait_for_timeout(250)
    log('admin_export_not_ready',control=name,**state,**forms)
    if state['visible'] and not state['enabled']:
        empty=page.locator('tbody td[colspan]').filter(has_text=re.compile(r'^\s*기록이 없습니다\s*\.?\s*$'))
        if empty.count()==1 and empty.is_visible():
            raise ExportStateError('선택한 상담 날짜·보이스봇 버전에 콜상담 기록이 없습니다. 로그인은 완료됐으며, 기록이 없어 내려받기 버튼이 비활성화되어 있습니다. 상담 날짜와 버전을 확인하세요.')
    if not state['visible']:reason='버튼이 표시되지 않았습니다'
    elif not state['enabled']:reason='버튼이 비활성화된 상태입니다. 조회 완료·다운로드 대상 선택·필수 입력값을 확인하세요'
    else:reason='버튼이 다른 팝업이나 로딩 화면에 가려져 클릭할 수 없습니다'
    raise ExportStateError('콜이력 '+name+' '+reason+' (버튼 준비 대기 시간 초과)')


def receive_call_download(context,page,button,*,cancel=None,log=lambda *a,**k:None,
                          phase=lambda value:None,login_error=ExportStateError,timeout=420):
    downloads=[];watched=[];dialog_kinds=[];http_errors=[]
    def received(download):
        if not downloads:downloads.append(download)
    def dialog_opened(dialog):
        # Never accept an unrecognised confirmation, credentials or agreements.
        dialog_kinds.append(dialog.type);dialog.dismiss()
    def watch(target):
        if target in watched:return
        watched.append(target);target.on('download',received);target.on('dialog',dialog_opened)
    def response_seen(response):
        if response.status in (401,403,429) or response.status>=500:
            if response.request.resource_type in ('xhr','fetch','document'):
                http_errors.append(response.status)
    for target in context.pages:watch(target)
    context.on('page',watch);context.on('response',response_seen)
    try:
        _cancelled(cancel);_authenticated(page,login_error)
        phase('콜이력 내려받기 버튼 실행')
        try:button.click(timeout=5000,no_wait_after=True)
        except Exception as error:
            if downloads:return downloads[0]
            if type(error).__name__=='TimeoutError':
                log('admin_export_click_blocked',reason='actionability_timeout')
                raise ExportStateError('콜이력 내려받기 버튼 클릭이 차단되었습니다. 팝업·로딩 화면과 버튼 활성 상태를 확인하세요.') from None
            raise
        log('admin_export_requested');phase('콜이력 XLSX 파일 수신 대기')
        deadline=time.monotonic()+timeout
        while time.monotonic()<deadline:
            if downloads:return downloads[0]
            _cancelled(cancel);_authenticated(page,login_error)
            if dialog_kinds:
                log('admin_export_confirmation_required',dialog_type=dialog_kinds[-1])
                raise ExportStateError('보이스봇 사이트가 추가 확인창을 표시하여 다운로드가 진행되지 않았습니다. 전용 Edge에서 확인이 필요합니다.')
            live=[p for p in context.pages if not p.is_closed()]
            if not live:raise ExportStateError('콜이력 다운로드 중 브라우저 창이 종료되었습니다.')
            live[0].wait_for_timeout(250)
        log('admin_export_file_timeout',http_statuses=sorted(set(http_errors)),timeout_seconds=timeout)
        suffix=' 서버 응답 상태: '+', '.join(map(str,sorted(set(http_errors)))) if http_errors else ''
        raise ExportStateError('콜이력 내려받기 요청은 실행됐지만 제한 시간 안에 XLSX 파일이 도착하지 않았습니다.'+suffix)
    finally:
        context.remove_listener('page',watch);context.remove_listener('response',response_seen)
        for target in watched:
            target.remove_listener('download',received);target.remove_listener('dialog',dialog_opened)
