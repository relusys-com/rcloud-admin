# Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
"""Tiny in-memory sliding-window limiter (single instance): `limit` hits per `window` seconds per key. Used per caller address and per applicant address."""
import time
from collections import defaultdict, deque


class RateLimiter:
    def __init__(self, limit: int, window: int = 60):
        self.n, self.window, self.hits = limit, window, defaultdict(deque)

    def allow(self, key: str) -> bool:
        now, q = time.monotonic(), self.hits[key]
        while q and now - q[0] > self.window:
            q.popleft()
        if len(q) >= self.n:
            return False
        q.append(now)
        return True
