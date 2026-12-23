"""Deployment-wide pacing for review requests; never bypass provider limits."""
from contextlib import contextmanager
import threading
import time
import math
from types import SimpleNamespace

_registry={}
_registry_lock=threading.Lock()


class RateWaitBudgetError(RuntimeError):
    status_code=429
    code='rate_limit_exceeded'
    def __init__(self,seconds):
        super().__init__('제공된 제한의 대기 시간이 자동 재시도 한도를 초과합니다.')
        self.body={'code':self.code}
        self.response=SimpleNamespace(headers={'retry-after':str(seconds)})


def shared_controller(config):
    key=tuple(str(config.get(k,'')) for k in ('provider','endpoint','deployment','openai_model'))
    with _registry_lock:
        if key not in _registry:_registry[key]=RateController()
        return _registry[key]


class RateController:
    def __init__(self):
        self.lock=threading.RLock();self.inflight=threading.Lock()
        self.cooldown_until=0.;self.next_request_at=0.;self.spacing=2.
        self.strikes=0;self.successes=0;self.last_limit_at=0.

    @contextmanager
    def serial(self,cancel):
        # Threads may prepare/check caches concurrently; only one API request
        # for this deployment is in flight, including format fallbacks/repairs.
        while not self.inflight.acquire(timeout=.25):
            if cancel.is_set():raise InterruptedError('검수를 취소했습니다.')
        try:
            if cancel.is_set():raise InterruptedError('검수를 취소했습니다.')
            yield
        finally:self.inflight.release()

    def wait(self,cancel):
        while True:
            if cancel.is_set():raise InterruptedError('검수를 취소했습니다.')
            with self.lock:
                remaining=max(self.cooldown_until,self.next_request_at)-time.monotonic()
                if remaining<=0:
                    self.next_request_at=time.monotonic()+self.spacing
                    return
                if remaining>900:raise RateWaitBudgetError(remaining)
            if cancel.wait(min(remaining,.25)):raise InterruptedError('검수를 취소했습니다.')

    def limited(self,provider_delay=None):
        with self.lock:
            self.strikes=min(8,self.strikes+1);self.successes=0;self.last_limit_at=time.monotonic()
            hint=max(0.,float(provider_delay or 0))
            # Also back off when a gateway repeatedly gives the same short wait.
            delay=max(hint,min(300.,15.*2**(self.strikes-1)))
            self.spacing=min(300.,max(self.spacing*1.5,hint*1.5,10.))
            self.cooldown_until=max(self.cooldown_until,time.monotonic()+delay)
            return delay

    def succeeded(self,headers,usage):
        """Use response limits and observed tokens when the provider supplies them."""
        def number(name):
            try:
                value=float(headers.get(name,0));return value if math.isfinite(value) and value>0 else 0
            except (TypeError,ValueError):return 0
        tokens=getattr(usage,'total_tokens',0) or 0
        if not isinstance(tokens,(int,float)) or not math.isfinite(tokens):tokens=0
        rpm=number('x-ratelimit-limit-requests');tpm=number('x-ratelimit-limit-tokens')
        floor=max(2.,66./rpm if rpm else 0,66.*tokens/tpm if tpm else 0)
        with self.lock:
            self.successes+=1
            # A few successful calls must not immediately undo a learned pause.
            self.spacing=max(floor,self.spacing*.98)
            self.next_request_at=max(self.next_request_at,time.monotonic()+self.spacing)
            if self.successes>=3:
                self.strikes=max(0,self.strikes-1);self.successes=0
