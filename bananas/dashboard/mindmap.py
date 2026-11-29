"""What Bananas knows about the business, by area, and how well: the data behind the mind map.

Two sources, both on this PC: the company brief in the private brain folder (what the team told it),
and the knowledge base (decisions, open questions, action items, facts from meetings and documents). Each area
gets a 0-100 score from how much of its brief is filled in, how many meetings touched it and how
recently, minus a little for questions still open. Nothing here is sent anywhere.
"""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..areas import Area, default_areas as _areas, place as _place
from ..redact import PLACEHOLDER_RE

if TYPE_CHECKING:
    from ..store import Store


_FIELD = re.compile(r"^\s*[-*]\s*\*\*(.+?):?\*\*:?\s*(.*)$")
_PLACEHOLDER_LINE = re.compile(r"^\s*_?\(.*\)_?\s*$")


def parse_brief(text: str) -> tuple[dict[str, list[dict]], dict[str, str]]:
    """Section heading -> fields [{label, value}] (free text counts as one unlabelled field each line)."""
    sections: dict[str, list[dict]] = {}
    meta: dict[str, str] = {}
    current = None
    for raw in text.splitlines():
        line = raw.rstrip()
        m = re.match(r"^_(Last updated|Onboarding status):\s*(.*?)_\s*$", line.strip())
        if m:
            meta[m.group(1).lower().replace(" ", "_")] = m.group(2)
            continue
        if line.startswith("## "):
            current = line[3:].strip()
            sections.setdefault(current, [])
            continue
        if current is None or not line.strip() or line.strip().startswith("<!--"):
            continue
        f = _FIELD.match(line)
        if f:
            sections[current].append({"label": f.group(1).strip(), "value": f.group(2).strip()})
        elif not _PLACEHOLDER_LINE.match(line):
            sections[current].append({"label": "", "value": line.strip().lstrip("-* ").strip()})
    return sections, meta


def _days_since(value: str | None) -> float | None:
    if not value:
        return None
    try:
        then = datetime.fromisoformat(value)
    except ValueError:
        return None
    now = datetime.now(then.tzinfo) if then.tzinfo else datetime.now()
    return max(0.0, (now - then).total_seconds() / 86400)


def _level(score: int) -> str:
    return "strong" if score >= 75 else "decent" if score >= 50 else "thin" if score >= 25 else "gap"


def build_mindmap(store: Store, brain_dir: Path | None, kb: Any = None) -> dict[str, Any]:
    areas = _areas()
    by_section = {a.section.lower(): a for a in areas}
    brief_found = False
    meta: dict[str, str] = {}
    brief = (brain_dir / "context" / "company-brief.md") if brain_dir else None
    if brief and brief.exists():
        brief_found = True
        sections, meta = parse_brief(brief.read_text(encoding="utf-8"))
        for heading, fields in sections.items():
            area = by_section.get(heading.lower())
            if area is None:   # a section the team added themselves becomes its own branch
                key = re.sub(r"[^a-z0-9]+", "-", heading.lower()).strip("-") or "section"
                area = Area(key, heading, heading, (), (), f"Keep the {heading} section of the brief up to date.")
                areas.append(area)
                by_section[heading.lower()] = area
            area.fields = fields

    # ---------------------------------------------------------------- knowledge base
    by_key = {a.key: a for a in areas}
    meetings = {r["id"]: dict(r) for r in store._query("SELECT id, title, tags, started_at FROM meetings")}
    maps: dict[int, dict[str, str]] = {}

    def restore(mid: int, text: str) -> str:
        if mid not in maps:
            maps[mid] = store.mapping(mid)
        return PLACEHOLDER_RE.sub(lambda x: maps[mid].get(x.group(0), x.group(0)), text or "")

    kind_map = {"decision": "decision", "question": "question", "action": "action", "fact": "fact",
                "summary": "summary"}
    excerpts: dict[str, int] = {}
    rows = kb.items(limit=5000)["items"] if kb else []
    for r in rows:
        if r["kind"] == "action" and r.get("status") == "done":
            continue
        targets = [by_key[r["area"]]] if r["area"] in by_key else [
            x for x in _place(r["text"], (meetings.get(r["meeting_id"], {}).get("tags") or "").split(","), areas)]
        if r["kind"] == "chunk":
            for area in targets[:1]:
                excerpts[area.key] = excerpts.get(area.key, 0) + 1
            continue
        mid = r["meeting_id"]
        for area in targets[:2]:
            area.items.append({"id": r["id"], "kind": kind_map.get(r["kind"], "fact"), "text": r["text"],
                               "area": r["area"], "origin": r["origin"], "meeting_id": mid,
                               "meeting": restore(mid, meetings[mid]["title"] or "") if mid in meetings else "",
                               "source_id": r["source_id"], "source": r.get("source_title") or "",
                               "source_url": r.get("source_url") or "", "who": r.get("who") or "",
                               "at": r["at"]})
    with_minutes = len(store._query("SELECT id FROM meetings WHERE minutes_status = 'done'"))

    # ---------------------------------------------------------------- scores
    out = []
    for a in areas:
        labelled = [f for f in a.fields if f["label"]]
        free = [f for f in a.fields if not f["label"] and f["value"]]
        if labelled:
            filled = sum(1 for f in labelled if f["value"]) + min(len(free), 2)
            total = len(labelled) + min(len(free), 2)
        else:
            filled, total = min(len(free), 3), 3
        brief_part = 50 * filled / total if total else 0
        mids = {i["meeting_id"] for i in a.items if i["meeting_id"]}
        decisions = sum(1 for i in a.items if i["kind"] == "decision")
        facts = sum(1 for i in a.items if i["kind"] == "fact")
        questions = sum(1 for i in a.items if i["kind"] == "question")
        last = max((i["at"] for i in a.items), default=None)
        days = _days_since(last)
        meeting_part = 25 * min(1.0, len(mids) / 3)
        decision_part = 15 * min(1.0, (decisions + facts / 2) / 3)   # facts from documents count too
        recency_part = 0.0 if days is None else 10 * max(0.0, 1 - days / 60)
        score = round(max(0.0, min(100.0, brief_part + meeting_part + decision_part + recency_part
                                   - min(15, questions * 5))))
        out.append({
            "key": a.key, "name": a.name, "section": a.section, "score": score, "level": _level(score),
            "hint": a.hint,
            "brief": {"filled": filled, "total": total,
                      "fields": [f for f in a.fields if f["value"]],
                      "missing": [f["label"] for f in labelled if not f["value"]]},
            "meetings": len(mids), "decisions": decisions, "facts": facts, "open_questions": questions,
            "excerpts": excerpts.get(a.key, 0), "last_discussed": last,
            "items": sorted(a.items, key=lambda i: i["at"] or "", reverse=True)[:80],
        })
    overall = round(sum(a["score"] for a in out) / len(out)) if out else 0
    return {"overall": overall, "level": _level(overall), "brief_found": brief_found,
            "onboarding": meta.get("onboarding_status", ""), "brief_updated": meta.get("last_updated", ""),
            "meetings_with_minutes": with_minutes, "areas": out}
