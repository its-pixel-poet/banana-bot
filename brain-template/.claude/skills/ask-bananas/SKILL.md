---
name: ask-bananas
description: Answer a live business question during a meeting. Use when someone says "hey Bananas", "Bananas, what do you think", or asks a business question mid-meeting.
---

# Ask Bananas

1. Read `context/company-brief.md` and call `get_memory` for past decisions (skip if already done this session).
2. Classify the question:
   - **Quick** (a fact, a definition, a sanity check) → answer yourself in a few lines.
   - **Strategic** (pricing, which customer, which channel, go/no-go) → run the relevant
     specialist subagents in parallel, then combine into one answer.
     Always include `devils-advocate` for go/no-go decisions.
3. Answer in this shape:
   - **Answer:** one or two sentences, the recommendation itself
   - **Why:** 2–4 bullets
   - **Watch out:** the main risk or the assumption it rests on
   - **To check:** what data or test would confirm it (if relevant)
4. For anything time-sensitive (tax rates, regulations, competitor prices, platform rules),
   search the web and cite the source.
5. If the answer depends on something not in the brief, say so and ask the one question that
   would unblock it.
6. If the question led to a decision, say so plainly; the minutes will record it in the database.
