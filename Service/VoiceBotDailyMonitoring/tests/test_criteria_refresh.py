from datetime import datetime
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
from quality.criteria_refresh import FILES,refresh,atomic_write
from quality.documents import Criteria
from quality.store import Repository,atomic_json,KST
from quality_api import QualityService
from fixtures import book

def books(root,code='F010',definition='제품 고장 수리 목적'):
    base=Path(root)/'eval/base_doc'
    book(base/FILES['usecase'],{'유즈케이스':{1:{'A':'유즈케이스','B':'의도','C':'봇 처리'},2:{'A':code,'B':'수리','C':definition}}})
    book(base/FILES['intent'],{'의도':{1:{'A':'코드','B':'설명'},2:{'A':'UNUSED_SHEET_SECRET','B':'제외할 시트'}},'세부 의도':{1:{'A':'코드','B':'의도','C':'세부의도','D':'정의'},2:{'A':'CODE_NEVER_SEND','B':'고장/AS','C':'자가해결','D':definition}}})

class Collector:
    def __init__(self,source,invalid=False):self.source=Path(source);self.calls=[];self.invalid=invalid
    def call(self,kind,**kwargs):
        self.calls.append((kind,kwargs))
        if kind in ('version','ensure_login'):return {'version':'v5','checked_at':'2026-12-19T00:00:00+09:00'}
        p=Path(kwargs['path']);p.parent.mkdir(parents=True,exist_ok=True)
        if self.invalid and kwargs['criterion']=='intent':p.write_bytes(b'not an Excel file')
        else:shutil.copyfile(self.source/'eval/base_doc'/FILES[kwargs['criterion']],p)
        return {'path':str(p)}
    def status(self):return {'status':'connected'}

class CriteriaRefreshTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name);books(self.root/'db');books(self.root/'new',code='F011',definition='새 수리 목적');self.repo=Repository(self.root/'db');self.collector=Collector(self.root/'new')
    def tearDown(self):self.temp.cleanup()
    def originals(self):return {k:(self.repo.root/'eval/base_doc'/name).read_bytes() for k,name in FILES.items()}
    def test_intent_only_definition_sheet_without_code_original_preserved(self):
        before=self.originals();c=Criteria(self.repo.root);content=json.dumps(c.core,ensure_ascii=False)
        self.assertNotIn('CODE_NEVER_SEND',content);self.assertNotIn('UNUSED_SHEET_SECRET',content);self.assertNotIn('"코드"',content);self.assertIn('제품 고장 수리 목적',content);self.assertEqual(before,self.originals())
    def test_live_export_headers_are_read_without_losing_columns(self):
        base=self.repo.root/'eval/base_doc'
        book(base/FILES['usecase'],{'유즈케이스':{1:{'A':'코드','B':'설명','C':'연결 방식','D':'큐','E':'DNIS','F':'의도','G':'세부 의도','H':'조건','I':'알림톡','J':'가이드'},2:{'A':'A024','B':'고객 상황과 봇 처리 전체','C':'상담사연결','D':'전문','E':'7752','F':'고장/AS','G':'PL','H':'제품 확정','I':'발송','J':'LIABILITY_AGENT'}}})
        book(base/FILES['intent'],{'의도':{1:{'A':'코드'},2:{'A':'UNUSED'}},'세부 의도':{1:{'A':'코드','B':'이름','C':'설명','D':'의도','E':'큐'},2:{'A':'SECRET_CODE','B':'자가해결','C':'세부 정의','D':'고장/AS','E':'간단'}}})
        c=Criteria(self.repo.root);self.assertEqual(c.case_codes,{'A024'})
        intent=next(r for r in c.core if r['sheet']=='세부 의도')['fields'];self.assertNotIn('코드',intent);self.assertEqual(intent['이름'],intent['세부의도']);self.assertEqual(intent['설명'],intent['정의']);self.assertEqual(intent['큐'],'간단')
        usecase=next(r for r in c.core if r['sheet']=='유즈케이스')['fields'];self.assertEqual(usecase['알림톡'],'발송');self.assertEqual(usecase['가이드'],'LIABILITY_AGENT')
    def test_download_validate_backup_replace_both(self):
        before=self.originals();r=refresh(self.repo,self.collector,threading.Event());self.assertEqual(r['usecase_count'],1)
        self.assertEqual([k['criterion'] for _,k in self.collector.calls],['usecase','intent'])
        for k,name in FILES.items():self.assertEqual((self.repo.root/r['backup']/name).read_bytes(),before[k])
        self.assertEqual(Criteria(self.repo.root).case_codes,{'F011'})
    def test_invalid_second_download_keeps_entire_old_pair(self):
        before=self.originals()
        with self.assertRaises(Exception):refresh(self.repo,Collector(self.root/'new',invalid=True),threading.Event())
        self.assertEqual(before,self.originals())
    def test_pair_rolls_back_if_second_commit_fails(self):
        before=self.originals();failed=False
        def replace(path,data):
            nonlocal failed
            if Path(path)==self.repo.root/'eval/base_doc'/FILES['intent'] and not failed:failed=True;raise OSError('simulated file lock')
            atomic_write(path,data)
        with patch('quality.criteria_refresh.atomic_write',side_effect=replace),self.assertRaises(OSError):refresh(self.repo,self.collector,threading.Event())
        self.assertEqual(before,self.originals())
    def test_cancelled_refresh_does_not_replace_files(self):
        before=self.originals();cancel=threading.Event();cancel.set()
        with self.assertRaises(InterruptedError):refresh(self.repo,self.collector,cancel)
        self.assertEqual(before,self.originals());self.assertFalse(self.collector.calls)
    def service(self):
        service=QualityService(self.repo.root,self.collector,clock=lambda:datetime(2026,12,19,23,49,tzinfo=KST));settings=service.repo.settings();settings.update(criteria_start_date='2026-12-19',schedule_start_date='2026-12-19');atomic_json(service.repo.root/'settings.json',settings);return service
    def test_midnight_version_then_refresh_before_review_once(self):
        s=self.service()
        try:
            with patch.object(s,'begin') as begin:
                s.tick();s.tick();self.assertFalse(self.collector.calls);begin.assert_not_called()
                s.clock=lambda:datetime(2026,12,19,23,50,tzinfo=KST);s.tick();s.tick();begin.assert_called_once_with('2026-12-19','v5',analysis_kind='daily',analysis_day='2026-12-19')
        finally:s.close()
    def test_failure_holds_automatic_review_until_manual_recovery(self):
        s=self.service();self.collector.invalid=True;s.clock=lambda:datetime(2026,12,19,23,50,tzinfo=KST)
        try:
            with patch.object(s,'begin') as begin:
                s.tick();begin.assert_not_called();self.assertEqual(s.repo.query("SELECT status FROM tasks WHERE name='criteria'")[0]['status'],'failed')
                self.collector.invalid=False;s.retry_daily();begin.assert_called_once()
        finally:s.close()
    def test_active_review_defers_refresh_without_reserving_day(self):
        s=self.service()
        try:
            s.clock=lambda:datetime(2026,12,19,23,50,tzinfo=KST);s.active='in-progress';s.tick();self.assertFalse(s.repo.query("SELECT * FROM tasks WHERE name='criteria'"));self.assertFalse(self.collector.calls)
            s.active=None
            with patch.object(s,'begin'):s.tick()
            self.assertEqual(len(self.collector.calls),3)
        finally:s.active=None;s.close()
    def test_refresh_runs_even_when_auto_review_disabled(self):
        s=self.service();settings=s.repo.settings();settings['schedule_enabled']=False;atomic_json(s.repo.root/'settings.json',settings)
        try:s.tick();self.assertFalse(self.collector.calls)
        finally:s.close()

if __name__=='__main__':unittest.main()
