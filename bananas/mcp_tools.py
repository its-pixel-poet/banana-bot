"""The MCP server Claude Code uses to reach back into Bananas (localhost only).

Every tool returns redacted text only. Raw transcripts never leave the bot through here.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import TYPE_CHECKING, Callable

from pydantic import BaseModel, Field

if TYPE_CHECKING:
    from .knowledge import Knowledge
    from .meeting import Meeting
    from .redact import Redactor
    from .store import Store

log = logging.getLogger(__name__)

TAGS = ["product", "pricing", "sales", "marketing", "clients", "finance", "hiring",
        "admin-legal", "other"]


class Decision(BaseModel):
    decision: str = Field(description="What was decided")
    who: str = Field(default="", description="Discord name(s) of who decided")
    quote: str = Field(default="", description="Their words, quoted from the transcript")


class ActionItem(BaseModel):
    owner: str = Field(default="no owner", description="Discord name of the owner, or 'no owner'")
    task: str
    due: str = Field(default="no date", description="Due date as said in the meeting, or 'no date'")
    asked_by: str = Field(default="", description="Only for Bananas' own tasks: Discord name of who asked for it")


class KnowledgeFact(BaseModel):
    fact: str = Field(description="One short, self-contained fact worth remembering about the business")
    area: str = Field(default="", description="snapshot, team, money, offer, market, goals, admin, risks or ''")


async def memory_digest(knowledge: "Knowledge", meeting: "Meeting | None", limit: int = 8,
                        redactor: "Redactor | None" = None) -> str:
    """Recent decisions, open questions, open action items and facts from the knowledge base, redacted."""
    kb = knowledge.kb
    exclude = meeting.id if meeting else None
    parts = []
    for title, kinds in (("Recent decisions", ("decision",)), ("Open questions", ("question",)),
                         ("Open action items", ("action",)), ("Recent facts", ("fact",))):
        rows = kb.recent(kinds, limit, exclude_meeting=exclude)
        text = await knowledge.for_agent(rows, redactor or (meeting.redactor if meeting else None)) if rows else "- none"
        parts.append(f"{title}:\n{text}")
    return "\n".join(parts)


class MinutesSaved(BaseModel):
    ok: bool
    message: str


class Source(BaseModel):
    title: str = Field(description="Page title or site name")
    url: str = Field(description="The address you actually opened")


def build_server(store: "Store", current: Callable[[], "Meeting | None"],
                 on_minutes: Callable[[int, dict], None], knowledge: "Knowledge",
                 task_redactor: Callable[[], "Redactor | None"] = lambda: None,
                 on_task_report: Callable[[int, dict], str] | None = None):
    from mcp.server.mcpserver import MCPServer

    server = MCPServer(
        name="bananas",
        instructions="Tools for Bananas, the meeting co-founder. Its memory is a knowledge base of facts, "
                     "decisions, action items, open questions, meeting summaries and excerpts from past calls and "
                     "documents. All text is redacted: placeholders like <PERSON_1> stand for real names and must "
                     "be used as written.",
    )

    def redactor() -> "Redactor | None":
        """The meeting's redactor during a call, the task's while Bananas works on a task, so the same
        placeholder always means the same person within one conversation."""
        m = current()
        return m.redactor if m else task_redactor()

    def safe(text: str) -> str:
        r = redactor()
        return r.final_check(text) if r else text

    @server.tool(description="Lines spoken in the current meeting, with Discord names. "
                             "minutes_back limits it to the last N minutes (0 = whole meeting).")
    def get_transcript(minutes_back: int = 15) -> str:
        m = current()
        if not m:
            return "No meeting is running."
        rows = store.utterances(m.id, minutes_back=minutes_back or None)
        return safe(store.format_lines(rows)) or "Nothing has been said yet."

    @server.tool(description="Search the team's knowledge base (past meetings, documents and facts the "
                             "team added) by meaning and keywords. Returns the best matching items with their "
                             "date and source. Use it before answering anything about the past.")
    async def search_knowledge(query: str, limit: int = 8) -> str:
        m = current()
        rows = await knowledge.relevant(query, exclude_meeting=m.id if m else None, k=max(1, min(limit, 20)))
        if not rows:
            return "Nothing in the knowledge base matches."
        return safe(await knowledge.for_agent(rows, redactor()))

    @server.tool(description="The latest from the knowledge base: recent decisions, open questions, open "
                             "action items and facts.")
    async def get_memory(limit: int = 8) -> str:
        return safe(await memory_digest(knowledge, current(), max(1, min(limit, 30)), redactor()))

    @server.tool(description="Action items across all meetings. status: 'open', 'done' or 'all'.")
    def list_action_items(status: str = "open") -> str:
        rows = store.action_items(status)
        if not rows:
            return f"No {status} action items."
        out = []
        for r in rows[:40]:
            day = datetime.fromisoformat(r["started_at"]).strftime("%Y-%m-%d")
            out.append(f"- [{r['status']}] {r['owner'] or 'no owner'}: {r['task']} (due {r['due'] or 'no date'};"
                       f" from {day} {r['title'] or ''})")
        return safe("\n".join(out))

    @server.tool(description="Save the minutes of a finished meeting. Call exactly once when asked to write "
                             f"minutes. tags must come from: {', '.join(TAGS)}. facts: the new things worth "
                             "remembering about the business (numbers, prices, clients, plans, who does what), each "
                             "one short self-contained sentence.")
    def save_minutes(meeting_id: int, title: str, tags: list[str], tldr: str,
                     decisions: list[Decision], action_items: list[ActionItem],
                     open_questions: list[str], facts: list[KnowledgeFact],
                     bananas_take: list[str]) -> MinutesSaved:
        minutes = {
            "title": title.strip()[:80],
            "tags": [t for t in (x.strip().lower() for x in tags) if t in TAGS] or ["other"],
            "tldr": tldr.strip(),
            "decisions": [d.model_dump() for d in decisions],
            "action_items": [a.model_dump() for a in action_items],
            "open_questions": open_questions,
            "facts": [f.model_dump() for f in facts],
            "bananas_take": bananas_take[:5],
        }
        try:
            on_minutes(meeting_id, minutes)
        except Exception as exc:  # report back to Claude Code instead of crashing the server
            log.exception("save_minutes failed")
            return MinutesSaved(ok=False, message=f"Could not save: {exc}")
        return MinutesSaved(ok=True, message="Minutes saved and posted.")

    @server.tool(description="Save your report on a task you were given after a meeting. Call exactly once, at the "
                             "end. status: 'done', 'partial' (ran out of steps or couldn't find enough) or "
                             "'needs_person' (it needs someone to act: send, call, pay, sign). summary: 2 to 4 short "
                             "lines with the answer itself. report: the full answer in Markdown. sources: only pages "
                             "you actually opened. facts: up to 5 short, self-contained facts worth remembering about "
                             "the business or its market; the team reviews them before they are kept. reason: for "
                             "needs_person or partial, one line on why.")
    def save_task_report(task_id: int, status: str, summary: str, report: str, sources: list[Source],
                         facts: list[KnowledgeFact], reason: str = "") -> MinutesSaved:
        if not on_task_report:
            return MinutesSaved(ok=False, message="Tasks are turned off.")
        try:
            msg = on_task_report(task_id, {"status": status.strip().lower(), "summary": summary, "report": report,
                                           "sources": [x.model_dump() for x in sources],
                                           "facts": [f.model_dump() for f in facts], "reason": reason})
        except Exception as exc:
            log.warning("save_task_report refused: %s", exc)
            return MinutesSaved(ok=False, message=f"Could not save: {exc}")
        return MinutesSaved(ok=True, message=msg)

    return server


class McpRunner:
    """Runs the MCP server on localhost inside the app's event loop, quietly, and stops it cleanly."""

    def __init__(self, server, port: int) -> None:
        import uvicorn

        app = server.streamable_http_app(host="127.0.0.1")
        self.uvicorn = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning",
                                                     access_log=False))
        self.task = None

    def start(self):
        import asyncio

        self.task = asyncio.create_task(self.uvicorn.serve())
        return self.task

    async def stop(self) -> None:
        if self.task and not self.task.done():
            self.uvicorn.should_exit = True
            try:
                await self.task
            except BaseException:
                pass
