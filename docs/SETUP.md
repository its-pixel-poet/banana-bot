# Setting up Bananas on Windows, end to end

This guide takes you from nothing to Bananas answering in your Discord call. It takes about
20 minutes, most of it waiting for downloads. Everything is free.

**You need**

- Windows 10 or 11, about 6 GB of free disk space, and an internet connection for setup.
- A Discord server where you have the **Manage Server** permission, so you can add a bot.
- A Claude account. The [Pro plan](https://claude.com/pricing) is enough.
- Ideally an NVIDIA graphics card (an RTX 3060 is plenty). Without one, Bananas still works but
  transcribes on the processor with a smaller, less accurate model.

**Contents**

1. [Download Bananas](#1-download-bananas)
2. [Create the Discord bot](#2-create-the-discord-bot)
3. [Run setup](#3-run-setup)
4. [First run](#4-first-run)
5. [Make Bananas yours](#5-make-bananas-yours)
6. [Troubleshooting](#6-troubleshooting)

---

## 1. Download Bananas

1. On the [Bananas GitHub page](https://github.com/its-pixel-poet/banana-bot), click the green
   **Code** button, then **Download ZIP**.
2. Unzip it to a folder with a short path and no spaces, for example `C:\Bananas`.
   (A path like `C:\Users\You\Downloads\banana-bot-main\banana-bot-main` works, but a short
   one is easier to find later.)

If you use Git, `git clone https://github.com/its-pixel-poet/banana-bot C:\Bananas` works too, and
`git pull` updates it later.

## 2. Create the Discord bot

Discord doesn't let apps create bots automatically, so you create it by hand once, in about
two minutes. **Setup walks you through this too**: it opens the right page, checks your token with
Discord and builds the invite link. These steps are here so you know what to expect, or if you'd
rather do it first.

Discord's own guide for this is
[Getting started with Discord apps](https://discord.com/developers/docs/quick-start/getting-started).

### 2a. Create the application

1. Open the [Discord Developer Portal](https://discord.com/developers/applications) and log in
   with your normal Discord account.
2. Click **New Application** (top right), name it `Bananas`, tick the box to accept Discord's
   [Developer Terms of Service](https://discord.com/developers/docs/policies-and-agreements/developer-terms-of-service)
   and [Developer Policy](https://discord.com/developers/docs/policies-and-agreements/developer-policy),
   and click **Create**.
3. Optional: on **General Information**, add an app icon (a banana works well).

### 2b. Get the bot token

1. In the left menu, open **Bot**.
2. Click **Reset Token**, confirm, and click **Copy**. This token is the bot's password:
   paste it only into Bananas' setup, and never share it or post it anywhere.
   If it ever leaks, come back here and click **Reset Token** again; the old one stops working.
3. **Privileged Gateway Intents:** leave all three switched **off**. Bananas only needs the
   standard *Guilds* and *Voice States* events, which don't need switching on.
   ([What intents are](https://discord.com/developers/docs/events/gateway#gateway-intents).)
4. Recommended: switch **Public Bot** off, so only you can add it to servers.

### 2c. Invite the bot to your server

Setup does this for you once the token checks out: it opens the invite page with the right
settings already filled in. To do it by hand instead:

1. In the left menu, open **OAuth2**, then **URL Generator**.
2. Under **Scopes**, tick **bot** and **applications.commands**.
3. Under **Bot Permissions**, tick:
   - View Channels, Send Messages, Read Message History (text)
   - Connect, Speak, Use Voice Activity (voice)
4. Copy the **Generated URL** at the bottom, open it in your browser, pick your server and click
   **Authorize**.

Discord's reference pages, if you want the details:
[OAuth2 and bot invites](https://discord.com/developers/docs/topics/oauth2#bot-authorization-flow) and
[Permissions](https://discord.com/developers/docs/topics/permissions).

### 2d. Optional: a text channel for Bananas

Create a text channel called `#bananas`. Bananas posts the live transcript, its answers and the
minutes there. Without it, Bananas posts in whichever channel you type `/bananas join` in.
You can change the name in `config.toml` (`text_channel`).

## 3. Run setup

Double-click **`setup.bat`** in the Bananas folder. If Windows shows "Windows protected your PC",
click **More info**, then **Run anyway** (the script isn't signed).

Setup goes through ten steps. Anything you already have is detected and skipped, so it's always
safe to run again.

| Step | What it does | What you do |
|---|---|---|
| 1. Python | Uses Python 3.12 or 3.13 if you have it, otherwise installs Python 3.12 with winget | Approve the Windows prompt if one appears |
| 2. Node.js | Uses Node 20 or newer if you have it, otherwise installs Node.js LTS | Approve the prompt if one appears |
| 3. Claude Code | Uses your Claude Code if it's installed, otherwise installs it. Checks whether you're logged in | If you're not logged in, a browser opens: log in with your Claude account |
| 4. Python packages | Installs Bananas' Python packages into a private `.venv` folder | Wait (a few minutes the first time) |
| 5. GPU | If you have an NVIDIA card, installs the CUDA libraries Whisper needs (no separate CUDA install) | Nothing |
| 6. Discord bridge | Installs the Node packages that connect to Discord voice | Nothing |
| 7. Settings | Creates `config.toml`, asks for the bot token, checks it with Discord, opens the invite page if the bot isn't in a server yet, and creates your private `brain` folder | Follow section 2, paste the token, authorize the bot |
| 8. Models | Downloads the Whisper speech model, the Piper voice and the spaCy redaction model (about 2 GB the first time) | Wait |
| 9. Ollama | Installs [Ollama](https://ollama.com) if it's missing and downloads the small embedding model `qwen3-embedding:0.6b` (about 600 MB). It runs on this PC and makes knowledge search smarter. Optional: without it Bananas uses keyword search | Approve the prompt if one appears |
| 10. Check | Runs `bananas doctor`, which tests every part, including a short test message to Claude Code | Look for any **FAIL** lines (see [Troubleshooting](#6-troubleshooting)) |

Setup options (run them from a terminal in the Bananas folder):

- `setup.bat -Brain C:\path\to\brain.zip` installs a brain folder someone gave you (persona and
  company brief).
- `setup.bat -SkipModels` skips the model downloads; they happen on first start instead.

`winget` comes with Windows 10 and 11 as the
[App Installer](https://learn.microsoft.com/en-us/windows/package-manager/winget/). If it's missing,
setup tells you which program to install by hand.

## 4. First run

1. Double-click **`start.bat`**. A window opens and loads the models (10 to 30 seconds), then says
   it's connected to Discord. Keep this window open while you use Bananas; close it to stop.
2. In Discord, join a voice channel and type **`/bananas join`**.
   The `/bananas` command can take a minute to appear the very first time.
3. Bananas joins and announces, in the text channel and out loud, that it's transcribing.
   Make sure everyone in the call is OK with that.
4. Talk normally. Your lines appear in `#bananas` as you speak.
5. Try it: say "**Bananas, what do you think about** charging per project?" It answers out loud in
   a few seconds and posts the answer as text.
6. When you're done, type `/bananas leave` (or everyone leaves). The minutes appear in `#bananas`
   shortly after.

To try Bananas without Discord, run a pretend meeting:
`.venv\Scripts\python -m bananas simulate examples\sample-meeting.txt`

## 5. Make Bananas yours

Open the `brain` folder in the Bananas folder. It's yours and never uploaded anywhere:

- `agent\identity.md`: which company Bananas works for and what it does.
- `context\company-brief.md`: the facts about your business. Fill in what you know, or open
  Claude Code in the `brain` folder and say "run the onboarding interview".
- `keep-terms.txt`: your company and product names, one per line, so they're never redacted.
- `agent\philosophy.md`, `agent\expertise.md`, `agent\meeting-style.md`: how it thinks, what it
  knows and how it talks.
- `.claude\skills\`: drop in a skill folder (with a `SKILL.md`) to teach it something new.

Changes apply from the next `/bananas join`.

## 6. Troubleshooting

Run `.venv\Scripts\python -m bananas doctor` any time. It checks every part and says what to fix.
Logs are in `data\logs\bananas.log`.

| Problem | Fix |
|---|---|
| "Python/Node.js was installed but isn't on PATH yet" | Close the window and double-click `setup.bat` again. Windows only picks up new programs in new windows. |
| Setup says the token isn't valid | Copy it again from the Developer Portal: **Bot**, **Reset Token**, **Copy**. Copy the token itself, not the Application ID or Public Key from General Information. |
| `/bananas` doesn't show up in Discord | Wait a minute and restart Discord. Check that the bot appears in your server's member list. If it doesn't, invite it again (section 2c) and make sure **applications.commands** is ticked. |
| "Bananas is not enabled in this server" | For privacy, Bananas only answers in the servers setup saw it in. Run `setup.bat` again after inviting it to a new server, or add the server ID to `BANANAS_SERVERS` in `.env` (comma-separated). |
| Bananas can't join the voice channel | The bot needs **Connect** and **Speak** in that channel. Check the channel's permissions, or re-invite with the permissions in section 2c. |
| Bananas joins but never writes anything | Check the start window for errors. Make sure people aren't muted and that "Bananas" can see the channel. Run `doctor`: the GPU and Whisper lines should be OK. |
| "Whisper could not use the GPU" in the log | Update your NVIDIA driver from [nvidia.com/drivers](https://www.nvidia.com/en-us/drivers/), then run setup again. Bananas uses the CPU in the meantime. |
| Bananas transcribes but doesn't answer | Start the sentence with its name: "Bananas, ...". Check that `doctor` shows Claude Code OK. If you're not logged in, run `claude auth login`. |
| Bananas says your Claude usage limit is reached | Bananas keeps transcribing and writes the minutes when your limit resets. Use `/bananas minutes` to retry sooner. |
| `doctor` shows WARN for "Local embeddings (Ollama)" | Start the Ollama app (it sits in the system tray), then run `ollama pull qwen3-embedding:0.6b`. Bananas fills in the missing vectors by itself once Ollama is back. |
| A document says "no readable text" | It's probably a scanned PDF (pictures of pages). Copy the text in by hand with **Add, Text** on the Knowledge page. |
| Upgrading from an older Bananas | Your `config.toml` is kept. To have the minutes written by Opus, set `minutes_model = "opus"` under `[claude]` (new installs do this already). Your past meetings are added to the knowledge base on the first start. |
| The voice sounds too fast or slow | Change `length_scale` in `config.toml` (higher is slower). |
| Something else | Open an [issue on GitHub](https://github.com/its-pixel-poet/banana-bot/issues). Describe it in words and never paste transcripts, tokens or company details. |
