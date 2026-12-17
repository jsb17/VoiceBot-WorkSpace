import json
from datetime import datetime

import pytest
import report_api
from report_api import ReportService, ReportError
from customer_ai.config import data_dir, load_config, save_config
from customer_ai.storage import save_report


def test_arrival_respects_time_and_does_not_read_key(sample,monkeypatch):
    save_report(sample)
    config=load_config();config['notify_time']='09:00';config['generate_time']='08:30';save_config(config)
    monkeypatch.setattr(report_api,'get_secret',lambda:pytest.fail('Arrival polling must not access API credentials'))
    service=ReportService()
    monkeypatch.setattr(report_api,'now',lambda:sample.generated_at.replace(hour=8,minute=59))
    before=service.get('notifications',{},False)['latest']
    assert before['ready'] is False
    monkeypatch.setattr(report_api,'now',lambda:sample.generated_at.replace(hour=9,minute=0))
    after=service.get('notifications',{},False)['latest']
    assert after['ready'] is True
    assert set(after)=={'date','revision','title','ready'}
    assert before['revision']==after['revision']


def test_regeneration_archives_in_database_and_changes_arrival_revision(sample):
    save_report(sample)
    service=ReportService();before=service.notifications()['latest']['revision']
    changed=sample.model_copy(update={'title':'두 번째 생성본'})
    save_report(changed,replace=True)
    assert service.notifications()['latest']['revision']!=before
    from customer_ai.report_db import connect, read
    assert not list((data_dir()/'reports').rglob('*.json'))
    assert not (data_dir()/'job.json').exists()
    with connect() as db:
        history=db.execute('SELECT payload FROM report_history').fetchall()
    assert len(history)==1
    assert json.loads(history[0][0])['title']==sample.title
    assert read(str(sample.date))[0]['title']=='두 번째 생성본'
    save_report(changed,replace=True)
    with connect() as db:
        assert db.execute('SELECT count(*) FROM report_history').fetchone()[0]==1


def test_markdown_export_is_no_longer_available(sample):
    save_report(sample)
    with pytest.raises(ReportError) as error:
        ReportService().export({'date':[str(sample.date)],'format':['md']})
    assert error.value.status==400


def test_catalog_uses_real_agent_names_without_red_markers():
    from types import SimpleNamespace as Item
    from customer_ai.catalog import news_tabs
    report=Item(agent_catalog=[Item(name='피클',aliases=['Pickle'],status='국내 이용 가능',call_confirmed=True),
                              Item(name='에이닷올',aliases=['에이닷 올'],status='국내 출시 예정',call_confirmed=True)],
                updates=[Item(company='Pickle'),Item(company='에이닷 올'),Item(company='ClawCall')])
    tabs=news_tabs(report)
    assert {t.name for t in tabs}=={'전체','피클','에이닷올','ClawCall'}
    assert all('🔴' not in tab.label for tab in tabs)
