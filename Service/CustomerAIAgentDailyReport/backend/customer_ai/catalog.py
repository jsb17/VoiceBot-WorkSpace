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
        return self.name


def news_tabs(report):
    normalize = lambda value: ''.join(c for c in value.casefold() if c.isalnum())
    tabs, aliases = [], {}
    for profile in report.agent_catalog:
        if normalize(profile.name) in aliases:
            continue
        tab = NewsTab(profile.name, [], profile)
        tabs.append(tab)
        for name in (profile.name, *profile.aliases):
            aliases.setdefault(normalize(name), tab)
    for fact in report.updates:
        key = normalize(fact.company)
        if key not in aliases:
            aliases[key] = NewsTab(fact.company)
            tabs.append(aliases[key])
        aliases[key].facts.append(fact)
    visible = [t for t in tabs if t.facts or t.profile and t.profile.status == '국내 이용 가능' and t.profile.call_confirmed]
    return [NewsTab('전체', list(report.updates)), *sorted(visible, key=lambda t:t.name.casefold())]
