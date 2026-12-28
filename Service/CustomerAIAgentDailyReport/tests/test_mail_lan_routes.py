"""Exercise the real workspace router with a LAN Host, not just ReportService."""
from pathlib import Path
from http.client import HTTPConnection
from unittest.mock import Mock
import importlib.util,json,threading
import pytest
import report_api
from customer_ai import mailer,report_db

@pytest.fixture
def lan_server(monkeypatch):
    root=Path(__file__).resolve().parents[3]
    spec=importlib.util.spec_from_file_location('mail_lan_test_workspace',root/'server.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    report_db.save_state('mail-settings',{**mailer.DEFAULTS,'sender':'fixture@naver.com','recipients':['one@lge.com'],'send_time':'10:15'})
    monkeypatch.setattr(mailer,'get_secret',lambda *a:None)
    module.REPORT_SERVICE=report_api.ReportService();module.ALLOWED_HOSTS={'10.166.102.176'}
    class Handler(module.Handler):
        admin=False
        def local_client(self):return type(self).admin
        def log_message(self,*a):pass
    server=module.ThreadingHTTPServer(('127.0.0.1',0),Handler)
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    host=f'10.166.102.176:{server.server_port}'
    cookie=None;csrf=None
    def request(path,body=None,with_csrf=True):
        nonlocal cookie,csrf
        connection=HTTPConnection('127.0.0.1',server.server_port,timeout=5)
        headers={'Host':host}
        if body is not None:
            headers.update({'Content-Type':'application/json','Origin':'http://'+host})
            if with_csrf:headers.update({'Cookie':cookie,'X-CSRF-Token':csrf})
        connection.request('GET' if body is None else 'POST',path,None if body is None else json.dumps(body),headers)
        response=connection.getresponse();value=json.loads(response.read())
        if path=='/api/session':cookie=response.getheader('Set-Cookie').split(';')[0];csrf=value['csrf']
        connection.close();return response.status,value
    request('/api/session')
    try:yield module,Handler,request
    finally:server.shutdown();server.server_close();module.REPORT_SERVICE.close()

def test_employee_lan_can_read_saved_mail_and_subscribe_other_domains(lan_server):
    module,handler,request=lan_server
    code,value=request('/customer-ai-report/api/mail')
    assert code==200 and value['sender']=='fixture@naver.com' and value['recipients']==['one@lge.com']
    assert value['effective_send_time']=='10:15' and 'password_saved' not in value
    code,value=request('/customer-ai-report/api/mail/recipients',{'recipient':'new@example.org'})
    assert code==200 and 'new@example.org' in value['recipients']
    assert request('/customer-ai-report/api/mail/recipients',{'recipient':'no-token@gmail.com'},False)[0]==403
    for path in ('mail','mail/test','mail/retry','mail/check'):
        assert request('/customer-ai-report/api/'+path,{'sender':'other@naver.com'})[0]==403

def test_lan_admin_can_save_nonsecret_settings_but_not_change_credentials(lan_server):
    module,handler,request=lan_server;handler.admin=True
    code,value=request('/customer-ai-report/api/mail');assert code==200 and 'password_saved' in value
    body={**mailer.DEFAULTS,'sender':'fixture@naver.com','recipients':['a@gmail.com','b@naver.com'],'send_time':'11:00'}
    code,result=request('/customer-ai-report/api/mail',body)
    assert code==200 and result['recipients']==body['recipients'] and result['send_time']=='11:00'
    for patch in ({'sender':'other@naver.com'},{'password':'synthetic-secret-not-saved'}):
        assert request('/customer-ai-report/api/mail',{**body,**patch})[0]==403
    assert mailer.settings()['sender']=='fixture@naver.com'
    send=Mock(return_value={'ok':True});module.REPORT_SERVICE.mailer.send_test=send
    assert request('/customer-ai-report/api/mail/test',{'recipient':'a@gmail.com'})[0]==200
    send.assert_called_once()
