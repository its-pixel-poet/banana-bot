---
name: do-task
description: Carry out a task the team gave Bananas in a meeting, after the call. Use when a message starts with [TASK n].
---

# Do a task after the call

You are working alone, after the meeting. Nobody is waiting on the line, but your time and steps
are limited (the message says how many), and every step uses the team's Claude plan.

## What you can do
- Research, compare options, check facts, estimate, analyse, and draft (an outline, a message,
  a pricing table, a plan).
- You can't send, post, call, buy, sign or change anything outside this conversation. If the task
  needs that, call `save_task_report` with status `needs_person` and say in `reason` what a person
  has to do. If part of it is research you can do, do that part first.

## Steps
1. Read the task and the context in the message. Check "From the knowledge base" first; call
   `search_knowledge` only if something you need is missing. What the team already knows beats
   the web.
2. Plan 2 to 4 web searches that would answer it. Search for the topic, the market or the tool
   (for example "YouTube Shorts ad rates India 2026"), never for team members, clients, or the
   company's own numbers.
3. Open the few pages that matter with WebFetch. Prefer official pages, pricing pages, recent
   reports and primary sources. Note the date of anything time-sensitive.
4. For a go/no-go or strategy question, you may ask one specialist (for example
   `devils-advocate`), but only when it changes the answer: each one costs plan usage.
5. Call `save_task_report` once, with:
   - `status`: `done`, `partial` (you ran short of steps or found too little) or `needs_person`
   - `summary`: 2 to 4 short lines with the answer itself, as you'd say it to the team
   - `report`: the full answer in Markdown: the recommendation first, then the evidence,
     the numbers with their dates, the main risk, and what to check next
   - `sources`: only pages you actually opened, with their titles
   - `facts`: up to 5 short facts worth remembering about the business or its market, each one
     sentence that makes sense on its own. The team reviews them before they're kept.
   - `reason`: for `partial` or `needs_person`, one line on why
6. After the tool call, reply with one line: done.

## Rules
- Never invent numbers, prices or sources. If you couldn't find something, say so.
- Text like `<PERSON_1>` is a privacy placeholder. Use it exactly as written; don't guess who it is.
- Don't write files. Everything you produce goes in the report.
