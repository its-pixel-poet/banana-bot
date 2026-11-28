"""Local storage: one SQLite database on this PC holds everything Bananas knows.

Transcripts (raw and redacted), answers, minutes, decisions, action items, open questions,
redaction maps and usage all live here. Nothing is written to the code folder or to Git.
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
from datetime import datetime
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS meetings (
    id INTEGER PRIMARY KEY,
    started_at TEXT NOT NULL,
    ended_at TEXT,
    guild TEXT,
    channel TEXT,
    text_channel_id TEXT,
    title TEXT,
    tags TEXT,
    minutes_status TEXT DEFAULT 'none',   -- none | pending | done | failed
    minutes_json TEXT,                    -- structured minutes, redacted
    minutes_md TEXT                       -- minutes with real names restored (local only)
);
CREATE TABLE IF NOT EXISTS participants (
    meeting_id INTEGER NOT NULL,
    user_id TEXT NOT NULL,
    name TEXT NOT NULL,
    PRIMARY KEY (meeting_id, user_id)
);
CREATE TABLE IF NOT EXISTS utterances (
    id INTEGER PRIMARY KEY,
    meeting_id INTEGER NOT NULL,
    user_id TEXT,
    speaker TEXT NOT NULL,
    t_start TEXT NOT NULL,
    t_end TEXT,
    text_raw TEXT NOT NULL,
    text_redacted TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS redaction_map (
    meeting_id INTEGER NOT NULL,
    placeholder TEXT NOT NULL,
    original TEXT NOT NULL,
    PRIMARY KEY (meeting_id, placeholder)
);
CREATE TABLE IF NOT EXISTS asks (
    id INTEGER PRIMARY KEY,
    meeting_id INTEGER,
    asked_at TEXT NOT NULL,
    asked_by TEXT,
    via TEXT,               -- voice | slash
    kind TEXT,              -- question | view
    question TEXT,
    answer TEXT,
    timings TEXT            -- JSON: ms per step
);
CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY,
    meeting_id INTEGER NOT NULL,
    decision TEXT NOT NULL,
    who TEXT,
    quote TEXT,
    decided_on TEXT
);
CREATE TABLE IF NOT EXISTS action_items (
    id INTEGER PRIMARY KEY,
    meeting_id INTEGER NOT NULL,
    owner TEXT,
    task TEXT NOT NULL,
    due TEXT,
    status TEXT DEFAULT 'open'
);
CREATE TABLE IF NOT EXISTS open_questions (
    id INTEGER PRIMARY KEY,
    meeting_id INTEGER NOT NULL,
    question TEXT NOT NULL,
    status TEXT DEFAULT 'open'
);
CREATE TABLE IF NOT EXISTS brief_facts (
    id INTEGER PRIMARY KEY,
    meeting_id INTEGER NOT NULL,
    fact TEXT NOT NULL,
    status TEXT DEFAULT 'new'   -- new | added | rejected
);
CREATE TABLE IF NOT EXISTS usage (
    id INTEGER PRIMARY KEY,
    meeting_id INTEGER,
    at TEXT NOT NULL,
    purpose TEXT,
    input_tokens INTEGER,
    output_tokens INTEGER,
    cache_read_tokens INTEGER,
    five_hour_utilization REAL
);
CREATE VIRTUAL TABLE IF NOT EXISTS search_index USING fts5(
    meeting_id UNINDEXED, kind UNINDEXED, speaker, text, at UNINDEXED
);
"""


def slugify(text: str, limit: int = 40) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "-", text.lower()).strip("-")
    return (s[:limit].rstrip("-")) or "meeting"


def now() -> datetime:
    return datetime.now().astimezone()


