"""Small fixed-window rate limiter for the two endpoints worth protecting.

Only the unauthenticated ones: the dev login and the payment webhook. Dispatch
traffic is authenticated and bursty by nature (their simulator places hundreds
of orders), so limiting it would break the very load the service is built for.
"""
from __future__ import annotations

import threading
import time
from collections import defaultdict

from fastapi import HTTPException, Request


class FixedWindow:
    def __init__(self, limit: int, window_s: float = 60.0) -> None:
        self.limit = limit
        self.window_s = window_s
        self._hits: dict[str, list[float]] = defaultdict(list)
        self._lock = threading.Lock()

    def check(self, key: str) -> None:
        if self.limit <= 0:
            return
        now = time.time()
        with self._lock:
            hits = [stamp for stamp in self._hits[key] if now - stamp < self.window_s]
            if len(hits) >= self.limit:
                retry_after = int(self.window_s - (now - hits[0])) + 1
                raise HTTPException(
                    status_code=429,
                    detail="rate limit exceeded",
                    headers={"Retry-After": str(retry_after)},
                )
            hits.append(now)
            self._hits[key] = hits

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


def client_key(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"
