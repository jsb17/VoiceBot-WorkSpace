"""Transactional report storage; legacy JSON is imported once and left intact."""
from contextlib import contextmanager
from datetime import date
import hashlib
import json
import sqlite3
from .config import data_dir, now


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def payload(raw):
    value = json.loads(raw)
    date.fromisoformat(value['date'])
    if not isinstance(value.get('summary'), list):
        raise ValueError('Invalid stored report')
    return value


@contextmanager
def connect():
    folder = data_dir()
    folder.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(folder / 'reports.sqlite3', timeout=30)
    try:
        db.executescript('''
            CREATE TABLE IF NOT EXISTS reports(day TEXT PRIMARY KEY, payload TEXT NOT NULL, revision TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS report_history(id INTEGER PRIMARY KEY, day TEXT NOT NULL, payload TEXT NOT NULL,
                revision TEXT NOT NULL, archived_at TEXT NOT NULL, origin TEXT UNIQUE);
            CREATE TABLE IF NOT EXISTS state(name TEXT PRIMARY KEY, payload TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS metadata(name TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS report_chat_threads(
                id TEXT PRIMARY KEY, day TEXT NOT NULL, revision TEXT NOT NULL, owner TEXT NOT NULL,
                display_name TEXT NOT NULL, report_payload TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS report_chat_turns(
                id TEXT PRIMARY KEY, thread_id TEXT NOT NULL, owner TEXT NOT NULL, request_id TEXT NOT NULL,
                display_name TEXT NOT NULL, selected_text TEXT NOT NULL, question TEXT NOT NULL,
                answer TEXT NOT NULL DEFAULT '', sources TEXT NOT NULL DEFAULT '[]',
                status TEXT NOT NULL, stage TEXT NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL, finished_at TEXT, UNIQUE(owner,request_id));
            CREATE INDEX IF NOT EXISTS report_chat_day ON report_chat_threads(day,updated_at);
            CREATE INDEX IF NOT EXISTS report_chat_thread ON report_chat_turns(thread_id,created_at);
        ''')
        db.execute('BEGIN IMMEDIATE')
        if not db.execute("SELECT 1 FROM metadata WHERE name='legacy-import'").fetchone():
            for path in sorted((folder / 'reports').glob('????-??-??.json')):
                raw = path.read_bytes(); value = payload(raw)
                if value['date'] != path.stem:
                    raise ValueError('Report date does not match filename')
                db.execute('INSERT OR IGNORE INTO reports VALUES(?,?,?)',
                           (value['date'], raw.decode('utf-8'), hashlib.sha256(raw).hexdigest()))
            for path in sorted((folder / 'reports' / 'history').glob('*.json')):
                raw = path.read_bytes(); value = payload(raw)
                db.execute('INSERT OR IGNORE INTO report_history(day,payload,revision,archived_at,origin) VALUES(?,?,?,?,?)',
                           (value['date'], raw.decode('utf-8'), hashlib.sha256(raw).hexdigest(), now().isoformat(), path.name))
            previous = folder / 'job.json'
            if previous.exists():
                db.execute('INSERT OR IGNORE INTO state VALUES(?,?)', ('job', encode(json.loads(previous.read_text(encoding='utf-8')))))
            db.execute("INSERT INTO metadata VALUES('legacy-import','1')")
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def read(day):
    with connect() as db:
        row = db.execute('SELECT payload,revision FROM reports WHERE day=?', (str(day),)).fetchone()
    return (json.loads(row[0]), row[1]) if row else (None, None)


def index():
    with connect() as db:
        return db.execute('SELECT day,revision FROM reports ORDER BY day DESC').fetchall()


def read_revision(day,revision):
    with connect() as db:
        row=db.execute('SELECT payload FROM reports WHERE day=? AND revision=?',(day,revision)).fetchone()
        if row is None:row=db.execute('SELECT payload FROM report_history WHERE day=? AND revision=? ORDER BY id DESC LIMIT 1',(day,revision)).fetchone()
    return json.loads(row[0]) if row else None


def save(value, replace=False):
    raw = encode(value)
    revision = hashlib.sha256(raw.encode('utf-8')).hexdigest()
    with connect() as db:
        previous = db.execute('SELECT payload,revision FROM reports WHERE day=?', (value['date'],)).fetchone()
        if previous:
            if encode(json.loads(previous[0])) == raw:
                return json.loads(previous[0])
            if not replace:
                raise ValueError('이미 확정된 날짜의 리포트는 덮어쓸 수 없습니다')
            db.execute('INSERT INTO report_history(day,payload,revision,archived_at) VALUES(?,?,?,?)',
                       (value['date'], *previous, now().isoformat()))
        db.execute('INSERT OR REPLACE INTO reports VALUES(?,?,?)', (value['date'], raw, revision))
    return value


def read_state(name, default=None):
    with connect() as db:
        row = db.execute('SELECT payload FROM state WHERE name=?', (name,)).fetchone()
    return json.loads(row[0]) if row else default


def save_state(name, value):
    with connect() as db:
        db.execute('INSERT OR REPLACE INTO state VALUES(?,?)', (name, encode(value)))


def visible_notes(notes):
    return [note for note in notes if not note.lstrip().startswith('문서 수집 불가')]
