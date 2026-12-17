import importlib.util
import json
from pathlib import Path
import threading
import time
from urllib.error import HTTPError
from urllib.request import Request, build_opener, ProxyHandler

import pytest
import report_api
from report_api import ReportService, ReportError
from customer_ai.config import load_config, save_config, data_dir
from customer_ai.storage import save_report


def test_report_view_and_exports_never_return_key(sample,monkeypatch):
    monkeypatch.setattr(report_api,'get_secret',lambda:'private-test-key-do-not-return')
    save_report(sample)
    service=ReportService()
    value=service.status(False)
    assert value['key_saved'] is True
    assert value['can_configure'] is False
    assert 'private-test-key' not in json.dumps(value)
    report=service.get('report',{'date':[str(sample.date)]},False)
    assert report['report']['title']==sample.title
    assert 'text' not in report['report']['sources'][0]
    body,mime,headers=service.export({'date':[str(sample.date)],'format':['docx']})
    assert body.startswith(b'PK') and 'wordprocessingml' in mime
    assert "filename*=UTF-8''" in headers['Content-Disposition']
    with pytest.raises(ReportError):service.get('report',{'date':['../../config']},False)


def test_shared_connection_requires_server_pc_and_validation(monkeypatch):
    from customer_ai import llm
    monkeypatch.setattr(report_api,'get_secret',lambda:'stored-test-key')
    calls=[]
    monkeypatch.setattr(llm,'validate_key',lambda config,key:calls.append(key))
    monkeypatch.setattr(report_api,'set_secret',lambda key:calls.append('saved'))
    service=ReportService()
    with pytest.raises(ReportError) as exc:service.post('connection/save',{},False)
    assert exc.value.status==403
    with pytest.raises(ReportError):service.post('connection/save',{},True)
    service.post('connection/validate',{},True)
    service.post('connection/save',{},True)
    assert calls==['stored-test-key']
    with pytest.raises(ReportError):service.post('connection/save',{'settings':{'deployment':'changed'}},True)


def test_generation_is_async_and_rejects_concurrent_calls(sample,monkeypatch):
    from customer_ai import service as core
    gate=threading.Event()
    def fake(config,key,force):
        gate.wait(3)
        return save_report(sample,replace=force)
    monkeypatch.setattr(core,'build_daily',fake)
    monkeypatch.setattr(report_api,'get_secret',lambda:'test-key')
    service=ReportService()
    code,value=service.post('generate',{'force':True},False)
    assert code==202 and value['job']['status']=='running'
    with pytest.raises(ReportError) as exc:service.post('generate',{'force':True},False)
    assert exc.value.status==409
    gate.set()
    deadline=time.monotonic()+5
    while service.job['status']=='running' and time.monotonic()<deadline:time.sleep(.02)
    assert service.job['status']=='succeeded'
    assert service.read(str(sample.date))[0]['title']==sample.title


def test_legacy_notification_flag_does_not_enable_shared_schedule(monkeypatch):
    config=load_config();config['notifications_enabled']=True;save_config(config)
    service=ReportService();calls=[]
    monkeypatch.setattr(service,'begin',lambda *args:calls.append(args))
    monkeypatch.setattr(report_api,'get_secret',lambda:'test-key')
    service.tick();assert not calls
    service.post('schedule',{'enabled':True,'notify_time':'00:01'},True)
    service.tick();service.tick()
    assert len(calls)==1 and calls[0][2] is False


def test_scheduler_request_from_remote_is_rejected():
    with pytest.raises(ReportError) as exc:ReportService().post('schedule',{'enabled':True},False)
    assert exc.value.status==403


def test_http_shared_service_and_settings_are_both_available(sample,monkeypatch):
    root=Path(__file__).resolve().parents[3]
    spec=importlib.util.spec_from_file_location('workspace_report_test_server',root/'server.py')
    server_module=importlib.util.module_from_spec(spec);spec.loader.exec_module(server_module)
    server_module.ALLOWED_HOSTS={'localhost'}
    server_module.REPOSITORY=server_module.WorkbookRepository(root/'Service/SettingValue/db/환경별설정값관리_하이텔레서비스.xlsx',data_dir()/'settings-backups')
    monkeypatch.setattr(report_api,'get_secret',lambda:'private-test-key')
    save_report(sample)
    server=server_module.ThreadingHTTPServer(('127.0.0.1',0),server_module.Handler)
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    opener=build_opener(ProxyHandler({}));base='http://localhost:'+str(server.server_port)
    try:
        with opener.open(base+'/api/services') as response:assert {'setting-value','customer-ai-report'} <= {item['id'] for item in json.load(response)}
        with opener.open(base+'/customer-ai-report/api/status') as response:
            value=response.read();assert b'private-test-key' not in value
        with opener.open(base+'/setting-value/api/settings') as response:assert json.load(response)['records']
        with pytest.raises(HTTPError) as exc:opener.open(Request(base+'/customer-ai-report/api/prompt',data=b'{"text":"test"}',headers={'Content-Type':'application/json','Origin':base}))
        assert exc.value.code==403
        with opener.open(base+'/api/session') as response:
            csrf=json.load(response)['csrf'];cookie=response.headers['Set-Cookie'].split(';')[0]
        body=json.dumps({'text':'Updated prompt for tests'}).encode()
        with opener.open(Request(base+'/customer-ai-report/api/prompt',data=body,headers={'Content-Type':'application/json','Origin':base,'Cookie':cookie,'X-CSRF-Token':csrf})) as response:assert response.status==200
        with opener.open(base+'/customer-ai-report/api/export?date='+str(sample.date)+'&format=pdf') as response:assert response.read().startswith(b'%PDF')
    finally:
        server.shutdown();server.server_close()
        if server_module.REPORT_SERVICE:server_module.REPORT_SERVICE.close()
