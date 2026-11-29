"""Bananas: wires Discord, transcription, redaction, Claude Code, voice and storage together."""

from __future__ import annotations

import asyncio
import base64
import logging
import time
from datetime import datetime, timedelta
from typing import Protocol

from .brain import ClaudeError, ClaudeSession, RateLimited, find_claude, write_mcp_config
from .config import Settings
from .knowledge import Knowledge
from .longcall import (RECENT_MINUTES, RESEND_WORDS, format_turns, keyword_matches, segments, summary_prompt,
                       tidy, vector_matches, words)
from .meeting import Meeting, parse_wake
from .redact import PLACEHOLDER_RE, Redactor
from .store import Store, now
from .tasks import Tasks, deferred_task
from .tts import SentenceSplitter

log = logging.getLogger(__name__)

ARM_WINDOW_S = 8.0


NOTICE_TEXT = ("Bananas is transcribing this call to write meeting notes. Audio is never recorded; only the text "
               "is kept, on this team's own PC. Personal details are removed before anything is sent to Claude. "
               "If you don't want to be transcribed, say so and use `/bananas leave`.")
NOTICE_SPOKEN = "Hi, Bananas here. I'm transcribing this call for the meeting notes. Audio is not recorded."


class Output(Protocol):
    """What the app needs from Discord. The real one is the Node bridge; tests use a fake."""

    async def reply(self, req: str, text: str) -> None: ...
    async def post(self, channel_id: str | None, text: str) -> None: ...
    async def play_start(self, answer_id: str) -> None: ...
    async def play_chunk(self, answer_id: str, pcm: bytes) -> None: ...
    async def play_end(self, answer_id: str) -> None: ...
    async def stop_audio(self) -> None: ...
    async def leave(self) -> None: ...


def _fmt_reset(ts: float | None) -> str:
    if not ts:
        return "in a few hours"
    return "at " + datetime.fromtimestamp(ts).astimezone().strftime("%H:%M")


