import hashlib
import json
import sqlite3
import pytest
from customer_ai.config import data_dir
from customer_ai import report_db
from customer_ai.storage import save_report
from report_api import ReportService


def test_legacy_import_keeps_revision_and_is_idempotent(sample):
    folder=data_dir()/'reports';folder.mkdir(parents=True)
    history=folder/'history';history.mkdir()
    raw=json.dumps(sample.model_dump(mode='json'),ensure_ascii=False,indent=2).encode()
    path=folder/f'{sample.date}.json';path.write_bytes(raw)
    (history/'old.json').write_bytes(raw)
    (data_dir()/'job.json').write_text('{"status":"idle"}')
    assert report_db.read(str(sample.date))[1]==hashlib.sha256(raw).hexdigest()
    save_report(sample.model_copy(update={'title':'new'}),replace=True)
    assert report_db.read(str(sample.date))[0]['title']=='new'
    with report_db.connect() as db:
        assert db.execute('SELECT count(*) FROM report_history').fetchone()[0]==2
    assert path.read_bytes()==raw
    assert report_db.read_state('job')['status']=='idle'


def test_replacement_rolls_back_current_and_history(sample):
    save_report(sample)
    with report_db.connect() as db:
        db.execute("CREATE TRIGGER fail_replace BEFORE INSERT ON reports BEGIN SELECT RAISE(ABORT,'test'); END")
    with pytest.raises(sqlite3.IntegrityError):
        save_report(sample.model_copy(update={'title':'new'}),replace=True)
    assert report_db.read(str(sample.date))[0]['title']==sample.title
    with report_db.connect() as db:
        assert db.execute('SELECT count(*) FROM report_history').fetchone()[0]==0


def test_job_state_does_not_create_json():
    report_db.save_state('job',{'status':'succeeded'})
    assert report_db.read_state('job')['status']=='succeeded'
    assert not list(data_dir().rglob('*.json'))


def test_hide_document_collection_failures_only(sample):
    sample=sample.model_copy(update={'collection_notes':['문서 수집 불가: example.com (Timeout)','검색 결과 없음: sample']})
    save_report(sample)
    value=ReportService().get('report',{'date':[str(sample.date)]},False)['report']
    assert value['collection_notes']==['검색 결과 없음: sample']
    assert len(report_db.read(str(sample.date))[0]['collection_notes'])==2
