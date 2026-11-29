"""Glue between the knowledge base, the local embedding model and Claude Code.

One Knowledge object is shared by the bot and the dashboard. It keeps vectors up to date in the
background, finds the knowledge that goes with a question, and reads documents you add.
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Callable

from .embed import EmbedConfig, EmbedError, Embedder
from .kb import KnowledgeBase
from .sources import SourceError, extract_facts, fetch_url, redact_long, text_from_file

if TYPE_CHECKING:
    from .config import Settings
    from .redact import Redactor
    from .store import Store

log = logging.getLogger(__name__)


def redactor_factory(settings: "Settings") -> Callable[[], "Redactor"]:
    """Fresh redactors with the same keep-terms the bot uses (config plus brain/keep-terms.txt)."""
    def make() -> "Redactor":
        from .redact import Redactor

        terms = list(settings.keep_terms)
        f = settings.brain_dir / "keep-terms.txt"
        if f.exists():
            terms += [t.strip() for t in f.read_text(encoding="utf-8").splitlines()
                      if t.strip() and not t.startswith("#")]
        return Redactor(settings.spacy_model, keep_terms=terms, always_redact=settings.always_redact)

    return make


class Knowledge:
    def __init__(self, settings: "Settings", store: "Store", make_redactor: Callable[[], "Redactor"],
                 embedder: Embedder | None = None, claude_cmd: list[str] | None = None) -> None:
        self.s = settings
        self.kb = KnowledgeBase(store)
        self.embedder = embedder or Embedder(EmbedConfig(url=settings.ollama_url, model=settings.embed_model))
        self.make_redactor = make_redactor
        self._claude_cmd = claude_cmd
        self.ollama: dict = {"ok": None, "detail": "not checked yet"}
        self._wake: asyncio.Event | None = None
        self._task: asyncio.Task | None = None
        self._source_lock: asyncio.Lock | None = None
        self._tasks: set[asyncio.Task] = set()

    # ================================================================ background embedding
    def start(self) -> None:
        if self._task:
            return
        self._wake = asyncio.Event()
        self._source_lock = asyncio.Lock()
        self._task = asyncio.create_task(self._embed_loop())

    def poke(self) -> None:
        """Something new to embed: don't wait for the next round."""
        if self._wake:
            self._wake.set()

    async def _embed_loop(self) -> None:
        assert self._wake
        while True:
            try:
                n = await asyncio.to_thread(self.kb.embed_pending, self.embedder)
                self.ollama = {"ok": True, "detail": self.embedder.model}
                if n:
                    log.info("Embedded %d knowledge items", n)
            except EmbedError as exc:
                if self.ollama.get("detail") != str(exc):
                    log.warning("Embeddings paused: %s", exc)
                self.ollama = {"ok": False, "detail": str(exc)}
            except Exception:
                log.exception("Embedding failed")
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=20)
            except asyncio.TimeoutError:
                pass
            self._wake.clear()

    async def stop(self) -> None:
        for t in [self._task, *self._tasks]:
            if t and not t.done():
                t.cancel()

    # ================================================================ retrieval
    async def query_vector(self, text: str) -> list[float] | None:
        try:
            return await asyncio.to_thread(self.embedder.embed_query, text)
        except EmbedError:
            return None   # keyword search still works

    async def relevant(self, question: str, *, exclude_meeting: int | None = None, k: int | None = None,
                       kinds: tuple[str, ...] = ()) -> list[dict]:
        if not question.strip():
            return []
        qvec = await self.query_vector(question)
        return await asyncio.to_thread(self.kb.search, question, qvec=qvec, k=k or self.s.knowledge_top_k,
                                       kinds=kinds, exclude_meeting=exclude_meeting)

    async def for_agent(self, rows: list[dict], redactor: "Redactor | None") -> str:
        r = redactor or self.make_redactor()
        return await asyncio.to_thread(self.kb.format_for_agent, rows, r.redact)

    # ================================================================ documents
    def claude_cmd(self) -> list[str]:
        if not self._claude_cmd:
            from .brain import find_claude

            self._claude_cmd = find_claude(self.s.claude_command)
        return self._claude_cmd

    def _spawn(self, coro) -> None:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def add_file(self, filename: str, data: bytes) -> int:
        sid = self.kb.add_source("file", filename or "document", filename=filename)
        self._spawn(self._read(sid, lambda: (filename, text_from_file(filename, data))))
        return sid

    def add_link(self, url: str) -> int:
        sid = self.kb.add_source("link", url, url=url)
        self._spawn(self._read(sid, lambda: fetch_url(url)))
        return sid

    def add_text(self, title: str, text: str) -> int:
        sid = self.kb.add_source("text", title or (text.strip().splitlines() or ["Pasted text"])[0][:80])
        self._spawn(self._read(sid, lambda: (None, text)))
        return sid

    async def _read(self, sid: int, load: Callable[[], tuple[str | None, str]]) -> None:
        try:
            title, text = await asyncio.to_thread(load)
            text = self.kb.scrub_text(text or "").strip()
            if len(text) < 20:
                raise SourceError("There's no readable text in it")
            fields = {"body": text, "chars": len(text)}
            if title:
                fields["title"] = title[:200]
            self.kb.set_source(sid, **fields)
            await self._extract(sid)
        except SourceError as exc:
            self.kb.set_source(sid, status="failed", error=str(exc))
        except Exception as exc:
            log.exception("Reading a document failed")
            self.kb.set_source(sid, status="failed", error=f"Something went wrong: {exc.__class__.__name__}")

    async def extract_more(self, sid: int) -> None:
        self._spawn(self._extract(sid))

    async def _extract(self, sid: int) -> None:
        """Facts from the next part of the document (at most doc_extract_chars), for you to review."""
        from .brain import ClaudeError, ClaudeSession, RateLimited

        src = self.kb.source(sid)
        if not src:
            return
        if self._source_lock is None:
            self._source_lock = asyncio.Lock()
        async with self._source_lock:
            start = src["extracted_chars"] or 0
            body = src["body"] or ""
            part = body[start:start + self.s.doc_extract_chars]
            if not part.strip():
                self.kb.set_source(sid, status="review" if src["proposed"] else "done")
                return
            if start + len(part) < len(body):   # end on a paragraph so no fact is cut in half
                cut = part.rfind("\n\n")
                if cut > len(part) // 2:
                    part = part[:cut]
            self.kb.set_source(sid, status="reading", error=None)
            redactor = self.make_redactor()
            facts: list[dict] = []
            for model, effort in ((self.s.minutes_model, self.s.minutes_effort), (self.s.live_model, "medium")):
                session = ClaudeSession(command=self.claude_cmd(), cwd=self.s.brain_dir, mcp_config=None,
                                        model=model, effort=effort, purpose="knowledge")
                try:
                    facts, usage = await extract_facts(session, part, src["title"],
                                                       lambda t: redact_long(redactor, t), redactor.restore)
                    self.kb.store.add_usage(None, "knowledge", usage, session.last_utilization)
                    break
                except RateLimited:
                    self.kb.set_source(sid, status="failed",
                                       error="Claude's usage limit is reached. Try again after it resets.")
                    return
                except ClaudeError as exc:
                    if model == self.s.live_model:
                        self.kb.set_source(sid, status="failed", error=str(exc)[:300])
                        return
                    log.warning("Reading with %s failed (%s); trying %s", model, exc, self.s.live_model)
                finally:
                    await session.close()
            pats = self.kb._patterns()
            facts = [f for f in facts if not self.kb.forgotten(f["fact"], pats)]
            self.kb.set_source(sid, status="review", proposed=(src["proposed"] or []) + facts,
                               extracted_chars=start + len(part))
