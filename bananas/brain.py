"""Talks to Claude Code running headless on this PC (your own Claude login, no API key).

One ClaudeSession stays open for the whole meeting: each question is one message written to
Claude Code's input, and the answer streams back token by token. During calls Claude Code gets
no file, shell or web tools; it only sees what we send it and the bot's MCP tools, all redacted.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import AsyncIterator

log = logging.getLogger(__name__)


class ClaudeError(RuntimeError):
    pass


class RateLimited(ClaudeError):
    def __init__(self, resets_at: float | None, message: str = "Claude usage limit reached") -> None:
        super().__init__(message)
        self.resets_at = resets_at


class OutOfTurns(ClaudeError):
    """The session used all the turns it was given (--max-turns)."""


def find_claude(configured: str = "") -> list[str]:
    """Returns the argv prefix that starts Claude Code on this OS."""
    if configured:
        return [configured]
    exe = shutil.which("claude")
    if not exe:
        home = Path.home()
        for candidate in (home / ".local" / "bin" / "claude.exe", home / ".local" / "bin" / "claude",
                          home / ".claude" / "local" / "claude"):
            if candidate.exists():
                exe = str(candidate)
                break
    if not exe:
        raise ClaudeError("Claude Code not found. Install it and run `claude` once to log in.")
    if sys.platform == "win32" and exe.lower().endswith((".cmd", ".bat")):
        # npm's .cmd shim can't be launched safely with arguments; run its script with node instead.
        script = Path(exe).parent / "node_modules" / "@anthropic-ai" / "claude-code" / "cli.js"
        node = shutil.which("node")
        if script.exists() and node:
            return [node, str(script)]
    return [exe]


@dataclass
class TurnResult:
    text: str = ""
    usage: dict = field(default_factory=dict)
    utilization: float | None = None
    duration_ms: int = 0


class ClaudeSession:
    def __init__(self, *, command: list[str], cwd: Path, mcp_config: Path | None, model: str,
                 effort: str, purpose: str = "live", tools: list[str] | None = None,
                 extra_args: list[str] | None = None) -> None:
        self.command = command
        # Built-in tools this session may use. Default: only Skill (so dropped-in skills work).
        self.tools = tools or ["Skill"]
        self.extra_args = extra_args or []
        self.tool_uses: list[dict] = []   # every tool call Claude made, e.g. {"name": "WebFetch", "input": {...}}
        self.cwd = cwd
        self.mcp_config = mcp_config
        self.model = model
        self.effort = effort
        self.purpose = purpose
        self.proc: asyncio.subprocess.Process | None = None
        self._events: asyncio.Queue[dict] | None = None
        self._reader: asyncio.Task | None = None
        self._turn_lock = asyncio.Lock()
        self.last_utilization: float | None = None
        self.resets_at: float | None = None

    def argv(self) -> list[str]:
        args = [
            *self.command, "-p",
            "--input-format", "stream-json",
            "--output-format", "stream-json",
            "--include-partial-messages", "--verbose",
            "--no-session-persistence",
            "--model", self.model,
            "--effort", self.effort,
            # Built-in tools: only what this session needs. Live calls get Skill only: no files, shell or web.
            "--tools", ",".join(self.tools),
            "--allowedTools", *self.tools, "mcp__bananas",
            *self.extra_args,
        ]
        if self.mcp_config:
            args += ["--mcp-config", str(self.mcp_config), "--strict-mcp-config"]
        return args

    async def start(self) -> None:
        if self.proc and self.proc.returncode is None:
            return
        env = dict(os.environ)
        env.pop("ANTHROPIC_API_KEY", None)  # always use the Claude login, never a stray API key
        log.info("Starting Claude Code (%s, %s, effort %s)", self.purpose, self.model, self.effort)
        self.proc = await asyncio.create_subprocess_exec(
            *self.argv(), cwd=str(self.cwd), env=env,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            limit=16 * 1024 * 1024,
        )
        self._events = asyncio.Queue()
        self._reader = asyncio.create_task(self._read())
        asyncio.create_task(self._drain_stderr())

    async def _drain_stderr(self) -> None:
        assert self.proc and self.proc.stderr
        async for line in self.proc.stderr:
            msg = line.decode("utf-8", "replace").rstrip()
            if msg:
                log.debug("claude: %s", msg)

    async def _read(self) -> None:
        assert self.proc and self.proc.stdout and self._events is not None
        async for line in self.proc.stdout:
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if event.get("type") == "rate_limit_event":
                info = event.get("rate_limit_info", {})
                windows = info.get("unifiedWindows", {})
                five = windows.get("five_hour", {})
                self.last_utilization = five.get("utilization", self.last_utilization)
                self.resets_at = info.get("resetsAt", self.resets_at)
                if info.get("status") == "rejected":
                    await self._events.put({"type": "_rate_limited", "resets_at": info.get("resetsAt")})
                continue
            await self._events.put(event)
        await self._events.put({"type": "_exited"})

    async def stream(self, message: str) -> AsyncIterator[str]:
        """Sends one user message and yields text deltas until Claude Code finishes the turn.
        The final TurnResult is available as `self.last_result` afterwards."""
        async with self._turn_lock:
            await self.start()
            assert self.proc and self.proc.stdin and self._events is not None
            payload = {"type": "user", "message": {"role": "user", "content": message}}
            self.proc.stdin.write((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
            await self.proc.stdin.drain()
            result = TurnResult()
            streamed_any = False
            while True:
                event = await self._events.get()
                etype = event.get("type")
                if etype == "stream_event":
                    ev = event.get("event", {})
                    if ev.get("type") == "content_block_delta" and ev.get("delta", {}).get("type") == "text_delta":
                        delta = ev["delta"]["text"]
                        result.text += delta
                        streamed_any = True
                        yield delta
                    elif ev.get("type") == "content_block_start" and result.text and not result.text.endswith("\n"):
                        # A new block (e.g. after a tool call): keep sentences apart.
                        result.text += "\n"
                        yield "\n"
                elif etype == "assistant":
                    for block in event.get("message", {}).get("content", []):
                        if block.get("type") == "tool_use":
                            self.tool_uses.append({"name": block.get("name", ""), "input": block.get("input") or {}})
                        elif block.get("type") == "text" and not streamed_any:
                            result.text += block["text"]
                            yield block["text"]
                elif etype == "result":
                    result.usage = event.get("usage", {}) or {}
                    result.duration_ms = int(event.get("duration_ms", 0) or 0)
                    result.utilization = self.last_utilization
                    self.last_result = result
                    if event.get("is_error") or event.get("subtype") not in (None, "success"):
                        text = json.dumps(event)[:500].lower()
                        if "limit" in text and ("usage" in text or "rate" in text):
                            raise RateLimited(self.resets_at)
                        if event.get("subtype") == "error_max_turns":
                            raise OutOfTurns("Claude Code used all its turns")
                        raise ClaudeError(f"Claude Code error: {event.get('subtype')} {event.get('result', '')}")
                    return
                elif etype == "_rate_limited":
                    self.last_result = result
                    raise RateLimited(event.get("resets_at"))
                elif etype == "_exited":
                    self.proc = None
                    self.last_result = result
                    raise ClaudeError("Claude Code stopped unexpectedly. Run `python -m bananas doctor`.")

    async def ask(self, message: str) -> TurnResult:
        async for _ in self.stream(message):
            pass
        return self.last_result

    async def close(self) -> None:
        if self.proc and self.proc.returncode is None:
            try:
                if self.proc.stdin:
                    self.proc.stdin.close()
                await asyncio.wait_for(self.proc.wait(), timeout=5)
            except (asyncio.TimeoutError, ProcessLookupError, BrokenPipeError):
                self.proc.kill()
        self.proc = None


def write_mcp_config(path: Path, port: int) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "mcpServers": {"bananas": {"type": "http", "url": f"http://127.0.0.1:{port}/mcp"}}
    }, indent=2), encoding="utf-8")
    return path
