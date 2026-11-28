"""Entry point.

  python -m bananas            start Bananas (Discord bot + everything else)
  python -m bananas doctor     check that every part works before your first call
  python -m bananas simulate   run a pretend meeting from a text file, no Discord needed
  python -m bananas say TEXT   speak TEXT with Bananas' voice into a .wav file
  python -m bananas download   fetch the speech, voice and redaction models
  python -m bananas minutes    write minutes for meetings still waiting (e.g. after a usage limit)
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys

from .config import ensure_brain, load_settings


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
    from .tts import load_speaker

    if not settings.discord_token:
        print("DISCORD_TOKEN is missing. Put your bot token in the .env file (see README).")
        return
    print("Loading speech recognition, redaction and voice (first start downloads models)...", flush=True)
    transcriber = await asyncio.to_thread(
        Transcriber, settings.device, settings.gpu_model, settings.cpu_model, settings.language,
        str(settings.models_dir / "whisper"), settings.beam_size)
    await asyncio.to_thread(Redactor(settings.spacy_model).warm_up)
    speaker = await asyncio.to_thread(load_speaker, settings)
    print(f"Voice: {speaker.label}", flush=True)

    bridge = Bridge(settings.app_dir / "bridge", settings.discord_token, settings.text_channel)
    app = BananasApp(settings, bridge, transcriber=transcriber, speaker=speaker)
    await app.start_background()
    stopped = asyncio.Event()

    async def on_event(ev: dict) -> None:
        await app.handle(ev)
        if ev.get("type") in ("bridge_exited", "fatal"):
            stopped.set()

    await bridge.start(on_event)
    try:
        await stopped.wait()
    finally:
        await app.shutdown()
        await bridge.shutdown()


# Kokoro-82M ONNX files from the kokoro-onnx project's release, checked against these SHA-256 hashes.
_KOKORO_FILES = {
    "kokoro-v1.0.onnx": "7d5df8ecf7d4b1878015a32686053fd0eebe2bc377234608764cc0ef3636a6c5",
    "kokoro-v1.0.int8.onnx": "6e742170d309016e5891a994e1ce1559c702a2ccd0075e67ef7157974f6406cb",
    "voices-v1.0.bin": "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d",
}


def _sha256(path) -> str:
    import hashlib

    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _download_kokoro(settings) -> bool:
    import urllib.request

    from .tts import KOKORO_RELEASE, KOKORO_VOICES

    folder = settings.models_dir / "kokoro"
    folder.mkdir(parents=True, exist_ok=True)
    ok = True
    for name in (settings.kokoro_model, KOKORO_VOICES):
        dest = folder / name
        expected = _KOKORO_FILES.get(name)
        if dest.exists() and (expected is None or _sha256(dest) == expected):
            print(f"      {name}: already downloaded")
            continue
        tmp = dest.with_suffix(dest.suffix + ".part")
        try:
            urllib.request.urlretrieve(f"{KOKORO_RELEASE}/{name}", tmp)
            if expected and _sha256(tmp) != expected:
                raise ValueError("the file's checksum doesn't match, so it was not used")
            tmp.replace(dest)
            print(f"      {name}: downloaded")
        except Exception as exc:
            tmp.unlink(missing_ok=True)
            print(f"      {name} failed: {exc}. Bananas will use the Piper voice until this works.")
            ok = False
    return ok


def _download(settings) -> int:
    """Fetch every model Bananas needs, so the first meeting starts quickly. Safe to run again."""
    import importlib.util
    import subprocess

    ok = True
    settings.models_dir.mkdir(parents=True, exist_ok=True)

    print(f"[1/4] spaCy language model for redaction ({settings.spacy_model})...", flush=True)
    if importlib.util.find_spec(settings.spacy_model):
        print("      already installed")
    else:
        ok &= subprocess.call([sys.executable, "-m", "spacy", "download", settings.spacy_model]) == 0

    print(f"[2/4] Piper voice, the backup voice ({settings.piper_voice})...", flush=True)
    if (settings.models_dir / f"{settings.piper_voice}.onnx").exists():
        print("      already downloaded")
    else:
        try:
            from piper.download_voices import download_voice

            download_voice(settings.piper_voice, settings.models_dir)
        except Exception as exc:
            print(f"      failed: {exc}")
            ok = False

    print(f"[3/4] Kokoro voice ({settings.kokoro_model}, about 340 MB)...", flush=True)
    ok &= _download_kokoro(settings)

    from .transcribe import cuda_available

    gpu = settings.device == "cuda" or (settings.device == "auto" and cuda_available())
    name = settings.gpu_model if gpu else settings.cpu_model
    print(f"[4/4] Whisper speech model ({name}, {'GPU' if gpu else 'CPU'})...", flush=True)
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
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args()

    settings = load_settings()
    if ensure_brain(settings):
        print(f"Created your private brain folder at {settings.brain_dir} from brain-template. "
              "Edit agent/identity.md and context/company-brief.md to describe your company.")
    _setup_logging(settings, args.verbose)
    cmd = args.cmd or "run"
    if cmd != "download" and any((settings.models_dir / "whisper").glob("models--*")):
        # The models are already on this PC, so stop the Hugging Face library checking online for updates.
        # Only "download" (run by setup) goes online; speech, voice and redaction then run fully offline.
        os.environ.setdefault("HF_HUB_OFFLINE", "1")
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
            from .tts import load_speaker, write_wav

            out = settings.data_dir / "say.wav"
            write_wav(out, load_speaker(settings).to_discord(args.text))
            print(f"Wrote {out}")
        elif cmd == "minutes":
            asyncio.run(_minutes(settings))
        elif cmd == "download":
            sys.exit(_download(settings))
    except KeyboardInterrupt:
        print("\nBananas stopped.")


if __name__ == "__main__":
    main()
