"""Speech-to-text with faster-whisper, running locally on the GPU (or CPU)."""

from __future__ import annotations

import logging
import os
import sys
import time

from pathlib import Path

import numpy as np

log = logging.getLogger(__name__)

# Whisper's habit of inventing these on near-silent clips.
_HALLUCINATIONS = {
    "thank you.", "thanks for watching!", "thank you for watching.", "you", "bye.", ".",
    "thanks for watching.", "subtitles by the amara.org community",
}


def _add_cuda_dlls() -> None:
    """On Windows, the CUDA libraries installed by setup (nvidia-cublas-cu12, nvidia-cudnn-cu12) live in
    site-packages/nvidia/*/bin. Tell Windows to look there so the GPU works without a CUDA install."""
    if sys.platform != "win32":
        return
    try:
        import nvidia  # namespace package from the pip wheels
    except ImportError:
        return
    for root in getattr(nvidia, "__path__", []):
        for bin_dir in Path(root).glob("*/bin"):
            os.add_dll_directory(str(bin_dir))
            os.environ["PATH"] = str(bin_dir) + os.pathsep + os.environ.get("PATH", "")


_add_cuda_dlls()


def cuda_available() -> bool:
    try:
        import ctranslate2

        return ctranslate2.get_cuda_device_count() > 0
    except Exception:
        return False


class Transcriber:
    def __init__(self, device: str = "auto", gpu_model: str = "large-v3-turbo",
                 cpu_model: str = "small", language: str | None = None,
                 download_root: str | None = None, beam_size: int = 5) -> None:
        from faster_whisper import WhisperModel

        use_gpu = device == "cuda" or (device == "auto" and cuda_available())
        self.device = "cuda" if use_gpu else "cpu"
        self.model_name = gpu_model if use_gpu else cpu_model
        compute = "int8_float16" if use_gpu else "int8"
        log.info("Loading Whisper %s on %s (%s)", self.model_name, self.device, compute)
        t = time.time()
        try:
            self.model = WhisperModel(self.model_name, device=self.device, compute_type=compute,
                                      download_root=download_root)
        except Exception as exc:
            if not use_gpu:
                raise
            log.warning("Whisper could not use the GPU (%s). Falling back to the CPU, which is slower.", exc)
            self.device, self.model_name = "cpu", cpu_model
            self.model = WhisperModel(cpu_model, device="cpu", compute_type="int8", download_root=download_root)
        log.info("Whisper ready in %.1fs", time.time() - t)
        self.language = language
        self.beam_size = beam_size
        self.hotwords = "Bananas"

    def set_hotwords(self, words: list[str]) -> None:
        self.hotwords = ", ".join(dict.fromkeys(w for w in words if w))

    def transcribe(self, pcm16k: np.ndarray) -> str:
        """pcm16k: float32 mono samples at 16 kHz in [-1, 1]."""
        if pcm16k.size < 16000 * 0.3:
            return ""
        segments, _info = self.model.transcribe(
            pcm16k,
            language=self.language,
            beam_size=self.beam_size,
            vad_filter=True,
            vad_parameters={"min_silence_duration_ms": 500},
            condition_on_previous_text=False,
            hotwords=self.hotwords,
            no_speech_threshold=0.6,
        )
        text = " ".join(s.text.strip() for s in segments if s.no_speech_prob < 0.8).strip()
        if text.lower() in _HALLUCINATIONS:
            return ""
        return text


def pcm16_to_float(pcm: bytes) -> np.ndarray:
    return np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
