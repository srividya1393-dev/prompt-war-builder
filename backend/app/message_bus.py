"""Shared asynchronous message bus for inter-agent communication and SSE streaming."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections import deque
from datetime import datetime, timezone
from typing import Any, AsyncGenerator, Deque, Dict, List, Set

from app.models import AgentMessage


class MessageBus:
    """Pub/sub message bus connecting all 6 agents and SSE dashboard clients."""

    def __init__(self, history_limit: int = 200) -> None:
        self._history: Deque[AgentMessage] = deque(maxlen=history_limit)
        self._subscribers: Set[asyncio.Queue[Dict[str, Any]]] = set()
        self._lock = asyncio.Lock()

    async def publish_agent_message(
        self,
        agent: str,
        text: str,
        target: str = "Swarm",
        level: str = "info",
        metadata: Dict[str, Any] | None = None,
    ) -> AgentMessage:
        """Log an agent message with timestamp and broadcast it to SSE subscribers."""
        msg = AgentMessage(
            id=f"msg-{uuid.uuid4().hex[:10]}",
            timestamp=datetime.now(timezone.utc).isoformat(),
            agent=agent,
            target=target,
            level=level,
            text=text,
            metadata=metadata or {},
        )
        async with self._lock:
            self._history.append(msg)
        await self.publish_event("agent_message", msg.model_dump())
        return msg

    async def publish_event(self, event_type: str, data: Dict[str, Any]) -> None:
        """Broadcast a typed event to all active SSE subscribers."""
        payload = {
            "event": event_type,
            "data": data,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        async with self._lock:
            subscribers = list(self._subscribers)

        for queue in subscribers:
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                queue.put_nowait(payload)
            except asyncio.QueueFull:
                pass

    async def get_recent_messages(self, limit: int = 50) -> List[AgentMessage]:
        """Return the most recent agent messages."""
        async with self._lock:
            items = list(self._history)
        return items[-limit:]

    async def subscribe(self) -> AsyncGenerator[str, None]:
        """Yield formatted SSE frames for a connected client."""
        queue: asyncio.Queue[Dict[str, Any]] = asyncio.Queue(maxsize=250)
        async with self._lock:
            self._subscribers.add(queue)
            recent = list(self._history)[-25:]

        try:
            # Send initial replay of recent agent log lines
            yield self._format_sse(
                "history",
                {"messages": [m.model_dump() for m in recent]},
            )
            while True:
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=15.0)
                    yield self._format_sse(item["event"], item["data"])
                except asyncio.TimeoutError:
                    # Keep-alive heartbeat comment for proxies/Cloud Run
                    yield ": keep-alive\n\n"
        finally:
            async with self._lock:
                self._subscribers.discard(queue)

    @staticmethod
    def _format_sse(event_name: str, data: Dict[str, Any]) -> str:
        return f"event: {event_name}\ndata: {json.dumps(data)}\n\n"
