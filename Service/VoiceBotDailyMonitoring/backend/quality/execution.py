"""Cooperative suspension at safe boundaries; never restart an in-flight request."""
from contextlib import contextmanager
import threading
import time

STAGES = [
    ('version', '🤖', '버전 확인'), ('criteria', '📚', '기준 문서 갱신'),
    ('calls', '📥', '콜상담 수집'), ('uplus', '💬', '상담이력 수집'),
    ('join', '🧩', '데이터 조인'), ('review', '🔎', 'LLM 품질 검수'),
    ('save', '💾', '결과 저장'),
]


class Execution:
    def __init__(self, day, cancel):
        self.day, self.cancel = day, cancel
        self.condition = threading.Condition(threading.RLock())
        self.requested = False
        self.waiters = self.inflight = 0
        self.paused_at = None
        self.paused_seconds = 0.
        self.finished = False
        self.stage = 'version'
        self.detail = '오늘 상담 날짜와 보이스봇 버전을 확인합니다.'
        self.page = self.total_pages = None

    def update(self, stage=None, detail=None, **counts):
        with self.condition:
            if stage and stage != self.stage:
                self.page = self.total_pages = None
            if stage:self.stage = stage
            if detail:self.detail = detail
            for key in ('page', 'total_pages'):
                if key in counts:setattr(self, key, counts[key])

    def pause(self):
        with self.condition:
            if not self.finished:self.requested = True

    def resume(self):
        with self.condition:
            self.requested = False
            self.condition.notify_all()

    def checkpoint(self):
        with self.condition:
            try:
                self.waiters += 1
                while self.requested and not self.cancel.is_set():
                    if self.paused_at is None:self.paused_at = time.monotonic()
                    self.condition.wait(.2)
                if self.cancel.is_set():raise InterruptedError('사용자가 작업을 중단했습니다.')
            finally:
                self.waiters -= 1
                if not self.requested and self.paused_at is not None:
                    self.paused_seconds += time.monotonic() - self.paused_at
                    self.paused_at = None

    @contextmanager
    def work(self):
        # Recheck under the same lock so pause cannot race a new request.
        with self.condition:
            self.checkpoint()
            self.inflight += 1
        try:yield
        finally:
            with self.condition:self.inflight -= 1

    def elapsed(self, started):
        with self.condition:
            paused = self.paused_seconds + (time.monotonic()-self.paused_at if self.paused_at else 0)
            return time.monotonic()-started-paused

    def finish(self):
        with self.condition:
            self.finished = True
            if self.paused_at is not None:
                self.paused_seconds += time.monotonic() - self.paused_at
                self.paused_at = None
            self.resume()

    def snapshot(self):
        with self.condition:
            index = next((i for i,x in enumerate(STAGES) if x[0] == self.stage), 0)
            _,icon,keyword = STAGES[index]
            return dict(day=self.day, stage=self.stage, step=index+1, steps=len(STAGES),
                        icon=icon, keyword=keyword, detail=self.detail,
                        pause_requested=self.requested,
                        paused=self.requested and self.waiters>0 and self.inflight==0,
                        finished=self.finished, page=self.page,total_pages=self.total_pages)
