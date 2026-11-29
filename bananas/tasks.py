"""Tasks Bananas does after a call: research, comparisons, drafts.

After the minutes are saved, every action item owned by Bananas becomes a task. Each task runs in its
own fresh Claude Code session from the brain folder (same persona, brief and skills as in calls), with
the knowledge-base tools plus web search. It ends by calling `save_task_report`: an answer, the sources
it opened and a few facts it suggests remembering. The facts wait for the team's review; nothing goes
into the knowledge base on its own.

Your Claude plan comes first: a few tasks per meeting, a cap on turns and minutes per task, no new task
while a call is running or once the 5-hour window is past `max_usage`, and a wait for the reset when
the limit is hit. Claude only ever sees redacted text; reports are stored with real names, on this PC.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .brain import ClaudeError, ClaudeSession, OutOfTurns, RateLimited
from .redact import PLACEHOLDER_RE
from .store import now

if TYPE_CHECKING:
    from .app import BananasApp
    from .redact import Redactor

log = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY,
    meeting_id INTEGER,              -- the call it came from (none when added on the dashboard)
    action_item_id INTEGER,          -- the action item it carries out
    task TEXT NOT NULL,              -- real words, local only; redacted before Claude sees them
    asked_by TEXT NOT NULL DEFAULT '',
    channel_id TEXT,                 -- Discord channel for the result
    status TEXT NOT NULL,            -- queued | held | running | done | partial | needs_person | failed | cancelled
    note TEXT NOT NULL DEFAULT '',   -- why it is waiting, failed or needs a person
    created_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT,
    summary TEXT NOT NULL DEFAULT '',
    report TEXT NOT NULL DEFAULT '', -- Markdown, real names
    sources TEXT NOT NULL DEFAULT '[]',
    source_id INTEGER,               -- kb_sources row holding the suggested facts for review
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    utilization REAL
);
CREATE INDEX IF NOT EXISTS tasks_status ON tasks(status);
CREATE TABLE IF NOT EXISTS task_meetings (   -- meetings whose action items were already turned into tasks
    meeting_id INTEGER PRIMARY KEY,
    done_at TEXT NOT NULL
);
"""

STATUSES = ("queued", "held", "running", "done", "partial", "needs_person", "failed", "cancelled")
FINISHED = ("done", "partial", "needs_person", "failed", "cancelled")
TASK_TOOLS = ["Skill", "WebSearch", "WebFetch", "Agent"]
# Never in a task session, subagents included: no shell, no files, no code.
TASK_DENIED = ["Bash", "PowerShell", "Read", "Write", "Edit", "MultiEdit", "NotebookEdit", "Glob", "Grep",
               "LS", "TodoWrite", "KillShell", "BashOutput"]
_POLITE = r"(?:(?:can|could|would) you |please |go and |also )*"
_VERBS = (r"(?:research|look (?:in)?to|look up|find(?: out)?|check|compare|dig into|draft|write|prepare|make|"
          r"put together|summari[sz]e|figure out|work out|analy[sz]e|estimate|list|get|pull together|plan|"
          r"come up with|go through|review|read up on)\b")
_LATER = r"(?:after (?:the|this) (?:call|meeting)|after we'?re done|once we'?re done|when we'?re done|later on|later|offline)"
# "after the call, research X" (any wording after it) or "research X after the call" (a task verb first,
# so a question like "what's our plan for later?" stays a live question).
_DEFER = re.compile(
    rf"^(?:{_POLITE}{_LATER}\s*,?\s*{_POLITE}(?P<a>.+)|(?P<b>{_POLITE}{_VERBS}.+?)\s*,?\s*{_LATER})[\s.!?]*$",
    re.IGNORECASE | re.S)


def deferred_task(question: str) -> str | None:
    """'after the call, research Shorts ad rates' -> 'research Shorts ad rates'. None for a live question."""
    m = _DEFER.match(question.strip())
    if not m:
        return None
    task = (m.group("a") or m.group("b") or "").strip(" ,.")
    return task if len(task.split()) >= 2 else None


def is_bananas(owner: str, wake_words: list[str] | None = None) -> bool:
    o = re.sub(r"[^a-z ]", "", (owner or "").lower()).strip()
    names = {"bananas", "banana", *[w.lower() for w in (wake_words or [])]}
    return o in names or o.startswith("bananas") or o == "the bot"


