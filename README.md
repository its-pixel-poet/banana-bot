# Bananas 🍌

**An AI co-founder that sits in your team's Discord calls.** Bananas listens, writes down who said
what, answers out loud when you ask ("Bananas, should we do retainers?"), and posts the minutes
when the call ends: summary, decisions, action items and open questions.

- **Runs on your own PC.** Speech-to-text (Whisper) and the voice (Piper) run locally. No audio is ever saved.
- **Private by design.** Names, phone numbers, emails, addresses, PAN/Aadhaar and bank details are
  removed on your PC before any text goes to Claude. Discord names are kept so answers make sense.
- **Uses your Claude subscription.** The thinking is done by [Claude Code](https://docs.claude.com/en/docs/claude-code)
  on your own login (a Pro plan works). No API key, no per-token bill.
- **Remembers, and you decide what.** After each call, the facts, decisions and action items go
  into a knowledge base in one local database on your PC (`data/bananas.db`). Bananas answers from
  that knowledge, not from old transcripts. You can edit or delete anything in it, block words it
  should forget, and add documents, links and notes.
- **Does the homework after the call.** "Bananas, after the call, compare the top three AI video
  editors" becomes a task. Once the call ends, Bananas works on it with what it knows plus web
  search, and posts a short answer with sources. Facts it finds wait for your OK before it remembers them.
- **Editable personality.** Who Bananas is, what it knows and how it talks are plain Markdown files.
  Add skills by dropping a folder in.

> Status: v1. Tested on Windows 11 with an NVIDIA GPU. macOS scripts are included but not tested yet.

## What it costs

Nothing extra. A Discord bot is free to create and run. Whisper, Piper and the redaction models are
free and run locally. Answers and minutes use your existing Claude plan; Bananas shows how much of
your 5-hour usage window each meeting used.

## Using it in a call

1. Join a voice channel and type **`/bananas join`**. Bananas joins and tells everyone, in text and
   out loud, that it's transcribing.
2. Talk normally. Each line appears in the `#bananas` text channel (or wherever you typed the command).
3. Ask out loud, starting with its name:
   - "**Bananas**, what do you think about charging per reel?"
   - "**Bananas**, share your view." (its honest take on the discussion so far)
   - "**Bananas**, stop." (stops talking)
   - Just "Bananas" on its own, then your question in the next breath, works too.
   - "**Bananas**, after the call, look into YouTube Shorts ad rates in India." (a task for later:
     no live answer, Bananas just says it's noted)
4. Or type: `/bananas ask`, `/bananas view`, `/bananas stop`, `/bananas actions` (open action items),
   `/bananas tasks` (what Bananas is working on).
5. `/bananas leave`, or everyone leaving, ends the meeting. The minutes are posted shortly after.

## Tasks after the call

Anything the team gives Bananas to do ("Bananas, after the call, ...", "let's have Bananas compare
those", or "I'll check that after the call" from Bananas itself) is recorded in the minutes as an
action item for Bananas. When the minutes are saved, each one becomes a task:

- It runs in its own Claude Code session from your `brain\` folder, so it has the same persona,
  company brief and skills, plus the knowledge base and **web search**. It can't run commands, read
  or write files, or open links to your PC or local network.
- The answer, the sources it opened and up to five suggested facts appear on the dashboard's
  **Tasks** page, and a short summary goes to Discord. Suggested facts are only remembered if you
  press **Keep**.
- It can research, compare, analyse and draft. Anything that needs a person (sending, calling,
  paying) is marked "Needs a person" with the reason.
- **Your Claude plan comes first.** By default the first 3 tasks of a meeting start on their own
  (the rest wait for you to press Run), each one stops after 20 steps or 10 minutes and keeps what it
  found, and no task starts during a call or once 60% of your 5-hour limit is used: they wait for the
  reset. Change all of it under `[tasks]` in `config.toml`, or set `auto_run = false` to start each
  task yourself.
- You can also give Bananas a task on the Tasks page, or hand it any open action item with
  **Give to Bananas**.

If you hit your Claude usage limit, Bananas keeps transcribing and writes the minutes when the limit
resets (or run `/bananas minutes`).

## Install on Windows

**Full step-by-step guide: [docs/SETUP.md](docs/SETUP.md)**. It covers creating the Discord bot, with
links to Discord's official docs, then setup, the first run and troubleshooting.

The short version:

1. **Download** this repo (green **Code** button, then **Download ZIP**) and unzip it, e.g. to `C:\Bananas`.
2. **Double-click `setup.bat`.** It detects what you already have and installs only what's missing:
   Python, Node.js, Claude Code (and your Claude login), the Python and Node packages, NVIDIA GPU
   support, and the Whisper, Piper and redaction models (about 2 GB). It's safe to run again.
3. **Create the Discord bot when setup asks.** Discord doesn't allow creating bots automatically,
   so setup opens the [Developer Portal](https://discord.com/developers/applications) and walks you
   through it. It takes about 2 minutes. Setup checks the token with Discord, then opens the invite
   page with the right permissions already filled in.
4. **Double-click `start.bat`**, join a voice channel and type `/bananas join`.

## Make Bananas yours

Everything about the agent lives in `brain\`, which is created on first setup and **never committed**
(it describes your company):

| File | What it controls |
|---|---|
| `agent\identity.md` | Who Bananas is and which company it works for |
| `agent\philosophy.md` | How it thinks and what it pushes back on |
| `agent\expertise.md` | What it knows well |
| `agent\meeting-style.md` | How it talks in calls (short, spoken sentences) |
| `context\company-brief.md` | The facts about your business. Fill it in, or run the onboarding interview |
| `keep-terms.txt` | Your company and product names, so they are never redacted |
| `.claude\skills\<name>\SKILL.md` | Skills. Drop in a new folder to teach it something; skills from the internet in the same format work |
| `.claude\agents\*.md` | Specialist helpers (finance, growth, market, devil's advocate) for working with Bananas directly in Claude Code |

You can also open Claude Code in the `brain\` folder and talk to Bananas directly, for example to run
the `onboarding-interview` skill.

Settings such as the wake words, Claude models, language and voice are in `config.toml`.

## The dashboard

When `start.bat` runs, Bananas opens a page in your browser at `http://127.0.0.1:8766`. It's served
by Bananas itself, reads the same local database, and only this PC can open it.

- **Meetings:** every meeting with its notes (summary, decisions, action items, open questions,
  Bananas' take) next to the full transcript with speakers and times. Find text in a transcript,
  hide or show speakers, and click a decision's quote to jump to where it was said. Live meetings
  update as people talk.
- **Search:** every word you type has to appear in the line; it covers transcripts and notes.
- **Action items:** everything still open across all meetings, by owner. Tick items off when done,
  or hand one to Bananas.
- **Tasks:** what Bananas is working on after your calls, each with its answer, sources and the
  facts it suggests remembering (Keep or Drop). Run, re-run, cancel or delete tasks here.
- **Knowledge:** everything Bananas remembers, by type, area and where it came from. Edit or
  delete any fact (deleted facts never come back, not even from old transcripts), add a fact by
  hand, or add a PDF, Word file, link or pasted text: Bananas picks out the key facts for you to
  check before they're saved, and makes the whole document searchable. The **Forget** list blocks
  words or names from ever being remembered, and **Test** shows what Bananas would find for a
  question.
- **Mind map:** what Bananas knows about each part of the business (from the company brief and the
  meetings), with a 0-100 score per area so you can see where it's thin.
- **Export:** a meeting's notes, or notes plus transcript, as a Markdown file, or copied to paste
  into Google Docs, Notion or an email.
- **Controls** (while the bot runs): turn the live transcript in Discord on or off, end the
  meeting, or retry minutes that failed.

To browse past meetings without starting the bot, double-click `dashboard.bat`. Turn it off, change
the port, or stop it opening the browser under `[dashboard]` in `config.toml`.

## Where your data lives

| What | Where | Leaves your PC? |
|---|---|---|
| Audio | Nowhere. Processed in memory and dropped | Never |
| Transcripts, minutes, decisions, action items, redaction maps | `data\bananas.db` (SQLite) | Never |
| Knowledge base (facts, document text, search vectors) | `data\bananas.db` (SQLite). Vectors are made by Ollama on this PC | Never |
| Documents and links you add | Read on this PC. Only redacted text goes to Claude Code to pick out the facts | Yes, redacted, to Anthropic |
| Redacted text of the meeting | Sent to Claude Code when you ask a question and for the minutes | Yes, to Anthropic, under your Claude account |
| Tasks after the call | The redacted task and meeting context go to Claude Code. Its web searches are about the topic only and go through Anthropic's search; pages are opened by Claude Code on this PC. Reports are stored in `data\bananas.db` | The redacted task and search terms, yes |
| Transcript lines, answers and minutes | Posted in your Discord text channel | Yes, to your Discord server |
| Your company brief and persona | `brain\` | Only as part of what Claude Code reads |
| The dashboard | Served from this PC on `127.0.0.1` only; other devices and web pages can't reach it | Never |

`brain\`, `data\`, `models\`, `config.toml` and `.env` are git-ignored, so they never end up in a
repository, even if you fork this one.

**Tell people before you transcribe them.** Bananas announces itself when it joins and when someone
joins later, but make sure everyone in the call is happy to be transcribed.

## How it works

```
Discord voice ──► Node bridge (discord.js) ──► Python app ──► Whisper (local GPU) ──► redaction (local)
                    ▲  one audio stream per person                                      │
                    │                                                                   ▼
             Piper voice (local) ◄── answer ◄── Claude Code (your login) ◄── "Bananas, ..."  SQLite (local)
                                                     │                                    ▲
                                                     └── MCP tools on localhost ──────────┘
```

- The **Node bridge** (`bridge\`) handles Discord: slash commands, joining voice, hearing each
  person separately (including Discord's end-to-end voice encryption) and playing answers.
- The **Python app** (`bananas\`) transcribes, redacts, stores, detects "Bananas, ..." and speaks.
- **Claude Code** runs as one long-lived session per meeting, so follow-up questions are fast. It
  reaches back into Bananas through a small MCP server on `127.0.0.1` with tools to read the
  current transcript, search the knowledge base, see past decisions and save the minutes.
- The **knowledge base** lives in the same SQLite file: keyword search (FTS5) plus vector search
  ([sqlite-vec](https://github.com/asg017/sqlite-vec)) with vectors from a small local model in
  [Ollama](https://ollama.com) (`qwen3-embedding:0.6b`). Before each question, Bananas finds the
  most relevant knowledge and sends it, redacted, with the question. Without Ollama it still works
  with keyword search only.
- **Which Claude model:** a fixed rule in `config.toml`. Quick spoken answers use `live_model`
  (Sonnet, fastest first word). "Share your view" uses `view_model` and the minutes use
  `minutes_model` (both Opus). If Opus fails, Bananas falls back to Sonnet.
- **Long calls:** the transcript is tidied (filler and repeats removed) before it's sent. Calls over
  45 minutes get their minutes written in 20-minute parts. During a long call, Bananas keeps a short
  rolling summary, so a question sends the last 10 minutes word for word plus the summary and the
  earlier lines that match, instead of the whole call.

## Commands

```
start.bat                      start Bananas (same as: .venv\Scripts\python -m bananas)
.venv\Scripts\python -m bananas doctor       check every part
.venv\Scripts\python -m bananas simulate examples\sample-meeting.txt   a pretend meeting, no Discord needed
.venv\Scripts\python -m bananas say "Hello"  test the voice (writes data\say.wav)
.venv\Scripts\python -m bananas download     download the models again
.venv\Scripts\python -m bananas minutes      write minutes for meetings still waiting
dashboard.bat                  only the dashboard, to browse past meetings (python -m bananas dashboard)
```

## Development

```
.venv\Scripts\python -m pip install pytest
.venv\Scripts\python -m pytest tests
```

Contributions are welcome. Please never include real meeting data, transcripts or company details
in issues, pull requests or test files.

## Licence

MIT, see [LICENSE](LICENSE). Bananas installs other open-source projects, listed with their licences
in [THIRD_PARTY.md](THIRD_PARTY.md).