class BananasApp:
    def __init__(self, settings: Settings, output: Output, *, transcriber=None, speaker=None) -> None:
        self.s = settings
        self.out = output
        self.store = Store(settings.data_dir)
        self.transcriber = transcriber
        self.speaker = speaker
        self.meeting: Meeting | None = None
        self.claude_cmd = find_claude(settings.claude_command)
        self.mcp_config = write_mcp_config(settings.data_dir / "mcp-config.json", settings.mcp_port)
        self._stt_queue: asyncio.Queue[dict] = asyncio.Queue()
        self._answer_lock = asyncio.Lock()
        self._stop_requested = False
        self._minutes_lock = asyncio.Lock()
        self._retry_tasks: dict[int, asyncio.Task] = {}
        self.loop: asyncio.AbstractEventLoop | None = None
        self.mcp = None
        self.knowledge = Knowledge(settings, self.store, self._new_redactor, claude_cmd=self.claude_cmd)
        self.tasks = Tasks(self)

    async def shutdown(self) -> None:
        if self.meeting:
            await self.end_meeting(reason="Bananas was shut down")
        for task in list(self._retry_tasks.values()):
            if not task.done():
                try:
                    await asyncio.wait_for(task, timeout=600)
                except (asyncio.TimeoutError, asyncio.CancelledError):
                    pass
        await self.tasks.stop()
        if self.mcp:
            await self.mcp.stop()
        await self.knowledge.stop()

    # ================================================================ lifecycle
    async def start_background(self) -> None:
        self.loop = asyncio.get_running_loop()
        asyncio.create_task(self._stt_worker())
        from .mcp_tools import McpRunner, build_server

        server = build_server(self.store, lambda: self.meeting, self._on_minutes_threadsafe, self.knowledge,
                              task_redactor=lambda: self.tasks.active.redactor if self.tasks.active else None,
                              on_task_report=self.tasks.on_report)
        self.mcp = McpRunner(server, self.s.mcp_port)
        self.mcp.start()
        # Meetings from before the knowledge base existed are added once; vectors follow in the background.
        try:
            added = await asyncio.to_thread(self.knowledge.kb.ingest_pending_meetings)
            if added:
                log.info("Added %d items from past meetings to the knowledge base", added)
        except Exception:
            log.exception("Adding past meetings to the knowledge base failed")
        self.knowledge.start()
        # Meetings whose minutes were waiting (e.g. on a usage limit) get another go.
        for row in self.store.pending_minutes():
            self._schedule_minutes(int(row["id"]), delay=30)
        if self.s.tasks_enabled:
            self.tasks.start()

    def _new_redactor(self) -> Redactor:
        return Redactor(self.s.spacy_model, keep_terms=self._keep_terms(), always_redact=self.s.always_redact)

    def _live_session(self) -> ClaudeSession:
        return ClaudeSession(command=self.claude_cmd, cwd=self.s.brain_dir, mcp_config=self.mcp_config,
                             model=self.s.live_model, effort=self.s.live_effort, purpose="live")

    def _view_session(self) -> ClaudeSession:
        return ClaudeSession(command=self.claude_cmd, cwd=self.s.brain_dir, mcp_config=self.mcp_config,
                             model=self.s.view_model, effort=self.s.view_effort, purpose="view")

    # ================================================================ bridge events
    async def handle(self, ev: dict) -> None:
        t = ev.get("type")
        if t == "ready":
            log.info("Discord bot online as %s in: %s", ev["user"]["name"], ", ".join(ev.get("guilds", [])))
            print(f"\nBananas is online as {ev['user']['name']}. In Discord, join a voice channel and type"
                  " /bananas join\n", flush=True)
        elif t == "fatal":
            log.error(ev.get("error"))
            print(f"\n{ev.get('error')}\n", flush=True)
        elif t == "joined":
            await self.start_meeting(ev)
        elif t == "members":
            self._update_members(ev.get("members", []))
        elif t == "utterance":
            if self.meeting and not self.meeting.ended:
                await self._stt_queue.put(ev)
        elif t == "command":
            await self._command(ev)
        elif t == "channel_empty":
            if self.meeting:
                await self.end_meeting(reason="everyone left")
        elif t == "left":
            if self.meeting and ev.get("reason") != "requested":
                await self.end_meeting(reason="disconnected", leave_voice=False)
        elif t == "bridge_exited":
            log.error("Discord bridge stopped (code %s)", ev.get("code"))

    # ================================================================ meetings
    async def start_meeting(self, ev: dict) -> None:
        if self.meeting:
            await self.end_meeting(reason="moved to another channel", leave_voice=False)
        meeting_id = self.store.start_meeting(ev.get("guild_name", ""), ev["voice_channel"]["name"],
                                              ev.get("text_channel_id"))
        m = Meeting(id=meeting_id, guild_name=ev.get("guild_name", ""),
                    voice_channel=ev["voice_channel"]["name"], text_channel_id=ev.get("text_channel_id"),
                    redactor=self._new_redactor())
        self.meeting = m
        self._update_members(ev.get("members", []))
        m.session = self._live_session()
        try:
            await m.session.start()   # warm up now so the first question doesn't wait for start-up
        except ClaudeError as exc:
            await self.out.post(m.text_channel_id, f"Warning: {exc}")
        names = ", ".join(m.participants.values()) or "nobody yet"
        await self.out.reply(ev["req"], f"Bananas joined **{m.voice_channel}** and is transcribing (in the call: {names}).\n"
                                        "Ask out loud: \"Bananas, what do you think about ...\", or use `/bananas ask`.\n"
                                        "Audio is never saved. Only redacted text is shared with Claude Code.")
        if m.text_channel_id:
            await self.out.post(m.text_channel_id, NOTICE_TEXT)
        m.notice_given = True
        asyncio.create_task(self.announce(NOTICE_SPOKEN))
        m.background.append(asyncio.create_task(self._long_call_worker(m)))

    async def announce(self, text: str) -> None:
        """Say a fixed line in the voice channel (used for the transcription notice)."""
        if not self.speaker:
            return
        try:
            pcm = await asyncio.to_thread(self.speaker.to_discord, text)
        except Exception:  # never let the notice break the meeting
            log.exception("Could not speak the notice")
            return
        notice_id = f"n{int(time.time() * 1000)}"
        await self.out.play_start(notice_id)
        await self.out.play_chunk(notice_id, pcm)
        await self.out.play_end(notice_id)

    def _keep_terms(self) -> list[str]:
        """Terms never redacted: config.toml's keep_terms plus brain/keep-terms.txt (one per line), so a
        company's own names (business, products) travel with its private brain folder."""
        terms = list(self.s.keep_terms)
        f = self.s.brain_dir / "keep-terms.txt"
        if f.exists():
            terms += [t.strip() for t in f.read_text(encoding="utf-8").splitlines()
                      if t.strip() and not t.startswith("#")]
        return terms

    def _update_members(self, members: list[dict]) -> None:
        m = self.meeting
        if not m:
            return
        joined_late = []
        for mem in members:
            if mem["id"] not in m.participants:
                if m.notice_given:
                    joined_late.append(mem["name"])
                m.participants[mem["id"]] = mem["name"]
                m.redactor.keep(mem["name"])
                self.store.add_participant(m.id, mem["id"], mem["name"])
        if self.transcriber:
            self.transcriber.set_hotwords(["Bananas", *self._keep_terms(), *m.participants.values()])
        if joined_late and m.text_channel_id and self.loop:
            # People who join mid-call didn't hear the notice, so tell them too.
            self.loop.create_task(self.out.post(
                m.text_channel_id, f"{', '.join(joined_late)}: heads up, " + NOTICE_TEXT[0].lower() + NOTICE_TEXT[1:]))

    async def end_meeting(self, reason: str = "", leave_voice: bool = True) -> None:
        m = self.meeting
        if not m or m.ended:
            return
        m.ended = True
        self.meeting = None
        if leave_voice:
            await self.out.leave()
        # Let lines still being transcribed land first.
        await self._stt_queue.join()
        self.store.end_meeting(m.id)
        self.store.save_mapping(m.id, m.redactor.mapping())
        for task in m.background:
            task.cancel()
        for session in (m.session, m.view_session):
            if session:
                await session.close()
        self.tasks.kick()   # tasks wait while a call is running
        lines = self.store.utterances(m.id)
        if not lines:
            await self.out.post(m.text_channel_id, "Bananas left. Nothing was said, so there are no minutes.")
            return
        self.store.set_minutes_status(m.id, "pending")
        await self.out.post(m.text_channel_id, f"Bananas left ({reason}). Writing the minutes now...")
        self._schedule_minutes(m.id, delay=0)

    # ================================================================ speech to text
    async def _stt_worker(self) -> None:
        while True:
            ev = await self._stt_queue.get()
            try:
                await self._process_utterance(ev)
            except Exception:
                log.exception("Failed to process an utterance")
            finally:
                self._stt_queue.task_done()

    async def _process_utterance(self, ev: dict) -> None:
        m = self.meeting
        if not m or not self.transcriber:
            return
        from .transcribe import pcm16_to_float

        t0 = time.perf_counter()
        pcm = pcm16_to_float(base64.b64decode(ev["pcm_b64"]))
        text = await asyncio.to_thread(self.transcriber.transcribe, pcm)
        stt_ms = int((time.perf_counter() - t0) * 1000)
        if not text:
            return
        user = ev["user"]
        start = datetime.fromtimestamp(ev["start_ms"] / 1000).astimezone()
        end = datetime.fromtimestamp(ev["end_ms"] / 1000).astimezone()
        await self.add_line(user["id"], user["name"], text, start, end, stt_ms=stt_ms, spoken_at=ev["end_ms"] / 1000)

    async def add_line(self, user_id: str, speaker: str, text: str, start: datetime, end: datetime, *,
                       stt_ms: int = 0, spoken_at: float | None = None) -> None:
        """One transcribed sentence: redact, store, show, and check for the wake phrase."""
        m = self.meeting
        if not m:
            return
        if user_id not in m.participants:
            self._update_members([{"id": user_id, "name": speaker}])
        t0 = time.perf_counter()
        redacted = await asyncio.to_thread(m.redactor.redact, text)
        redact_ms = int((time.perf_counter() - t0) * 1000)
        self.store.add_utterance(m.id, user_id, speaker, start, end, text, redacted)
        if self.s.post_live_transcript and m.text_channel_id:
            await self.out.post(m.text_channel_id, f"`{start:%H:%M}` **{speaker}:** {text}")

        wake = parse_wake(text, self.s.wake_words)
        armed_at = m.armed.pop(user_id, None)
        if wake is None and armed_at and time.time() - armed_at < ARM_WINDOW_S:
            wake = parse_wake(f"Bananas, {text}", ["bananas"])
        if wake is None:
            return
        timings = {"stt_ms": stt_ms, "redact_ms": redact_ms}
        if wake.kind == "stop":
            await self.stop_talking()
        elif wake.kind == "armed":
            m.armed[user_id] = time.time()
        else:
            asyncio.create_task(self.answer(kind=wake.kind, question=wake.question, asked_by=speaker,
                                            via="voice", timings=timings, spoken_at=spoken_at))

    # ================================================================ answering
    async def stop_talking(self) -> None:
        self._stop_requested = True
        await self.out.stop_audio()

    async def _build_message(self, m: Meeting, kind: str, question: str, asked_by: str, *, view: bool) -> str:
        """What Claude gets for one question: the new lines of this call, plus the knowledge that matches.

        Bananas looks the knowledge up itself (about 50 ms), so Claude doesn't spend a turn searching.
        In a long call, if too much was said since the last question, the older part is replaced by the
        rolling summary and the few earlier lines that match the question."""
        attr = "view_last_sent" if view else "last_sent_utterance"
        rows = self.store.utterances(m.id, since_id=getattr(m, attr))
        if rows:
            setattr(m, attr, int(rows[-1]["id"]))
        when = now().strftime("%H:%M")
        if kind == "view":
            head = f"[SHARE YOUR VIEW] {asked_by} asked for your view at {when}."
            ask = "Give your honest co-founder take on the discussion so far."
            recent = self.store.utterances(m.id, minutes_back=5) or rows[-15:]
            query = " ".join(r["text_raw"] for r in recent[-15:])
        else:
            head = f"[LIVE QUESTION] from {asked_by} at {when}."
            ask = f"Question: {m.redactor.redact(question)}"
            query = question

        turns = tidy(rows)
        if words(turns) > RESEND_WORDS and (time.time() - m.started) / 60 >= self.s.long_meeting_minutes:
            cutoff = now() - timedelta(minutes=RECENT_MINUTES)
            last = [r for r in rows if datetime.fromisoformat(r["t_start"]) >= cutoff]
            older = [r for r in self.store.utterances(m.id) if r["id"] < (last[0]["id"] if last else 10**12)]
            matches = await self._matching_lines(m, query, older)
            lines = (f"This is a long call, so here is the rolling summary of the earlier part:\n"
                     f"{m.summary or '(the summary is still being written)'}\n\n"
                     + (f"Earlier lines that match:\n{self.store.format_lines(matches)}\n\n" if matches else "")
                     + f"Last {RECENT_MINUTES} minutes, word for word:\n"
                     + (format_turns(tidy(last)) or "(nothing)"))
        else:
            lines = "New lines since the last question:\n" + (format_turns(turns) or "(nothing new)")

        found = await self.knowledge.relevant(query, exclude_meeting=m.id)
        memory = ("From the knowledge base (past meetings, documents and facts; use these, don't invent):\n"
                  + await self.knowledge.for_agent(found, m.redactor)) if found else \
            "Nothing in the knowledge base matches this."
        msg = (f"{head}\n{lines}\n\n{memory}\n\n{ask}\n"
               "Answer out loud: 2 to 4 short plain sentences, no markdown.")
        return m.redactor.final_check(msg)

    async def _matching_lines(self, m: Meeting, query: str, older: list) -> list:
        if m.line_vecs:
            qvec = await self.knowledge.query_vector(query)
            if qvec is not None:
                return vector_matches(qvec, m.line_vecs, older)
        return keyword_matches(query, older)

    async def _long_call_worker(self, m: Meeting) -> None:
        """During the call: embed new lines (to find earlier ones later) and, once the call is long,
        keep a rolling summary of everything older than the last few minutes. Uses the live model."""
        start_summary = max(5, self.s.long_meeting_minutes - 15) * 60
        while not m.ended:
            await asyncio.sleep(60)
            try:
                rows = self.store.utterances(m.id, since_id=m.vec_upto)
                if rows:
                    vecs = await asyncio.to_thread(self.knowledge.embedder.embed, [r["text_raw"] for r in rows])
                    m.line_vecs.update({r["id"]: v for r, v in zip(rows, vecs)})
                    m.vec_upto = rows[-1]["id"]
            except Exception as exc:   # no Ollama: keyword matching is the fallback
                log.debug("Line embedding skipped: %s", exc)
            if time.time() - m.started < start_summary:
                continue
            cutoff = now() - timedelta(minutes=RECENT_MINUTES)
            new = [r for r in self.store.utterances(m.id, since_id=m.summary_upto)
                   if datetime.fromisoformat(r["t_start"]) < cutoff]
            if words(tidy(new)) < 400 and not (new and not m.summary):
                continue
            session = ClaudeSession(command=self.claude_cmd, cwd=self.s.brain_dir, mcp_config=None,
                                    model=self.s.live_model, effort="low", purpose="summary")
            try:
                res = await session.ask(m.redactor.final_check(summary_prompt(m.summary, format_turns(tidy(new)))))
                if res.text.strip():
                    m.summary = res.text.strip()
                    m.summary_upto = new[-1]["id"]
                self.store.add_usage(m.id, "summary", res.usage, res.utilization)
            except ClaudeError as exc:
                log.warning("Rolling summary skipped: %s", exc)
            finally:
                await session.close()

    async def answer(self, *, kind: str, question: str, asked_by: str, via: str, req: str | None = None,
                     timings: dict | None = None, spoken_at: float | None = None) -> str:
        m = self.meeting
        if not m or not m.session:
            if req:
                await self.out.reply(req, "I'm not in a meeting. Use `/bananas join` first.")
            return ""
        if kind == "question" and self.s.tasks_enabled and (later := deferred_task(question)):
            return await self.remember_for_later(m, later, asked_by=asked_by, via=via, req=req)
        timings = dict(timings or {})
        async with self._answer_lock:
            if not self.meeting or self.meeting.id != m.id:
                return ""
            self._stop_requested = False
            t_start = time.perf_counter()
            # The app picks the model by a fixed rule: views go to the deeper model, questions to the fast one.
            view = kind == "view" and not m.view_disabled and self.s.view_model != self.s.live_model
            if view and not m.view_session:
                m.view_session = self._view_session()
            message = await self._build_message(m, kind, question, asked_by, view=view)
            timings["context_ms"] = int((time.perf_counter() - t_start) * 1000)
            answer_id = f"a{int(time.time() * 1000)}"
            sentences: asyncio.Queue[str | None] = asyncio.Queue()
            speaker_task = asyncio.create_task(self._speak(answer_id, sentences, timings, t_start, spoken_at))
            text = ""
            try:
                try:
                    text = await self._stream(m.view_session if view else m.session, message, sentences,
                                              timings, t_start, m.id)
                except ClaudeError as exc:
                    if not view or isinstance(exc, RateLimited):
                        raise
                    # The deeper model isn't available on this plan (or failed): answer with the live one.
                    log.warning("View model failed (%s); using %s for views from now on", exc, self.s.live_model)
                    m.view_disabled = True
                    await m.view_session.close()
                    m.view_session = None
                    message = await self._build_message(m, kind, question, asked_by, view=False)
                    text = await self._stream(m.session, message, sentences, timings, t_start, m.id)
            except RateLimited as exc:
                text = (f"I've hit the Claude usage limit. It resets {_fmt_reset(exc.resets_at)}. "
                        "I'll keep taking notes and write the minutes after.")
                await sentences.put(text)
            except ClaudeError as exc:
                log.error("Claude Code failed: %s", exc)
                text = "Sorry, I couldn't reach Claude Code just now."
                await sentences.put(text)
                m.session = self._live_session()   # fresh process next time
                # The new process has no memory of this call, so send it the whole transcript again.
                m.last_sent_utterance = 0
                m.memory_sent = False
            finally:
                await sentences.put(None)
            await speaker_task
            timings["claude_total_ms"] = int((time.perf_counter() - t_start) * 1000)

        spoken = m.redactor.restore(text.strip())
        label = "Bananas' view" if kind == "view" else f"Bananas (to {asked_by})"
        shown = spoken if kind == "view" else f"> {question}\n{spoken}"
        if req:
            await self.out.reply(req, f"**{label}:**\n{shown}")
        elif m.text_channel_id:
            await self.out.post(m.text_channel_id, f"**{label}:** {spoken}")
        self.store.add_ask(m.id, asked_by, via, kind, question, spoken, timings)
        if text.strip() and not m.ended:
            # Bananas' own answer joins the transcript (redacted form = what Claude Code wrote),
            # so later questions and the minutes know what it said.
            t = now()
            self.store.add_utterance(m.id, "bananas", "Bananas", t, t, spoken,
                                     m.redactor.final_check(text.strip()))
        log.info("Answered %s from %s; timings %s", kind, asked_by, timings)
        return spoken

    async def remember_for_later(self, m: Meeting, task: str, *, asked_by: str, via: str,
                                 req: str | None = None) -> str:
        """'Bananas, after the call, research X': no live answer. The minutes record it as Bananas' action
        item, and Bananas works on it once the call is over."""
        reply = "Noted. I'll do that after the call and post what I find."
        self.store.add_ask(m.id, asked_by, via, "later", task, reply, {})
        t = now()
        self.store.add_utterance(m.id, "bananas", "Bananas", t, t, f"{reply} (Task for Bananas: {task})",
                                 m.redactor.final_check(f"{reply} (Task for Bananas: {m.redactor.redact(task)})"))
        if req:
            await self.out.reply(req, f"**Bananas (to {asked_by}):** {reply}\n> {task}")
        elif m.text_channel_id:
            await self.out.post(m.text_channel_id, f"**Bananas (to {asked_by}):** {reply} _(Task: {task})_")
        asyncio.create_task(self.announce(reply))
        return reply

    async def _stream(self, session: ClaudeSession, message: str, sentences: asyncio.Queue, timings: dict,
                      t_start: float, meeting_id: int) -> str:
        splitter = SentenceSplitter()
        text = ""
        first = True
        async for delta in session.stream(message):
            if first:
                timings["claude_first_token_ms"] = int((time.perf_counter() - t_start) * 1000)
                first = False
            text += delta
            for sentence in splitter.feed(delta):
                await sentences.put(sentence)
        for sentence in splitter.flush():
            await sentences.put(sentence)
        result = session.last_result
        self.store.add_usage(meeting_id, session.purpose, result.usage, result.utilization)
        return text

    async def _speak(self, answer_id: str, sentences: asyncio.Queue, timings: dict, t_start: float,
                     spoken_at: float | None) -> None:
        started = False
        m = self.meeting
        while True:
            sentence = await sentences.get()
            if sentence is None:
                break
            if self._stop_requested or not self.speaker or not m:
                continue
            text = m.redactor.restore(sentence)
            pcm = await asyncio.to_thread(self.speaker.to_discord, text)
            if not started:
                await self.out.play_start(answer_id)
                started = True
                timings["first_audio_ms"] = int((time.perf_counter() - t_start) * 1000)
                if spoken_at:
                    timings["since_question_ended_ms"] = int((time.time() - spoken_at) * 1000)
            if not self._stop_requested:
                await self.out.play_chunk(answer_id, pcm)
        if started:
            await self.out.play_end(answer_id)

    # ================================================================ slash commands
    async def _command(self, ev: dict) -> None:
        name, req, user = ev["name"], ev["req"], ev["user"]
        if name == "ask":
            q = ev["args"].get("question", "").strip()
            if not q:
                await self.out.reply(req, "Ask a question, e.g. `/bananas ask should we offer retainers?`")
                return
            asyncio.create_task(self.answer(kind="question", question=q, asked_by=user["name"], via="slash", req=req))
        elif name == "view":
            asyncio.create_task(self.answer(kind="view", question="", asked_by=user["name"], via="slash", req=req))
        elif name == "stop":
            await self.stop_talking()
            await self.out.reply(req, "Stopped.")
        elif name == "leave":
            await self.out.reply(req, "Leaving the call. Minutes coming up in this channel.")
            await self.end_meeting(reason=f"{user['name']} ended it")
        elif name == "actions":
            await self.out.reply(req, self._actions_text())
        elif name == "tasks":
            await self.out.reply(req, self.tasks.summary_text())
        elif name == "minutes":
            pending = self.store.pending_minutes()
            if not pending:
                await self.out.reply(req, "No meetings are waiting for minutes.")
                return
            await self.out.reply(req, f"Writing minutes for {len(pending)} meeting(s)...")
            for row in pending:
                self._schedule_minutes(int(row["id"]), delay=0)

    def _actions_text(self) -> str:
        rows = self.store.action_items("open")
        if not rows:
            return "No open action items."
        out = ["**Open action items**"]
        for r in rows[:30]:
            mapping = self.store.mapping(int(r["meeting_id"]))
            task = PLACEHOLDER_RE.sub(lambda x: mapping.get(x.group(0), x.group(0)), r["task"])
            day = datetime.fromisoformat(r["started_at"]).strftime("%d %b")
            out.append(f"- **{r['owner'] or 'no owner'}**: {task} (due {r['due'] or 'no date'}; {day})")
        return "\n".join(out)

    # ================================================================ minutes
    def _minutes_parts(self, meeting_id: int) -> tuple[str, list[str]]:
        """The redacted, tidied transcript: one part for a normal call, 20-minute parts for a long one."""
        row = self.store.meeting(meeting_id)
        started = datetime.fromisoformat(row["started_at"])
        names = ", ".join(self.store.participants(meeting_id))
        head = (f"Meeting {meeting_id}, {started:%d %b %Y %H:%M}, channel {row['channel']}. In the call: {names}.\n"
                "(Redacted: placeholders like <PERSON_1> replace personal details. Filler words were removed.)")
        turns = tidy(self.store.utterances(meeting_id))
        minutes_long = (turns[-1]["at"] - turns[0]["at"]).total_seconds() / 60 if turns else 0
        if minutes_long < self.s.long_meeting_minutes:
            return head, [format_turns(turns)]
        return head, [format_turns(part) for part in segments(turns)]

    def _schedule_minutes(self, meeting_id: int, delay: float) -> None:
        old = self._retry_tasks.get(meeting_id)
        if old and not old.done():
            old.cancel()

        async def run() -> None:
            if delay:
                await asyncio.sleep(delay)
            await self.generate_minutes(meeting_id)

        self._retry_tasks[meeting_id] = asyncio.create_task(run())

    async def generate_minutes(self, meeting_id: int) -> bool:
        async with self._minutes_lock:
            row = self.store.meeting(meeting_id)
            if not row or row["minutes_status"] == "done":
                return True
            head, parts = self._minutes_parts(meeting_id)
            channel = row["text_channel_id"]
            rules = (
                "Follow the approach of the meeting-insights skill, but do not run sub-agents and do not edit files: "
                "instead call the `save_minutes` tool from the bananas MCP server exactly once, with meeting_id="
                f"{meeting_id}. Use the team's Discord names as owners. Quote the team's own words for decisions. "
                "Keep placeholders like <PERSON_1> exactly as written. Tags must come from: product, "
                "pricing, sales, marketing, clients, finance, hiring, admin-legal, other. In `facts`, list the new "
                "things worth remembering about the business, each one short sentence that makes sense on its own. "
                "When someone asked Bananas to do something after the call, or Bananas said it would check something "
                "after the call, add an action item with owner 'Bananas' and asked_by set to who asked. Write that task "
                "so it makes sense on its own: what to find out or produce, and what for. Bananas can research, "
                "compare, analyse and draft; work that needs a person (sending, calling, paying) keeps a person as "
                "owner. After the tool call, reply with one line: done.")
            models = [(self.s.minutes_model, self.s.minutes_effort)]
            if self.s.minutes_model != self.s.live_model:
                models.append((self.s.live_model, "medium"))   # e.g. no Opus on this plan
            try:
                for model, effort in models:
                    session = ClaudeSession(command=self.claude_cmd, cwd=self.s.brain_dir,
                                            mcp_config=self.mcp_config, model=model, effort=effort, purpose="minutes")
                    try:
                        if await self._write_minutes(session, meeting_id, head, parts, rules):
                            return True
                        break
                    except RateLimited:
                        raise
                    except ClaudeError as exc:
                        if (model, effort) == models[-1]:
                            raise
                        log.warning("Minutes with %s failed (%s); trying %s", model, exc, self.s.live_model)
                    finally:
                        await session.close()
                self.store.set_minutes_status(meeting_id, "failed")
                await self.out.post(channel,
                                    "I couldn't write the minutes this time. Run `/bananas minutes` to try again.")
                return False
            except RateLimited as exc:
                self.store.set_minutes_status(meeting_id, "pending")
                wait = max(60.0, (exc.resets_at or time.time() + 3600) - time.time() + 60)
                await self.out.post(channel,
                                    f"Claude's usage limit is reached, so the minutes will be written automatically "
                                    f"once it resets {_fmt_reset(exc.resets_at)}. The transcript is saved.")
                self._schedule_minutes(meeting_id, delay=wait)
                return False
            except ClaudeError as exc:
                log.error("Minutes failed: %s", exc)
                self.store.set_minutes_status(meeting_id, "failed")
                await self.out.post(channel,
                                    f"I couldn't write the minutes ({exc}). Run `/bananas minutes` to try again.")
                return False

    async def _write_minutes(self, session: ClaudeSession, meeting_id: int, head: str, parts: list[str],
                             rules: str) -> bool:
        """A long call is read part by part (notes after each), then written up in one go, so nothing from
        the middle of a two-hour call gets lost."""
        async def ask(msg: str) -> None:
            result = await session.ask(msg)
            self.store.add_usage(meeting_id, "minutes", result.usage, result.utilization)

        if len(parts) == 1:
            await ask(f"[WRITE MINUTES] The meeting with id {meeting_id} has ended. Its redacted transcript is "
                      f"below.\n{rules}\n\n{head}\n\n{parts[0]}")
        else:
            for i, part in enumerate(parts, 1):
                await ask(f"[LONG MEETING, PART {i} OF {len(parts)}] {head if i == 1 else ''}\n"
                          "Read this part and reply with short notes only: decisions (with quotes), action items "
                          "(owner, due), open questions, and facts worth remembering. Don't call any tool yet.\n\n"
                          + part)
            await ask(f"[WRITE MINUTES] That was the whole meeting (id {meeting_id}). Merge your notes from all "
                      f"{len(parts)} parts, drop duplicates from the overlaps, and write the minutes.\n{rules}")
        for attempt in range(2):
            await asyncio.sleep(0.5)
            if self.store.meeting(meeting_id)["minutes_status"] == "done":
                return True
            if attempt == 0:
                await ask("You haven't called save_minutes yet. Call it now with the minutes.")
        return False

    def _on_minutes_threadsafe(self, meeting_id: int, minutes: dict) -> None:
        """Called by the save_minutes MCP tool (possibly from a worker thread)."""
        row = self.store.meeting(meeting_id)
        if not row:
            raise ValueError(f"No meeting with id {meeting_id}")
        mapping = self.store.mapping(meeting_id)
        minutes = self.knowledge.kb.filter_minutes(
            minutes, lambda t: PLACEHOLDER_RE.sub(lambda x: mapping.get(x.group(0), x.group(0)), t))
        text = self._minutes_markdown(meeting_id, minutes)
        self.store.save_minutes(meeting_id, minutes, text)
        try:
            self.knowledge.kb.ingest_meeting(meeting_id)   # into the knowledge base; vectors follow
        except Exception:
            log.exception("Adding the meeting to the knowledge base failed")
        assert self.loop
        self.loop.call_soon_threadsafe(self.knowledge.poke)
        asyncio.run_coroutine_threadsafe(self.out.post(row["text_channel_id"], text), self.loop)
        if self.s.tasks_enabled:
            self.loop.call_soon_threadsafe(self.tasks.from_minutes, meeting_id)

    def _minutes_markdown(self, meeting_id: int, mi: dict) -> str:
        """Minutes for people: real names put back. Stays on this PC and in your Discord."""
        row = self.store.meeting(meeting_id)
        started = datetime.fromisoformat(row["started_at"])
        mapping = self.store.mapping(meeting_id)

        def r(text: str) -> str:
            return PLACEHOLDER_RE.sub(lambda x: mapping.get(x.group(0), x.group(0)), text or "")

        lines = [f"# {r(mi['title']) or 'Meeting'} ({started:%d %b %Y %H:%M})",
                 f"Tags: {', '.join(mi['tags'])}", "", "## TL;DR", r(mi["tldr"]), "", "## Decisions"]
        lines += [f"- {r(d['decision'])}" + (f" ({d['who']})" if d.get("who") else "")
                  + (f": \"{r(d['quote'])}\"" if d.get("quote") else "") for d in mi["decisions"]] or ["- None"]
        lines += ["", "## Action items"]
        lines += [f"- **{a.get('owner') or 'no owner'}**: {r(a['task'])} (due {a.get('due') or 'no date'})"
                  for a in mi["action_items"]] or ["- None"]
        lines += ["", "## Open questions"] + ([f"- {r(q)}" for q in mi["open_questions"]] or ["- None"])
        lines += ["", "## Bananas' take"] + ([f"- {r(t)}" for t in mi["bananas_take"]] or ["- Nothing to flag"])
        facts = [f.get("fact", "") if isinstance(f, dict) else f
                 for f in (mi.get("facts") or mi.get("new_facts_for_brief") or [])]
        if facts:
            lines += ["", "## New facts Bananas will remember (edit or delete them in the dashboard)"]
            lines += [f"- {r(f)}" for f in facts]
        usage = self.store.latest_utilization(meeting_id)
        if usage is not None:
            lines += ["", f"_Claude plan usage in the current 5-hour window: {usage * 100:.0f}%_"]
        return "\n".join(lines)
