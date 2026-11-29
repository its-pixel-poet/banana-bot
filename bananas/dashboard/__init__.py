"""The local dashboard: a web page on this PC for reviewing meetings, transcripts and notes.

It is served by Bananas itself on 127.0.0.1 only, so nothing outside this computer can reach it.
Requests whose Host or Origin isn't this PC's own address are refused (this stops other web pages
and DNS-rebinding tricks from reading your meetings), and every change needs a same-origin JSON
request with a custom header, which a foreign web page cannot send.

    python -m bananas              starts it together with the bot and opens it in the browser
    python -m bananas dashboard    only the dashboard (no Discord), to browse past meetings
"""

from __future__ import annotations

import asyncio
import logging
import socket
import tomllib
import webbrowser
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ..config import Settings
    from ..store import Store

log = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).resolve().parent / "static"


@dataclass
class DashboardConfig:
    enabled: bool = True
    port: int = 8766
    open_browser: bool = True


def load_config(settings: Settings) -> DashboardConfig:
    """Reads the [dashboard] section of config.toml (falls back to the example file, then defaults)."""
    for name in ("config.toml", "config.example.toml"):
        path = settings.app_dir / name
        if path.exists():
            try:
                d = tomllib.loads(path.read_text(encoding="utf-8")).get("dashboard", {})
            except tomllib.TOMLDecodeError:
                d = {}
            return DashboardConfig(enabled=bool(d.get("enabled", True)), port=int(d.get("port", 8766)),
                                   open_browser=bool(d.get("open_browser", True)))
    return DashboardConfig()


def _bind(port: int) -> socket.socket | None:
    """Claim the port ourselves first, so a busy port is a friendly warning instead of a crash."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", port))
    except OSError:
        sock.close()
        return None
    return sock


class DashboardServer:
    def __init__(self, store: Store, port: int, app: Any = None, brain_dir: Path | None = None,
                 knowledge: Any = None) -> None:
        import uvicorn

        from .server import build_app

        self.port = port
        self.url = f"http://127.0.0.1:{port}/"
        asgi = build_app(store, port, app, brain_dir, knowledge)
        self.uvicorn = uvicorn.Server(uvicorn.Config(asgi, host="127.0.0.1", port=port, log_level="warning",
                                                     access_log=False, lifespan="off"))
        self.task: asyncio.Task | None = None

    async def start(self) -> bool:
        sock = _bind(self.port)
        if sock is None:
            log.warning("Dashboard port %s is busy; the dashboard is off this time.", self.port)
            print(f"The dashboard couldn't start: port {self.port} is in use (is Bananas already running?). "
                  "Change [dashboard] port in config.toml to use another one.", flush=True)
            return False
        self.task = asyncio.create_task(self.uvicorn.serve(sockets=[sock]))
        for _ in range(100):
            if self.uvicorn.started or self.task.done():
                break
            await asyncio.sleep(0.05)
        return bool(self.uvicorn.started)

    async def stop(self) -> None:
        if self.task and not self.task.done():
            self.uvicorn.should_exit = True
            try:
                await asyncio.wait_for(self.task, timeout=5)
            except BaseException:
                pass


async def start_dashboard(settings: Settings, store: Store, app: Any = None,
                          open_browser: bool | None = None, knowledge: Any = None) -> DashboardServer | None:
    """Starts the dashboard in the running event loop. Returns None if it is turned off or can't start."""
    cfg = load_config(settings)
    if not cfg.enabled:
        return None
    try:
        server = DashboardServer(store, cfg.port, app, settings.brain_dir, knowledge)
        ok = await server.start()
    except Exception:
        log.exception("The dashboard failed to start")
        return None
    if not ok:
        return None
    print(f"Dashboard: {server.url}  (only this PC can open it)", flush=True)
    if cfg.open_browser if open_browser is None else open_browser:
        try:
            await asyncio.to_thread(webbrowser.open, server.url)
        except Exception:
            log.warning("Couldn't open the browser; open %s yourself.", server.url)
    return server


async def run_standalone(settings: Settings) -> None:
    """Only the dashboard, for browsing past meetings without starting the Discord bot."""
    from ..knowledge import Knowledge, redactor_factory
    from ..store import Store

    store = Store(settings.data_dir)
    knowledge = Knowledge(settings, store, redactor_factory(settings))
    try:
        await asyncio.to_thread(knowledge.kb.ingest_pending_meetings)
    except Exception:
        log.exception("Adding past meetings to the knowledge base failed")
    knowledge.start()
    server = await start_dashboard(settings, store, knowledge=knowledge)
    if not server:
        return
    print("Press Ctrl+C (or close this window) to stop the dashboard.", flush=True)
    try:
        await server.task
    finally:
        await server.stop()
