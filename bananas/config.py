"""Loads config.toml and .env into one settings object."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent


def _load_env(path: Path) -> None:
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


@dataclass
class Settings:
    app_dir: Path
    discord_token: str
    text_channel: str
    post_live_transcript: bool
    brain_dir: Path
    wake_words: list[str]
    keep_terms: list[str]
    claude_command: str
    live_model: str
    live_effort: str
    minutes_model: str
    minutes_effort: str
    view_model: str
    view_effort: str
    device: str
    gpu_model: str
    cpu_model: str
    language: str | None
    spacy_model: str
    always_redact: list[str]
    piper_voice: str
    length_scale: float
    data_dir: Path
    mcp_port: int
    models_dir: Path = field(default_factory=lambda: APP_DIR / "models")
    ollama_url: str = "http://127.0.0.1:11434"
    embed_model: str = "qwen3-embedding:0.6b"
    knowledge_top_k: int = 8
    doc_extract_chars: int = 40000
    long_meeting_minutes: int = 45
    # Tasks Bananas does after a call (see [tasks] in config.example.toml).
    tasks_enabled: bool = True
    tasks_auto_run: bool = True
    task_model: str = "sonnet"
    task_effort: str = "medium"
    task_max_per_meeting: int = 3
    task_max_turns: int = 20
    task_max_minutes: int = 10
    task_max_usage: int = 60      # percent of the 5-hour window; above it tasks wait for the reset


def _path(value: str, base: Path) -> Path:
    p = Path(value).expanduser()
    return p if p.is_absolute() else (base / p).resolve()


def load_settings(app_dir: Path = APP_DIR) -> Settings:
    _load_env(app_dir / ".env")
    cfg_path = app_dir / "config.toml"
    if not cfg_path.exists():
        cfg_path = app_dir / "config.example.toml"
    cfg = tomllib.loads(cfg_path.read_text(encoding="utf-8"))
    d, a, c = cfg.get("discord", {}), cfg.get("agent", {}), cfg.get("claude", {})
    t, r, v = cfg.get("transcription", {}), cfg.get("redaction", {}), cfg.get("voice", {})
    s, m, k = cfg.get("storage", {}), cfg.get("mcp", {}), cfg.get("knowledge", {})
    tk = cfg.get("tasks", {})
    return Settings(
        app_dir=app_dir,
        discord_token=os.environ.get("DISCORD_TOKEN", ""),
        text_channel=d.get("text_channel", "bananas"),
        post_live_transcript=bool(d.get("post_live_transcript", True)),
        brain_dir=_path(a.get("brain_dir", "brain"), app_dir),
        wake_words=[w.lower() for w in a.get("wake_words", ["bananas"])],
        keep_terms=list(a.get("keep_terms", ["Bananas"])),
        claude_command=c.get("command", ""),
        live_model=c.get("live_model", "sonnet"),
        live_effort=c.get("live_effort", "low"),
        minutes_model=c.get("minutes_model", "opus"),
        minutes_effort=c.get("minutes_effort", "medium"),
        view_model=c.get("view_model", "opus"),
        view_effort=c.get("view_effort", "medium"),
        device=t.get("device", "auto"),
        gpu_model=t.get("gpu_model", "large-v3-turbo"),
        cpu_model=t.get("cpu_model", "small"),
        language=(t.get("language") or None),
        spacy_model=r.get("spacy_model", "en_core_web_lg"),
        always_redact=list(r.get("always_redact", [])),
        piper_voice=v.get("piper_voice", "en_US-lessac-medium"),
        length_scale=float(v.get("length_scale", 0.95)),
        data_dir=_path(s.get("data_dir", "data"), app_dir),
        mcp_port=int(m.get("port", 8765)),
        ollama_url=k.get("ollama_url", "http://127.0.0.1:11434"),
        embed_model=k.get("embed_model", "qwen3-embedding:0.6b"),
        knowledge_top_k=int(k.get("top_k", 8)),
        doc_extract_chars=int(k.get("doc_extract_chars", 40000)),
        long_meeting_minutes=int(k.get("long_meeting_minutes", 45)),
        tasks_enabled=bool(tk.get("enabled", True)),
        tasks_auto_run=bool(tk.get("auto_run", True)),
        task_model=tk.get("model", "sonnet"),
        task_effort=tk.get("effort", "medium"),
        task_max_per_meeting=max(0, int(tk.get("max_per_meeting", 3))),
        task_max_turns=max(3, int(tk.get("max_turns", 20))),
        task_max_minutes=max(2, int(tk.get("max_minutes", 10))),
        task_max_usage=max(5, min(100, int(tk.get("max_usage", 60)))),
    )


def ensure_brain(settings: Settings, app_dir: Path = APP_DIR) -> bool:
    """Create the private brain folder from the public template on first run. Returns True if created.

    The brain folder holds your company's details, so it is git-ignored and never leaves this PC."""
    import shutil

    if (settings.brain_dir / "CLAUDE.md").exists():
        return False
    template = app_dir / "brain-template"
    shutil.copytree(template, settings.brain_dir, dirs_exist_ok=True)
    return True


def add_missing_skills(settings: Settings, app_dir: Path = APP_DIR) -> list[str]:
    """Copies skills that are new in brain-template/ (e.g. do-task) into an existing brain folder.
    Skills you already have are never touched, so your own edits stay. Returns the names added."""
    import shutil

    src = app_dir / "brain-template" / ".claude" / "skills"
    dst = settings.brain_dir / ".claude" / "skills"
    if not src.is_dir() or not (settings.brain_dir / "CLAUDE.md").exists():
        return []
    added = []
    for skill in sorted(p for p in src.iterdir() if p.is_dir()):
        if not (dst / skill.name).exists():
            shutil.copytree(skill, dst / skill.name)
            added.append(skill.name)
    return added
