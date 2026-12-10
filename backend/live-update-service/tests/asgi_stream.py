"""A minimal ASGI request driver for streaming (SSE) endpoints.

httpx.ASGITransport buffers the whole response — it awaits the app to
completion before returning — so an endless /api/live/stream never yields.
This driver runs the ASGI interface directly on the current event loop (the
same loop the EventHub's queues live on, so hub.publish() delivers
immediately) and streams body chunks as they arrive.
"""

import asyncio


class StreamDriver:
    def __init__(self, app, path: str, headers: list[tuple[str, str]] | None = None):
        self.app = app
        self.path = path
        self.headers = [(k.lower().encode(), v.encode()) for k, v in (headers or [])]
        self.status: int | None = None
        self.response_headers: dict[str, str] = {}
        self.chunks: asyncio.Queue[bytes] = asyncio.Queue()
        self.started = asyncio.Event()
        self._request_sent = False
        self._disconnect = False
        self.task: asyncio.Task | None = None

    async def start(self) -> "StreamDriver":
        path, _, query = self.path.partition("?")
        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "GET",
            "headers": self.headers,
            "scheme": "http",
            "path": path,
            "raw_path": path.encode(),
            "query_string": query.encode(),
            "server": ("test", 80),
            "client": ("test", 80),
        }

        async def receive():
            if not self._request_sent:
                self._request_sent = True
                return {"type": "http.request", "body": b""}
            while not self._disconnect:
                await asyncio.sleep(0.05)
            return {"type": "http.disconnect"}

        async def send(message):
            if message["type"] == "http.response.start":
                self.status = message["status"]
                for k, v in message.get("headers", []):
                    self.response_headers[k.decode().lower()] = v.decode()
                self.started.set()
            elif message["type"] == "http.response.body":
                body = message.get("body", b"")
                if body:
                    await self.chunks.put(body)

        self.task = asyncio.create_task(self.app(scope, receive, send))
        await asyncio.wait_for(self.started.wait(), timeout=5)
        return self

    async def lines_until_data(self) -> list[str]:
        """Read streamed chunks and split into lines until a `data:` line arrives."""
        buffer = b""
        lines: list[str] = []
        while True:
            buffer += await asyncio.wait_for(self.chunks.get(), timeout=10)
            while b"\n" in buffer:
                raw, buffer = buffer.split(b"\n", 1)
                lines.append(raw.decode())
                if raw.startswith(b"data:"):
                    return lines

    async def finish(self) -> bytes:
        """Stop driving this request (cancelling an open stream) and drain the body."""
        assert self.task is not None
        if not self.task.done():
            self._disconnect = True
            self.task.cancel()
            try:
                await self.task
            except asyncio.CancelledError:
                pass
        parts = []
        while not self.chunks.empty():
            parts.append(self.chunks.get_nowait())
        return b"".join(parts)
