import sys
from pathlib import Path
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))


@pytest.fixture(autouse=True)
def isolated_data(tmp_path, monkeypatch):
    monkeypatch.setenv("CUSTOMER_AI_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("AZURE_OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)



@pytest.fixture
def sample():
    from customer_ai.config import now
    from customer_ai.models import Report, Source, Fact, Recommendation
    t = now()
    evidence = "The agent can make calls on behalf of the user."
    return Report(date=t.date(), generated_at=t, window_start=t.date(), window_end=t,
        title="테스트 리포트 · 실제 뉴스가 아닙니다", summary=["테스트 핵심 요약"],
        sources=[Source(id="S01", title="Fixture document", url="https://example.com/news",
                        published=t.date(), retrieved_at=t, text=evidence, agent_names=["테스트 에이전트"])],
        updates=[Fact(company="테스트 에이전트", title="테스트 전화 기능", detail="테스트 내용",
                      change="테스트 변화", status="업데이트", source_id="S01", evidence=evidence)],
        responses=[], recommendations=[Recommendation(title="위임 범위 확인", action="고객이 승인한 업무 범위만 처리",
            voicebot_example="요청하신 예약 확인만 도와드리겠습니다.", kpi="위임 범위 초과 요청 차단률", priority="P1", basis_ids=["S01"])])

