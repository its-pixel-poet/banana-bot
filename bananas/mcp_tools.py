"""The MCP server Claude Code uses to reach back into Bananas (localhost only).

Every tool returns redacted text only. Raw transcripts never leave the bot through here.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import TYPE_CHECKING, Callable

from pydantic import BaseModel, Field

if TYPE_CHECKING:
    from .meeting import Meeting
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


def memory_digest(store: "Store", meeting: "Meeting | None", limit: int = 8) -> str:
    """Recent decisions, open questions and open action items from past meetings.

    Each past meeting has its own placeholders, so names are put back with that meeting's map and
    then redacted again with the current meeting's redactor, keeping placeholders consistent."""
    from .redact import PLACEHOLDER_RE

    maps: dict[int, dict[str, str]] = {}

    def fix(meeting_id: int, text: str) -> str:
        if meeting_id not in maps:
            maps[meeting_id] = store.mapping(meeting_id)
        mp = maps[meeting_id]
        text = PLACEHOLDER_RE.sub(lambda x: mp.get(x.group(0), x.group(0)), text or "")
        return meeting.redactor.redact(text) if meeting else text

    def day(value: str) -> str:
        return (value or "")[:10]

    exclude = meeting.id if meeting else None
    dec = [r for r in store.decisions(limit * 2) if r["meeting_id"] != exclude][:limit]
    qs = [r for r in store.open_questions(limit * 2) if r["meeting_id"] != exclude][:limit]
    acts = [r for r in store.action_items("open") if r["meeting_id"] != exclude][:limit]
    if not (dec or qs or acts):
        return "No past meetings with minutes yet."
    out = ["Recent decisions:"] + ([f"- {day(r['decided_on'])}: {fix(r['meeting_id'], r['decision'])}"
                                    for r in dec] or ["- none"])
    out += ["Open questions:"] + ([f"- {day(r['started_at'])}: {fix(r['meeting_id'], r['question'])}"
                                   for r in qs] or ["- none"])
    out += ["Open action items:"] + ([f"- {r['owner'] or 'no owner'}: {fix(r['meeting_id'], r['task'])}"
                                      f" (due {r['due'] or 'no date'})" for r in acts] or ["- none"])
    return "\n".join(out)


class MinutesSaved(BaseModel):
    ok: bool
    message: str


def build_server(store: "Store", current: Callable[[], "Meeting | None"],
                 on_minutes: Callable[[int, dict], None]):
    from mcp.server.mcpserver import MCPServer

    server = MCPServer(
        name="bananas",
        instructions="Tools for Bananas, the meeting co-founder. All text is redacted: placeholders like "
                     "<PERSON_1> stand for real names and must be used as written.",
    )

    def safe(text: str) -> str:
        m = current()
        return m.redactor.final_check(text) if m else text

    @server.tool(description="Lines spoken in the current meeting, with Discord names. "
                             "minutes_back limits it to the last N minutes (0 = whole meeting).")
    def get_transcript(minutes_back: int = 15) -> str:
        m = current()
        if not m:
            return "No meeting is running."
        rows = store.utterances(m.id, minutes_back=minutes_back or None)
        return safe(store.format_lines(rows)) or "Nothing has been said yet."

    @server.tool(description="Keyword search over past meetings' transcripts and minutes. "
                             "Returns the best matching lines with their meeting date.")
    def search_meetings(query: str, limit: int = 6) -> str:
        m = current()
        rows = store.search(query, limit=max(1, min(limit, 20)), exclude_meeting=m.id if m else None)
        if not rows:
            return "No matches in past meetings."
        out = []
        for r in rows:
            day = datetime.fromisoformat(r["at"]).strftime("%Y-%m-%d")
            label = r["title"] or "meeting"
            who = f"{r['speaker']}: " if r["speaker"] else "(minutes) "
            out.append(f"[{day} {label}] {who}{r['text']}")
        return safe("\n".join(out))

    @server.tool(description="The team's memory from past meetings: recent decisions, open questions "
                             "and open action items. Check it before answering anything about past choices.")
    def get_memory(limit: int = 8) -> str:
        return safe(memory_digest(store, current(), max(1, min(limit, 30))))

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
                             f"minutes. tags must come from: {', '.join(TAGS)}.")
    def save_minutes(meeting_id: int, title: str, tags: list[str], tldr: str,
                     decisions: list[Decision], action_items: list[ActionItem],
                     open_questions: list[str], new_facts_for_brief: list[str],
                     bananas_take: list[str]) -> MinutesSaved:
        minutes = {
            "title": title.strip()[:80],
            "tags": [t for t in (x.strip().lower() for x in tags) if t in TAGS] or ["other"],
            "tldr": tldr.strip(),
            "decisions": [d.model_dump() for d in decisions],
            "action_items": [a.model_dump() for a in action_items],
            "open_questions": open_questions,
            "new_facts_for_brief": new_facts_for_brief,
            "bananas_take": bananas_take[:5],
        }
        try:
            on_minutes(meeting_id, minutes)
        except Exception as exc:  # report back to Claude Code instead of crashing the server
            log.exception("save_minutes failed")
            return MinutesSaved(ok=False, message=f"Could not save: {exc}")
        return MinutesSaved(ok=True, message="Minutes saved and posted.")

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
