from datetime import date, datetime
from typing import Literal
from pydantic import BaseModel, Field, HttpUrl, model_validator


class Source(BaseModel):
    id: str
    title: str
    url: HttpUrl
    published: date | None = None
    retrieved_at: datetime
    text: str
    kind: Literal["news", "background"] = "news"
    agent_names: list[str] = Field(default_factory=list)


class Fact(BaseModel):
    company: str
    title: str
    detail: str
    change: str
    status: Literal["출시", "출시 예정", "업데이트", "대응", "배경"]
    source_id: str
    evidence: str = Field(description="출처 원문에서 그대로 복사한 근거 구절, 최대 160자")


class Recommendation(BaseModel):
    title: str
    action: str
    voicebot_example: str = ""
    kpi: str = ""
    priority: Literal["P1", "P2", "P3"]
    basis_ids: list[str] = Field(default_factory=list)


class AgentProfile(BaseModel):
    name: str
    aliases: list[str] = Field(default_factory=list)
    status: Literal["국내 이용 가능", "국내 출시 예정", "국내 이용 확인 중", "통화 대행 기능 확인 중"]
    call_confirmed: bool = False
    note: str = ""
    source_ids: list[str] = Field(default_factory=list)


from .audience import AudienceMetric,validate_metric

class Report(BaseModel):
    schema_version: int = 1
    prompt_text: str = ""
    prompt_hash: str = ""
    discovery_checked: bool = False
    eligible_agents: list[str] = Field(default_factory=list)
    agent_catalog: list[AgentProfile] = Field(default_factory=list)
    policy_version: int = 0
    date: date
    generated_at: datetime
    window_start: date
    window_end: datetime
    title: str
    summary: list[str]
    updates: list[Fact]
    responses: list[Fact]
    recommendations: list[Recommendation]
    sources: list[Source]
    audience_metrics: list[AudienceMetric] = Field(default_factory=list)
    collection_notes: list[str] = Field(default_factory=list)
    mode: Literal["local"] = "local"

    @model_validator(mode="after")
    def grounded(self):
        refs = {s.id: s for s in self.sources}
        if len(refs) != len(self.sources):
            raise ValueError("중복 출처 ID")
        for section, facts in (("updates", self.updates), ("responses", self.responses)):
            for fact_index, f in enumerate(facts):
                if section == "responses" and any(x in f.company.lower().replace(" ", "")
                                                      for x in ("lg전자", "lgelectronics")):
                    raise ValueError(f"{section}[{fact_index}]: 타사 대응에서 LG전자는 제외해야 합니다")
                if f.source_id not in refs:
                    raise ValueError(f"{section}[{fact_index}]: 존재하지 않는 출처")
                source = refs[f.source_id]
                if section == "updates" and self.discovery_checked:
                    if f.company not in self.eligible_agents or f.company not in source.agent_names:
                        raise ValueError(f"{section}[{fact_index}]: 통화 대행 기능을 확인한 추적 대상 Agent의 기사만 사용할 수 있습니다")
                    if f.status == "배경":
                        raise ValueError(f"{section}[{fact_index}]: 최신 기사 없는 에이전트는 최근 소식에서 제외해야 합니다")
                normalize = lambda s: " ".join(s.split())
                if not 8 <= len(f.evidence) <= 160 or normalize(f.evidence) not in normalize(source.text):
                    raise ValueError(f"{section}[{fact_index}]: 출처 원문에서 확인할 수 없는 근거")
                if f.status != "배경":
                    if source.kind != "news" or source.published is None:
                        raise ValueError(f"{section}[{fact_index}]: 날짜 미확인 출처는 배경으로만 사용해야 합니다")
                    if not self.window_start <= source.published <= self.date:
                        raise ValueError(f"{section}[{fact_index}]: 수집 기간 밖의 소식을 오늘의 뉴스로 사용할 수 없습니다")
        for idea_index, r in enumerate(self.recommendations):
            if any(i not in refs for i in r.basis_ids):
                raise ValueError(f"recommendations[{idea_index}]: 제언 근거 출처 오류")
        if self.policy_version >= 3:
            import re
            if len(self.recommendations) > 2:
                raise ValueError("시사점은 유의미한 아이디어가 있을 때 최대 2개만 작성해야 합니다")
            news_ids = {f.source_id for f in self.updates}
            for idea_index, idea in enumerate(self.recommendations):
                if not news_ids.intersection(idea.basis_ids):
                    raise ValueError(f"recommendations[{idea_index}]: 시사점은 최근 소식의 실제 출처에 근거해야 합니다")
                if len(idea.action) > 240 or len(idea.voicebot_example) > 120 or len(idea.kpi) > 80:
                    raise ValueError(f"recommendations[{idea_index}]: 시사점은 간략히 작성해야 합니다")
                if re.search(r"콜백|callback|call\s*back|아웃바운드|outbound|재발신|후속\s*전화|다시\s*(전화|발신)",
                             " ".join((idea.title, idea.action, idea.voicebot_example)), re.I):
                    raise ValueError(f"recommendations[{idea_index}]: 시사점은 현재 인입 통화 내 대응으로 한정해야 합니다")
        agents=set(self.eligible_agents)|{p.name for p in self.agent_catalog}
        for metric in self.audience_metrics:validate_metric(metric,refs,agents,self.date)
        return self

