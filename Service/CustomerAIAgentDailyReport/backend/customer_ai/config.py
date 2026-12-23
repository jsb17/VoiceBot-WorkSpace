import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path


KST = timezone(timedelta(hours=9))
APP_NAME = "CustomerAIAgentDailyReport"
DEFAULTS = {
    "notify_time": "09:00", "generate_time": "08:30",
    "provider": "azure", "endpoint": "https://lgehit-eastus.services.ai.azure.com/",
    "deployment": "gpt-5.6-luna", "api_version": "2025-01-01-preview",
    "openai_model": "gpt-4.1", "installed_on": "", "notifications_enabled": False,
    "auto_generate_enabled": False,
}


def now():
    return datetime.now(KST)


def application_root():
    return Path(__file__).resolve().parents[2]


def data_dir():
    root = Path(os.getenv("CUSTOMER_AI_DATA_DIR") or application_root() / "db")
    root.mkdir(parents=True, exist_ok=True)
    return root


def reports_root():
    return data_dir() / "reports"



def atomic_json(path, value):
    import tempfile
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix=".tmp-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(value, f, ensure_ascii=False, indent=2)
        os.replace(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)


def load_config():
    path = data_dir() / "config.json"
    value = {**DEFAULTS}
    if path.exists():
        old = json.loads(path.read_text(encoding="utf-8"))
        value.update({k: v for k, v in old.items() if k in DEFAULTS})
        try:
            value["notify_time"], value["generate_time"] = schedule_times(value["notify_time"])
        except ValueError:
            value["notify_time"], value["generate_time"] = "09:00", "08:30"
        if value != old:
            atomic_json(path, value)
    else:
        value["installed_on"] = now().date().isoformat()
        atomic_json(path, value)
    return value


def schedule_times(notify_time):
    import re
    if not isinstance(notify_time, str) or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", notify_time):
        raise ValueError("알림 시간은 00:00~23:59의 HH:MM 형식으로 입력하세요.")
    hour, minute = map(int, notify_time.split(":"))
    # Daily report date stays the same: early-morning preparation starts at midnight.
    prepare = max(0, hour * 60 + minute - 30)
    return notify_time, f"{prepare // 60:02d}:{prepare % 60:02d}"


def save_config(value):
    saved = {k: value[k] for k in DEFAULTS}
    saved["notify_time"], saved["generate_time"] = schedule_times(saved["notify_time"])
    atomic_json(data_dir() / "config.json", saved)


def get_secret(name="llm"):
    if name == "llm" and os.getenv("VOICEBOT_DAILY_REPORT_API_KEY"):
        return os.environ["VOICEBOT_DAILY_REPORT_API_KEY"]
    if name == "smtp" and os.getenv("VOICEBOT_REPORT_SMTP_PASSWORD"):
        return os.environ["VOICEBOT_REPORT_SMTP_PASSWORD"]
    import keyring
    return keyring.get_password(APP_NAME, name) or ""


def set_secret(value, name="llm"):
    import keyring
    if value:
        keyring.set_password(APP_NAME, name, value)
    elif keyring.get_password(APP_NAME, name):
        keyring.delete_password(APP_NAME, name)

