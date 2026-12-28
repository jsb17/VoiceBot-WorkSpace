import io
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from threading import Event

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
from stt_api import PrivacyService, PrivacyError
from guard.files import SAMPLE


class WebIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.service = PrivacyService(Path(self.temporary.name) / 'db')
        self.owner = 'browser-a'

    def tearDown(self):
        for job in self.service.jobs.values():
            job['cancel'].set()
        self.temporary.cleanup()

    def wait(self, job):
        deadline = time.monotonic() + 20
        while self.service.job(self.owner, job['id'])['status'] == 'running' and time.monotonic() < deadline:
            time.sleep(.02)
        value = self.service.job(self.owner, job['id'])
        self.assertNotEqual(value['status'], 'failed', value.get('error'))
        self.assertNotEqual(value['status'], 'running')
        return value

    def upload(self, names):
        ident = self.service.start_upload(self.owner)['id']
        for name, raw in names:
            self.service.upload_file(self.owner, ident, name, len(raw), io.BytesIO(raw))
        return ident

    def test_single_engine_export_and_browser_isolation(self):
        job = self.wait(self.service.post('single', {'text': SAMPLE}, self.owner, True))
        result = self.service.result(self.owner, job['id'])
        self.assertNotIn('010-2345-6789', result['results'][0]['output'])
        self.assertIn('[고객]', result['results'][0]['output'])
        with self.assertRaises(PrivacyError):
            self.service.get('result', {'id': [job['id']]}, 'different-browser', False)
        self.assertEqual(self.service.list_jobs('different-browser'), [])
        for extension in ('csv', 'txt', 'json'):
            path, _, _ = self.service.download({'id': [job['id']], 'kind': ['export'], 'format': [extension]}, self.owner)
            self.assertTrue(path.exists())
            self.assertNotIn('010-2345-6789', path.read_text(encoding='utf-8-sig'))
        protected = self.service.job_root(self.owner, job['id']) / 'result.protected.json'
        self.assertNotIn('검토 필요', protected.read_text(encoding='utf-8'))

    def test_template_upload_cleanup_and_pagination(self):
        rows = '상담내용\n' + '\n'.join('연락처 010-2345-6789입니다.' for _ in range(51))
        source=Path(self.temporary.name)/'template.csv';source.write_text(rows,encoding='utf-8')
        job = self.wait(self.service.post('batch', {'source':str(source)}, self.owner, True))
        data = self.service.get('result', {'id': [job['id']], 'offset': ['50']}, self.owner, True)['result']
        self.assertEqual(data['total'], 51)
        self.assertEqual(len(data['results']), 1)


    def test_folder_selection_non_recursive_and_reopen(self):
        source=Path(self.temporary.name)/'chosen';(source/'nested').mkdir(parents=True)
        (source/'root.txt').write_text(SAMPLE,encoding='utf-8');(source/'nested/ignored.txt').write_text(SAMPLE,encoding='utf-8')
        job = self.wait(self.service.post('folder', {'source':str(source), 'recursive':False}, self.owner, True))
        result = self.service.result(self.owner, job['id'])
        self.assertEqual(result['report']['total'], 1)
        self.assertTrue(result['mapping']['문서_0001'].endswith('root.txt'))
        path, _, _ = self.service.download({'id': [job['id']], 'kind': ['zip']}, self.owner)
        self.assertTrue(path.exists())
        original = self.service.job_root(self.owner, job['id']) / 'artifacts' / result['folder']
        reopened = self.wait(self.service.post('import', {'source': str(original)}, self.owner, True))
        self.assertEqual(self.service.result(self.owner, reopened['id'])['report']['completed'], 1)

    def test_admin_criteria_and_stale_result_export(self):
        with self.assertRaises(PrivacyError):
            self.service.post('admin/create', {'password': 'test-password-long'}, self.owner, False)
        token = self.service.post('admin/create', {'password': 'test-password-long'}, self.owner, True)['token']
        job = self.wait(self.service.post('single', {'text': SAMPLE}, self.owner, True))
        self.service.post('rules/toggle', {'id': 'email', 'reason': 'synthetic test', 'admin_token': token}, self.owner, True)
        with self.assertRaises(PrivacyError):
            self.service.download({'id': [job['id']], 'kind': ['export'], 'format': ['csv']}, self.owner)
        self.assertNotIn('test-password-long', json.dumps(self.service.get('status', {}, self.owner, False)))

    def test_upload_rejects_traversal_and_foreign_owner(self):
        ident = self.service.start_upload(self.owner)['id']
        for name in ('../escape.txt', '/absolute.txt', 'C:/x.txt', 'a/../../x.txt'):
            with self.assertRaises(PrivacyError):
                self.service.upload_file(self.owner, ident, name, 1, io.BytesIO(b'a'))
        with self.assertRaises(PrivacyError):
            self.service.upload_file('other-owner', ident, 'file.txt', 1, io.BytesIO(b'a'))
        with self.assertRaises(PrivacyError):
            self.service.post('folder', {'source': str(Path(self.temporary.name))}, self.owner, False)

    def test_simulation_runs_real_documents_without_audit(self):
        simulation = self.service.post('simulation/create', {'scenario': 'documents'}, self.owner, True)
        for _ in range(4):
            self.wait(self.service.post('simulation/step', {'id': simulation['id']}, self.owner, True))
        value = self.service.get('result', {'id': [simulation['id']]}, self.owner, True)['result']
        self.assertEqual(len(value['frames']), 4)
        self.assertTrue(any(file['name'].endswith('.docx') and '수정본' in file['name'] for file in value['files']))
        self.assertEqual(self.service.store.history(), [])
        self.assertTrue(self.service.download({'id': [simulation['id']], 'kind': ['zip']}, self.owner)[0].exists())


if __name__ == '__main__':
    unittest.main()
