"""HTTP side of the dashboard: a small JSON API over the local database, plus the static page."""

from __future__ import annotations

import json
import logging
import mimetypes
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from ..areas import area_names
from ..redact import PLACEHOLDER_RE
from ..tasks import task_row, task_rows
from . import STATIC_DIR
from .export import meeting_markdown, slug_filename
from .mindmap import build_mindmap

if TYPE_CHECKING:
    from ..knowledge import Knowledge
    from ..store import Store

log = logging.getLogger(__name__)

# Windows can map .js to text/plain in its registry, which browsers refuse for module scripts.
for _ext, _type in ((".js", "text/javascript"), (".css", "text/css"), (".svg", "image/svg+xml"),
                    (".json", "application/json"), (".png", "image/png")):
    mimetypes.add_type(_type, _ext)

CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; "
       "connect-src 'self'; manifest-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


# ====================================================================== security
class LocalOnly:
    """Refuses anything that isn't this PC talking to itself.

    - Host must be 127.0.0.1 / localhost / [::1] on our port: blocks DNS rebinding, where a web page
      points its own domain at 127.0.0.1 to read local servers.
    - A browser's Origin header, when present, must be ours too: other web pages can't read the API.
    - Changes (anything but GET/HEAD) need our Origin, a JSON body and the X-Bananas header. A foreign
      page can't add a custom header without a CORS preflight, which this server never approves.
    """

    def __init__(self, app, port: int) -> None:
        self.app = app
        self.hosts = {f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}"}
        self.origins = {f"http://{h}" for h in self.hosts}

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 1008})
            return
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        host = headers.get("host", "").lower()
        origin = headers.get("origin")
        method = scope["method"]
        reason = None
        if host not in self.hosts:
            reason = "Host not allowed"
        elif origin is not None and origin.lower() not in self.origins:
            reason = "Origin not allowed"
        elif headers.get("sec-fetch-site") not in (None, "same-origin", "none"):
            reason = "Cross-site request"
        elif method not in ("GET", "HEAD"):
            if origin is None:
                reason = "Origin required"
            elif headers.get("x-bananas") != "1":
                reason = "Missing X-Bananas header"
            elif not headers.get("content-type", "").startswith("application/json"):
                reason = "JSON required"
        if reason:
            log.warning("Dashboard refused %s %s (%s)", method, scope.get("path"), reason)
            await PlainTextResponse(f"Forbidden: {reason}", status_code=403)(scope, receive, send)
            return

        async def send_with_headers(message) -> None:
            if message["type"] == "http.response.start":
                extra = [
                    (b"content-security-policy", CSP.encode()),
                    (b"x-content-type-options", b"nosniff"),
                    (b"x-frame-options", b"DENY"),
                    (b"referrer-policy", b"no-referrer"),
                    (b"cross-origin-opener-policy", b"same-origin"),
                    (b"cross-origin-resource-policy", b"same-origin"),
                ]
                if scope["path"].startswith("/api/"):
                    extra.append((b"cache-control", b"no-store"))
                message["headers"] = list(message.get("headers", [])) + extra
            await send(message)

        await self.app(scope, receive, send_with_headers)


