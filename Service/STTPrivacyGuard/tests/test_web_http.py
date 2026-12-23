import http.cookiejar
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from urllib.error import HTTPError
from urllib.request import Request, build_opener, HTTPCookieProcessor, ProxyHandler

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
from stt_api import PrivacyService


class WebHttpTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(__file__).resolve().parents[3]
        spec = importlib.util.spec_from_file_location('stt_http_test_server', root / 'server.py')
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)
        self.module.STT_SERVICE = PrivacyService(Path(self.temp.name) / 'db')
        self.module.ALLOWED_HOSTS = {'localhost'}
        self.server = self.module.ThreadingHTTPServer(('127.0.0.1', 0), self.module.Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = 'http://localhost:' + str(self.server.server_port)
        self.client = build_opener(ProxyHandler({}), HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.get('/stt-privacy/api/status')
        self.csrf = self.get('/api/session')['csrf']

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.temp.cleanup()

    def get(self, path):
        with self.client.open(self.base + path) as response:
            return json.load(response)

    def post(self, path, body, csrf=True):
        headers = {'Origin': self.base, 'Content-Type': 'application/json'}
        if csrf:
            headers['X-CSRF-Token'] = self.csrf
        with self.client.open(Request(self.base + path, data=json.dumps(body).encode(), headers=headers)) as response:
            return json.load(response)

    def test_upload_scan_download_and_csrf(self):
        with self.assertRaises(HTTPError) as error:
            self.post('/stt-privacy/api/uploads/start', {}, csrf=False)
        self.assertEqual(error.exception.code, 403)
        ident = self.post('/stt-privacy/api/uploads/start', {})['id']
        headers = {'Origin': self.base, 'Content-Type': 'application/octet-stream', 'X-CSRF-Token': self.csrf}
        raw = '상담내용\n연락처 010-2345-6789입니다.'.encode()
        with self.client.open(Request(self.base + '/stt-privacy/api/upload?id=' + ident + '&name=test.csv', data=raw, headers=headers)) as response:
            self.assertEqual(response.status, 200)
        job = self.post('/stt-privacy/api/batch', {'upload_id': ident})
        for _ in range(100):
            state = self.get('/stt-privacy/api/job?id=' + job['id'])
            if state['status'] != 'running':
                break
            time.sleep(.02)
        self.assertEqual(state['status'], 'complete')
        with self.client.open(self.base + '/stt-privacy/api/download?id=' + job['id'] + '&kind=export&format=txt') as response:
            self.assertIn('attachment', response.headers['Content-Disposition'])
            self.assertNotIn(b'010-2345-6789', response.read())
        foreign = build_opener(ProxyHandler({}))
        with self.assertRaises(HTTPError) as error:
            foreign.open(self.base + '/stt-privacy/api/result?id=' + job['id'])
        self.assertEqual(error.exception.code, 404)

    def test_routes_registry_and_service_separation(self):
        services = self.get('/api/services')
        self.assertTrue({'setting-value', 'customer-ai-report', 'stt-privacy', 'quality-monitor'} <= {s['id'] for s in services})
        for path in ('single', 'folder', 'batch', 'master', 'simulation', 'history', 'help'):
            with self.client.open(self.base + '/stt-privacy/' + path) as response:
                self.assertIn('text/html', response.headers['Content-Type'])
        state = self.get('/stt-privacy/api/status')
        self.assertGreaterEqual(state['rule_count'], 17)
        self.assertFalse(state['admin_configured'])


if __name__ == '__main__':
    unittest.main()
