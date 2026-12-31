"""Restore only the dedicated administrator site's protected login state."""
import json
from urllib.parse import urlsplit
from .protected_session import save as protected_save,load as protected_load

ORIGIN='https://hitele-admin.allganize.ai'
HOST='hitele-admin.allganize.ai'


def site_cookie(cookie):
    return cookie.get('domain','').lstrip('.') in (HOST,'allganize.ai')


def capture(repo,context,page):
    if urlsplit(page.url).scheme!='https' or urlsplit(page.url).hostname!=HOST:
        raise ValueError('보이스봇 사이트 인증 상태의 출처를 확인할 수 없습니다.')
    state=context.storage_state(indexed_db=True)
    session=page.evaluate('() => Object.fromEntries(Object.entries(sessionStorage))')
    if not isinstance(state,dict) or not isinstance(session,dict):raise ValueError('보이스봇 사이트 인증 상태를 읽지 못했습니다.')
    cookies=[c for c in state.get('cookies',[]) if site_cookie(c)]
    origins=[o for o in state.get('origins',[]) if o.get('origin')==ORIGIN]
    protected_save(repo.root/'admin-auth.dpapi',{'origin':ORIGIN,'cookies':cookies,'origins':origins,'session':session})
    repo.log('admin_auth_saved',cookie_count=len(cookies),storage_origin_count=len(origins),session_key_count=len(session))


def restore(repo,context):
    try:state=protected_load(repo.root/'admin-auth.dpapi')
    except Exception:raise ValueError('보이스봇 사이트의 보호 저장된 인증을 복원하지 못했습니다. 서버 PC에서 다시 로그인해 주세요.') from None
    if not state:return
    if state.get('origin')!=ORIGIN:raise ValueError('보이스봇 사이트 인증 상태의 출처가 다릅니다.')
    cookies=[c for c in state.get('cookies',[]) if site_cookie(c)]
    origins=[o for o in state.get('origins',[]) if o.get('origin')==ORIGIN]
    if cookies or origins:context.set_storage_state({'cookies':cookies,'origins':origins})
    local={str(item['name']):str(item['value']) for origin in origins for item in origin.get('localStorage',[])}
    payload=json.dumps({'origin':ORIGIN,'local':local,'session':state.get('session',{})},ensure_ascii=True)
    context.add_init_script('''(() => { const saved='''+payload+'''; if(location.origin!==saved.origin)return;
      for(const [k,v] of Object.entries(saved.local))if(localStorage.getItem(k)===null)localStorage.setItem(k,v);
      for(const [k,v] of Object.entries(saved.session))if(sessionStorage.getItem(k)===null)sessionStorage.setItem(k,v);
    })();''')