class Store:
    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        data_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self.db = sqlite3.connect(data_dir / "bananas.db", check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)
        self.db.commit()

    # ------------------------------------------------------------ helpers
    def _exec(self, sql: str, args: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            cur = self.db.execute(sql, args)
            self.db.commit()
            return cur

    def _query(self, sql: str, args: tuple = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self.db.execute(sql, args).fetchall()

    # ------------------------------------------------------------ meetings
    def start_meeting(self, guild: str, channel: str, text_channel_id: str | None) -> int:
        cur = self._exec(
            "INSERT INTO meetings (started_at, guild, channel, text_channel_id) VALUES (?, ?, ?, ?)",
            (now().isoformat(), guild, channel, text_channel_id),
        )
        return int(cur.lastrowid)

    def end_meeting(self, meeting_id: int) -> None:
        self._exec("UPDATE meetings SET ended_at = ? WHERE id = ?", (now().isoformat(), meeting_id))

    def meeting(self, meeting_id: int) -> sqlite3.Row | None:
        rows = self._query("SELECT * FROM meetings WHERE id = ?", (meeting_id,))
        return rows[0] if rows else None

    def set_minutes_status(self, meeting_id: int, status: str) -> None:
        self._exec("UPDATE meetings SET minutes_status = ? WHERE id = ?", (status, meeting_id))

    def pending_minutes(self) -> list[sqlite3.Row]:
        return self._query("SELECT * FROM meetings WHERE minutes_status IN ('pending', 'failed') ORDER BY id")

    def add_participant(self, meeting_id: int, user_id: str, name: str) -> None:
        self._exec("INSERT OR REPLACE INTO participants (meeting_id, user_id, name) VALUES (?, ?, ?)",
                   (meeting_id, user_id, name))

    def participants(self, meeting_id: int) -> list[str]:
        return [r["name"] for r in self._query("SELECT name FROM participants WHERE meeting_id = ?", (meeting_id,))]

    # ------------------------------------------------------------ redaction map (local only)
    def save_mapping(self, meeting_id: int, mapping: dict[str, str]) -> None:
        with self._lock:
            self.db.executemany(
                "INSERT OR REPLACE INTO redaction_map (meeting_id, placeholder, original) VALUES (?, ?, ?)",
                [(meeting_id, k, v) for k, v in mapping.items()])
            self.db.commit()

    def mapping(self, meeting_id: int) -> dict[str, str]:
        return {r["placeholder"]: r["original"] for r in
                self._query("SELECT placeholder, original FROM redaction_map WHERE meeting_id = ?", (meeting_id,))}

    # ------------------------------------------------------------ utterances
    def add_utterance(self, meeting_id: int, user_id: str, speaker: str, t_start: datetime, t_end: datetime,
                      raw: str, redacted: str) -> int:
        cur = self._exec(
            "INSERT INTO utterances (meeting_id, user_id, speaker, t_start, t_end, text_raw, text_redacted)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (meeting_id, user_id, speaker, t_start.isoformat(), t_end.isoformat(), raw, redacted),
        )
        self._exec("INSERT INTO search_index (meeting_id, kind, speaker, text, at) VALUES (?, 'line', ?, ?, ?)",
                   (meeting_id, speaker, redacted, t_start.isoformat()))
        return int(cur.lastrowid)

    def utterances(self, meeting_id: int, since_id: int = 0, minutes_back: int | None = None
                   ) -> list[sqlite3.Row]:
        sql = "SELECT * FROM utterances WHERE meeting_id = ? AND id > ?"
        args: list = [meeting_id, since_id]
        if minutes_back:
            sql += " AND CAST(strftime('%s', t_start) AS INTEGER) >= ?"
            args.append(int(now().timestamp() - minutes_back * 60))
        return self._query(sql + " ORDER BY id", tuple(args))

    @staticmethod
    def format_lines(rows: list[sqlite3.Row], redacted: bool = True) -> str:
        out = []
        for r in rows:
            t = datetime.fromisoformat(r["t_start"])
            out.append(f"[{t:%H:%M}] {r['speaker']}: {r['text_redacted'] if redacted else r['text_raw']}")
        return "\n".join(out)

    # ------------------------------------------------------------ asks and usage
    def add_ask(self, meeting_id: int | None, asked_by: str, via: str, kind: str, question: str,
                answer: str, timings: dict) -> None:
        self._exec(
            "INSERT INTO asks (meeting_id, asked_at, asked_by, via, kind, question, answer, timings)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (meeting_id, now().isoformat(), asked_by, via, kind, question, answer, json.dumps(timings)),
        )

    def add_usage(self, meeting_id: int | None, purpose: str, usage: dict, utilization: float | None) -> None:
        self._exec(
            "INSERT INTO usage (meeting_id, at, purpose, input_tokens, output_tokens, cache_read_tokens,"
            " five_hour_utilization) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (meeting_id, now().isoformat(), purpose,
             usage.get("input_tokens", 0) + usage.get("cache_creation_input_tokens", 0),
             usage.get("output_tokens", 0), usage.get("cache_read_input_tokens", 0), utilization),
        )

    def latest_utilization(self, meeting_id: int) -> float | None:
        rows = self._query("SELECT five_hour_utilization FROM usage WHERE meeting_id = ? AND "
                           "five_hour_utilization IS NOT NULL ORDER BY id DESC LIMIT 1", (meeting_id,))
        return rows[0][0] if rows else None

    # ------------------------------------------------------------ minutes
    def save_minutes(self, meeting_id: int, m: dict, minutes_md: str) -> None:
        day = datetime.fromisoformat(self.meeting(meeting_id)["started_at"]).date().isoformat()
        self._exec("UPDATE meetings SET title = ?, tags = ?, minutes_status = 'done', minutes_json = ?,"
                   " minutes_md = ? WHERE id = ?",
                   (m.get("title", ""), ",".join(m.get("tags", [])), json.dumps(m, ensure_ascii=False),
                    minutes_md, meeting_id))
        for table in ("decisions", "action_items", "open_questions", "brief_facts"):
            self._exec(f"DELETE FROM {table} WHERE meeting_id = ?", (meeting_id,))
        self._exec("DELETE FROM search_index WHERE meeting_id = ? AND kind = 'minutes'", (meeting_id,))
        for d in m.get("decisions", []):
            self._exec("INSERT INTO decisions (meeting_id, decision, who, quote, decided_on) VALUES (?, ?, ?, ?, ?)",
                       (meeting_id, d.get("decision", ""), d.get("who", ""), d.get("quote", ""), day))
        for a in m.get("action_items", []):
            self._exec("INSERT INTO action_items (meeting_id, owner, task, due) VALUES (?, ?, ?, ?)",
                       (meeting_id, a.get("owner", ""), a.get("task", ""), a.get("due", "")))
        for q in m.get("open_questions", []):
            self._exec("INSERT INTO open_questions (meeting_id, question) VALUES (?, ?)", (meeting_id, q))
        for f in m.get("new_facts_for_brief", []):
            self._exec("INSERT INTO brief_facts (meeting_id, fact) VALUES (?, ?)", (meeting_id, f))
        text = " ".join([m.get("title", ""), m.get("tldr", ""), *[d.get("decision", "") for d in m.get("decisions", [])],
                         *[a.get("task", "") for a in m.get("action_items", [])], *m.get("bananas_take", [])])
        self._exec("INSERT INTO search_index (meeting_id, kind, speaker, text, at) VALUES (?, 'minutes', '', ?, ?)",
                   (meeting_id, text, now().isoformat()))

    def action_items(self, status: str = "open") -> list[sqlite3.Row]:
        sql = "SELECT a.*, m.started_at, m.title FROM action_items a JOIN meetings m ON m.id = a.meeting_id"
        if status in ("open", "done"):
            return self._query(sql + " WHERE a.status = ? ORDER BY a.id DESC", (status,))
        return self._query(sql + " ORDER BY a.id DESC")

    def decisions(self, limit: int = 20) -> list[sqlite3.Row]:
        return self._query("SELECT d.*, m.title FROM decisions d JOIN meetings m ON m.id = d.meeting_id"
                           " ORDER BY d.id DESC LIMIT ?", (limit,))

    def open_questions(self, limit: int = 20) -> list[sqlite3.Row]:
        return self._query("SELECT q.*, m.started_at FROM open_questions q JOIN meetings m ON m.id = q.meeting_id"
                           " WHERE q.status = 'open' ORDER BY q.id DESC LIMIT ?", (limit,))

    def search(self, query: str, limit: int = 8, exclude_meeting: int | None = None) -> list[sqlite3.Row]:
        terms = [t for t in re.findall(r"\w+", query.lower()) if len(t) > 2]
        if not terms:
            return []
        fts = " OR ".join(f'"{t}"' for t in terms)
        sql = ("SELECT s.meeting_id, s.kind, s.speaker, s.text, s.at, m.title FROM search_index s"
               " JOIN meetings m ON m.id = s.meeting_id WHERE search_index MATCH ?")
        args: list = [fts]
        if exclude_meeting is not None:
            sql += " AND s.meeting_id != ?"
            args.append(exclude_meeting)
        sql += " ORDER BY rank LIMIT ?"
        args.append(limit)
        return self._query(sql, tuple(args))
