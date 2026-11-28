# Bananas 🍌

**An AI co-founder that sits in your team's Discord calls.** Bananas listens, writes down who said
what, answers out loud when you ask ("Bananas, should we do retainers?"), and posts the minutes
when the call ends: summary, decisions, action items and open questions.

- **Runs on your own PC.** Speech-to-text (Whisper) and the voice (Piper) run locally. No audio is ever saved.
- **Private by design.** Names, phone numbers, emails, addresses, PAN/Aadhaar and bank details are
  removed on your PC before any text goes to Claude. Discord names are kept so answers make sense.
- **Uses your Claude subscription.** The thinking is done by [Claude Code](https://docs.claude.com/en/docs/claude-code)
  on your own login (a Pro plan works). No API key, no per-token bill.
- **Remembers.** Every transcript, decision and action item goes in one local database on your PC
  (`data/bananas.db`). Bananas looks things up there in later meetings.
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
4. Or type: `/bananas ask`, `/bananas view`, `/bananas stop`, `/bananas actions` (open action items).
5. `/bananas leave`, or everyone leaving, ends the meeting. The minutes are posted shortly after.

If you hit your Claude usage limit, Bananas keeps transcribing and writes the minutes when the limit
resets (or run `/bananas minutes`).

## Install on Windows

You need: Windows 10/11, about 6 GB of free disk, and ideally an NVIDIA GPU (an RTX 3060 is plenty;
without one Bananas uses the CPU and a smaller model).

1. **Download Bananas.** Click the green **Code** button on this page, then **Download ZIP**, and
   unzip it somewhere like `C:\Bananas`. (Or `git clone` it.)
2. **Create the Discord bot** (5 minutes, free):
   1. Go to <https://discord.com/developers/applications> and click **New Application**. Name it Bananas.
   2. Open the **Bot** tab and click **Reset Token**. Copy the token and keep it for step 3.
   3. Open **OAuth2 → URL Generator**. Tick **bot** and **applications.commands**. Under bot
      permissions tick **View Channels, Send Messages, Connect, Speak, Use Voice Activity**.
   4. Open the generated URL and add the bot to your server.
   5. Optional: create a text channel called `#bananas` for transcripts and minutes.
3. **Run setup.** Double-click **`setup.bat`**. It installs and checks everything:
   - Python 3.12, Node.js and Claude Code (through winget and npm) if you don't have them,
     and walks you through logging in to Claude Code
   - The Python packages, plus NVIDIA's CUDA libraries if you have a GPU (no CUDA install needed)
   - The Discord voice bridge
   - The Whisper speech model, the Piper voice and the spaCy redaction model (about 2 GB)
   - Your settings: it asks for the bot token and saves it in `.env`
   - Your private `brain\` folder, created from `brain-template\`
   - A final check (`python -m bananas doctor`) that tests every part, including a test message to Claude Code
4. **Start it.** Double-click **`start.bat`**, then type `/bananas join` in Discord.

Setup is safe to run again at any time. If you already have a brain folder from someone, add it
with `setup.bat -Brain C:\path\to\brain.zip`.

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

## Where your data lives

| What | Where | Leaves your PC? |
|---|---|---|
| Audio | Nowhere. Processed in memory and dropped | Never |
| Transcripts, minutes, decisions, action items, redaction maps | `data\bananas.db` (SQLite) | Never |
| Redacted text of the meeting | Sent to Claude Code when you ask a question and for the minutes | Yes, to Anthropic, under your Claude account |
| Transcript lines, answers and minutes | Posted in your Discord text channel | Yes, to your Discord server |
| Your company brief and persona | `brain\` | Only as part of what Claude Code reads |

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
  current transcript, search past meetings, see past decisions and save the minutes.

## Commands

```
start.bat                      start Bananas (same as: .venv\Scripts\python -m bananas)
.venv\Scripts\python -m bananas doctor       check every part
.venv\Scripts\python -m bananas simulate examples\sample-meeting.txt   a pretend meeting, no Discord needed
.venv\Scripts\python -m bananas say "Hello"  test the voice (writes data\say.wav)
.venv\Scripts\python -m bananas download     download the models again
.venv\Scripts\python -m bananas minutes      write minutes for meetings still waiting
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
