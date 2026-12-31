from copy import deepcopy
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile
from lxml import etree as ET
from openpyxl import load_workbook
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
from fixtures import conversations,aicc_csv
from quality.documents import read_calls
from quality.aicc import read_aicc,match_times,join_workbook,aicc_url
from quality.workbook import Q
from quality_api import QualityService
from test_quality import FakeCollector

class AiccJoinTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name);self.source=conversations(self.root/'calls.xlsx');self.csv=aicc_csv(self.root/'aicc.csv')
    def tearDown(self):self.temp.cleanup()
    def test_encodings_and_preserve_id_strings(self):
        for encoding in ('utf-8-sig','cp949','utf-16'):
            records,_=read_aicc(aicc_csv(self.csv,encoding));self.assertEqual(len(records),4);self.assertEqual(records[0]['speaker'],'봇')
        self.csv.write_text('대화ID,화자,시작 일시,종료 일시\n001.000123,고객,2026-12-17 10:00:00,2026-12-17 10:00:01\n',encoding='utf-8')
        self.assertEqual(read_aicc(self.csv)[0][0]['id'],'001.000123')
    def test_per_speaker_time_order_not_csv_row_order(self):
        parsed=read_calls(self.source);records,_=read_aicc(self.csv);matches,report=match_times(parsed,records)
        self.assertEqual(report['matched_utterances'],4);self.assertEqual(matches[('call-1',3)]['start'],'2026-12-17 10:00:00');self.assertEqual(matches[('call-1',4)]['start'],'2026-12-17 10:00:03');self.assertNotIn(('call-1',5),matches)
    def test_count_mismatch_does_not_zip_truncate(self):
        parsed=read_calls(self.source);records,_=read_aicc(self.csv);extra=deepcopy(records[1]);extra['order']=(extra['order'][0].replace(minute=1),extra['order'][1].replace(minute=1),9);records.append(extra)
        matches,report=match_times(parsed,records);self.assertNotIn(('call-1',3),matches);self.assertIn(('call-1',4),matches);self.assertEqual(report['unmatched_utterances'],1);self.assertEqual(report['issues'][0]['reason'],'발화 건수 불일치')
    def test_invalid_csv_and_no_matching_ids_rejected(self):
        for body in ['대화ID,시작 일시,종료 일시\nx,a,b\n','대화ID,화자,시작 일시,종료 일시\nx,고객,2026-12-17 10:00:02,2026-12-17 10:00:01\n']:
            self.csv.write_text(body,encoding='utf-8')
            with self.assertRaises(ValueError):read_aicc(self.csv)
        aicc_csv(self.csv);self.csv.write_text(self.csv.read_text(encoding='utf-8-sig').replace('call-','other-'),encoding='utf-8')
        with self.assertRaises(ValueError):join_workbook(self.source,self.csv,self.root/'bad.xlsx')
        self.assertFalse((self.root/'bad.xlsx').exists())
    def test_saved_join_preserves_original_cells_parts_and_timestamps(self):
        digest=hashlib.sha256(self.source.read_bytes()).hexdigest();csv_digest=hashlib.sha256(self.csv.read_bytes()).hexdigest();target=self.root/'joined.xlsx';report=join_workbook(self.source,self.csv,target)
        self.assertEqual(report['matched_utterances'],4);self.assertEqual(digest,hashlib.sha256(self.source.read_bytes()).hexdigest());self.assertEqual(csv_digest,hashlib.sha256(self.csv.read_bytes()).hexdigest())
        with zipfile.ZipFile(self.source) as original,zipfile.ZipFile(target) as joined:
            for name in original.namelist():
                if name not in ('xl/styles.xml','xl/worksheets/sheet3.xml','xl/worksheets/sheet4.xml'):self.assertEqual(original.read(name),joined.read(name))
            before=ET.fromstring(original.read('xl/worksheets/sheet3.xml'));after=ET.fromstring(joined.read('xl/worksheets/sheet3.xml'))
            for cell in before.findall('.//'+Q('c')):self.assertEqual(ET.tostring(cell),ET.tostring(after.find('.//'+Q('c')+'[@r="'+cell.get('r')+'"]')))
            self.assertEqual(ET.tostring(before.find(Q('hyperlinks'))),ET.tostring(after.find(Q('hyperlinks'))));self.assertEqual(ET.tostring(before.find(Q('mergeCells'))),ET.tostring(after.find(Q('mergeCells'))))
        parsed=read_calls(target);self.assertEqual(parsed['calls'][0]['turns'][0]['시작 일시'],'2026-12-17 10:00:00');self.assertEqual(parsed['calls'][0]['turns'][1]['종료 일시'],'2026-12-17 10:00:05');self.assertNotIn('시작 일시',parsed['calls'][0]['turns'][2])
    def test_join_only_and_uploaded_csv_never_call_llm(self):
        service=QualityService(self.root/'db',FakeCollector(self.source),reviewer_factory=lambda *a:(_ for _ in ()).throw(AssertionError('LLM not allowed')))
        with self.source.open('rb') as source:imported=service.import_file('2026-12-17','v5',self.source.stat().st_size,source)
        joined=service.import_aicc(imported['id'],self.csv.stat().st_size,io.BytesIO(self.csv.read_bytes()));self.assertEqual(joined['status'],'joined');self.assertEqual(joined['join_stats']['matched_utterances'],4)
        self.assertEqual(service.download({'id':[joined['id']],'kind':['aicc']})[0].read_bytes(),self.csv.read_bytes());self.assertTrue(service.download({'id':[joined['id']],'kind':['joined']})[0].is_file())
        run=service.new_run('2026-12-17','v5');service.process(run['id'],'join',False);self.assertEqual(service.repo.run(run['id'])['status'],'joined');service.close()
    def test_aicc_url_uses_yesterday_preset(self):
        self.assertEqual(aicc_url('2026-12-16'),'https://aicccloud.lguplus.co.kr/portal/callagent/monitoring/all-conversations?preset=custom&startDate=2026-12-16&endDate=2026-12-17')
        with self.assertRaises(ValueError):aicc_url('2026-12-17','2026-12-16')

if __name__=='__main__':unittest.main()
