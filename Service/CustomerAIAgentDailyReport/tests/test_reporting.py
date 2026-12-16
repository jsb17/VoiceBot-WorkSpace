import json
from datetime import timedelta
import pytest
from pydantic import ValidationError
from customer_ai.models import Report
from customer_ai.storage import save_report, read_report, digest, to_markdown


def test_reject_invented_citation(sample):
    raw = sample.model_dump()
    raw["updates"][0]["source_id"] = "nonexistent"
    with pytest.raises(ValidationError, match="존재하지 않는 출처"):
        Report.model_validate(raw)


def test_reject_quote_not_in_document(sample):
    raw = sample.model_dump()
    raw["updates"][0]["evidence"] = "This is an entirely invented quotation."
    with pytest.raises(ValidationError, match="원문에서 확인"):
        Report.model_validate(raw)


def test_undated_source_must_be_background(sample):
    raw = sample.model_dump()
    raw["sources"][0]["published"] = None
    raw["sources"][0]["kind"] = "background"
    with pytest.raises(ValidationError, match="날짜 미확인"):
        Report.model_validate(raw)
    raw["updates"][0]["status"] = "배경"
    Report.model_validate(raw)


def test_older_news_cannot_be_current_update(sample):
    raw = sample.model_dump()
    raw["sources"][0]["published"] -= timedelta(days=10)
    with pytest.raises(ValidationError, match="수집 기간 밖"):
        Report.model_validate(raw)


def test_lg_electronics_excluded_but_lgu_allowed(sample):
    raw = sample.model_dump()
    fact = dict(raw["updates"][0], company="LG Electronics", status="대응")
    raw["responses"] = [fact]
    with pytest.raises(ValidationError, match="LG전자"):
        Report.model_validate(raw)
    raw["responses"][0]["company"] = "LG유플러스"
    Report.model_validate(raw)


def test_immutable_publication_and_local_archive(sample):
    save_report(sample)
    restored = read_report(sample.date)
    assert digest(restored) == digest(sample)
    save_report(sample)
    changed = sample.model_copy(update={"title": "changed"})
    with pytest.raises(ValueError, match="덮어쓸"):
        save_report(changed)
    markdown = to_markdown(restored)
    assert "https://example.com/news" in markdown
    assert "AI 분석" in markdown


def test_metadata_modified_is_not_publication():
    from bs4 import BeautifulSoup
    from customer_ai.collector import published_date
    soup = BeautifulSoup('<script type="application/ld+json">{"dateModified":"2026-12-07"}</script>', "html.parser")
    assert published_date(soup) is None


def test_repair_invalid_model_response(sample, monkeypatch):
    from customer_ai import llm
    result = sample.model_dump(mode="json")
    result["updates"][0]["source_id"] = "made-up"
    calls = []
    def completion(*args, **kwargs):
        calls.append(1)
        return json.dumps(result)
    monkeypatch.setattr(llm, "complete", completion)
    with pytest.raises(ValueError, match="검証|검증"):
        llm.generate({}, "fake", sample.sources, [], sample.date, "local")
    assert len(calls) == 2

