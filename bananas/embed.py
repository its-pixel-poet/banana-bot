"""Turns text into vectors with a local embedding model served by Ollama on this PC.

Nothing leaves the computer: Ollama listens on 127.0.0.1 and the model runs on your GPU or CPU.
If Ollama isn't running, Bananas keeps working with keyword search only and fills the vectors in
later, once Ollama is back.
"""

from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request
from dataclasses import dataclass

log = logging.getLogger(__name__)


class EmbedError(RuntimeError):
    pass


@dataclass
class EmbedConfig:
    url: str = "http://127.0.0.1:11434"
    model: str = "qwen3-embedding:0.6b"
    # Qwen3 embeddings work best when the search question carries a short instruction.
    query_prefix: str = "Instruct: Given a question from a team meeting, find notes that answer it\nQuery: "
    timeout: float = 30.0


class Embedder:
    """Small Ollama client: POST /api/embed {model, input: [...]} -> {embeddings: [[...], ...]}."""

    def __init__(self, cfg: EmbedConfig | None = None) -> None:
        self.cfg = cfg or EmbedConfig()
        if not self.cfg.url.startswith(("http://127.0.0.1", "http://localhost", "http://[::1]")):
            # The texts are your meetings: only a model on this PC may see them.
            raise EmbedError("The embedding server must be on this PC (127.0.0.1)")

    @property
    def model(self) -> str:
        return self.cfg.model

    def _post(self, path: str, body: dict, timeout: float | None = None) -> dict:
        req = urllib.request.Request(self.cfg.url.rstrip("/") + path, data=json.dumps(body).encode("utf-8"),
                                     headers={"Content-Type": "application/json"}, method="POST")
        # No proxy: the request goes straight to Ollama on this PC.
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(req, timeout=timeout or self.cfg.timeout) as res:
                return json.loads(res.read())
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:300]
            if exc.code == 404 and "not found" in detail.lower():
                raise EmbedError(f"Ollama doesn't have {self.cfg.model} yet. Run: ollama pull {self.cfg.model}") from exc
            raise EmbedError(f"Ollama error {exc.code}: {detail}") from exc
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            raise EmbedError("Ollama isn't running on this PC (start the Ollama app)") from exc

    def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        out: list[list[float]] = []
        for i in range(0, len(texts), 32):
            res = self._post("/api/embed", {"model": self.cfg.model, "input": texts[i:i + 32], "truncate": True})
            vecs = res.get("embeddings") or []
            if len(vecs) != len(texts[i:i + 32]):
                raise EmbedError("Ollama returned the wrong number of vectors")
            out.extend(vecs)
        return out

    def embed_query(self, text: str) -> list[float]:
        return self.embed([self.cfg.query_prefix + text])[0]

    def check(self) -> tuple[bool, str]:
        try:
            dims = len(self.embed(["test"])[0])
            return True, f"{self.cfg.model}, {dims} dimensions"
        except EmbedError as exc:
            return False, str(exc)
