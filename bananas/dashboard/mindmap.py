"""What Bananas knows about the business, by area, and how well: the data behind the mind map.

Two sources, both on this PC: the company brief in the private brain folder (what the team told it),
and the meeting database (decisions, open questions, action items and suggested facts). Each area
gets a 0-100 score from how much of its brief is filled in, how many meetings touched it and how
recently, minus a little for questions still open. Nothing here is sent anywhere.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..redact import PLACEHOLDER_RE

if TYPE_CHECKING:
    from ..store import Store


@dataclass
class Area:
    key: str
    name: str
    section: str                      # heading in context/company-brief.md
    tags: tuple[str, ...]             # minutes tags that belong here
    words: tuple[str, ...]            # words that place a decision or question here
    hint: str
    fields: list[dict] = field(default_factory=list)
    items: list[dict] = field(default_factory=list)


def _areas() -> list[Area]:
    return [
        Area("snapshot", "Company", "Snapshot", ("other",),
             ("company", "stage", "business line", "brand", "positioning"),
             "Run the onboarding interview, or fill in Snapshot in the company brief."),
        Area("team", "Team", "Team", ("hiring",),
             ("hire", "hiring", "editor", "freelanc", "team", "role", "intern", "salary", "workload"),
             "Tell Bananas who does what, and talk about hiring or roles in a call."),
        Area("money", "Funding and runway", "Funding and runway", ("finance",),
             ("runway", "funding", "cash", "cost", "expense", "invest", "loan", "budget", "profit", "margin",
              "revenue", "burn"),
             "Add monthly costs and runway to the brief; discuss cash flow in a call."),
        Area("offer", "What we sell", "What we sell", ("product", "pricing"),
             ("price", "pricing", "retainer", "package", "reel", "video", "deliver", "revision", "product",
              "feature", "tool", "subscription", "₹", "rupee", "per month"),
             "Describe your packages, prices and time per project in the brief."),
        Area("market", "Market and customers", "Market and competition", ("marketing", "sales", "clients"),
             ("client", "customer", "lead", "sales", "pitch", "proposal", "competitor", "market", "instagram",
              "outreach", "referral", "campaign", "marketing", "city"),
             "Name competitors, target industries and where clients come from."),
        Area("goals", "Goals", "Goals", (),
             ("goal", "target", "milestone", "quarter", "this year", "next year", "12 months", "3 months"),
             "Write down 3-month and 12-month goals in the brief."),
        Area("admin", "Admin and legal", "Admin and constraints", ("admin-legal",),
             ("gst", "tax", "bank", "registration", "invoice", "contract", "legal", "compliance", "agreement"),
             "Add registration, tax and banking basics, and any hard constraints."),
        Area("risks", "Risks", "Key risks", (),
             ("risk", "worry", "concern", "threat", "churn", "depend", "fail"),
             "List the top risks in the brief; Bananas will track them across meetings."),
    ]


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


def build_mindmap(store: Store, brain_dir: Path | None) -> dict[str, Any]:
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

    # ---------------------------------------------------------------- meeting knowledge
    maps: dict[int, dict[str, str]] = {}

    def restore(mid: int, text: str) -> str:
        if mid not in maps:
            maps[mid] = store.mapping(mid)
        return PLACEHOLDER_RE.sub(lambda x: maps[mid].get(x.group(0), x.group(0)), text or "")

    meetings = {r["id"]: dict(r) for r in store._query(
        "SELECT id, started_at, title, tags FROM meetings WHERE minutes_status = 'done'")}

    def place(text: str, meeting_id: int) -> list[Area]:
        low = text.lower()
        hits = [a for a in areas if any(w in low for w in a.words)]
        if hits:
            return hits[:2]
        tags = [t for t in (meetings.get(meeting_id, {}).get("tags") or "").split(",") if t]
        return [a for a in areas if set(tags) & set(a.tags)][:1]

    def add(kind: str, meeting_id: int, text: str, extra: dict | None = None) -> None:
        m = meetings.get(meeting_id)
        if not m:
            return
        text = restore(meeting_id, text)
        for area in place(text, meeting_id):
            area.items.append({"kind": kind, "text": text, "meeting_id": meeting_id,
                               "meeting": restore(meeting_id, m["title"] or ""), "at": m["started_at"],
                               **(extra or {})})

    for r in store._query("SELECT meeting_id, decision, who FROM decisions ORDER BY id DESC LIMIT 400"):
        add("decision", r["meeting_id"], r["decision"], {"who": r["who"] or ""})
    for r in store._query("SELECT meeting_id, question FROM open_questions WHERE status = 'open' ORDER BY id DESC"
                          " LIMIT 200"):
        add("question", r["meeting_id"], r["question"])
    for r in store._query("SELECT meeting_id, task, owner FROM action_items WHERE status = 'open' ORDER BY id DESC"
                          " LIMIT 200"):
        add("action", r["meeting_id"], r["task"], {"who": r["owner"] or ""})
    for r in store._query("SELECT meeting_id, fact FROM brief_facts WHERE status = 'new' ORDER BY id DESC LIMIT 200"):
        add("suggested", r["meeting_id"], r["fact"])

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
        mids = {i["meeting_id"] for i in a.items}
        decisions = sum(1 for i in a.items if i["kind"] == "decision")
        questions = sum(1 for i in a.items if i["kind"] == "question")
        last = max((i["at"] for i in a.items), default=None)
        days = _days_since(last)
        meeting_part = 25 * min(1.0, len(mids) / 3)
        decision_part = 15 * min(1.0, decisions / 3)
        recency_part = 0.0 if days is None else 10 * max(0.0, 1 - days / 60)
        score = round(max(0.0, min(100.0, brief_part + meeting_part + decision_part + recency_part
                                   - min(15, questions * 5))))
        out.append({
            "key": a.key, "name": a.name, "section": a.section, "score": score, "level": _level(score),
            "hint": a.hint,
            "brief": {"filled": filled, "total": total,
                      "fields": [f for f in a.fields if f["value"]],
                      "missing": [f["label"] for f in labelled if not f["value"]]},
            "meetings": len(mids), "decisions": decisions, "open_questions": questions, "last_discussed": last,
            "items": sorted(a.items, key=lambda i: i["at"] or "", reverse=True)[:60],
        })
    overall = round(sum(a["score"] for a in out) / len(out)) if out else 0
    return {"overall": overall, "level": _level(overall), "brief_found": brief_found,
            "onboarding": meta.get("onboarding_status", ""), "brief_updated": meta.get("last_updated", ""),
            "meetings_with_minutes": len(meetings), "areas": out}
