"""Entry point.

  python -m bananas            start Bananas (Discord bot + everything else)
  python -m bananas doctor     check that every part works before your first call
  python -m bananas simulate   run a pretend meeting from a text file, no Discord needed
  python -m bananas say TEXT   speak TEXT with the Piper voice into a .wav file
  python -m bananas download   fetch the speech, voice and redaction models
  python -m bananas minutes    write minutes for meetings still waiting (e.g. after a usage limit)
  python -m bananas dashboard  only the dashboard (browse past meetings without starting the bot)
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys

from .config import add_missing_skills, ensure_brain, load_settings


def _setup_logging(settings, verbose: bool) -> None:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    (settings.data_dir / "logs").mkdir(exist_ok=True)
    handlers = [logging.FileHandler(settings.data_dir / "logs" / "bananas.log", encoding="utf-8")]
    console = logging.StreamHandler(sys.stdout)
    console.setLevel(logging.DEBUG if verbose else logging.INFO)
    handlers.append(console)
    logging.basicConfig(level=logging.DEBUG if verbose else logging.INFO, handlers=handlers,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    for noisy in ("httpx", "httpcore", "faster_whisper", "uvicorn.access", "uvicorn.error", "mcp"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    logging.getLogger("presidio-analyzer").setLevel(logging.ERROR)


async def _run(settings) -> None:
    from .app import BananasApp
    from .bridge import Bridge
    from .redact import Redactor
    from .transcribe import Transcriber
    from .tts import Speaker

    if not settings.discord_token:
        print("DISCORD_TOKEN is missing. Put your bot token in the .env file (see README).")
        return
    print("Loading speech recognition, redaction and voice (first start downloads models)...", flush=True)
    transcriber = await asyncio.to_thread(
        Transcriber, settings.device, settings.gpu_model, settings.cpu_model, settings.language,
        str(settings.models_dir / "whisper"))
    await asyncio.to_thread(Redactor(settings.spacy_model).warm_up)
    speaker = await asyncio.to_thread(Speaker, settings.models_dir, settings.piper_voice, settings.length_scale)

    bridge = Bridge(settings.app_dir / "bridge", settings.discord_token, settings.text_channel)
    app = BananasApp(settings, bridge, transcriber=transcriber, speaker=speaker)
    await app.start_background()
    from .dashboard import start_dashboard

    dashboard = await start_dashboard(settings, app.store, app)
    stopped = asyncio.Event()

    async def on_event(ev: dict) -> None:
        await app.handle(ev)
        if ev.get("type") in ("bridge_exited", "fatal"):
            stopped.set()

    await bridge.start(on_event)
    try:
        await stopped.wait()
    finally:
        if dashboard:
            await dashboard.stop()
        await app.shutdown()
        await bridge.shutdown()


def _download(settings) -> int:
    """Fetch every model Bananas needs, so the first meeting starts quickly. Safe to run again."""
    import importlib.util
    import subprocess

    ok = True
    settings.models_dir.mkdir(parents=True, exist_ok=True)

    print(f"[1/3] spaCy language model for redaction ({settings.spacy_model})...", flush=True)
    if importlib.util.find_spec(settings.spacy_model):
        print("      already installed")
    else:
        ok &= subprocess.call([sys.executable, "-m", "spacy", "download", settings.spacy_model]) == 0

    print(f"[2/3] Piper voice ({settings.piper_voice})...", flush=True)
    if (settings.models_dir / f"{settings.piper_voice}.onnx").exists():
        print("      already downloaded")
    else:
        try:
            from piper.download_voices import download_voice

            download_voice(settings.piper_voice, settings.models_dir)
        except Exception as exc:
            print(f"      failed: {exc}")
            ok = False

    from .transcribe import cuda_available

    gpu = settings.device == "cuda" or (settings.device == "auto" and cuda_available())
    name = settings.gpu_model if gpu else settings.cpu_model
    print(f"[3/3] Whisper speech model ({name}, {'GPU' if gpu else 'CPU'})...", flush=True)
    try:
        from faster_whisper import download_model

        download_model(name, cache_dir=str(settings.models_dir / "whisper"))
    except Exception as exc:
        print(f"      failed: {exc}")
        ok = False
    print("Models ready." if ok else "Some downloads failed. Check your internet connection and run setup again.")
    return 0 if ok else 1


async def _minutes(settings) -> None:
    from .app import BananasApp

    from .simulate import ConsoleOutput

    app = BananasApp(settings, ConsoleOutput())
    rows = app.store.pending_minutes()
    if not rows:
        print("No meetings are waiting for minutes.")
        return
    await app.start_background()   # also queues the waiting meetings
    await asyncio.sleep(0.5)
    print(f"Writing minutes for {len(rows)} meeting(s)...")
    for row in rows:
        app._schedule_minutes(int(row["id"]), delay=0)
    await app.shutdown()


def main() -> None:
    parser = argparse.ArgumentParser(prog="bananas", description="Bananas, the meeting co-founder")
    sub = parser.add_subparsers(dest="cmd")
    sub.add_parser("run", help="start Bananas (default)")
    d = sub.add_parser("doctor", help="check the setup")
    d.add_argument("--skip-claude", action="store_true", help="don't send a test message to Claude Code")
    s = sub.add_parser("simulate", help="pretend meeting from a script file")
    s.add_argument("script", help="text file with lines like 'Asha: we should try retainers'")
    s.add_argument("--no-voice", action="store_true", help="skip Piper (no .wav files)")
    s.add_argument("--model", help="override the Claude model for this run")
    say = sub.add_parser("say", help="speak text into a .wav file to test the voice")
    say.add_argument("text")
    sub.add_parser("minutes", help="write minutes for meetings still waiting")
    sub.add_parser("download", help="download the speech, voice and redaction models")
    sub.add_parser("dashboard", help="open the meetings dashboard without starting the bot")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args()

    settings = load_settings()
    if ensure_brain(settings):
        print(f"Created your private brain folder at {settings.brain_dir} from brain-template. "
              "Edit agent/identity.md and context/company-brief.md to describe your company.")
    else:
        for name in add_missing_skills(settings):
            print(f"Added the new '{name}' skill to your brain folder ({settings.brain_dir}).")
    _setup_logging(settings, args.verbose)
    cmd = args.cmd or "run"
    try:
        if cmd == "run":
            asyncio.run(_run(settings))
        elif cmd == "doctor":
            from .doctor import doctor

            sys.exit(doctor(settings, skip_claude=args.skip_claude))
        elif cmd == "simulate":
            from .simulate import simulate

            asyncio.run(simulate(settings, args.script, voice=not args.no_voice, model=args.model))
        elif cmd == "say":
            from .tts import Speaker, write_wav

            out = settings.data_dir / "say.wav"
            write_wav(out, Speaker(settings.models_dir, settings.piper_voice, settings.length_scale).to_discord(args.text))
            print(f"Wrote {out}")
        elif cmd == "minutes":
            asyncio.run(_minutes(settings))
        elif cmd == "download":
            sys.exit(_download(settings))
        elif cmd == "dashboard":
            from .dashboard import run_standalone

            asyncio.run(run_standalone(settings))
    except KeyboardInterrupt:
        print("\nBananas stopped.")


if __name__ == "__main__":
    main()
