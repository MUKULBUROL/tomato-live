"""Realtime fan-out for tracking.

One asyncio.Queue per subscriber. The tracking endpoint streams from it, and
the dispatch worker publishes to it. Nothing blocks the request that caused the
event: publishing is a put_nowait on queues that already exist.
"""
from __future__ import annotations

import asyncio
import json
from collections import defaultdict


class EventHub:
    def __init__(self) -> None:
        self._subs: dict[str, set[asyncio.Queue]] = defaultdict(set)

    def subscribe(self, channel: str) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=100)
        self._subs[channel].add(queue)
        return queue

    def unsubscribe(self, channel: str, queue: asyncio.Queue) -> None:
        self._subs.get(channel, set()).discard(queue)
        if not self._subs.get(channel):
            self._subs.pop(channel, None)

    def publish(self, channel: str, event: dict) -> None:
        payload = json.dumps(event, separators=(",", ":"))
        for queue in list(self._subs.get(channel, ())):
            try:
                queue.put_nowait(payload)
            except asyncio.QueueFull:
                # a stalled subscriber must not slow dispatch down
                pass


hub = EventHub()
