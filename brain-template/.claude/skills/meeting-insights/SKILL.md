---
name: meeting-insights
description: Review past meetings for decisions, action items and Bananas' business insights. Use when the team says "what did we decide", "what did we miss", or "review last week's meetings".
---

# Meeting insights

Meeting minutes are written automatically by the Bananas app after each call and saved in its
database. This skill is for looking back across meetings.

## Steps
1. Read `context/company-brief.md`.
2. Call `get_memory` for recent decisions, open questions and open action items.
3. Use `search_knowledge` for the topic the team asked about.
4. Answer with:
   - **What was decided** — quote the team's words where possible
   - **What is still open** — action items with no owner or date, unanswered questions
   - **Bananas' take** — up to 5 insights: risks nobody raised, numbers that don't add up,
     assumptions stated as facts, contradictions between meetings, missed opportunities
5. If you find new facts about the business, run the `update-brief` skill.

Never write transcripts, minutes or decisions into files. They belong in the database.

## Tone
Direct and short. Flag a problem once, clearly — don't lecture.
