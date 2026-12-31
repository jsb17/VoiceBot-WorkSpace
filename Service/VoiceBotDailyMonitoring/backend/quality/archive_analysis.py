"""Archive explicitly selected daily analyses transactionally; keep source files intact."""
from datetime import date,datetime,timezone
import json,sqlite3
from contextlib import closing

def archive_days(path,days):
    days=tuple(date.fromisoformat(day).isoformat() for day in days)
    if not days:return 0
    with closing(sqlite3.connect(path,timeout=30)) as db, db:
        db.row_factory=sqlite3.Row;db.execute('BEGIN IMMEDIATE')
        marks=','.join('?' for _ in days)
        rows=db.execute("SELECT * FROM runs WHERE day IN ("+marks+") AND analysis_kind IN ('daily','legacy')",days).fetchall()
        if any(r['status'] in ('queued','collecting','joining','reviewing','writing','cancelling') for r in rows):raise ValueError('진행 중인 분석은 보관할 수 없습니다.')
        db.execute('CREATE TABLE IF NOT EXISTS archived_daily_analyses(id TEXT PRIMARY KEY,day TEXT,payload TEXT,judgments TEXT,archived_at TEXT)')
        for row in rows:
            judgments=[dict(r) for r in db.execute('SELECT * FROM judgments WHERE run_id=?',(row['id'],))]
            db.execute('INSERT OR IGNORE INTO archived_daily_analyses VALUES(?,?,?,?,?)',(row['id'],row['day'],json.dumps(dict(row),ensure_ascii=False),json.dumps(judgments,ensure_ascii=False),datetime.now(timezone.utc).isoformat()))
            db.execute('DELETE FROM judgments WHERE run_id=?',(row['id'],));db.execute('DELETE FROM runs WHERE id=?',(row['id'],))
        return len(rows)
