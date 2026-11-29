---
name: ask-bananas
description: Answer a live business question during a meeting. Use when someone says "hey Bananas", "Bananas, what do you think", or asks a business question mid-meeting.
---

Requests for later ("Bananas, after the call, research X") never reach you: the app notes them
as tasks, and the `do-task` skill handles them once the call ends.

# Ask Bananas

1. Use the knowledge under "What you know" in the message. Only if it's not enough, call
   `search_knowledge` for the topic (skip lookups for quick questions: they make the team wait).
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
4. You have no web search during calls. For anything time-sensitive (tax rates, regulations,
   competitor prices, platform rules) that isn't in the knowledge base, give what you know with a
   caveat and say "I'll check that after the call". The minutes turn that into a task, and you look
   it up with web search once the call is over.
5. If the answer depends on something not in the brief or the knowledge base, say so and ask the one question that
   would unblock it.
6. If the question led to a decision, say so plainly; the minutes will record it in the database.
