"""The knowledge base: everything Bananas remembers, as small editable items, in the local database.

Each item is one fact, decision, action item, open question, meeting summary or transcript excerpt.
Items keep their real words here on this PC; they are redacted only when they are sent to Claude.
Search is hybrid: SQLite full-text search (keywords) plus vectors from a local embedding model
(meaning), merged by rank. Vectors live in the same database (sqlite-vec), so deleting an item deletes
its vector in the same step, and nothing can retrieve it again.

Deletions stick: the item's fingerprint (a hash of its words) is remembered, so re-processing a
meeting or document never brings it back. Terms on the Forget list are kept out of anything new.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
from datetime import datetime
from typing import TYPE_CHECKING, Any, Callable, Iterable

from .areas import area_names, place
from .redact import PLACEHOLDER_RE

if TYPE_CHECKING:
    from .embed import Embedder
    from .store import Store

log = logging.getLogger(__name__)

KINDS = ("fact", "decision", "action", "question", "summary", "chunk")
REF_TABLES = {"decision": ("decisions", "decision"), "action": ("action_items", "task"),
              "question": ("open_questions", "question")}

SCHEMA = """
CREATE TABLE IF NOT EXISTS kb_items (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,               -- fact | decision | action | question | summary | chunk
    text TEXT NOT NULL,               -- real words, local only; redacted before Claude sees them
    area TEXT NOT NULL DEFAULT '',    -- mind-map area key, '' = not placed
    origin TEXT NOT NULL,             -- meeting | document | task | you
    meeting_id INTEGER,
    source_id INTEGER,
    ref_table TEXT,                   -- the decisions / action_items / open_questions row it mirrors
    ref_id INTEGER,
    who TEXT NOT NULL DEFAULT '',
    at TEXT,                          -- when it was said or added
    hash TEXT NOT NULL,
    embedded INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS kb_items_meeting ON kb_items(meeting_id);
CREATE INDEX IF NOT EXISTS kb_items_source ON kb_items(source_id);
CREATE INDEX IF NOT EXISTS kb_items_hash ON kb_items(hash);
CREATE INDEX IF NOT EXISTS kb_items_embedded ON kb_items(embedded);
CREATE VIRTUAL TABLE IF NOT EXISTS kb_fts USING fts5(text, tokenize='unicode61 remove_diacritics 2');
CREATE TABLE IF NOT EXISTS kb_sources (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,               -- file | link | text | task (facts from a Bananas task)
    title TEXT NOT NULL,
    url TEXT,
    filename TEXT,
    added_at TEXT NOT NULL,
    status TEXT NOT NULL,             -- reading | review | done | failed
    error TEXT,
    chars INTEGER DEFAULT 0,
    extracted_chars INTEGER DEFAULT 0,
    proposed TEXT,                    -- JSON list of facts waiting for review
    body TEXT                         -- the document's text (local only), so it can be re-read
);
CREATE TABLE IF NOT EXISTS kb_forget (
    id INTEGER PRIMARY KEY,
    term TEXT NOT NULL UNIQUE COLLATE NOCASE,
    added_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS kb_tombstones (
    hash TEXT PRIMARY KEY,
    deleted_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS kb_meta (
    key TEXT PRIMARY KEY,
    value TEXT
);
"""

FILLER = re.compile(r"\b(?:um+|uh+|erm+|hmm+|uh-huh|mm-hmm|you know|i mean|sort of|kind of)\b[,.]?\s*", re.I)
REPEAT = re.compile(r"\b(\w+(?:\s+\w+){0,2})(?:[\s,]+\1\b)+", re.I)
STOP = set("""a an and are as at be but by can could did do does for from had has have how i if in into is it its
me my no not of on or our so than that the their them then there these they this to us was we were what when where
which who why will with would you your about just like also any some all""".split())


def now_iso() -> str:
    return datetime.now().astimezone().isoformat()


def fingerprint(text: str) -> str:
    norm = re.sub(r"[^\w]+", " ", (text or "").lower()).strip()
    return hashlib.sha1(norm.encode("utf-8")).hexdigest()


def term_pattern(term: str) -> re.Pattern:
    return re.compile(r"(?<!\w)" + re.escape(term.strip()) + r"(?!\w)", re.I)


def clean_line(text: str) -> str:
    """Drops filler words and stutters from a transcribed line ('the the' -> 'the')."""
    text = FILLER.sub("", text or "")
    text = REPEAT.sub(r"\1", text)
    return re.sub(r"\s{2,}", " ", text).strip(" ,")


def chunk_lines(lines: list[dict], words_per_chunk: int = 220, min_words: int = 3) -> list[dict]:
    """Cleaned transcript turns -> excerpts of about `words_per_chunk` words, each with its speakers and
    start time. A speaker's consecutive lines become one turn; empty chatter ('ok', 'yeah') is dropped."""
    turns: list[dict] = []
    for ln in lines:
        text = clean_line(ln["text"])
        if not text:
            continue
        if turns and turns[-1]["speaker"] == ln["speaker"]:
            turns[-1]["text"] += " " + text
            continue
        turns.append({"speaker": ln["speaker"], "text": text, "at": ln["at"]})
    turns = [t for t in turns if len(t["text"].split()) >= min_words or re.search(r"\d|\?", t["text"])]
    chunks: list[dict] = []
    cur: list[dict] = []
    count = 0
    for t in turns:
        n = len(t["text"].split())
        if cur and count + n > words_per_chunk:
            chunks.append(cur)
            cur, count = [cur[-1]], len(cur[-1]["text"].split())   # one turn of overlap
        cur.append(t)
        count += n
    if cur and (not chunks or cur != chunks[-1][-1:]):
        chunks.append(cur)
    return [{"text": "\n".join(f"{t['speaker']}: {t['text']}" for t in c), "at": c[0]["at"],
             "who": ", ".join(dict.fromkeys(t["speaker"] for t in c))} for c in chunks]


class KnowledgeBase:
    def __init__(self, store: "Store") -> None:
        self.store = store
        self.db: sqlite3.Connection = store.db
        self.lock = store._lock
        self.vec_ok = False
        with self.lock:
            self.db.executescript(SCHEMA)
            self.db.commit()
            try:
                import sqlite_vec

                self.db.enable_load_extension(True)
                sqlite_vec.load(self.db)
                self.db.enable_load_extension(False)
                self.vec_ok = True
            except Exception as exc:   # ImportError, or a Python built without extension loading
                log.warning("Vector search is off (%s); keyword search still works.", exc)

    # ================================================================ helpers
    def _q(self, sql: str, args: tuple = ()) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, args).fetchall()]

    def meta(self, key: str, default: str | None = None) -> str | None:
        rows = self._q("SELECT value FROM kb_meta WHERE key = ?", (key,))
        return rows[0]["value"] if rows else default

    def set_meta(self, key: str, value: str) -> None:
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO kb_meta (key, value) VALUES (?, ?)", (key, value))
            self.db.commit()

    def _vec_table(self) -> bool:
        if not self.vec_ok:
            return False
        return bool(self.db.execute("SELECT 1 FROM sqlite_master WHERE name = 'kb_vec'").fetchone())

    # ================================================================ forget list
    def forget_terms(self) -> list[dict]:
        return self._q("SELECT id, term, added_at FROM kb_forget ORDER BY term")

    def _patterns(self) -> list[re.Pattern]:
        return [term_pattern(r["term"]) for r in self._q("SELECT term FROM kb_forget")]

    def forgotten(self, text: str, patterns: list[re.Pattern] | None = None) -> bool:
        pats = self._patterns() if patterns is None else patterns
        return any(p.search(text or "") for p in pats)

    def matching(self, term: str) -> list[dict]:
        pat = term_pattern(term)
        rows = self._q("SELECT id, kind, text, meeting_id, source_id FROM kb_items WHERE text LIKE ? ESCAPE '\\'",
                       ("%" + term.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%",))
        return [r for r in rows if pat.search(r["text"])]

    def add_forget(self, term: str) -> dict:
        term = term.strip()
        if not term:
            raise ValueError("Type a word or phrase")
        with self.lock:
            self.db.execute("INSERT OR IGNORE INTO kb_forget (term, added_at) VALUES (?, ?)", (term, now_iso()))
            self.db.commit()
        return {"term": term, "matches": self.matching(term)}

    def remove_forget(self, term_id: int) -> bool:
        with self.lock:
            cur = self.db.execute("DELETE FROM kb_forget WHERE id = ?", (term_id,))
            self.db.commit()
            return cur.rowcount > 0

    def scrub_text(self, text: str, patterns: list[re.Pattern] | None = None) -> str:
        """Drops the lines and sentences that mention a forgotten term."""
        pats = self._patterns() if patterns is None else patterns
        if not pats:
            return text
        keep = []
        for line in (text or "").splitlines():
            parts = re.split(r"(?<=[.!?])\s+", line)
            parts = [p for p in parts if not any(pt.search(p) for pt in pats)]
            if parts:
                keep.append(" ".join(parts))
        return "\n".join(keep)

    def filter_minutes(self, minutes: dict, restore: Callable[[str], str] = lambda s: s) -> dict:
        """Takes forgotten terms out of fresh minutes before they are saved or posted."""
        pats = self._patterns()
        if not pats:
            return minutes
        bad = lambda s: any(p.search(restore(s or "")) for p in pats)  # noqa: E731
        m = dict(minutes)
        m["decisions"] = [d for d in m.get("decisions", []) if not bad(d.get("decision")) and not bad(d.get("quote"))]
        m["action_items"] = [a for a in m.get("action_items", []) if not bad(a.get("task"))]
        m["open_questions"] = [q for q in m.get("open_questions", []) if not bad(q)]
        m["facts"] = [f for f in m.get("facts", []) if not bad(f.get("fact") if isinstance(f, dict) else f)]
        m["new_facts_for_brief"] = [f for f in m.get("new_facts_for_brief", []) if not bad(f)]
        m["bananas_take"] = [t for t in m.get("bananas_take", []) if not bad(t)]
        tldr = re.split(r"(?<=[.!?])\s+", m.get("tldr", "") or "")
        m["tldr"] = " ".join(s for s in tldr if not bad(s))
        if bad(m.get("title")):
            m["title"] = "Meeting"
        return m

    # ================================================================ add / edit / delete
    def add(self, kind: str, text: str, *, origin: str, area: str = "", meeting_id: int | None = None,
            source_id: int | None = None, ref: tuple[str, int] | None = None, who: str = "",
            at: str | None = None, patterns: list[re.Pattern] | None = None, force: bool = False) -> int | None:
        """Adds one item. Returns None when it is empty, forgotten, deleted before, or already there.
        `force` (you typed it yourself) skips the deleted-before and forgotten checks."""
        if kind not in KINDS:
            raise ValueError(f"Unknown kind {kind}")
        text = (text or "").strip()
        if not text:
            return None
        if not force and self.forgotten(text, patterns):
            return None
        h = fingerprint(text)
        stamp = now_iso()
        with self.lock:
            if not force and self.db.execute("SELECT 1 FROM kb_tombstones WHERE hash = ?", (h,)).fetchone():
                return None
            if self.db.execute("SELECT 1 FROM kb_items WHERE hash = ? AND kind = ?", (h, kind)).fetchone():
                return None
            if force:
                self.db.execute("DELETE FROM kb_tombstones WHERE hash = ?", (h,))
            cur = self.db.execute(
                "INSERT INTO kb_items (kind, text, area, origin, meeting_id, source_id, ref_table, ref_id, who, at,"
                " hash, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (kind, text, area or "", origin, meeting_id, source_id, ref[0] if ref else None,
                 ref[1] if ref else None, who or "", at or stamp, h, stamp, stamp))
            item_id = int(cur.lastrowid)
            self.db.execute("INSERT INTO kb_fts (rowid, text) VALUES (?, ?)", (item_id, text))
            self.db.commit()
            return item_id

    def get(self, item_id: int) -> dict | None:
        rows = self._q("SELECT * FROM kb_items WHERE id = ?", (item_id,))
        return rows[0] if rows else None

    def update(self, item_id: int, text: str | None = None, area: str | None = None) -> bool:
        item = self.get(item_id)
        if not item:
            return False
        stamp = now_iso()
        with self.lock:
            if area is not None:
                self.db.execute("UPDATE kb_items SET area = ?, updated_at = ? WHERE id = ?",
                                (area if area in area_names() or area == "" else item["area"], stamp, item_id))
            if text is not None and text.strip() and text.strip() != item["text"]:
                text = text.strip()
                # The old wording stays deleted: re-processing the meeting won't bring it back.
                self.db.execute("INSERT OR IGNORE INTO kb_tombstones (hash, deleted_at) VALUES (?, ?)",
                                (item["hash"], stamp))
                self.db.execute("UPDATE kb_items SET text = ?, hash = ?, embedded = 0, updated_at = ? WHERE id = ?",
                                (text, fingerprint(text), stamp, item_id))
                self.db.execute("DELETE FROM kb_fts WHERE rowid = ?", (item_id,))
                self.db.execute("INSERT INTO kb_fts (rowid, text) VALUES (?, ?)", (item_id, text))
                if self._vec_table():
                    self.db.execute("DELETE FROM kb_vec WHERE rowid = ?", (item_id,))
                if item["ref_table"] and item["meeting_id"]:
                    table, col = REF_TABLES[item["kind"]]
                    stored = self._to_placeholders(item["meeting_id"], text)
                    self.db.execute(f"UPDATE {table} SET {col} = ? WHERE id = ?", (stored, item["ref_id"]))
            self.db.commit()
        return True

    def _to_placeholders(self, meeting_id: int, text: str) -> str:
        """Meeting tables keep redacted words: put that meeting's placeholders back for names it knows.
        Runs under self.lock."""
        mapping = {r[1]: r[0] for r in self.db.execute(
            "SELECT placeholder, original FROM redaction_map WHERE meeting_id = ?", (meeting_id,)).fetchall()}
        for original in sorted(mapping, key=len, reverse=True):
            text = re.sub(r"(?<!\w)" + re.escape(original) + r"(?!\w)", mapping[original], text, flags=re.I)
        return text

    def delete(self, ids: Iterable[int]) -> int:
        """Deletes items, their vectors and the meeting rows they mirror. Their words are remembered as
        deleted (a hash, not the words), so they are never re-added."""
        n = 0
        stamp = now_iso()
        with self.lock:
            has_vec = self._vec_table()
            for item_id in ids:
                row = self.db.execute("SELECT * FROM kb_items WHERE id = ?", (int(item_id),)).fetchone()
                if not row:
                    continue
                self.db.execute("INSERT OR IGNORE INTO kb_tombstones (hash, deleted_at) VALUES (?, ?)",
                                (row["hash"], stamp))
                self.db.execute("DELETE FROM kb_fts WHERE rowid = ?", (row["id"],))
                if has_vec:
                    self.db.execute("DELETE FROM kb_vec WHERE rowid = ?", (row["id"],))
                if row["ref_table"] in ("decisions", "action_items", "open_questions"):
                    self.db.execute(f"DELETE FROM {row['ref_table']} WHERE id = ?", (row["ref_id"],))
                self.db.execute("DELETE FROM kb_items WHERE id = ?", (row["id"],))
                n += 1
            self.db.commit()
        return n

    # ================================================================ listing
    def items(self, *, q: str = "", kind: str = "", area: str = "", origin: str = "", meeting_id: int | None = None,
              source_id: int | None = None, limit: int = 300, offset: int = 0) -> dict:
        where, args = [], []
        if kind == "knowledge":
            where.append("i.kind != 'chunk'")
        elif kind:
            where.append("i.kind = ?")
            args.append(kind)
        if area == "none":
            where.append("i.area = ''")
        elif area:
            where.append("i.area = ?")
            args.append(area)
        if origin:
            where.append("i.origin = ?")
            args.append(origin)
        if meeting_id:
            where.append("i.meeting_id = ?")
            args.append(meeting_id)
        if source_id:
            where.append("i.source_id = ?")
            args.append(source_id)
        for term in re.findall(r"\w+", q.lower())[:6]:
            where.append("i.text LIKE ? ESCAPE '\\'")
            args.append("%" + term.replace("_", "\\_") + "%")
        sql_where = (" WHERE " + " AND ".join(where)) if where else ""
        base = (" FROM kb_items i LEFT JOIN meetings m ON m.id = i.meeting_id"
                " LEFT JOIN kb_sources s ON s.id = i.source_id" + sql_where)
        total = self._q("SELECT COUNT(*) AS n" + base, tuple(args))[0]["n"]
        rows = self._q("SELECT i.id, i.kind, i.text, i.area, i.origin, i.meeting_id, i.source_id, i.who, i.at,"
                       " i.embedded, i.created_at, i.updated_at, m.title AS meeting_title, m.started_at,"
                       " s.title AS source_title, s.url AS source_url, s.kind AS source_kind,"
                       " (SELECT a.status FROM action_items a WHERE i.kind = 'action' AND a.id = i.ref_id) AS status"
                       + base + " ORDER BY COALESCE(i.at, i.created_at) DESC, i.id DESC LIMIT ? OFFSET ?",
                       (*args, limit, offset))
        self._restore_titles(rows)
        return {"total": total, "items": rows}

    def _restore_titles(self, rows: list[dict]) -> None:
        maps: dict[int, dict[str, str]] = {}
        for r in rows:
            mid = r.get("meeting_id")
            if mid and r.get("meeting_title"):
                if mid not in maps:
                    maps[mid] = self.store.mapping(mid)
                r["meeting_title"] = PLACEHOLDER_RE.sub(lambda x: maps[mid].get(x.group(0), x.group(0)),
                                                        r["meeting_title"])

    def stats(self) -> dict:
        rows = self._q("SELECT kind, COUNT(*) AS n, SUM(embedded) AS e FROM kb_items GROUP BY kind")
        total = sum(r["n"] for r in rows)
        embedded = sum(r["e"] or 0 for r in rows)
        return {"total": total, "embedded": embedded, "pending": total - embedded,
                "by_kind": {r["kind"]: r["n"] for r in rows}, "vector_search": self.vec_ok,
                "embed_model": self.meta("embed_model"), "forget_terms": len(self.forget_terms())}

    # ================================================================ embeddings
    def embed_pending(self, embedder: "Embedder", batch: int = 32, limit: int = 2000) -> int:
        """Gives vectors to items that don't have one yet. Safe to call any time; returns how many."""
        if not self.vec_ok:
            return 0
        done = 0
        stored = self.meta("embed_model") or ""
        if stored and stored.rsplit(":", 1)[0] != embedder.model:
            with self.lock:   # a different model: every item needs a new vector
                self.db.execute("UPDATE kb_items SET embedded = 0")
                self.db.commit()
        while done < limit:
            rows = self._q("SELECT id, kind, text FROM kb_items WHERE embedded = 0 ORDER BY id LIMIT ?", (batch,))
            if not rows:
                break
            vecs = embedder.embed([r["text"] for r in rows])
            import sqlite_vec

            with self.lock:
                dims = len(vecs[0])
                model = embedder.model
                if (self.db.execute("SELECT value FROM kb_meta WHERE key = 'embed_model'").fetchone() or [None])[0] \
                        != f"{model}:{dims}" or not self._vec_table():
                    # First run, or a different model: vectors from different models don't mix.
                    self.db.execute("DROP TABLE IF EXISTS kb_vec")
                    self.db.execute(f"CREATE VIRTUAL TABLE kb_vec USING vec0(embedding float[{dims}]"
                                    " distance_metric=cosine)")
                    self.db.execute("UPDATE kb_items SET embedded = 0")
                    self.db.execute("INSERT OR REPLACE INTO kb_meta (key, value) VALUES ('embed_model', ?)",
                                    (f"{model}:{dims}",))
                for r, v in zip(rows, vecs):
                    cur = self.db.execute("SELECT text FROM kb_items WHERE id = ?", (r["id"],)).fetchone()
                    if not cur or cur["text"] != r["text"]:
                        continue   # edited or deleted meanwhile; picked up next round
                    self.db.execute("DELETE FROM kb_vec WHERE rowid = ?", (r["id"],))
                    self.db.execute("INSERT INTO kb_vec (rowid, embedding) VALUES (?, ?)",
                                    (r["id"], sqlite_vec.serialize_float32(v)))
                    self.db.execute("UPDATE kb_items SET embedded = 1 WHERE id = ?", (r["id"],))
                    done += 1
                self.db.commit()
        return done

    # ================================================================ search
    def search(self, query: str, *, qvec: list[float] | None = None, k: int = 8, kinds: tuple[str, ...] = (),
               exclude_meeting: int | None = None, pool: int = 40) -> list[dict]:
        """Hybrid search: keyword ranks and meaning ranks merged with reciprocal rank fusion."""
        scores: dict[int, float] = {}
        terms = [t for t in re.findall(r"\w+", (query or "").lower()) if len(t) > 1 and t not in STOP][:12]
        if terms:
            fts = " OR ".join(f'"{t}"' for t in terms)
            for rank, r in enumerate(self._q("SELECT rowid AS id FROM kb_fts WHERE kb_fts MATCH ? ORDER BY rank"
                                             " LIMIT ?", (fts, pool))):
                scores[r["id"]] = scores.get(r["id"], 0.0) + 1.0 / (60 + rank)
        if qvec is not None and self.vec_ok:
            import sqlite_vec

            with self.lock:
                if self._vec_table():
                    try:
                        hits = self.db.execute("SELECT rowid AS id, distance FROM kb_vec WHERE embedding MATCH ?"
                                               " AND k = ?", (sqlite_vec.serialize_float32(qvec), pool)).fetchall()
                    except sqlite3.OperationalError as exc:   # e.g. the model changed since the last embedding
                        log.warning("Vector search skipped: %s", exc)
                        hits = []
                    for rank, r in enumerate(hits):
                        scores[r["id"]] = scores.get(r["id"], 0.0) + 1.0 / (60 + rank)
        if not scores:
            return []
        ids = list(scores)
        rows = self._q(f"SELECT i.*, m.title AS meeting_title, s.title AS source_title,"
                       f" (SELECT a.status FROM action_items a WHERE i.kind = 'action' AND a.id = i.ref_id) AS status"
                       f" FROM kb_items i LEFT JOIN meetings m ON m.id = i.meeting_id"
                       f" LEFT JOIN kb_sources s ON s.id = i.source_id"
                       f" WHERE i.id IN ({','.join('?' * len(ids))})", tuple(ids))
        pats = self._patterns()
        out = []
        for r in rows:
            if kinds and r["kind"] not in kinds:
                continue
            if exclude_meeting and r["kind"] == "chunk" and r["meeting_id"] == exclude_meeting:
                continue   # the live transcript already covers the current call
            if self.forgotten(r["text"], pats):
                continue
            # Short curated items beat raw excerpts when both match about as well.
            r["score"] = scores[r["id"]] * (1.0 if r["kind"] == "chunk" else 1.15)
            out.append(r)
        out.sort(key=lambda r: r["score"], reverse=True)
        out = out[:k]
        self._restore_titles(out)
        return out

    def recent(self, kinds: tuple[str, ...], limit: int, exclude_meeting: int | None = None) -> list[dict]:
        rows = self._q(f"SELECT i.*, m.title AS meeting_title, s.title AS source_title,"
                       f" (SELECT a.status FROM action_items a WHERE i.kind = 'action' AND a.id = i.ref_id) AS status"
                       f" FROM kb_items i LEFT JOIN meetings m ON m.id = i.meeting_id"
                       f" LEFT JOIN kb_sources s ON s.id = i.source_id"
                       f" WHERE i.kind IN ({','.join('?' * len(kinds))}) AND (i.meeting_id IS NULL OR i.meeting_id != ?)"
                       f" ORDER BY COALESCE(i.at, i.created_at) DESC, i.id DESC LIMIT ?",
                       (*kinds, exclude_meeting or -1, limit * 3))
        rows = [r for r in rows if not (r["kind"] == "action" and r["status"] == "done")][:limit]
        self._restore_titles(rows)
        return rows

    # ================================================================ for Claude
    @staticmethod
    def format_for_agent(rows: list[dict], redact: Callable[[str], str]) -> str:
        """One line per item, redacted: '- [12 Nov 2026 · decision · Pricing call] Offer retainers'."""
        label = {"fact": "fact", "decision": "decision", "action": "action item", "question": "open question",
                 "summary": "meeting summary", "chunk": "excerpt"}
        out = []
        for r in rows:
            day = ""
            try:
                day = datetime.fromisoformat(r["at"]).strftime("%d %b %Y") if r.get("at") else ""
            except ValueError:
                pass
            src = r.get("meeting_title") or r.get("source_title") or ("added by the team" if r["origin"] == "you" else "")
            extra = ""
            if r["kind"] == "action":
                extra = f" (owner: {r.get('who') or 'no owner'}" + (", done)" if r.get("status") == "done" else ")")
            elif r["kind"] == "decision" and r.get("who"):
                extra = f" ({r['who']})"
            head = " · ".join(x for x in (day, label.get(r["kind"], r["kind"]), redact(src) if src else "") if x)
            text = r["text"].replace("\n", " / ") if r["kind"] == "chunk" else r["text"]
            out.append(f"- [{head}] {redact(text)}{extra}")
        return "\n".join(out)

    # ================================================================ ingest
    def ingest_meeting(self, meeting_id: int) -> int:
        """Turns one meeting's minutes and transcript into knowledge items. Safe to run twice."""
        m = self.store.meeting(meeting_id)
        if not m or m["minutes_status"] != "done":
            return 0
        mapping = self.store.mapping(meeting_id)

        def r(text: Any) -> str:
            return PLACEHOLDER_RE.sub(lambda x: mapping.get(x.group(0), x.group(0)), str(text or ""))

        tags = [t for t in (m["tags"] or "").split(",") if t]
        pats = self._patterns()

        def area_of(text: str, given: str = "") -> str:
            if given in area_names():
                return given
            hits = place(text, tags)
            return hits[0].key if hits else ""

        minutes: dict = {}
        try:
            minutes = json.loads(m["minutes_json"] or "{}")
        except ValueError:
            pass
        day = m["started_at"]
        n = 0

        def add(kind: str, text: str, **kw: Any) -> None:
            nonlocal n
            if self.add(kind, text, origin="meeting", meeting_id=meeting_id, patterns=pats, **kw):
                n += 1

        for d in self.store._query("SELECT * FROM decisions WHERE meeting_id = ?", (meeting_id,)):
            t = r(d["decision"])
            add("decision", t, area=area_of(t), ref=("decisions", d["id"]), who=d["who"] or "", at=day)
        for a in self.store._query("SELECT * FROM action_items WHERE meeting_id = ?", (meeting_id,)):
            t = r(a["task"])
            add("action", t, area=area_of(t), ref=("action_items", a["id"]), who=a["owner"] or "", at=day)
        for q in self.store._query("SELECT * FROM open_questions WHERE meeting_id = ? AND status = 'open'",
                                   (meeting_id,)):
            t = r(q["question"])
            add("question", t, area=area_of(t), ref=("open_questions", q["id"]), at=day)
        if minutes.get("tldr"):
            t = f"{r(minutes.get('title')) or 'Meeting'}: {r(minutes['tldr'])}"
            add("summary", t, area=area_of(t), at=day)
        facts = [f if isinstance(f, dict) else {"fact": f, "area": ""} for f in
                 (minutes.get("facts") or minutes.get("new_facts_for_brief") or [])]
        for f in facts:
            t = r(f.get("fact"))
            add("fact", t, area=area_of(t, f.get("area", "")), at=day)
        lines = [{"speaker": u["speaker"], "text": u["text_raw"], "at": u["t_start"]}
                 for u in self.store._query("SELECT speaker, text_raw, t_start FROM utterances WHERE meeting_id = ?"
                                            " ORDER BY id", (meeting_id,))
                 if not self.forgotten(u["text_raw"], pats)]
        for c in chunk_lines(lines):
            add("chunk", c["text"], area=area_of(c["text"]), who=c["who"], at=c["at"])
        self.set_meta(f"ingested:{meeting_id}", now_iso())
        return n

    def ingest_pending_meetings(self) -> int:
        """Meetings written before the knowledge base existed (or while it was off) get added once."""
        done = {r["key"] for r in self._q("SELECT key FROM kb_meta WHERE key LIKE 'ingested:%'")}
        total = 0
        for m in self.store._query("SELECT id FROM meetings WHERE minutes_status = 'done' ORDER BY id"):
            if f"ingested:{m['id']}" not in done:
                total += self.ingest_meeting(int(m["id"]))
        return total

    # ================================================================ documents
    def add_source(self, kind: str, title: str, *, url: str = "", filename: str = "") -> int:
        with self.lock:
            cur = self.db.execute("INSERT INTO kb_sources (kind, title, url, filename, added_at, status)"
                                  " VALUES (?, ?, ?, ?, ?, 'reading')", (kind, title[:200], url, filename, now_iso()))
            self.db.commit()
            return int(cur.lastrowid)

    def set_source(self, source_id: int, **fields: Any) -> None:
        allowed = {"title", "status", "error", "chars", "extracted_chars", "proposed", "body"}
        fields = {k: v for k, v in fields.items() if k in allowed}
        if not fields:
            return
        if "proposed" in fields and not isinstance(fields["proposed"], (str, type(None))):
            fields["proposed"] = json.dumps(fields["proposed"], ensure_ascii=False)
        with self.lock:
            self.db.execute(f"UPDATE kb_sources SET {', '.join(f'{k} = ?' for k in fields)} WHERE id = ?",
                            (*fields.values(), source_id))
            self.db.commit()

    def sources(self) -> list[dict]:
        rows = self._q("SELECT s.id, s.kind, s.title, s.url, s.filename, s.added_at, s.status, s.error, s.chars,"
                       " s.extracted_chars, s.proposed,"
                       " (SELECT COUNT(*) FROM kb_items i WHERE i.source_id = s.id AND i.kind = 'fact') AS facts,"
                       " (SELECT COUNT(*) FROM kb_items i WHERE i.source_id = s.id AND i.kind = 'chunk') AS chunks"
                       " FROM kb_sources s ORDER BY s.id DESC")
        for r in rows:
            r["proposed"] = json.loads(r["proposed"]) if r["proposed"] else []
        return rows

    def source(self, source_id: int) -> dict | None:
        rows = self._q("SELECT * FROM kb_sources WHERE id = ?", (source_id,))
        if not rows:
            return None
        r = rows[0]
        r["proposed"] = json.loads(r["proposed"]) if r["proposed"] else []
        return r

    def accept_source(self, source_id: int, facts: list[dict]) -> int:
        """Saves the facts you kept from a document, plus the document itself as searchable excerpts.
        For a task's report only the facts you kept are saved."""
        src = self.source(source_id)
        if not src:
            raise ValueError("No such document")
        origin = "task" if src["kind"] == "task" else "document"
        pats = self._patterns()
        n = 0
        for f in facts:
            text = str(f.get("fact") or "").strip()[:1000]
            area = f.get("area", "")
            if not area:
                hits = place(text)
                area = hits[0].key if hits else ""
            if self.add("fact", text, origin=origin, source_id=source_id, area=area, patterns=pats):
                n += 1
        if origin == "document" and not self._q("SELECT 1 FROM kb_items WHERE source_id = ? AND kind = 'chunk' LIMIT 1", (source_id,)):
            for chunk in chunk_document(self.scrub_text(src.get("body") or "", pats)):
                hits = place(chunk)
                self.add("chunk", chunk, origin="document", source_id=source_id,
                         area=hits[0].key if hits else "", patterns=pats)
        self.set_source(source_id, status="done", proposed=[])
        return n

    def delete_source(self, source_id: int) -> int:
        ids = [r["id"] for r in self._q("SELECT id FROM kb_items WHERE source_id = ?", (source_id,))]
        n = self.delete(ids)
        with self.lock:
            self.db.execute("DELETE FROM kb_sources WHERE id = ?", (source_id,))
            self.db.commit()
        return n


def chunk_document(text: str, words_per_chunk: int = 220) -> list[str]:
    """Splits a document into excerpts on paragraph boundaries, about `words_per_chunk` words each."""
    paras = [p.strip() for p in re.split(r"\n\s*\n|\n(?=[-*•]|\d+[.)] )", text or "") if p.strip()]
    chunks, cur, count = [], [], 0
    for p in paras:
        words = p.split()
        while len(words) > words_per_chunk * 1.5:   # a very long paragraph is cut by words
            head, words = words[:words_per_chunk], words[words_per_chunk:]
            if cur:
                chunks.append("\n".join(cur))
                cur, count = [], 0
            chunks.append(" ".join(head))
        p = " ".join(words)
        n = len(words)
        if cur and count + n > words_per_chunk:
            chunks.append("\n".join(cur))
            cur, count = [], 0
        if p:
            cur.append(p)
            count += n
    if cur:
        chunks.append("\n".join(cur))
    return chunks
