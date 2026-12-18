from __future__ import annotations

import asyncio
import json
from typing import Any, AsyncIterator


class EventBus:
    """Thread-safe in-process SSE broadcast hub for real-time dispatch UI updates."""

    def __init__(self) -> None:
        self._subscribers: set[tuple[asyncio.AbstractEventLoop, asyncio.Queue[str]]] = set()

    def _safe_put(self, sub: tuple[asyncio.AbstractEventLoop, asyncio.Queue[str]], msg: str) -> None:
        _, q = sub
        try:
            q.put_nowait(msg)
        except asyncio.QueueFull:
            self._subscribers.discard(sub)

    def publish(self, event_type: str, payload: dict[str, Any] | None = None) -> None:
        data = json.dumps(
            {"type": event_type, "payload": payload or {}},
            ensure_ascii=False,
        )
        msg = f"event: {event_type}\ndata: {data}\n\n"
        dead: list[tuple[asyncio.AbstractEventLoop, asyncio.Queue[str]]] = []
        for sub in list(self._subscribers):
            loop, _ = sub
            try:
                if loop.is_closed():
                    dead.append(sub)
                else:
                    loop.call_soon_threadsafe(self._safe_put, sub, msg)
            except RuntimeError:
                dead.append(sub)
        for sub in dead:
            self._subscribers.discard(sub)

    async def subscribe(self) -> AsyncIterator[str]:
        loop = asyncio.get_running_loop()
        q: asyncio.Queue[str] = asyncio.Queue(maxsize=128)
        sub = (loop, q)
        self._subscribers.add(sub)
        try:
            yield "event: connected\ndata: {\"ok\":true}\n\n"
            while True:
                try:
                    msg = await asyncio.wait_for(q.get(), timeout=20.0)
                    yield msg
                except asyncio.TimeoutError:
                    yield ": keep-alive\n\n"
        finally:
            self._subscribers.discard(sub)


event_bus = EventBus()
