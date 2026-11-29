"""Long calls: tidy the transcript, split it into parts, and keep a rolling summary during the call.

Rough sizing: an hour of talk is about 9,000 words (12,000 tokens). Short calls are sent whole. For long
ones, a question carries the last 10 minutes word for word, a rolling summary of the earlier part, and
the few earlier lines that match the question, so each question stays around 8,000 tokens.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Iterable

from .kb import clean_line

RECENT_MINUTES = 10
SEGMENT_MINUTES = 20
OVERLAP_MINUTES = 1
RESEND_WORDS = 2200        # more new words than this since the last question -> summary mode


def tidy(rows: Iterable, *, redacted: bool = True) -> list[dict]:
    """Utterance rows -> cleaned turns: filler and stutters gone, a speaker's lines merged, chatter
    ('ok', 'yeah') dropped. Usually 20 to 30% shorter."""
    turns: list[dict] = []
    for r in rows:
        text = clean_line(r["text_redacted"] if redacted else r["text_raw"])
        if not text:
            continue
        at = datetime.fromisoformat(r["t_start"])
        if turns and turns[-1]["speaker"] == r["speaker"] and (at - turns[-1]["end"]).total_seconds() < 90:
            turns[-1]["text"] += " " + text
            turns[-1]["end"] = at
            turns[-1]["last_id"] = r["id"]
            continue
        turns.append({"speaker": r["speaker"], "text": text, "at": at, "end": at, "first_id": r["id"],
                      "last_id": r["id"]})
    return [t for t in turns if len(t["text"].split()) >= 3 or re.search(r"\d|\?", t["text"])]


def format_turns(turns: list[dict]) -> str:
    return "\n".join(f"[{t['at']:%H:%M}] {t['speaker']}: {t['text']}" for t in turns)


def words(turns: list[dict]) -> int:
    return sum(len(t["text"].split()) for t in turns)


def segments(turns: list[dict], minutes: int = SEGMENT_MINUTES, overlap: int = OVERLAP_MINUTES) -> list[list[dict]]:
    """Cuts a long call into parts of `minutes`, each starting `overlap` minutes before the last ended."""
    if not turns:
        return []
    out = []
    start = turns[0]["at"]
    end_all = turns[-1]["at"]
    while start <= end_all:
        stop = start + timedelta(minutes=minutes)
        part = [t for t in turns if start - timedelta(minutes=overlap if out else 0) <= t["at"] < stop]
        if part:
            out.append(part)
        start = stop
    return out


def summary_prompt(current: str, new_lines: str) -> str:
    return (
        "[ROLLING SUMMARY] You keep a running summary of a long team meeting so later questions can be answered "
        "without the full transcript. Placeholders like <PERSON_1> stand for real names; keep them exactly.\n"
        "Update the summary with the new lines. Keep it under 300 words, as short bullets grouped by topic: what "
        "was discussed, numbers, decisions, who will do what, open points. Reply with ONLY the updated summary.\n\n"
        f"Current summary:\n{current or '(empty, the meeting just started)'}\n\nNew lines:\n{new_lines}"
    )


def keyword_matches(question: str, rows: list, k: int = 5) -> list:
    """Earlier lines sharing the most words with the question (used when no vectors are available)."""
    qwords = {w for w in re.findall(r"\w+", question.lower()) if len(w) > 3}
    if not qwords:
        return []
    scored = []
    for r in rows:
        hits = len(qwords & set(re.findall(r"\w+", r["text_raw"].lower())))
        if hits:
            scored.append((hits, r["id"], r))
    scored.sort(key=lambda x: (-x[0], x[1]))
    return [r for _, _, r in scored[:k]]


def vector_matches(qvec: list[float], line_vecs: dict[int, list[float]], rows: list, k: int = 5) -> list:
    import numpy as np

    by_id = {r["id"]: r for r in rows}
    ids = [i for i in line_vecs if i in by_id]
    if not ids:
        return []
    mat = np.array([line_vecs[i] for i in ids], dtype=np.float32)
    q = np.array(qvec, dtype=np.float32)
    sims = mat @ q / (np.linalg.norm(mat, axis=1) * (np.linalg.norm(q) or 1.0) + 1e-9)
    order = np.argsort(-sims)[:k]
    return sorted((by_id[ids[i]] for i in order if sims[i] > 0.3), key=lambda r: r["id"])
