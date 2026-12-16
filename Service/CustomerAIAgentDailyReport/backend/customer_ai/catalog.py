"""Service tabs from grounded report catalog, including services with no recent news."""
from dataclasses import dataclass, field
import re


@dataclass
class NewsTab:
    name: str
    facts: list = field(default_factory=list)
    profile: object = None

    @property
    def has_news(self):
        return bool(self.facts)

    @property
    def label(self):
        escaped = re.sub(r"([\\`*_{}\[\]()#+.!|>~])", r"\\\1", self.name)
        return escaped + (" **🔴**" if self.has_news and self.name != "전체" else "")


def news_tabs(report):
    normalize = lambda value: re.sub(r"\s+", "", value).casefold()
    available = [p for p in report.agent_catalog if p.status == "국내 이용 가능" and p.call_confirmed]
    result = [NewsTab("전체", list(report.updates))]
    matched = set()
    for profile in sorted(available, key=lambda p: p.name.casefold()):
        aliases = {normalize(x) for x in [profile.name, *profile.aliases]}
        facts = [fact for fact in report.updates if normalize(fact.company) in aliases]
        matched.update(id(fact) for fact in facts)
        result.append(NewsTab(profile.name, facts, profile))
    other = [fact for fact in report.updates if id(fact) not in matched]
    if other and report.agent_catalog:
        result.append(NewsTab("출시 예정·확인 중", other))
    return result
