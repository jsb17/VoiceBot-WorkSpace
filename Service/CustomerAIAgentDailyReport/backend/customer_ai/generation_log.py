"""Bounded operational logs without API credentials or model/source bodies."""
import json
import logging
from logging.handlers import RotatingFileHandler
import threading
from .config import data_dir, now

_lock = threading.Lock()


def event(name, **fields):
    record = {'time': now().isoformat(), 'event': name, **fields}
    line = json.dumps(record, ensure_ascii=False)
    # Console remains available even if the file cannot be opened.
    print('[daily-report] ' + json.dumps(record, ensure_ascii=True), flush=True)
    try:
        with _lock:
            folder = data_dir() / 'logs'
            folder.mkdir(parents=True, exist_ok=True)
            handler = RotatingFileHandler(folder / 'generation.log', maxBytes=2_000_000,
                                          backupCount=3, encoding='utf-8')
            try:
                handler.emit(logging.LogRecord('daily-report', logging.INFO, '', 0, line, (), None))
            finally:
                handler.close()
    except OSError:
        print('[daily-report] log_file_unavailable', flush=True)
