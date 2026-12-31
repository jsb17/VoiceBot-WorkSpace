import importlib.util,json,threading,time
from pathlib import Path
from http.cookiejar import CookieJar
from urllib.request import build_opener,ProxyHandler,HTTPCookieProcessor,Request
from urllib.error import HTTPError
import pytest
import report_api
from test_report_chat import connected,save,body

def test_chat_http_csrf_browser_ownership_and_daily_history(sample,connected,monkeypatch):
    root=Path(__file__).resolve().parents[3];spec=importlib.util.spec_from_file_location('report_chat_http_server',root/'server.py');server=importlib.util.module_from_spec(spec);spec.loader.exec_module(server)
    server.ALLOWED_HOSTS={'localhost'};monkeypatch.setattr(report_api,'get_secret',lambda:'fixture-key');value,revision=save(sample)
    http=server.ThreadingHTTPServer(('127.0.0.1',0),server.Handler);threading.Thread(target=http.serve_forever,daemon=True).start();base='http://localhost:'+str(http.server_port)
    a=build_opener(ProxyHandler({}),HTTPCookieProcessor(CookieJar()));b=build_opener(ProxyHandler({}),HTTPCookieProcessor(CookieJar()))
    def get(client,path):
        with client.open(base+path,timeout=10) as response:return json.load(response)
    def ask(client,payload,csrf=True):
        headers={'Content-Type':'application/json','Origin':base}
        if csrf:headers['X-CSRF-Token']=get(client,'/api/session')['csrf']
        with client.open(Request(base+'/customer-ai-report/api/chat/ask',data=json.dumps(payload).encode(),headers=headers),timeout=10) as response:return json.load(response)
    query='/customer-ai-report/api/chat/threads?date='+value['date']
    try:
        assert get(a,query)['threads']==[];assert get(b,query)['threads']==[]
        with pytest.raises(HTTPError) as error:ask(a,body(value,revision),False)
        assert error.value.code==403
        receipt=ask(a,body(value,revision));url='/customer-ai-report/api/chat/thread?date='+value['date']+'&id='+receipt['thread_id'];end=time.monotonic()+8
        while time.monotonic()<end:
            view=get(a,url)
            if view['messages'][0]['status']=='complete':break
            time.sleep(.02)
        assert view['messages'][0]['status']=='complete' and view['thread']['mine']
        assert get(b,url)['thread']['mine'] is False
        with pytest.raises(HTTPError) as error:ask(b,body(value,revision,thread_id=receipt['thread_id']))
        assert error.value.code==403
        assert '다른 사용자' in json.load(error.value)['error']
        assert len(get(a,query)['threads'])==1
        assert get(a,'/customer-ai-report/api/chat/threads?date=2000-01-01')['threads']==[]
    finally:
        http.shutdown();http.server_close()
        if server.REPORT_SERVICE:server.REPORT_SERVICE.close()