def _has_table(store) -> bool:
    return bool(store._query("SELECT 1 FROM sqlite_master WHERE name = 'tasks'"))


def _decode(store, r: dict) -> dict:
    r["sources"] = json.loads(r.get("sources") or "[]")
    if r.get("meeting_id") and r.get("meeting_title"):
        mapping = store.mapping(int(r["meeting_id"]))
        r["meeting_title"] = PLACEHOLDER_RE.sub(lambda x: mapping.get(x.group(0), x.group(0)), r["meeting_title"])
    return r


def task_rows(store, limit: int = 200) -> list[dict]:
    """Tasks, newest first, with real names (they are stored that way). Works without the bot running."""
    if not _has_table(store):
        return []
    rows = store._query("SELECT t.*, m.title AS meeting_title, m.started_at AS meeting_at FROM tasks t"
                        " LEFT JOIN meetings m ON m.id = t.meeting_id ORDER BY t.id DESC LIMIT ?", (limit,))
    return [_decode(store, dict(r)) for r in rows]


def task_row(store, task_id: int) -> dict | None:
    if not _has_table(store):
        return None
    rows = store._query("SELECT t.*, m.title AS meeting_title, m.started_at AS meeting_at FROM tasks t"
                        " LEFT JOIN meetings m ON m.id = t.meeting_id WHERE t.id = ?", (task_id,))
    return _decode(store, dict(rows[0])) if rows else None


@dataclass
class Active:
    task_id: int
    redactor: "Redactor"
    session: ClaudeSession | None = None
    saved: bool = False
    cancelled: bool = False
    started: float = field(default_factory=time.time)


