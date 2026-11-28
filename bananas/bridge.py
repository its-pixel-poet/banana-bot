"""Starts the Node Discord bridge and exchanges JSON lines with it."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import shutil
from pathlib import Path
from typing import Awaitable, Callable

log = logging.getLogger(__name__)

Handler = Callable[[dict], Awaitable[None]]


class Bridge:
    def __init__(self, bridge_dir: Path, token: str, text_channel: str) -> None:
        self.bridge_dir = bridge_dir
        self.token = token
        self.text_channel = text_channel
        self.proc: asyncio.subprocess.Process | None = None
        self._write_lock = asyncio.Lock()

    async def start(self, on_event: Handler) -> None:
        node = shutil.which("node")
        if not node:
            raise RuntimeError("Node.js not found. Install Node.js 20 or newer (setup does this).")
        if not (self.bridge_dir / "node_modules").exists():
            raise RuntimeError("Discord bridge isn't installed. Run setup again (it runs `npm install` in bridge/).")
        env = dict(os.environ, DISCORD_TOKEN=self.token, BANANAS_TEXT_CHANNEL=self.text_channel)
        self.proc = await asyncio.create_subprocess_exec(
            node, "index.mjs", cwd=str(self.bridge_dir), env=env,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            limit=32 * 1024 * 1024,
        )
        asyncio.create_task(self._read(on_event))
        asyncio.create_task(self._stderr())

    async def _read(self, on_event: Handler) -> None:
        assert self.proc and self.proc.stdout
        async for line in self.proc.stdout:
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            try:
                await on_event(event)
            except Exception:
                log.exception("Error handling bridge event %s", event.get("type"))
        await on_event({"type": "bridge_exited", "code": await self.proc.wait()})

    async def _stderr(self) -> None:
        assert self.proc and self.proc.stderr
        async for line in self.proc.stderr:
            msg = line.decode("utf-8", "replace").rstrip()
            if msg:
                log.info("%s", msg)

    async def send(self, obj: dict) -> None:
        if not self.proc or not self.proc.stdin or self.proc.returncode is not None:
            return
        data = (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")
        async with self._write_lock:
            self.proc.stdin.write(data)
            await self.proc.stdin.drain()

    # convenience wrappers
    async def reply(self, req: str, text: str) -> None:
        await self.send({"type": "reply", "req": req, "text": text})

    async def post(self, channel_id: str | None, text: str) -> None:
        await self.send({"type": "post", "channel_id": channel_id, "text": text})

    async def play_start(self, answer_id: str) -> None:
        await self.send({"type": "play_start", "id": answer_id})

    async def play_chunk(self, answer_id: str, pcm: bytes) -> None:
        # ~0.5 s per message keeps lines small
        step = 48000 * 4 // 2
        for i in range(0, len(pcm), step):
            await self.send({"type": "play_chunk", "id": answer_id,
                             "pcm_b64": base64.b64encode(pcm[i:i + step]).decode("ascii")})

    async def play_end(self, answer_id: str) -> None:
        await self.send({"type": "play_end", "id": answer_id})

    async def stop_audio(self) -> None:
        await self.send({"type": "stop_audio"})

    async def leave(self) -> None:
        await self.send({"type": "leave"})

    async def shutdown(self) -> None:
        await self.send({"type": "shutdown"})
        if self.proc:
            try:
                await asyncio.wait_for(self.proc.wait(), timeout=5)
            except asyncio.TimeoutError:
                self.proc.kill()
