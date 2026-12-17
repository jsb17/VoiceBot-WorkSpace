import json
import pytest
from customer_ai.prompts import load_prompt, save_prompt, DEFAULT_PROMPT, OUTPUT_CONTRACT, prompt_hash, prompt_path


def test_prompt_persists_and_invalid_save_preserves_previous():
    assert load_prompt() == DEFAULT_PROMPT
    save_prompt("  인증·위임 대응을 세 문장으로 요약하세요.  ")
    assert load_prompt() == "인증·위임 대응을 세 문장으로 요약하세요."
    for invalid in ("", "  ", "x" * 24001):
        with pytest.raises(ValueError):
            save_prompt(invalid)
    assert load_prompt() == "인증·위임 대응을 세 문장으로 요약하세요."
    assert prompt_path().exists()


def test_generation_uses_saved_prompt_and_records_snapshot(sample, monkeypatch):
    from customer_ai import llm
    save_prompt("최대 다섯 문장으로 간결히 작성하라.")
    received = []
    def completion(config, key, messages, **kwargs):
        received.extend(messages)
        return json.dumps(sample.model_dump(mode="json"), ensure_ascii=False)
    monkeypatch.setattr(llm, "complete", completion)
    result = llm.generate({}, "fake", sample.sources, [], sample.date, "local")
    assert received[0]["content"] == load_prompt()
    assert received[1]["content"].startswith(OUTPUT_CONTRACT)
    assert "JSON_SCHEMA:" in received[1]["content"]
    assert result.prompt_text == load_prompt()
    assert result.prompt_hash == prompt_hash(load_prompt())


def test_prompt_changes_do_not_rewrite_archived_reports(sample):
    from customer_ai.storage import save_report, read_report, digest
    save_report(sample)
    before = digest(read_report(sample.date))
    save_prompt("다른 분석 지침")
    assert digest(read_report(sample.date)) == before
