"""Meeting notes (and optionally the transcript) as a Markdown file, with real names."""

from __future__ import annotations

from datetime import datetime

from ..store import slugify


def _dt(value: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(value) if value else None
    except ValueError:
        return None


def _duration(m: dict) -> str:
    start, end = _dt(m.get("started_at")), _dt(m.get("ended_at"))
    if not start or not end:
        return ""
    mins = max(0, round((end - start).total_seconds() / 60))
    return f"{mins // 60} h {mins % 60} min" if mins >= 60 else f"{mins} min"


def meeting_markdown(m: dict, lines: list[dict] | None = None) -> str:
    start = _dt(m.get("started_at"))
    title = m.get("title") or "Meeting"
    out = [f"# {title}", ""]
    facts = []
    if start:
        facts.append(f"**When:** {start:%A %d %B %Y, %H:%M}" + (f" ({_duration(m)})" if _duration(m) else ""))
    if m.get("channel"):
        facts.append(f"**Channel:** {m['channel']}")
    if m.get("participants"):
        facts.append(f"**In the call:** {', '.join(m['participants'])}")
    if m.get("tags"):
        facts.append(f"**Tags:** {', '.join(m['tags'])}")
    out += [f"{f}  " for f in facts] + [""]

    if m.get("minutes_status") != "done":
        out += ["_Minutes haven't been written for this meeting yet._", ""]
    else:
        out += ["## Summary", m.get("tldr") or "_No summary._", ""]
        out += ["## Decisions"]
        out += [f"- {d['decision']}" + (f" ({d['who']})" if d.get("who") else "")
                + (f"  \n  > {d['quote']}" if d.get("quote") else "") for d in m.get("decisions", [])] or ["- None"]
        out += ["", "## Action items"]
        out += [f"- [{'x' if a.get('status') == 'done' else ' '}] **{a.get('owner') or 'No owner'}**: {a['task']}"
                + (f" (due {a['due']})" if a.get("due") and a["due"] != "no date" else "")
                for a in m.get("action_items", [])] or ["- None"]
        out += ["", "## Open questions"]
        out += [f"- {q['question']}" for q in m.get("open_questions", [])] or ["- None"]
        if m.get("bananas_take"):
            out += ["", "## Bananas' take"] + [f"- {t}" for t in m["bananas_take"]]
        if m.get("new_facts"):
            out += ["", "## New facts for the company brief"] + [f"- {f}" for f in m["new_facts"]]
        out.append("")

    if m.get("asks"):
        out += ["## Questions asked to Bananas"]
        for a in m["asks"]:
            q = a.get("question") or ("Share your view" if a.get("kind") == "view" else "")
            out += [f"**{a.get('asked_by') or 'Someone'}:** {q}  ", f"**Bananas:** {a.get('answer', '')}", ""]

    if lines is not None:
        out += ["## Transcript", ""]
        for ln in lines:
            t = _dt(ln.get("t_start"))
            out.append(f"`{t:%H:%M:%S}` **{ln['speaker']}:** {ln['text']}  " if t else f"**{ln['speaker']}:** {ln['text']}  ")
        out.append("")
    out += ["---", "_Exported from Bananas. Keep this file somewhere private: it holds your meeting notes._", ""]
    return "\n".join(out)


def slug_filename(m: dict) -> str:
    start = _dt(m.get("started_at"))
    day = f"{start:%Y-%m-%d}" if start else "meeting"
    return f"{day}-{slugify(m.get('title') or 'meeting')}.md"