# ====================================================================== data
class Data:
    """Read-only views over the Store, with real names put back (the page is local, like the database)."""

    def __init__(self, store: Store) -> None:
        self.store = store

    def q(self, sql: str, args: tuple = ()) -> list[dict]:
        return [dict(r) for r in self.store._query(sql, args)]

    def _has_kb(self) -> bool:
        return bool(self.q("SELECT 1 FROM sqlite_master WHERE name = 'kb_items'"))

    def restorer(self, meeting_id: int):
        mapping = self.store.mapping(meeting_id)

        def r(text: Any) -> str:
            return PLACEHOLDER_RE.sub(lambda x: mapping.get(x.group(0), x.group(0)), str(text or ""))

        return r

    # ------------------------------------------------------------------ meetings
    def meetings(self) -> list[dict]:
        rows = self.q(
            "SELECT m.id, m.started_at, m.ended_at, m.guild, m.channel, m.title, m.tags, m.minutes_status,"
            " (SELECT COUNT(*) FROM utterances u WHERE u.meeting_id = m.id) AS lines,"
            " (SELECT COUNT(*) FROM action_items a WHERE a.meeting_id = m.id AND a.status = 'open') AS open_actions,"
            " (SELECT COUNT(*) FROM decisions d WHERE d.meeting_id = m.id) AS decisions,"
            " (SELECT MAX(t_start) FROM utterances u WHERE u.meeting_id = m.id) AS last_line_at"
            " FROM meetings m ORDER BY m.started_at DESC, m.id DESC")
        people: dict[int, list[str]] = {}
        for p in self.q("SELECT meeting_id, name FROM participants ORDER BY rowid"):
            people.setdefault(p["meeting_id"], []).append(p["name"])
        for r in rows:
            r["title"] = self.restorer(r["id"])(r["title"]) if r["title"] else ""
            r["tags"] = [t for t in (r["tags"] or "").split(",") if t]
            r["participants"] = people.get(r["id"], [])
        return rows

    def meeting(self, meeting_id: int) -> dict | None:
        rows = self.q("SELECT * FROM meetings WHERE id = ?", (meeting_id,))
        if not rows:
            return None
        m = rows[0]
        r = self.restorer(meeting_id)
        minutes = {}
        if m.get("minutes_json"):
            try:
                minutes = json.loads(m["minutes_json"])
            except ValueError:
                minutes = {}
        out = {
            "id": m["id"], "started_at": m["started_at"], "ended_at": m["ended_at"], "guild": m["guild"],
            "channel": m["channel"], "title": r(m["title"]), "tags": [t for t in (m["tags"] or "").split(",") if t],
            "minutes_status": m["minutes_status"],
            "participants": [p["name"] for p in self.q(
                "SELECT name FROM participants WHERE meeting_id = ? ORDER BY rowid", (meeting_id,))],
            "line_count": self.q("SELECT COUNT(*) AS n FROM utterances WHERE meeting_id = ?", (meeting_id,))[0]["n"],
            "tldr": r(minutes.get("tldr", "")),
            "bananas_take": [r(t) for t in minutes.get("bananas_take", [])],
            "new_facts": [f["text"] for f in self.q("SELECT text FROM kb_items WHERE meeting_id = ? AND kind = 'fact'"
                                                    " ORDER BY id", (meeting_id,))] if self._has_kb() else [],
            "decisions": [{"id": d["id"], "decision": r(d["decision"]), "who": d["who"] or "", "quote": r(d["quote"])}
                          for d in self.q("SELECT * FROM decisions WHERE meeting_id = ? ORDER BY id", (meeting_id,))],
            "action_items": [{"id": a["id"], "owner": a["owner"] or "", "task": r(a["task"]), "due": a["due"] or "",
                              "status": a["status"]}
                             for a in self.q("SELECT * FROM action_items WHERE meeting_id = ? ORDER BY id",
                                             (meeting_id,))],
            "open_questions": [{"id": q["id"], "question": r(q["question"]), "status": q["status"]}
                               for q in self.q("SELECT * FROM open_questions WHERE meeting_id = ? ORDER BY id",
                                               (meeting_id,))],
            "asks": [{"id": a["id"], "asked_at": a["asked_at"], "asked_by": a["asked_by"], "via": a["via"],
                      "kind": a["kind"], "question": a["question"] or "", "answer": a["answer"] or ""}
                     for a in self.q("SELECT * FROM asks WHERE meeting_id = ? ORDER BY id", (meeting_id,))],
        }
        return out

    def transcript(self, meeting_id: int, since_id: int = 0) -> list[dict]:
        return self.q("SELECT id, user_id, speaker, t_start, t_end, text_raw AS text FROM utterances"
                      " WHERE meeting_id = ? AND id > ? ORDER BY id", (meeting_id, since_id))

    # ------------------------------------------------------------------ action items
    def action_items(self, status: str) -> list[dict]:
        sql = ("SELECT a.id, a.meeting_id, a.owner, a.task, a.due, a.status, m.started_at, m.title"
               " FROM action_items a JOIN meetings m ON m.id = a.meeting_id")
        args: tuple = ()
        if status in ("open", "done"):
            sql += " WHERE a.status = ?"
            args = (status,)
        rows = self.q(sql + " ORDER BY m.started_at DESC, a.id", args)
        # The newest task Bananas has for each item, so the page can show where it stands.
        tasks: dict[int, dict] = {}
        if self.q("SELECT 1 FROM sqlite_master WHERE name = 'tasks'"):
            for t in self.q("SELECT id, action_item_id, status FROM tasks WHERE action_item_id IS NOT NULL ORDER BY id"):
                tasks[t["action_item_id"]] = {"id": t["id"], "status": t["status"]}
        cache: dict[int, Any] = {}
        for row in rows:
            r = cache.setdefault(row["meeting_id"], self.restorer(row["meeting_id"]))
            row["task"], row["title"] = r(row["task"]), r(row["title"])
            row["bananas_task"] = tasks.get(row["id"])
        return rows

    def set_action_status(self, item_id: int, status: str) -> bool:
        cur = self.store._exec("UPDATE action_items SET status = ? WHERE id = ?", (status, item_id))
        return cur.rowcount > 0

    # ------------------------------------------------------------------ search
    def search(self, query: str, limit: int = 150) -> list[dict]:
        """Every word must appear (any order, any case). Searches the real transcript text and the notes."""
        terms = [t for t in re.findall(r"\w+", query.lower()) if len(t) >= 2][:8]
        if not terms:
            return []

        def like(t: str) -> str:
            return "%" + t.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"

        cond = " AND ".join("u.text_raw LIKE ? ESCAPE '\\'" for _ in terms)
        lines = self.q("SELECT u.id AS utterance_id, u.meeting_id, u.speaker, u.t_start AS at, u.text_raw AS text,"
                       " m.title, m.started_at FROM utterances u JOIN meetings m ON m.id = u.meeting_id"
                       f" WHERE {cond} ORDER BY m.started_at DESC, u.id LIMIT ?",
                       (*[like(t) for t in terms], limit))
        out = [{"kind": "line", **row} for row in lines]
        # Notes: match against the restored minutes, line by line, so redacted names are findable too.
        for m in self.q("SELECT id, title, started_at, minutes_md FROM meetings WHERE minutes_md IS NOT NULL"
                        " ORDER BY started_at DESC"):
            for line in (m["minutes_md"] or "").splitlines():
                text = line.lstrip("#-* ").strip()
                low = text.lower()
                if text and all(t in low for t in terms) and not text.startswith("_Claude plan usage"):
                    out.append({"kind": "notes", "meeting_id": m["id"], "title": m["title"],
                                "started_at": m["started_at"], "text": text.replace("**", ""), "speaker": "",
                                "at": m["started_at"], "utterance_id": None})
        cache: dict[int, Any] = {}
        for row in out:
            r = cache.setdefault(row["meeting_id"], self.restorer(row["meeting_id"]))
            row["title"] = r(row["title"])
        return out[: limit * 2]


