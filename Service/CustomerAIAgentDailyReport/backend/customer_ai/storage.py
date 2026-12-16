import hashlib
import json
from datetime import date
from pathlib import Path
from filelock import FileLock
from .config import atomic_json, data_dir, reports_root
from .models import Report


def report_dir():
    path = reports_root()
    path.mkdir(parents=True, exist_ok=True)
    return path


def read_report(day):
    day = date.fromisoformat(str(day)).isoformat()
    path = report_dir() / f"{day}.json"
    return Report.model_validate_json(path.read_text(encoding="utf-8")) if path.exists() else None


def digest(report):
    raw = json.dumps(report.model_dump(mode="json"), sort_keys=True, ensure_ascii=False).encode()
    return hashlib.sha256(raw).hexdigest()


def save_report(report, replace=False):
    if report.mode != "local":
        raise ValueError("정규 리포트만 날짜별로 저장할 수 있습니다")
    path = report_dir() / f"{report.date.isoformat()}.json"
    with FileLock(str(path) + ".lock", timeout=10):
        if path.exists():
            existing = Report.model_validate_json(path.read_text(encoding="utf-8"))
            if digest(existing) != digest(report):
                if not replace:
                    raise ValueError("이미 확정된 날짜의 리포트는 덮어쓸 수 없습니다")
                import uuid
                from .config import now
                history = report_dir() / "history"
                history.mkdir(exist_ok=True)
                name = f"{report.date}_{now():%H%M%S}_{uuid.uuid4().hex[:8]}"
                atomic_json(history / f"{name}.json", existing.model_dump(mode="json"))
                (history / f"{name}.md").write_text(to_markdown(existing), encoding="utf-8")
            else:
                return existing
        atomic_json(path, report.model_dump(mode="json"))
        path.with_suffix(".md").write_text(to_markdown(report), encoding="utf-8")
    return report


def list_dates():
    return sorted([date.fromisoformat(p.stem) for p in report_dir().glob("????-??-??.json")], reverse=True)


def to_markdown(r):
    refs = {s.id: s for s in r.sources}
    lines = [f"# {r.title}", f"{r.date} · {r.mode} · 생성 {r.generated_at.isoformat()}",
             f"수집 기간: {r.window_start} ~ {r.window_end.isoformat()}", "", "## 오늘의 핵심"]
    lines += [f"- {x}" for x in r.summary]
    for heading, facts in (("고객 AI Agent 최근 소식", r.updates), ("타사 콜센터 대응 방식 · LG전자 제외", r.responses)):
        lines += ["", f"## {heading}"]
        if not facts:
            lines += ["검증된 신규 소식 없음. 아래 수집 상태를 함께 확인하세요."]
        for f in facts:
            s = refs[f.source_id]
            lines += [f"### {f.company} · {f.title} [{f.status}]", f.detail,
                      f"변화 포인트: {f.change}", f"[출처: {s.title}]({s.url}) · 발행일 {s.published or '미확인'}"]
    if r.recommendations:
        lines += ["", "## LG전자 보이스봇의 고객 AI Agent 대응 시사점 · AI 분석"]
    for rcmd in r.recommendations:
        lines += [f"### {rcmd.priority} · {rcmd.title}", rcmd.action,
                  f"대화 예시: {rcmd.voicebot_example}", f"측정 지표: {rcmd.kpi}"]
    lines += ["", "## 수집 상태", *[f"- {x}" for x in r.collection_notes]]
    return "\n\n".join(lines)

