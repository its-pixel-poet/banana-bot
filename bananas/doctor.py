"""`python -m bananas doctor`: checks every part of the setup and says how to fix what's missing."""

from __future__ import annotations

import asyncio
import shutil
import subprocess
import sys
import time


def _line(ok: bool | None, name: str, detail: str = "") -> bool:
    mark = {True: "OK  ", False: "FAIL", None: "WARN"}[ok]
    print(f"  [{mark}] {name}" + (f": {detail}" if detail else ""), flush=True)
    return ok is not False


def doctor(settings, skip_claude: bool = False) -> int:
    print("\nBananas setup check\n")
    good = True

    good &= _line(sys.version_info >= (3, 11), "Python", sys.version.split()[0] + (
        "" if sys.version_info >= (3, 11) else " (need 3.11 or newer)"))

    node = shutil.which("node")
    if node:
        ver = subprocess.run([node, "--version"], capture_output=True, text=True).stdout.strip()
        major = int(ver.lstrip("v").split(".")[0]) if ver else 0
        good &= _line(major >= 20, "Node.js", ver + ("" if major >= 20 else " (need 20 or newer)"))
    else:
        good &= _line(False, "Node.js", "not found. Install Node.js 20+ from nodejs.org")
    bridge = settings.app_dir / "bridge" / "node_modules"
    good &= _line(bridge.exists(), "Discord bridge packages", "installed" if bridge.exists() else
                  "missing. Run: cd bridge && npm install")

    good &= _line(bool(settings.discord_token), "Discord bot token", "set in .env" if settings.discord_token
                  else "missing. Add DISCORD_TOKEN=... to .env")

    try:
        from .transcribe import cuda_available

        gpu = cuda_available()
        _line(True if gpu else None, "GPU for transcription",
              "NVIDIA GPU found" if gpu else "no CUDA GPU found, will use the CPU (slower, uses the small model)")
    except Exception as exc:
        good &= _line(False, "faster-whisper", str(exc))

    try:
        from .redact import Redactor

        t = time.time()
        r = Redactor(settings.spacy_model, keep_terms=["Asha"])
        out = r.redact("Asha will call Neha Kapoor on 98765 43210.")
        ok = "<PERSON_1>" in out and "<PHONE_1>" in out and "Asha" in out
        good &= _line(ok, "Redaction", f"{out!r} ({time.time() - t:.1f}s incl. loading)")
    except Exception as exc:
        good &= _line(False, "Redaction", f"{exc}. Run: python -m spacy download {settings.spacy_model}")

    try:
        import sqlite3

        import sqlite_vec

        db = sqlite3.connect(":memory:")
        db.enable_load_extension(True)
        sqlite_vec.load(db)
        ver = db.execute("select vec_version()").fetchone()[0]
        _line(True, "Vector search (sqlite-vec)", ver)
    except Exception as exc:
        _line(None, "Vector search (sqlite-vec)", f"{exc}. Knowledge search uses keywords only. "
              "Run setup again to install it.")

    try:
        from .embed import EmbedConfig, Embedder

        ok, detail = Embedder(EmbedConfig(url=settings.ollama_url, model=settings.embed_model)).check()
        _line(True if ok else None, "Local embeddings (Ollama)", detail if ok else
              f"{detail}. Knowledge search uses keywords only until this works.")
    except Exception as exc:
        _line(None, "Local embeddings (Ollama)", str(exc))

    try:
        import pypdf  # noqa: F401

        _line(True, "PDF reading", "pypdf installed")
    except ImportError:
        _line(None, "PDF reading", "pypdf missing, PDFs can't be added. Run setup again.")

    try:
        from .tts import Speaker

        Speaker(settings.models_dir, settings.piper_voice).to_discord("Test.")
        good &= _line(True, "Voice (Piper)", settings.piper_voice)
    except Exception as exc:
        good &= _line(False, "Voice (Piper)", str(exc))

    try:
        from .brain import ClaudeSession, find_claude

        cmd = find_claude(settings.claude_command)
        _line(True, "Claude Code found", " ".join(cmd))
        if not skip_claude:
            async def ping() -> str:
                s = ClaudeSession(command=cmd, cwd=settings.brain_dir, mcp_config=None,
                                  model=settings.live_model, effort="low", purpose="doctor")
                try:
                    res = await asyncio.wait_for(s.ask("Reply with exactly: Bananas ready"), timeout=120)
                    return res.text.strip()
                finally:
                    await s.close()

            t = time.time()
            reply = asyncio.run(ping())
            good &= _line("ready" in reply.lower(), "Claude Code answers",
                          f"{reply!r} in {time.time() - t:.1f}s (your Claude login, no API key)")
    except Exception as exc:
        good &= _line(False, "Claude Code", f"{exc}. Install Claude Code and run `claude` once to log in.")

    brain = settings.brain_dir / "CLAUDE.md"
    good &= _line(brain.exists(), "Agent brain", str(settings.brain_dir) if brain.exists() else
                  f"{brain} missing; check brain_dir in config.toml")

    print("\nAll good. Start Bananas with start.bat (or: python -m bananas)\n" if good else
          "\nFix the FAIL lines above, then run this check again.\n")
    return 0 if good else 1
