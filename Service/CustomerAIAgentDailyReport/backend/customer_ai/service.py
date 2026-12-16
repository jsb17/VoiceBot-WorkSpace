from filelock import FileLock
from .config import data_dir, now
from .collector import collect
from .llm import generate
from .storage import read_report, save_report


def build_daily(config, key, force=False):
    day = now().date()
    with FileLock(str(data_dir() / "generate-local.lock"), timeout=1):
        existing = read_report(day)
        if existing and not force:
            return existing
        sources, notes = collect(day, config=config, key=key)
        return save_report(generate(config, key, sources, notes, day, "local"), replace=force)