class Tasks:
    def __init__(self, app: "BananasApp") -> None:
        self.app = app
        self.s = app.s
        self.store = app.store
        with self.store._lock:
            self.store.db.executescript(SCHEMA)
            self.store.db.commit()
        self.active: Active | None = None
        self.resets_at: float | None = None
        self._wake = asyncio.Event()
        self._worker: asyncio.Task | None = None

    # ================================================================ rows
    def _q(self, sql: str, args: tuple = ()) -> list[dict]:
        return [dict(r) for r in self.store._query(sql, args)]

    def get(self, task_id: int) -> dict | None:
        return task_row(self.store, task_id)

    def list(self, limit: int = 200) -> list[dict]:
        return task_rows(self.store, limit)

    def _set(self, task_id: int, **fields: Any) -> None:
        allowed = {"status", "note", "started_at", "finished_at", "summary", "report", "sources", "source_id",
                   "input_tokens", "output_tokens", "utilization"}
        fields = {k: v for k, v in fields.items() if k in allowed}
        if "sources" in fields and not isinstance(fields["sources"], str):
            fields["sources"] = json.dumps(fields["sources"], ensure_ascii=False)
        if fields:
            self.store._exec(f"UPDATE tasks SET {', '.join(f'{k} = ?' for k in fields)} WHERE id = ?",
                             (*fields.values(), task_id))

    def add(self, task: str, *, asked_by: str = "", meeting_id: int | None = None,
            action_item_id: int | None = None, channel_id: str | None = None, hold: bool = False) -> int:
        task = re.sub(r"\s+", " ", task or "").strip()[:2000]
        if not task:
            raise ValueError("The task is empty")
        status = "held" if hold or not self.s.tasks_auto_run else "queued"
        note = "" if status == "queued" else "Press Run to start it."
        cur = self.store._exec(
            "INSERT INTO tasks (meeting_id, action_item_id, task, asked_by, channel_id, status, note, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (meeting_id, action_item_id, task, asked_by, channel_id, status, note, now().isoformat()))
        self.kick()
        return int(cur.lastrowid)

    def from_minutes(self, meeting_id: int, earlier: bool = False) -> list[int]:
        """Action items owned by Bananas become tasks. The first max_per_meeting start on their own.
        `earlier`: a meeting from before tasks existed. Its open items wait for you to press Run."""
        if not self.s.tasks_enabled:
            return []
        row = self.store.meeting(meeting_id)
        if not row:
            return []
        self.store._exec("INSERT OR IGNORE INTO task_meetings (meeting_id, done_at) VALUES (?, ?)",
                         (meeting_id, now().isoformat()))
        mapping = self.store.mapping(meeting_id)
        old = self._q("SELECT action_item_id, task FROM tasks WHERE meeting_id = ?", (meeting_id,))
        have = {r["action_item_id"] for r in old}
        said = {r["task"].lower() for r in old}
        try:
            listed = json.loads(row["minutes_json"] or "{}").get("action_items", [])
        except ValueError:
            listed = []
        ids = []
        rows = self._q("SELECT * FROM action_items WHERE meeting_id = ? ORDER BY id", (meeting_id,))
        for n, a in enumerate(rows):
            if a["id"] in have or not is_bananas(a["owner"], self.s.wake_words):
                continue
            if earlier and a["status"] != "open":
                continue
            text = PLACEHOLDER_RE.sub(lambda x: mapping.get(x.group(0), x.group(0)), a["task"])
            if a["due"] and a["due"] not in ("no date", ""):
                text += f" (due {a['due']})"
            if text.lower() in said:
                continue
            # Rows are saved in the order the minutes listed them, so the same position is the same item.
            who = str(listed[n].get("asked_by") or "") if n < len(listed) and isinstance(listed[n], dict) else ""
            who = PLACEHOLDER_RE.sub(lambda x: mapping.get(x.group(0), x.group(0)), who)
            hold = earlier or len(ids) >= self.s.task_max_per_meeting
            tid = self.add(text, asked_by=who, meeting_id=meeting_id, action_item_id=a["id"],
                           channel_id=row["text_channel_id"], hold=hold)
            if earlier:
                self._set(tid, note="From a meeting before Bananas did tasks. Press Run to start it.")
            ids.append(tid)
        if ids:
            log.info("Meeting %s: %d task(s) for Bananas", meeting_id, len(ids))
        return ids

    def assign(self, action_item_id: int) -> int:
        """Hands an existing action item to Bananas (from the dashboard). Starts right away."""
        rows = self._q("SELECT a.*, m.text_channel_id FROM action_items a JOIN meetings m ON m.id = a.meeting_id"
                       " WHERE a.id = ?", (action_item_id,))
        if not rows:
            raise ValueError("No such action item")
        a = rows[0]
        if self._q("SELECT 1 FROM tasks WHERE action_item_id = ? AND status NOT IN ('cancelled', 'failed')",
                   (action_item_id,)):
            raise ValueError("Bananas already has this one")
        mapping = self.store.mapping(int(a["meeting_id"]))
        text = PLACEHOLDER_RE.sub(lambda x: mapping.get(x.group(0), x.group(0)), a["task"])
        self.store._exec("UPDATE action_items SET owner = 'Bananas' WHERE id = ?", (action_item_id,))
        tid = self.add(text, asked_by=a["owner"] or "", meeting_id=int(a["meeting_id"]),
                       action_item_id=action_item_id, channel_id=a["text_channel_id"])
        self.run_now(tid)
        return tid

    def run_now(self, task_id: int) -> bool:
        t = self.get(task_id)
        if not t or t["status"] == "running":
            return False
        self._set(task_id, status="queued", note="")
        self.kick()
        return True

    def cancel(self, task_id: int) -> bool:
        t = self.get(task_id)
        if not t or t["status"] in FINISHED:
            return False
        a = self.active
        if a and a.task_id == task_id:
            a.cancelled = True
            if a.session:
                asyncio.get_running_loop().create_task(a.session.close())
        self._set(task_id, status="cancelled", note="Cancelled.", finished_at=now().isoformat())
        return True

    def delete(self, task_id: int) -> bool:
        t = self.get(task_id)
        if not t:
            return False
        if t["status"] == "running":
            self.cancel(task_id)
        kb = self.app.knowledge.kb
        if t["source_id"]:
            src = kb.source(int(t["source_id"]))
            if src and src["status"] == "review":   # facts not reviewed yet: drop them too
                kb.delete_source(int(t["source_id"]))
        self.store._exec("DELETE FROM tasks WHERE id = ?", (task_id,))
        return True

    # ================================================================ worker
    def backfill(self) -> list[int]:
        """Meetings written up before tasks existed: their open items for Bananas show up as tasks that wait
        for Run, once, so nothing old starts on its own and a task you delete stays deleted."""
        ids: list[int] = []
        for m in self._q("SELECT id FROM meetings WHERE minutes_status = 'done' AND id NOT IN"
                         " (SELECT meeting_id FROM task_meetings) ORDER BY id"):
            ids += self.from_minutes(int(m["id"]), earlier=True)
        if ids:
            log.info("Added %d task(s) from earlier meetings; they wait for Run", len(ids))
        return ids

    def start(self) -> None:
        # A task that was running when Bananas stopped starts again.
        self.store._exec("UPDATE tasks SET status = 'queued', note = 'Restarted after Bananas restarted.'"
                         " WHERE status = 'running'")
        try:
            self.backfill()
        except Exception:
            log.exception("Adding tasks from earlier meetings failed")
        if not self._worker or self._worker.done():
            self._worker = asyncio.create_task(self._loop())
        self.kick()

    def kick(self) -> None:
        try:
            asyncio.get_running_loop().call_soon(self._wake.set)
        except RuntimeError:   # called from the MCP worker thread
            if self.app.loop:
                self.app.loop.call_soon_threadsafe(self._wake.set)

    async def stop(self) -> None:
        if self.active and self.active.session:
            await self.active.session.close()
        if self._worker:
            self._worker.cancel()

    def wait_reason(self) -> tuple[str, float] | None:
        """Why no task may start now, and how long to wait (seconds). None when one may start."""
        if self.app.meeting and not self.app.meeting.ended:
            return "Waiting for the call to end.", 60
        if self.resets_at and self.resets_at > time.time():
            return (f"Waiting for the Claude usage limit to reset "
                    f"({datetime.fromtimestamp(self.resets_at).astimezone():%H:%M}).",
                    self.resets_at - time.time() + 60)
        rows = self._q("SELECT five_hour_utilization AS u, at FROM usage WHERE five_hour_utilization IS NOT NULL"
                       " ORDER BY id DESC LIMIT 1")
        if rows:
            u, at = rows[0]["u"], datetime.fromisoformat(rows[0]["at"])
            fresh = now() - at < timedelta(hours=5) and not (self.resets_at and self.resets_at < at.timestamp())
            if fresh and u is not None and u * 100 >= self.s.task_max_usage:
                return (f"Waiting: {u * 100:.0f}% of your 5-hour Claude limit is used (tasks stop at "
                        f"{self.s.task_max_usage}%).", 30 * 60)
        return None

    async def _loop(self) -> None:
        while True:
            try:
                self._wake.clear()
                nxt = self._q("SELECT id FROM tasks WHERE status = 'queued' ORDER BY id LIMIT 1")
                if not nxt:
                    await self._sleep(3600)
                    continue
                why = self.wait_reason()
                if why:
                    self.store._exec("UPDATE tasks SET note = ? WHERE status = 'queued'", (why[0],))
                    await self._sleep(why[1])
                    continue
                await self.run(int(nxt[0]["id"]))
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Task worker error")
                await self._sleep(30)

    async def _sleep(self, seconds: float) -> None:
        try:
            await asyncio.wait_for(self._wake.wait(), timeout=max(1.0, seconds))
        except asyncio.TimeoutError:
            pass

    # ================================================================ one task
    def session_for(self, task_id: int) -> ClaudeSession:
        return ClaudeSession(command=self.app.claude_cmd, cwd=self.s.brain_dir, mcp_config=self.app.mcp_config,
                             model=self.s.task_model, effort=self.s.task_effort, purpose="task",
                             tools=TASK_TOOLS, extra_args=self.extra_args())

    def extra_args(self) -> list[str]:
        guard = Path(__file__).with_name("urlguard.py")
        hook = f'"{Path(sys.executable).as_posix()}" "{guard.as_posix()}"'
        settings = {"hooks": {"PreToolUse": [{"matcher": "WebFetch",
                                              "hooks": [{"type": "command", "command": hook, "timeout": 15}]}]}}
        return ["--max-turns", str(self.s.task_max_turns),
                "--disallowedTools", *TASK_DENIED,
                "--settings", json.dumps(settings)]

    async def message(self, t: dict, redactor: "Redactor") -> str:
        """What the task session gets: the task, where it came from, and what Bananas knows about it."""
        parts = [f"[TASK {t['id']}] Use the do-task skill.", f"Task: {redactor.redact(t['task'])}"]
        if t["asked_by"]:
            parts.append(f"Asked by: {t['asked_by']}")
        mid = t.get("meeting_id")
        if mid:
            m = self.store.meeting(int(mid))
            mapping = self.store.mapping(int(mid))

            def r(text: Any) -> str:
                return redactor.redact(PLACEHOLDER_RE.sub(lambda x: mapping.get(x.group(0), x.group(0)), str(text or "")))

            minutes = {}
            try:
                minutes = json.loads(m["minutes_json"] or "{}") if m else {}
            except ValueError:
                pass
            if m:
                day = datetime.fromisoformat(m["started_at"]).strftime("%d %b %Y")
                parts.append(f"From the meeting \"{r(m['title']) or 'Meeting'}\" on {day}.")
            if minutes.get("tldr"):
                parts.append(f"What the meeting was about: {r(minutes['tldr'])}")
            decisions = [r(d.get("decision")) for d in minutes.get("decisions", [])][:8]
            if decisions:
                parts.append("Decisions in that meeting:\n" + "\n".join(f"- {d}" for d in decisions))
        found = await self.app.knowledge.relevant(t["task"])
        parts.append(("From the knowledge base (use these, don't invent):\n"
                      + await self.app.knowledge.for_agent(found, redactor)) if found
                     else "Nothing in the knowledge base matches this task yet.")
        parts.append(
            f"Limits: at most {self.s.task_max_turns} steps and {self.s.task_max_minutes} minutes, so pick the few "
            "searches that matter. Search the web for the topic only, never for people, clients or the company's "
            "own numbers. Finish by calling `save_task_report` from the bananas MCP server exactly once, with "
            f"task_id={t['id']}.")
        return redactor.final_check("\n\n".join(parts))

    def _redactor(self, t: dict) -> "Redactor":
        red = self.app.knowledge.make_redactor()
        if t.get("meeting_id"):
            for name in self.store.participants(int(t["meeting_id"])):
                red.keep(name)
        if t.get("asked_by"):
            red.keep(t["asked_by"])
        return red

    async def run(self, task_id: int) -> str:
        t = self.get(task_id)
        if not t or t["status"] != "queued":
            return t["status"] if t else "missing"
        redactor = await asyncio.to_thread(self._redactor, t)
        active = Active(task_id, redactor)
        self.active = active
        self._set(task_id, status="running", note="", started_at=now().isoformat())
        session = self.session_for(task_id)
        active.session = session
        text: list[str] = []
        tokens = {"in": 0, "out": 0}

        async def turn(msg: str) -> None:
            async for delta in session.stream(msg):
                text.append(delta)
            res = session.last_result
            tokens["in"] += res.usage.get("input_tokens", 0) + res.usage.get("cache_creation_input_tokens", 0)
            tokens["out"] += res.usage.get("output_tokens", 0)
            self.store.add_usage(t.get("meeting_id"), "task", res.usage, res.utilization)

        deadline = time.time() + self.s.task_max_minutes * 60
        outcome = ""
        try:
            msg = await self.message(t, redactor)
            await asyncio.wait_for(turn(msg), timeout=max(5.0, deadline - time.time()))
            if not active.saved and not active.cancelled and deadline - time.time() > 30:
                await asyncio.wait_for(turn("You haven't called save_task_report yet. Call it now with what you "
                                            "have (status 'partial' if it isn't finished)."),
                                       timeout=max(5.0, deadline - time.time()))
        except asyncio.TimeoutError:
            outcome = f"Stopped at the {self.s.task_max_minutes}-minute limit."
        except OutOfTurns:
            outcome = f"Stopped at the {self.s.task_max_turns}-step limit."
        except RateLimited as exc:
            self.resets_at = exc.resets_at or time.time() + 3600
            if not active.saved and not active.cancelled:
                self._set(task_id, status="queued", note="Waiting for the Claude usage limit to reset.",
                          started_at=None)
                outcome = "rate-limited"
        except ClaudeError as exc:
            if not active.saved and not active.cancelled:
                log.error("Task %s failed: %s", task_id, exc)
                self._set(task_id, status="failed", note=str(exc)[:300], finished_at=now().isoformat())
                outcome = "failed"
        finally:
            if session.resets_at:
                self.resets_at = session.resets_at if session.resets_at > time.time() else self.resets_at
            await session.close()
            self.active = None
            self._set(task_id, input_tokens=tokens["in"], output_tokens=tokens["out"],
                      utilization=session.last_utilization)

        if active.cancelled or active.saved or outcome in ("failed", "rate-limited"):
            return self.get(task_id)["status"]
        # No report: keep what it had, so the work isn't lost.
        written = redactor.restore("".join(text).strip())
        fetched = [{"title": u["input"].get("url", ""), "url": u["input"].get("url", "")}
                   for u in session.tool_uses if u["name"] == "WebFetch" and u["input"].get("url")]
        self._set(task_id, status="partial", note=outcome or "Bananas didn't write a report.",
                  finished_at=now().isoformat(), summary=(written[:300] or "No report was written."),
                  report=written or "Bananas ran out of time before writing a report.", sources=fetched[:20])
        await self._post(self.get(task_id))
        return "partial"

    # ================================================================ the report (MCP tool)
    def on_report(self, task_id: int, report: dict) -> str:
        """Called by save_task_report (possibly from the MCP worker thread). Returns a message for Claude."""
        a = self.active
        if not a or a.task_id != task_id:
            raise ValueError(f"Task {task_id} isn't the one being worked on")
        if a.saved:
            raise ValueError("The report for this task was already saved")
        r = a.redactor.restore
        status = report.get("status") if report.get("status") in ("done", "partial", "needs_person") else "done"
        sources = [{"title": r(str(s.get("title") or s.get("url") or ""))[:200], "url": str(s.get("url") or "")[:1000]}
                   for s in report.get("sources", []) if isinstance(s, dict)][:20]
        sources = [s for s in sources if re.match(r"^https?://", s["url"])]
        kb = self.app.knowledge.kb
        facts = [{"fact": r(str(f.get("fact") or "")).strip()[:1000], "area": str(f.get("area") or "")}
                 for f in report.get("facts", []) if isinstance(f, dict)]
        facts = [f for f in facts if f["fact"] and not kb.forgotten(f["fact"])][:5]
        t = self.get(task_id)
        source_id = None
        if facts:
            source_id = kb.add_source("task", f"Task: {t['task'][:180]}")
            kb.set_source(source_id, status="review", proposed=facts, body="")
        self._set(task_id, status=status, note=r(str(report.get("reason") or ""))[:500],
                  finished_at=now().isoformat(), summary=r(str(report.get("summary") or "")).strip()[:1500],
                  report=r(str(report.get("report") or "")).strip()[:60000], sources=sources, source_id=source_id)
        if status == "done" and t["action_item_id"]:
            self.store._exec("UPDATE action_items SET status = 'done' WHERE id = ?", (t["action_item_id"],))
        a.saved = True
        loop = self.app.loop
        if loop:
            asyncio.run_coroutine_threadsafe(self._post(self.get(task_id)), loop)
        return "Report saved. It's on the dashboard and posted to Discord."

    async def _post(self, t: dict | None) -> None:
        if not t:
            return
        head = {"done": "Bananas finished a task", "partial": "Bananas got partway on a task",
                "needs_person": "Bananas can't do this one, it needs a person"}.get(t["status"], "Task update")
        lines = [f"**{head}:** {t['task']}"]
        if t["status"] == "needs_person" and t["note"]:
            lines.append(t["note"])
        if t["summary"]:
            lines.append(t["summary"])
        extra = []
        if t["sources"]:
            extra.append(f"{len(t['sources'])} source{'s' if len(t['sources']) != 1 else ''}")
        if t["source_id"]:
            extra.append("facts to review")
        lines.append("Full report" + (f" ({', '.join(extra)})" if extra else "") + " on the dashboard, Tasks page.")
        try:
            await self.app.out.post(t["channel_id"], "\n".join(lines)[:1900])
        except Exception:
            log.exception("Posting task %s to Discord failed", t["id"])

    def summary_text(self) -> str:
        rows = self.list(15)
        if not rows:
            return "Bananas has no tasks yet. Say \"Bananas, after the call, look into ...\" in a meeting."
        label = {"queued": "waiting", "held": "waiting for Run", "running": "working on it", "done": "done",
                 "partial": "partly done", "needs_person": "needs a person", "failed": "failed",
                 "cancelled": "cancelled"}
        out = ["**Bananas' tasks** (full reports on the dashboard)"]
        for r in rows:
            out.append(f"- {r['task'][:140]} ({label.get(r['status'], r['status'])})")
        return "\n".join(out)