# ====================================================================== app
def build_app(store: Store, port: int, bot: Any = None, brain_dir: Path | None = None,
              knowledge: "Knowledge | None" = None) -> Any:
    data = Data(store)
    knowledge = knowledge or getattr(bot, "knowledge", None)
    kb = knowledge.kb if knowledge else None

    def live_meeting() -> Any:
        m = getattr(bot, "meeting", None) if bot else None
        return m if m and not getattr(m, "ended", False) else None

    def bad(msg: str, code: int = 400) -> JSONResponse:
        return JSONResponse({"error": msg}, status_code=code)

    def meeting_id(request: Request) -> int:
        return int(request.path_params["meeting_id"])

    async def body(request: Request, limit: int = 10_000) -> dict:
        try:
            raw = await request.body()
            if len(raw) > limit:
                return {}
            value = json.loads(raw or b"{}")
            return value if isinstance(value, dict) else {}
        except ValueError:
            return {}

    # ------------------------------------------------------------------ reads (sync: Starlette runs them in a thread)
    def status(request: Request) -> JSONResponse:
        m = live_meeting()
        settings = getattr(bot, "s", None)
        return JSONResponse({
            "bot": bot is not None,
            "live": {"id": m.id, "channel": m.voice_channel, "participants": list(m.participants.values())}
            if m else None,
            "controls": {"post_live_transcript": bool(getattr(settings, "post_live_transcript", False))}
            if settings else None,
        })

    def meetings(request: Request) -> JSONResponse:
        rows = data.meetings()
        live = live_meeting()
        for r in rows:
            r["live"] = bool(live and live.id == r["id"])
        return JSONResponse(rows)

    def meeting(request: Request) -> JSONResponse:
        out = data.meeting(meeting_id(request))
        if not out:
            return bad("No such meeting", 404)
        live = live_meeting()
        out["live"] = bool(live and live.id == out["id"])
        return JSONResponse(out)

    def transcript(request: Request) -> JSONResponse:
        try:
            since = int(request.query_params.get("since", "0"))
        except ValueError:
            since = 0
        return JSONResponse(data.transcript(meeting_id(request), since))

    def search(request: Request) -> JSONResponse:
        return JSONResponse(data.search(request.query_params.get("q", "")[:200]))

    def mindmap(request: Request) -> JSONResponse:
        return JSONResponse(build_mindmap(store, brain_dir, kb))

    def actions(request: Request) -> JSONResponse:
        return JSONResponse(data.action_items(request.query_params.get("status", "open")))

    def export(request: Request) -> Response:
        mid = meeting_id(request)
        m = data.meeting(mid)
        if not m:
            return bad("No such meeting", 404)
        lines = data.transcript(mid) if request.query_params.get("transcript") == "1" else None
        text = meeting_markdown(m, lines)
        headers = {}
        if request.query_params.get("download") == "1":
            headers["content-disposition"] = f'attachment; filename="{slug_filename(m)}"'
        return Response(text, media_type="text/markdown; charset=utf-8", headers=headers)

    # ------------------------------------------------------------------ changes
    async def set_action(request: Request) -> JSONResponse:
        status = (await body(request)).get("status")
        if status not in ("open", "done"):
            return bad("status must be 'open' or 'done'")
        ok = data.set_action_status(int(request.path_params["item_id"]), status)
        return JSONResponse({"ok": ok}) if ok else bad("No such action item", 404)

    async def controls(request: Request) -> JSONResponse:
        if not bot:
            return bad("Controls work only while the Bananas bot is running", 409)
        b = await body(request)
        if "post_live_transcript" in b:
            bot.s.post_live_transcript = bool(b["post_live_transcript"])
            log.info("Dashboard: post_live_transcript set to %s", bot.s.post_live_transcript)
        return JSONResponse({"post_live_transcript": bool(bot.s.post_live_transcript)})

    async def end_live(request: Request) -> JSONResponse:
        if not live_meeting():
            return bad("No meeting is running", 409)
        await bot.end_meeting(reason="ended from the dashboard")
        return JSONResponse({"ok": True})

    async def retry_minutes(request: Request) -> JSONResponse:
        if not bot:
            return bad("Start Bananas (start.bat) to write minutes", 409)
        mid = meeting_id(request)
        row = store.meeting(mid)
        if not row:
            return bad("No such meeting", 404)
        if row["minutes_status"] not in ("pending", "failed"):
            return bad("This meeting's minutes aren't waiting", 409)
        bot._schedule_minutes(mid, delay=0)
        return JSONResponse({"ok": True})

    # ------------------------------------------------------------------ knowledge base
    def need_kb() -> JSONResponse | None:
        return None if kb else bad("The knowledge base isn't available", 409)

    def int_param(request: Request, name: str) -> int | None:
        try:
            return int(request.query_params.get(name, "")) or None
        except ValueError:
            return None

    def kb_list(request: Request) -> JSONResponse:
        if (err := need_kb()):
            return err
        qp = request.query_params
        try:
            limit = max(1, min(int(qp.get("limit", "200")), 1000))
            offset = max(0, int(qp.get("offset", "0")))
        except ValueError:
            limit, offset = 200, 0
        out = kb.items(q=qp.get("q", "")[:200], kind="" if qp.get("kind") == "all" else qp.get("kind", ""), area=qp.get("area", ""),
                       origin=qp.get("origin", ""), meeting_id=int_param(request, "meeting"),
                       source_id=int_param(request, "source"), limit=limit, offset=offset)
        out["areas"] = area_names()
        return JSONResponse(out)

    def kb_status(request: Request) -> JSONResponse:
        if (err := need_kb()):
            return err
        return JSONResponse({**kb.stats(), "ollama": knowledge.ollama, "areas": area_names()})

    async def kb_add(request: Request) -> JSONResponse:
        if (err := need_kb()):
            return err
        b = await body(request)
        text = str(b.get("text") or "").strip()
        if not text or len(text) > 2000:
            return bad("Type a fact (up to 2,000 characters)")
        area = str(b.get("area") or "")
        if area and area not in area_names():
            return bad("Unknown area")
        item_id = kb.add("fact", text, origin="you", area=area, force=True)
        if item_id is None:
            return bad("That fact is already in the knowledge base", 409)
        knowledge.poke()
        return JSONResponse(kb.get(item_id))

    async def kb_edit(request: Request) -> JSONResponse:
        if (err := need_kb()):
            return err
        b = await body(request)
        text = b.get("text")
        area = b.get("area")
        if text is not None and (not str(text).strip() or len(str(text)) > 4000):
            return bad("The text can't be empty (or over 4,000 characters)")
        if area is not None and area not in ("", *area_names()):
            return bad("Unknown area")
        ok = kb.update(int(request.path_params["item_id"]), None if text is None else str(text), area)
        if not ok:
            return bad("No such item", 404)
        knowledge.poke()
        return JSONResponse(kb.get(int(request.path_params["item_id"])))

    async def kb_delete(request: Request) -> JSONResponse:
        if (err := need_kb()):
            return err
        ids = (await body(request, 200_000)).get("ids")
        if not isinstance(ids, list) or not all(isinstance(i, int) for i in ids) or len(ids) > 20_000:
            return bad("ids must be a list of numbers")
        return JSONResponse({"deleted": kb.delete(ids)})

    async def kb_ask(request: Request) -> JSONResponse:
        """The test box: exactly which items Bananas would hand Claude for this question."""
        if (err := need_kb()):
            return err
        q = request.query_params.get("q", "")[:500]
        rows = await knowledge.relevant(q) if q.strip() else []
        return JSONResponse({"items": [{k: r.get(k) for k in ("id", "kind", "text", "area", "origin", "meeting_id",
                                                              "source_id", "who", "at", "meeting_title",
                                                              "source_title", "score")} for r in rows],
                             "vector": knowledge.ollama.get("ok") is True})

    def kb_sources(request: Request) -> JSONResponse:
        if (err := need_kb()):
            return err
        return JSONResponse(kb.sources())

    async def kb_add_source(request: Request) -> JSONResponse:
        if (err := need_kb()):
            return err
        b = await body(request, 22_000_000)
        kind = b.get("kind")
        try:
            if kind == "file":
                import base64

                data = base64.b64decode(str(b.get("data_b64") or ""), validate=True)
                if not data:
                    return bad("The file is empty")
                sid = knowledge.add_file(Path(str(b.get("filename") or "document")).name[:200], data)
            elif kind == "link":
                url = str(b.get("url") or "").strip()
                if not re.match(r"^https?://", url, re.I) or len(url) > 2000:
                    return bad("Paste a link that starts with http:// or https://")
                sid = knowledge.add_link(url)
            elif kind == "text":
                text = str(b.get("text") or "")
                if len(text.strip()) < 20 or len(text) > 2_000_000:
                    return bad("Paste at least a sentence or two")
                sid = knowledge.add_text(str(b.get("title") or "")[:200], text)
            else:
                return bad("kind must be file, link or text")
        except ValueError:
            return bad("That file couldn't be read")
        return JSONResponse({"id": sid})

    async def kb_accept(request: Request) -> JSONResponse:
        if (err := need_kb()):
            return err
        sid = int(request.path_params["source_id"])
        facts = (await body(request, 500_000)).get("facts")
        if not isinstance(facts, list):
            return bad("facts must be a list")
        clean = [{"fact": str(f.get("fact") or "")[:1000], "area": str(f.get("area") or "")}
                 for f in facts if isinstance(f, dict)]
        try:
            n = kb.accept_source(sid, clean)
        except ValueError as exc:
            return bad(str(exc), 404)
        knowledge.poke()
        return JSONResponse({"added": n})

    async def kb_more(request: Request) -> JSONResponse:
        if (err := need_kb()):
            return err
        sid = int(request.path_params["source_id"])
        if not kb.source(sid):
            return bad("No such document", 404)
        await knowledge.extract_more(sid)
        return JSONResponse({"ok": True})

    async def kb_delete_source(request: Request) -> JSONResponse:
        if (err := need_kb()):
            return err
        return JSONResponse({"deleted": kb.delete_source(int(request.path_params["source_id"]))})

    def kb_forget_list(request: Request) -> JSONResponse:
        if (err := need_kb()):
            return err
        term = request.query_params.get("term", "")[:200]
        if term.strip():
            return JSONResponse({"matches": kb.matching(term)})
        return JSONResponse(kb.forget_terms())

    async def kb_forget_add(request: Request) -> JSONResponse:
        if (err := need_kb()):
            return err
        term = str((await body(request)).get("term") or "").strip()
        if not term or len(term) > 200:
            return bad("Type a word or phrase (up to 200 characters)")
        return JSONResponse(kb.add_forget(term))

    async def kb_forget_remove(request: Request) -> JSONResponse:
        if (err := need_kb()):
            return err
        ok = kb.remove_forget(int(request.path_params["term_id"]))
        return JSONResponse({"ok": ok}) if ok else bad("No such term", 404)

    # ------------------------------------------------------------------ tasks
    def tasks_obj():
        return getattr(bot, "tasks", None) if bot else None

    def need_tasks() -> JSONResponse | None:
        return None if tasks_obj() else bad("Start Bananas (start.bat) to run tasks", 409)

    def task_out(t: dict) -> dict:
        out = {k: t.get(k) for k in ("id", "meeting_id", "action_item_id", "task", "asked_by", "status", "note",
                                     "created_at", "started_at", "finished_at", "summary", "report", "sources",
                                     "source_id", "input_tokens", "output_tokens", "utilization", "meeting_title",
                                     "meeting_at")}
        out["review"] = None
        if t.get("source_id") and kb:
            src = kb.source(int(t["source_id"]))
            if src:
                out["review"] = {"status": src["status"], "proposed": src["proposed"],
                                 "kept": kb.items(source_id=int(t["source_id"]), limit=50)["total"]}
        return out

    def tasks_list(request: Request) -> JSONResponse:
        t = tasks_obj()
        settings = getattr(bot, "s", None)
        return JSONResponse({
            "tasks": [task_out(r) for r in task_rows(store)],
            "running": bool(t and t.active),
            "waiting": (t.wait_reason() or [None])[0] if t else "Bananas isn't running, so tasks won't start.",
            "limits": {"per_meeting": settings.task_max_per_meeting, "turns": settings.task_max_turns,
                       "minutes": settings.task_max_minutes, "usage": settings.task_max_usage,
                       "auto_run": settings.tasks_auto_run, "enabled": settings.tasks_enabled} if settings else None,
        })

    def task_get(request: Request) -> JSONResponse:
        t = task_row(store, int(request.path_params["task_id"]))
        return JSONResponse(task_out(t)) if t else bad("No such task", 404)

    async def task_add(request: Request) -> JSONResponse:
        if (err := need_tasks()):
            return err
        text = str((await body(request)).get("task") or "").strip()
        if len(text) < 8 or len(text) > 2000:
            return bad("Describe the task in a sentence (up to 2,000 characters)")
        tid = tasks_obj().add(text, asked_by="you (dashboard)")
        tasks_obj().run_now(tid)
        return JSONResponse(task_out(task_row(store, tid)))

    async def task_assign(request: Request) -> JSONResponse:
        if (err := need_tasks()):
            return err
        try:
            tid = tasks_obj().assign(int(request.path_params["item_id"]))
        except ValueError as exc:
            return bad(str(exc), 409)
        return JSONResponse(task_out(task_row(store, tid)))

    async def task_action(request: Request) -> JSONResponse:
        if (err := need_tasks()):
            return err
        tid, action = int(request.path_params["task_id"]), request.path_params["action"]
        t = tasks_obj()
        ok = {"run": t.run_now, "cancel": t.cancel, "delete": t.delete}[action](tid) \
            if action in ("run", "cancel", "delete") else None
        if ok is None:
            return bad("Unknown action", 404)
        if not ok:
            return bad("That can't be done to this task now", 409)
        row = task_row(store, tid)
        return JSONResponse(task_out(row) if row else {"deleted": True})

    def index(request: Request) -> Response:
        return Response((STATIC_DIR / "index.html").read_bytes(), media_type="text/html; charset=utf-8",
                        headers={"cache-control": "no-cache"})

    routes = [
        Route("/", index),
        Route("/api/status", status),
        Route("/api/meetings", meetings),
        Route("/api/meetings/{meeting_id:int}", meeting),
        Route("/api/meetings/{meeting_id:int}/transcript", transcript),
        Route("/api/meetings/{meeting_id:int}/export.md", export),
        Route("/api/meetings/{meeting_id:int}/minutes", retry_minutes, methods=["POST"]),
        Route("/api/search", search),
        Route("/api/actions", actions),
        Route("/api/mindmap", mindmap),
        Route("/api/actions/{item_id:int}", set_action, methods=["POST"]),
        Route("/api/controls", controls, methods=["POST"]),
        Route("/api/live/end", end_live, methods=["POST"]),
        Route("/api/kb", kb_list),
        Route("/api/kb", kb_add, methods=["POST"]),
        Route("/api/kb/status", kb_status),
        Route("/api/kb/ask", kb_ask),
        Route("/api/kb/delete", kb_delete, methods=["POST"]),
        Route("/api/kb/sources", kb_sources),
        Route("/api/kb/sources", kb_add_source, methods=["POST"]),
        Route("/api/kb/sources/{source_id:int}/accept", kb_accept, methods=["POST"]),
        Route("/api/kb/sources/{source_id:int}/more", kb_more, methods=["POST"]),
        Route("/api/kb/sources/{source_id:int}/delete", kb_delete_source, methods=["POST"]),
        Route("/api/kb/forget", kb_forget_list),
        Route("/api/kb/forget", kb_forget_add, methods=["POST"]),
        Route("/api/kb/forget/{term_id:int}/delete", kb_forget_remove, methods=["POST"]),
        Route("/api/kb/{item_id:int}", kb_edit, methods=["POST"]),
        Route("/api/tasks", tasks_list),
        Route("/api/tasks", task_add, methods=["POST"]),
        Route("/api/tasks/{task_id:int}", task_get),
        Route("/api/tasks/{task_id:int}/{action:str}", task_action, methods=["POST"]),
        Route("/api/actions/{item_id:int}/assign", task_assign, methods=["POST"]),
        Mount("/static", StaticFiles(directory=STATIC_DIR), name="static"),
    ]
    return LocalOnly(Starlette(routes=routes), port)

