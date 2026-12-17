from datetime import date
from .models import Report
from . import report_db


def read_report(day):
    value, _ = report_db.read(date.fromisoformat(str(day)).isoformat())
    return Report.model_validate(value) if value else None


def save_report(report, replace=False):
    if report.mode != "local":
        raise ValueError("정규 리포트만 날짜별로 저장할 수 있습니다")
    return Report.model_validate(report_db.save(report.model_dump(mode="json"), replace=replace))


def list_dates():
    return [date.fromisoformat(day) for day, _ in report_db.index()]


def digest(report):
    import hashlib
    return hashlib.sha256(report_db.encode(report.model_dump(mode="json")).encode("utf-8")).hexdigest()
