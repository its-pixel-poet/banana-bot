"""A pretend meeting without Discord: feeds lines from a text file through the real pipeline
(redaction, storage, wake phrase, Claude Code, voice, minutes). Good for checking the setup
and for tuning the agent's personality files.

Script format, one line per utterance:
    Asha: I think we should charge per video.
    Ravi: Bananas, what do you think about per-video pricing?
    # comments and blank lines are ignored
"""

from __future__ import annotations

import asyncio
import re
from datetime import timedelta
from pathlib import Path

from .store import now


class ConsoleOutput:
    """Prints what would go to Discord, and writes spoken answers to .wav files."""

    def __init__(self, wav_dir: Path | None = None) -> None:
        self.wav_dir = wav_dir
        self.audio: dict[str, bytearray] = {}

    async def reply(self, req: str, text: str) -> None:
        print(f"\n[reply] {text}\n", flush=True)

    async def post(self, channel_id, text: str) -> None:
        print(f"[discord] {text}", flush=True)

    async def play_start(self, answer_id: str) -> None:
        self.audio[answer_id] = bytearray()

    async def play_chunk(self, answer_id: str, pcm: bytes) -> None:
        self.audio.setdefault(answer_id, bytearray()).extend(pcm)

    async def play_end(self, answer_id: str) -> None:
        pcm = self.audio.pop(answer_id, b"")
        if self.wav_dir and pcm:
            from .tts import write_wav

            self.wav_dir.mkdir(parents=True, exist_ok=True)
            path = self.wav_dir / f"{answer_id}.wav"
            write_wav(path, bytes(pcm))
            print(f"[voice] spoken answer saved to {path}", flush=True)

    async def stop_audio(self) -> None:
        print("[voice] stopped", flush=True)

    async def leave(self) -> None:
        print("[discord] Bananas left the voice channel", flush=True)


async def simulate(settings, script: str, voice: bool = True, model: str | None = None) -> None:
    from .app import BananasApp

    if model:
        settings.live_model = model
        settings.minutes_model = model
        settings.view_model = model
    speaker = None
    if voice:
        from .tts import Speaker

        speaker = Speaker(settings.models_dir, settings.piper_voice, settings.length_scale)
    out = ConsoleOutput(settings.data_dir / "simulate")
    app = BananasApp(settings, out, speaker=speaker)
    await app.start_background()
    await asyncio.sleep(1.0)   # let the MCP server come up

    lines = []
    for raw in Path(script).read_text(encoding="utf-8").splitlines():
        raw = raw.strip()
        if not raw or raw.startswith("#"):
            continue
        m = re.match(r"^([^:]{1,40}):\s*(.+)$", raw)
        if m:
            lines.append((m.group(1).strip(), m.group(2).strip()))
    speakers = sorted({s for s, _ in lines})
    members = [{"id": f"sim-{i}", "name": n} for i, n in enumerate(speakers)]
    ids = {mem["name"]: mem["id"] for mem in members}
    await app.handle({"type": "joined", "req": "sim", "guild_name": "Simulation",
                      "voice_channel": {"id": "v", "name": "simulated-call"}, "text_channel_id": "t",
                      "members": members})
    t = now()
    for speaker_name, text in lines:
        t += timedelta(seconds=6)
        await app.add_line(ids[speaker_name], speaker_name, text, t, t + timedelta(seconds=5))
        await asyncio.sleep(0.05)
        # wait for any answer this line triggered, like a real pause in conversation
        await asyncio.sleep(0.2)
        while app._answer_lock.locked():
            await asyncio.sleep(0.2)
    await app.end_meeting(reason="simulation finished")
    await app.shutdown()
    print(f"\nEverything from this meeting is in the local database: {settings.data_dir / 'bananas.db'}")
