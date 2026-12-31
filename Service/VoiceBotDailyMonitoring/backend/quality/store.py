from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading

KST=timezone(timedelta(hours=9))
SITE='https://hitele-admin.allganize.ai'


def now():return datetime.now(KST)


def atomic_json(path,value):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    name=None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent,suffix='.tmp',delete=False) as stream:
            name=Path(stream.name);stream.write(json.dumps(value,ensure_ascii=False,default=str).encode());stream.flush();os.fsync(stream.fileno())
        os.replace(name,path)
    finally:
        if name:name.unlink(missing_ok=True)


def shared_connection():
    backend=Path(__file__).resolve().parents[3]/'CustomerAIAgentDailyReport'/'backend'
    if str(backend) not in sys.path:sys.path.insert(0,str(backend))
    from customer_ai.config import load_config,get_secret
    return load_config(),get_secret()


class Repository:
    def __init__(self,root=None):
        self.root=Path(root or os.getenv('VOICEBOT_QUALITY_DATA_DIR') or Path(__file__).resolve().parents[2]/'db').resolve()
        for folder in ('input','joined','output','eval/base_doc','eval/prompt','snapshots','logs'):self.root.joinpath(folder).mkdir(parents=True,exist_ok=True)
        self.log_lock=threading.Lock()
        self.path=self.root/'monitoring.sqlite3'
        with self.connect() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS versions(day TEXT PRIMARY KEY,version TEXT,checked_at TEXT,error TEXT);
                CREATE TABLE IF NOT EXISTS tasks(day TEXT,name TEXT,status TEXT,error TEXT,PRIMARY KEY(day,name));
                CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY,day TEXT,version TEXT,status TEXT,created_at TEXT,updated_at TEXT,
                  input_path TEXT,output_path TEXT,input_hash TEXT,criteria_hash TEXT,prompt_hash TEXT,
                  progress INTEGER DEFAULT 0,total INTEGER DEFAULT 0,error TEXT DEFAULT '',stats TEXT);
                CREATE TABLE IF NOT EXISTS judgments(run_id TEXT,call_id TEXT,sheet TEXT,label TEXT,status TEXT,payload TEXT,
                  PRIMARY KEY(run_id,call_id));
                CREATE TABLE IF NOT EXISTS cache(cache_key TEXT PRIMARY KEY,payload TEXT);
            ''')
            columns={r['name'] for r in db.execute('PRAGMA table_info(runs)')}
            for column in ('aicc_path','joined_path','join_stats','cutoff_at'):
                if column not in columns:db.execute('ALTER TABLE runs ADD COLUMN '+column+' TEXT')
            for column in ('review_limit','source_total'):
                if column not in columns:db.execute('ALTER TABLE runs ADD COLUMN '+column+' INTEGER DEFAULT 0')
            if 'analysis_kind' not in columns:db.execute("ALTER TABLE runs ADD COLUMN analysis_kind TEXT DEFAULT 'legacy'")
            if 'end_day' not in columns:db.execute("ALTER TABLE runs ADD COLUMN end_day TEXT DEFAULT ''")
            if 'ag_only' not in columns:db.execute("ALTER TABLE runs ADD COLUMN ag_only INTEGER DEFAULT 0")
            if 'analysis_day' not in columns:db.execute("ALTER TABLE runs ADD COLUMN analysis_day TEXT DEFAULT ''")
        path=self.root/'settings.json'
        if not path.exists():atomic_json(path,{'schedule_enabled':True,'schedule_start_date':(now().date()+timedelta(days=1)).isoformat(),
             'workers':2,'headless':True,'browser_channel':'chrome','llm_connection':'shared-report-azure','consent_shared_azure':True})
        with self.connect() as db:
            db.execute("UPDATE runs SET status='interrupted',error='서버 재시작으로 중단되었습니다. 저장된 원본으로 검수를 다시 실행하세요.' WHERE status IN ('queued','collecting','joining','reviewing','writing')")
            db.execute("UPDATE tasks SET status='failed',error='서버 재시작으로 중단되었습니다.' WHERE status='running'")

    @contextmanager
    def connect(self):
        connection=sqlite3.connect(self.path,timeout=30);connection.row_factory=sqlite3.Row
        try:yield connection;connection.commit()
        except BaseException:connection.rollback();raise
        finally:connection.close()

    def settings(self):return json.loads((self.root/'settings.json').read_text(encoding='utf-8'))

    def query(self,sql,params=()):
        with self.connect() as db:return [dict(row) for row in db.execute(sql,params)]

    def execute(self,sql,params=()):
        with self.connect() as db:db.execute(sql,params)

    def update(self,ident,**fields):
        allowed={'status','input_path','output_path','input_hash','criteria_hash','prompt_hash','progress','total','error','stats','version','aicc_path','joined_path','join_stats','review_limit','source_total','analysis_kind','analysis_day','end_day','ag_only','cutoff_at'}
        if not fields.keys()<=allowed:raise ValueError('Invalid run update')
        fields['updated_at']=now().isoformat()
        self.execute('UPDATE runs SET '+','.join(k+'=?' for k in fields)+' WHERE id=?',(*fields.values(),ident))

    def run(self,ident):
        rows=self.query('SELECT * FROM runs WHERE id=?',(ident,))
        if not rows:raise ValueError('검수 실행을 찾을 수 없습니다.')
        value=rows[0];value['stats']=json.loads(value['stats']) if value['stats'] else None
        value['join_stats']=json.loads(value['join_stats']) if value.get('join_stats') else None
        return value

    def record(self,run_id,call,result):
        self.execute('INSERT OR REPLACE INTO judgments VALUES(?,?,?,?,?,?)',
                     (run_id,call['call_id'],call['sheet'],result.get('label',''),result.get('status','complete'),json.dumps(result,ensure_ascii=False)))

    def log(self,event,**data):
        # Do not put transcripts, API keys, cookies, prompts or complete model responses here.
        from logging import LogRecord,INFO
        from logging.handlers import RotatingFileHandler
        value={'time':now().isoformat(),'event':event,**data};line=json.dumps(value,ensure_ascii=False)
        print('[quality-monitor] '+json.dumps(value,ensure_ascii=True),flush=True)
        try:
            with self.log_lock:
                handler=RotatingFileHandler(self.root/'logs/monitoring.log',maxBytes=2_000_000,backupCount=3,encoding='utf-8')
                try:handler.emit(LogRecord('quality',INFO,'',0,line,(),None))
                finally:handler.close()
        except OSError:print('[quality-monitor] log_file_unavailable',flush=True)

    def relative(self,path):return Path(path).resolve().relative_to(self.root).as_posix()

    def file(self,relative):
        path=(self.root/relative).resolve()
        if not path.is_relative_to(self.root) or not path.is_file():raise ValueError('파일을 찾을 수 없습니다.')
        return path
