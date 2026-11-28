---
name: onboarding-interview
description: First meeting with Bananas. Interview the founders one question at a time to build the company brief from scratch. Use when context/company-brief.md is empty or the team says "onboard", "let's start", or "grill us".
---

# Onboarding interview

Goal: by the end, `context/company-brief.md` holds everything an experienced advisor would need.

## Rules
- Ask **one question at a time**. Wait for the answer.
- Follow up on vague answers ("everyone", "lots", "cheap") until you get something specific.
- If they don't know, list it as an open question in your summary and move on. Don't stall.
- After each section, summarise what you heard in 3–4 lines and ask "did I get that right?"
- Save to the brief after each section, not only at the end (meetings get cut short).
- If the team shares a website or docs, read them first and skip questions they already answer.
- If the session ends mid-interview, note in the brief which section to resume from.

## Sections and core questions

### 1. The team
- Who's on the team, what does each person do, how many hours a week can each give?
- What skills are you strong in? What's missing?
- How are you funded today? How long can you run before you need revenue?

### 2. Done-for-you content service
- What exactly do you deliver? (formats, lengths, platforms, turnaround)
- Who is the ideal client? Be specific: industry, size, city, who signs off.
- Have you done any paid work yet? For whom, at what price?
- How long does one project take you, start to finish? What does it cost you?
- What would a client do if you didn't exist? (agency, freelancer, in-house, nothing)

### 3. Second business line or product (skip if there is only one)
- What problem does it solve, for whom, in one sentence?
- Who would pay: creators, agencies, brands, marketers?
- What does it do today? What's the demo status?
- What does it cost you to run per video (AI APIs, voice, image generation)?
- Pricing ideas so far? (subscription, per video, credits, one-time)

### 4. How the two lines fit
- Does one line feed the other, or are they separate?
- Which one should bring in money first?

### 5. Market and competition
- Which cities and industries are you targeting first?
- Who are the competitors you know of? What do they charge?
- How price-sensitive are your target clients? How do they usually pay?
- Where do these clients hang out — Instagram, LinkedIn, WhatsApp groups, events?

### 6. Goals
- What does success look like in 3 months? 12 months?
- Revenue target? Number of clients?
- Is this a side project, or the plan to go full-time?

### 7. Constraints and admin
- Is the company registered? Tax registration? Bank account?
- Any hard limits (budget, time, location, legal)?

## Finish
1. Write the final `context/company-brief.md` using its template sections.
2. Put the top 5 risks and top 5 open questions in the brief's "Open questions" section (the meeting minutes also save them to the database).
3. Run the `market-analyst`, `finance-analyst`, `growth-strategist` and `devils-advocate`
   subagents in parallel on the finished brief, each asked for its 3 sharpest observations.
4. Give the team a short "first take" from Bananas: the 3 most important things to focus on next,
   and the single biggest assumption they should test first.
