"""In-process pub/sub: everything that happens in a project is published here; each open browser
tab subscribes over a WebSocket."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from typing import Any

Event = dict[str, Any]


class EventBus:
    def __init__(self, maxsize: int = 1000) -> None:
        self._subs: dict[str, set[asyncio.Queue[Event]]] = defaultdict(set)
        self._maxsize = maxsize

    def subscribe(self, project: str) -> asyncio.Queue[Event]:
        q: asyncio.Queue[Event] = asyncio.Queue(self._maxsize)
        self._subs[project].add(q)
        return q

    def unsubscribe(self, project: str, q: asyncio.Queue[Event]) -> None:
        self._subs[project].discard(q)

    def publish(self, project: str, event: Event) -> None:
        for q in list(self._subs[project]):
            if q.full():  # a stalled tab never blocks the pipeline; it just misses events
                continue
            q.put_nowait(event)
