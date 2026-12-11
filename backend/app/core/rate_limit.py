"""In-memory limit on failed password logins, keyed by email.

Keyed by email rather than IP: behind Cloudflare and NGINX every request reaches uvicorn from the
proxy's address. State is per worker process and resets on restart, which is enough to turn an
online password guess from thousands per minute into a handful per window.
"""

from __future__ import annotations

import time
from collections import defaultdict, deque


class FailedLoginLimiter:
    def __init__(self, max_failures: int = 10, window_seconds: float = 15 * 60) -> None:
        self.max_failures = max_failures
        self.window_seconds = window_seconds
        self._failures: dict[str, deque[float]] = defaultdict(deque)

    def _recent(self, key: str, now: float) -> deque[float]:
        q = self._failures[key]
        while q and now - q[0] > self.window_seconds:
            q.popleft()
        return q

    def is_blocked(self, email: str) -> bool:
        key = email.lower()
        if key not in self._failures:
            return False
        q = self._recent(key, time.monotonic())
        if not q:
            del self._failures[key]
            return False
        return len(q) >= self.max_failures

    def record_failure(self, email: str) -> None:
        now = time.monotonic()
        if len(self._failures) > 10_000:  # spraying many emails must not grow memory forever
            for key in [k for k in self._failures if not self._recent(k, now)]:
                del self._failures[key]
        self._recent(email.lower(), now).append(now)

    def reset(self, email: str | None = None) -> None:
        if email is None:
            self._failures.clear()
        else:
            self._failures.pop(email.lower(), None)


login_limiter = FailedLoginLimiter()


class WorkLimiter:
    """A sliding-window budget of work units per key (e.g. recipes rendered to PDF per minute).

    For routes anyone can call that cost real CPU. Like the login limiter it is per worker
    process; anonymous callers share one key, since behind the proxy they all arrive from the
    same address.
    """

    def __init__(self, budget: int, window_seconds: float = 60) -> None:
        self.budget = budget
        self.window_seconds = window_seconds
        self._spent: dict[str, deque[tuple[float, int]]] = defaultdict(deque)

    def _used(self, key: str, now: float) -> int:
        q = self._spent[key]
        while q and now - q[0][0] > self.window_seconds:
            q.popleft()
        return sum(cost for _, cost in q)

    def take(self, key: str, cost: int = 1) -> bool:
        """Spend `cost` units for key if the window has room; False (nothing spent) if not."""
        now = time.monotonic()
        if len(self._spent) > 10_000:
            for k in [k for k in self._spent if not self._used(k, now)]:
                del self._spent[k]
        if self._used(key, now) + cost > self.budget:
            return False
        self._spent[key].append((now, cost))
        return True

    def reset(self) -> None:
        self._spent.clear()


# Recipes rendered to PDF per minute per caller (cache hits are free); a 20-recipe order PDF
# costs 20.
pdf_limiter = WorkLimiter(budget=60)
