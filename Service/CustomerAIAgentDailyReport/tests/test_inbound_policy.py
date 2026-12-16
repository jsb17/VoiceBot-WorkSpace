import json
import pytest
from pydantic import ValidationError
from customer_ai.models import Report, Source
from customer_ai.config import now


def test_outbound_idea_rejected_and_empty_ideas_allowed(sample):
    value = sample.model_dump()
    value["policy_version"] = 3
    value["recommendations"][0]["action"] = "고객 AI Agent에게 콜백하여 결과를 전달합니다."
    with pytest.raises(ValidationError, match="인입 통화"):
        Report.model_validate(value)
    value["recommendations"] = []
    Report.model_validate(value)


def test_ideas_need_recent_news_and_must_be_short(sample):
    value = sample.model_dump()
    value["policy_version"] = 3
    value["updates"] = []
    with pytest.raises(ValidationError, match="최근 소식"):
        Report.model_validate(value)
    value["updates"] = sample.model_dump()["updates"]
    value["recommendations"][0]["action"] = "긴 아이디어" * 100
    with pytest.raises(ValidationError, match="간략"):
        Report.model_validate(value)


def test_launch_planned_and_feature_unconfirmed_are_retained(monkeypatch):
    from customer_ai import collector, llm
    text = "NewAgent will make phone calls for customers. Launches in Seoul next month."
    source = Source(id="x", title="NewAgent launch", url="https://example.com/launch", retrieved_at=now(), text=text)
    record = {"name":"NewAgent", "aliases":[], "status":"국내 출시 예정", "call_confirmed":True,
              "call_source_id":"D001", "call_evidence":"NewAgent will make phone calls for customers.",
              "status_source_id":"D001", "status_evidence":"Launches in Seoul next month.", "note":"출시 예정"}
    monkeypatch.setattr(llm,"complete",lambda *a,**k: json.dumps({"agents":[record]}))
    result = collector.discover_agents({},"fake",[source])
    assert result[0].status == "국내 출시 예정"
    record["call_confirmed"] = False
    record["status"] = "통화 대행 기능 확인 중"
    result = collector.discover_agents({},"fake",[source])
    assert result[0].call_confirmed is False
    assert result[0].status == "통화 대행 기능 확인 중"


def test_discovery_reads_later_source_batches(monkeypatch):
    from customer_ai import collector, llm
    sources = [Source(id="x",title=f"Agent{i}",url=f"https://example.com/{i}",retrieved_at=now(),
               text=f"Agent{i} makes calls for customers. Available in Korea.") for i in range(32)]
    batches = []
    def complete(config,key,messages,**kwargs):
        batch = json.loads(messages[-1]["content"])
        batches.append(len(batch))
        first = batch[0]
        return json.dumps({"agents":[{"name":first["title"],"aliases":[],"status":"국내 이용 가능", "call_confirmed":True,
             "call_source_id":first["id"],"call_evidence":first["text"].split(". ")[0]+".",
             "status_source_id":first["id"],"status_evidence":"Available in Korea.","note":"범위 확인"}]})
    monkeypatch.setattr(llm,"complete",complete)
    profiles = collector.discover_agents({},"fake",sources)
    assert batches == [16,16]
    assert {p.name for p in profiles} == {"Agent0","Agent16"}
