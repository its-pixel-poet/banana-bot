"""Text-to-speech, local and offline: Kokoro (default) or Piper, output as 48 kHz stereo PCM for Discord."""

from __future__ import annotations

import logging
import re
import wave
from pathlib import Path

import numpy as np

log = logging.getLogger(__name__)

DISCORD_RATE = 48000


def clean_for_speech(text: str) -> str:
    """Strips markdown and symbols a voice would read out literally."""
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)          # links -> their text
    text = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s+", "", text, flags=re.M)  # list markers
    text = re.sub(r"[*_#`>|~]", "", text)
    text = text.replace("₹", " rupees ").replace("&", " and ").replace("%", " percent")
    text = re.sub(r"<([A-Z_]+)_(\d+)>", lambda m: m.group(1).lower().replace("_", " ") + " " + m.group(2), text)
    return re.sub(r"\s+", " ", text).strip()


def to_discord_pcm(samples: np.ndarray, rate: int) -> bytes:
    """Mono float32 [-1, 1] at any rate -> 48 kHz stereo signed 16-bit little-endian."""
    if samples.size == 0:
        return b""
    n_out = int(round(samples.size * DISCORD_RATE / rate))
    x_old = np.linspace(0.0, 1.0, num=samples.size, endpoint=False)
    x_new = np.linspace(0.0, 1.0, num=n_out, endpoint=False)
    resampled = np.interp(x_new, x_old, samples)
    pcm = (np.clip(resampled, -1.0, 1.0) * 32767).astype("<i2")
    return np.repeat(pcm, 2).tobytes()


class Speaker:
    def __init__(self, models_dir: Path, voice: str, length_scale: float = 0.95) -> None:
        from piper import PiperVoice
        from piper.config import SynthesisConfig

        model = models_dir / f"{voice}.onnx"
        if not model.exists():
            raise FileNotFoundError(
                f"Piper voice {model} not found. Run setup again, or: "
                f"python -m piper.download_voices --download-dir models {voice}"
            )
        self.voice = PiperVoice.load(str(model))
        self.syn = SynthesisConfig(length_scale=length_scale)

    def synthesize(self, text: str) -> tuple[np.ndarray, int]:
        chunks = list(self.voice.synthesize(clean_for_speech(text), syn_config=self.syn))
        if not chunks:
            return np.zeros(0, dtype=np.float32), 22050
        rate = chunks[0].sample_rate
        audio = np.concatenate([c.audio_float_array.astype(np.float32).reshape(-1) for c in chunks])
        return audio, rate

    def to_discord(self, text: str) -> bytes:
        audio, rate = self.synthesize(text)
        # A short pause after each sentence sounds more natural.
        audio = np.concatenate([audio, np.zeros(int(rate * 0.12), dtype=np.float32)])
        return to_discord_pcm(audio, rate)


class KokoroSpeaker:
    """Kokoro-82M (Apache 2.0) through ONNX Runtime on the CPU. Fully offline: the model and voices are two
    local files downloaded once by setup, and nothing here opens a network connection."""

    name = "Kokoro"

    def __init__(self, models_dir: Path, model: str = "kokoro-v1.0.onnx", voice: str = "af_heart",
                 speed: float = 1.05) -> None:
        from kokoro_onnx import Kokoro

        model_path, voices_path = models_dir / "kokoro" / model, models_dir / "kokoro" / KOKORO_VOICES
        missing = [p for p in (model_path, voices_path) if not p.exists()]
        if missing:
            raise FileNotFoundError(f"Kokoro file {missing[0]} not found. Run setup again (it downloads it once).")
        self.kokoro = Kokoro(str(model_path), str(voices_path))
        if voice not in self.kokoro.get_voices():
            raise ValueError(f"Kokoro has no voice {voice!r}. Try af_heart, af_bella, am_michael or bf_emma.")
        self.voice, self.speed = voice, speed
        self.label = f"Kokoro {voice}"
        self.synthesize("Ready.")   # first call is slower; do it at start-up, not during the first answer

    def synthesize(self, text: str) -> tuple[np.ndarray, int]:
        text = clean_for_speech(text)
        if not text:
            return np.zeros(0, dtype=np.float32), KOKORO_RATE
        audio, rate = self.kokoro.create(text, voice=self.voice, speed=self.speed, lang="en-us")
        return audio.astype(np.float32).reshape(-1), rate

    def to_discord(self, text: str) -> bytes:
        audio, rate = self.synthesize(text)
        audio = np.concatenate([audio, np.zeros(int(rate * 0.12), dtype=np.float32)])
        return to_discord_pcm(audio, rate)


KOKORO_RATE = 24000
KOKORO_VOICES = "voices-v1.0.bin"
KOKORO_RELEASE = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0"


def load_speaker(settings):
    """The voice from config.toml: Kokoro by default, Piper if Kokoro isn't available."""
    if settings.tts_engine == "kokoro":
        try:
            return KokoroSpeaker(settings.models_dir, settings.kokoro_model, settings.kokoro_voice,
                                 settings.kokoro_speed)
        except Exception as exc:
            log.warning("Kokoro voice unavailable (%s). Using the Piper voice instead.", exc)
    speaker = Speaker(settings.models_dir, settings.piper_voice, settings.length_scale)
    speaker.label = f"Piper {settings.piper_voice}"
    return speaker


def write_wav(path: Path, pcm48k_stereo: bytes) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(DISCORD_RATE)
        w.writeframes(pcm48k_stereo)


class SentenceSplitter:
    """Collects streamed text and releases whole sentences as soon as they're complete."""

    _END = re.compile(r"(.+?[.!?])(\s+|$)", re.S)

    _CLAUSE = re.compile(r"([^.!?]+?[,;:])\s+", re.S)

    def __init__(self, min_chars: int = 18, first_clause_words: int = 0) -> None:
        self.buf = ""
        self.min_chars = min_chars
        # Release the opening clause ("Charging per project makes sense,") on its own so the voice can start
        # sooner. 0 turns this off.
        self.first_clause_words = first_clause_words
        self._started = False

    def feed(self, delta: str) -> list[str]:
        self.buf += delta
        out: list[str] = []
        if self.first_clause_words and not self._started:
            m = self._CLAUSE.match(self.buf)
            if m and len(m.group(1).split()) >= self.first_clause_words:
                out.append(m.group(1).strip())
                self.buf = self.buf[m.end():]
        while True:
            m = self._END.match(self.buf)
            if not m or not m.group(2):   # need the whitespace after the stop to be sure
                break
            sentence = m.group(1).strip()
            if len(sentence) < self.min_chars and len(self.buf) > m.end():
                # Very short sentence: merge with the next one ("Yes. Do it." reads better joined).
                nxt = self._END.match(self.buf, m.end())
                if not nxt or not nxt.group(2):
                    break
                sentence = (sentence + " " + nxt.group(1).strip()).strip()
                self.buf = self.buf[nxt.end():]
            else:
                self.buf = self.buf[m.end():]
            out.append(sentence)
        if out:
            self._started = True
        return out

    def flush(self) -> list[str]:
        rest = self.buf.strip()
        self.buf = ""
        return [rest] if rest else []
