import asyncio
import logging
from dataclasses import dataclass
from enum import Enum
from typing import Callable

logger = logging.getLogger("worker")


class MessageType(Enum):
    TEXT = "text"
    TEMPLATE = "template"
    INTERACTIVE = "interactive"


@dataclass
class OutgoingMessage:
    type: MessageType
    to: str
    text: str = ""
    template_name: str = ""
    template_params: list[str] = None
    interactive_payload: dict = None
    retries: int = 3
    priority: int = 0


class MessageQueue:
    def __init__(self, max_concurrent: int = 5):
        self._queue: asyncio.PriorityQueue = asyncio.PriorityQueue()
        self._running = False
        self._semaphore = asyncio.Semaphore(max_concurrent)
        self._send_funcs: dict[MessageType, Callable] = {}

    def register_sender(self, msg_type: MessageType, func: Callable):
        self._send_funcs[msg_type] = func

    async def enqueue(self, msg: OutgoingMessage):
        await self._queue.put((msg.priority, msg))

    async def _worker(self):
        while self._running:
            try:
                _, msg = await asyncio.wait_for(self._queue.get(), timeout=1.0)
            except asyncio.TimeoutError:
                continue
            async with self._semaphore:
                for attempt in range(msg.retries):
                    try:
                        sender = self._send_funcs.get(msg.type)
                        if not sender:
                            break
                        if msg.type == MessageType.TEXT:
                            ok = await sender(msg.to, msg.text)
                        elif msg.type == MessageType.TEMPLATE:
                            ok = await sender(msg.to, msg.template_name, msg.template_params or [])
                        elif msg.type == MessageType.INTERACTIVE:
                            ok = await sender(msg.to, msg.interactive_payload or {})
                        if ok:
                            break
                        await asyncio.sleep(2 ** attempt)
                    except Exception as e:
                        logger.error(f"Worker error: {e}")
                        await asyncio.sleep(2 ** attempt)

    def start(self):
        self._running = True
        asyncio.create_task(self._worker())

    def stop(self):
        self._running = False


queue = MessageQueue(max_concurrent=5)
