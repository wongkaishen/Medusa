"""Synchronous wrapper around mcp.client.stdio for use from non-async code paths."""
from __future__ import annotations

import asyncio
import os
import threading
from pathlib import Path
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


class ShimClient:
    """Spawns an MCP stdio server subprocess and exposes a sync call_tool API."""

    def __init__(
        self,
        command: list[str],
        *,
        env: dict[str, str] | None = None,
        stderr_path: Path | None = None,
    ):
        self.command = command
        self.env = {**os.environ, **(env or {})}
        self.stderr_path = stderr_path
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._session: ClientSession | None = None
        self._stop_event: asyncio.Event | None = None
        self._stderr_fp = None

    def start(self) -> None:
        ready = threading.Event()
        startup_error: list[BaseException] = []
        params = StdioServerParameters(
            command=self.command[0],
            args=self.command[1:],
            env=self.env,
        )

        async def runner():
            self._stop_event = asyncio.Event()
            errlog = None
            if self.stderr_path is not None:
                self.stderr_path.parent.mkdir(parents=True, exist_ok=True)
                self._stderr_fp = open(self.stderr_path, "a", buffering=1)
                errlog = self._stderr_fp
            try:
                kwargs = {"errlog": errlog} if errlog is not None else {}
                async with stdio_client(params, **kwargs) as (read, write):
                    async with ClientSession(read, write) as session:
                        await session.initialize()
                        self._session = session
                        ready.set()
                        await self._stop_event.wait()
            except BaseException as exc:  # noqa: BLE001
                startup_error.append(exc)
                ready.set()
                raise
            finally:
                if self._stderr_fp is not None:
                    try:
                        self._stderr_fp.close()
                    except Exception:
                        pass
            self._session = None

        def thread_target():
            self._loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self._loop)
            self._loop.run_until_complete(runner())

        self._thread = threading.Thread(target=thread_target, daemon=True)
        self._thread.start()
        if not ready.wait(timeout=20):
            raise RuntimeError("shim subprocess failed to initialise within 20s")
        if startup_error:
            raise RuntimeError(
                f"shim subprocess failed to initialise: {startup_error[0]!r}"
            ) from startup_error[0]

    def call_tool(self, name: str, arguments: dict) -> dict[str, Any]:
        if self._session is None or self._loop is None:
            raise RuntimeError("ShimClient not started")
        fut = asyncio.run_coroutine_threadsafe(
            self._session.call_tool(name, arguments), self._loop
        )
        result = fut.result(timeout=60)
        return {
            "is_error": bool(getattr(result, "isError", False)),
            "content": [
                {"type": "text", "text": getattr(c, "text", str(c))}
                for c in result.content
            ],
        }

    def stop(self) -> None:
        if self._loop and self._stop_event:
            self._loop.call_soon_threadsafe(self._stop_event.set)
        if self._thread:
            self._thread.join(timeout=10)
