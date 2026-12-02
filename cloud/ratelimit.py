"""Shared, multi-window rate limiter (one per site).

Each service has several sliding windows (1s, 10s, 1min, 10min, 30min, 1h,
1 day ...). A request is allowed only when every window has room. Threads
share one limiter per service, so 8 or 32 worker threads together still stay
under the limits.

Yahoo additionally backs off on its first 429: the next requests pause for
BACKOFF_START seconds (doubling on each repeat up to BACKOFF_MAX), and the
allowed rate is halved until 30 minutes pass without another 429.
"""
import threading
import time
from collections import deque

from . import settings


class DailyCapReached(RuntimeError):
    pass


class _ServiceLimiter:
    def __init__(self, service, windows):
        self.service = service
        self.windows = sorted(windows)
        self.stamps = {w: deque() for w, _ in self.windows}   # one queue per window
        self.lock = threading.Lock()
        self.total = 0
        self.throttled = 0
        self.cooldown_until = 0.0
        self.backoff = settings.BACKOFF_START
        self.scale = 1.0
        self.last_429 = 0.0
        self.rate_limit_hits = 0
        self.wait_seconds = 0.0

    def _limit(self, n):
        return max(1, int(n * self.scale))

    def acquire(self):
        waited = 0.0
        while True:
            with self.lock:
                now = time.time()
                if self.scale < 1.0 and now - self.last_429 > 1800:
                    self.scale = 1.0
                    self.backoff = settings.BACKOFF_START
                for window, q in self.stamps.items():
                    while q and now - q[0] >= window:
                        q.popleft()

                wait = max(0.0, self.cooldown_until - now)
                if wait == 0.0:
                    for window, limit in self.windows:
                        q = self.stamps[window]
                        if len(q) >= self._limit(limit):
                            if window == settings.DAY:
                                raise DailyCapReached(
                                    f'{self.service}: daily cap of {self._limit(limit)} requests reached')
                            # oldest request that must expire to free a slot
                            idx = len(q) - self._limit(limit)
                            wait = max(wait, q[idx] + window - now + 0.01)
                if wait == 0.0:
                    for q in self.stamps.values():
                        q.append(now)
                    self.total += 1
                    if waited:
                        self.throttled += 1
                        self.wait_seconds += waited
                    return
            time.sleep(min(wait, 5.0))
            waited += min(wait, 5.0)

    def penalize(self):
        """Called on a 429: pause everyone, halve the rate for 30 minutes."""
        with self.lock:
            now = time.time()
            self.rate_limit_hits += 1
            self.cooldown_until = max(self.cooldown_until, now + self.backoff)
            pause = self.backoff
            self.backoff = min(self.backoff * 2, settings.BACKOFF_MAX)
            self.scale = max(0.25, self.scale * 0.5)
            self.last_429 = now
        print(f'[ratelimit] {self.service}: 429 received - pausing {pause}s, rate now {self.scale:.0%}')
        return pause

    def preload(self, used_today):
        """Seed today's count (from earlier runs) so the daily cap holds across runs."""
        if used_today:
            now = time.time()
            with self.lock:
                if settings.DAY in self.stamps:
                    self.stamps[settings.DAY].extend([now - 60] * int(used_today))

    def stats(self):
        return dict(service=self.service, requests=self.total, throttled=self.throttled,
                    wait_seconds=round(self.wait_seconds, 1), rate_limit_hits=self.rate_limit_hits,
                    final_rate_scale=self.scale)


class Limiters:
    def __init__(self, limits=None):
        self._limits = limits or settings.RATE_LIMITS
        self._by_service = {}
        self._lock = threading.Lock()

    def get(self, service):
        with self._lock:
            if service not in self._by_service:
                windows = self._limits.get(service, [(1, 2), (settings.MINUTE, 60)])
                self._by_service[service] = _ServiceLimiter(service, windows)
            return self._by_service[service]

    def acquire(self, service):
        self.get(service).acquire()

    def stats(self):
        return [lim.stats() for lim in self._by_service.values() if lim.total or lim.rate_limit_hits]


LIMITERS = Limiters()
