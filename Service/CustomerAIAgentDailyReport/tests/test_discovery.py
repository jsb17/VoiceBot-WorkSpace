import json
import pytest
from pydantic import ValidationError
from customer_ai.models import Report, Source
from customer_ai.config import now


def discovery_source():
    return Source(id="original", title="새 통화 대행 서비스", url="https://example.com/discovery",
                  retrieved_at=now(), text="NewAgent makes phone calls for customers. Available in South Korea today.", kind="background")


def candidates():
    return {"agents": [{"name": "NewAgent", "call_source_id": "D001",
            "call_evidence": "NewAgent makes phone calls for customers.", "status_source_id": "D001",
            "status_evidence": "Available in South Korea today.", "status":"국내 이용 가능", "call_confirmed":True, "aliases":[], "note":"공식 범위 확인"}]}


def test_discovery_requires_country_and_phone_evidence(monkeypatch):
    from customer_ai import collector, llm
    result = candidates()
    monkeypatch.setattr(llm, "complete", lambda *a, **k: json.dumps(result))
    assert [p.name for p in collector.discover_agents({}, "fake", [discovery_source()])] == ["NewAgent"]
    result["agents"][0]["status_evidence"] = "한국 지원을 확인하지 못한 임의의 문구"
    assert collector.discover_agents({}, "fake", [discovery_source()]) == []


def test_two_stage_search_is_driven_by_discovered_agents(monkeypatch):
    from customer_ai import collector, llm
    calls = []
    def search(queries, notes, recent=False):
        calls.append((queries, recent))
        return {q: ["https://example.com/news" if recent else "https://example.com/discovery"] for q in queries}
    def fetch(urls, day, notes):
        if urls and "news" in urls[0]:
            source = Source(id="pending", title="새로운 업데이트", url="https://example.com/canonical",
                            published=day, retrieved_at=now(), text="고객을 대신해 전화하는 새로운 서비스 업데이트입니다.")
            object.__setattr__(source, "_requested_url", "https://example.com/news")
            return [source]
        return [discovery_source()]
    monkeypatch.setattr(collector, "search_queries", search)
    monkeypatch.setattr(collector, "fetch_sources", fetch)
    monkeypatch.setattr(llm, "complete", lambda *a, **k: json.dumps(candidates()))
    sources, notes = collector.collect(now().date(), config={}, key="fake")
    assert calls[0][1] is False and calls[1][1] is True
    assert any("NewAgent" in query for query in calls[1][0])
    assert not any("Genspark" in query or "피클" in query for query in calls[1][0])
    assert any(s.kind == "news" and s.agent_names == ["NewAgent"] for s in sources)


def test_only_confirmed_agents_with_recent_news_can_be_updates(sample):
    data = sample.model_dump()
    data.update(discovery_checked=True, eligible_agents=["다른 서비스"])
    with pytest.raises(ValidationError, match="통화 대행 기능"):
        Report.model_validate(data)
    data["eligible_agents"] = ["테스트 에이전트"]
    data["updates"][0]["status"] = "배경"
    with pytest.raises(ValidationError, match="최신 기사"):
        Report.model_validate(data)
