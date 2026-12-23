"""WebSocket fan-out with bounded memory.

Every message the hub sends is a complete snapshot, so an old message is
worthless once a newer one exists. Each client therefore has a tiny queue
(ws_queue_size): when a slow client falls behind, its oldest queued snapshot
is dropped instead of letting memory grow. A client that cannot accept a
single message within ws_send_timeout_s is disconnected.
"""

import asyncio
from dataclasses import dataclass, field
from datetime import datetime

from fastapi import WebSocket


@dataclass(eq=False)
class LiveClient:
    websocket: WebSocket
    user_id: int
    username: str
    role: str
    expires_at: datetime
    queue: asyncio.Queue[str] = field(default_factory=lambda: asyncio.Queue(maxsize=4))
    dropped: int = 0

    def offer(self, text: str) -> None:
        if self.queue.full():
            try:
                self.queue.get_nowait()
                self.dropped += 1
            except asyncio.QueueEmpty:
                pass
        self.queue.put_nowait(text)


class LiveHub:
    def __init__(self, max_clients: int) -> None:
        self._max = max_clients
        self._clients: set[LiveClient] = set()

    @property
    def count(self) -> int:
        return len(self._clients)

    def register(self, client: LiveClient) -> bool:
        if len(self._clients) >= self._max:
            return False
        self._clients.add(client)
        return True

    def unregister(self, client: LiveClient) -> None:
        self._clients.discard(client)

    def broadcast(self, text: str) -> None:
        for client in list(self._clients):
            client.offer(text)

    def clients(self) -> list[LiveClient]:
        return list(self._clients)
