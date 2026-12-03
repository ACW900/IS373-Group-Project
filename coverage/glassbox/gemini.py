"""Talking to Google's Gemini REST API with nothing but the standard library.

Two calls matter for RAG:
  * embeddings:  text -> list of numbers           (models/{m}:batchEmbedContents)
  * generation:  prompt -> streamed answer text    (models/{m}:streamGenerateContent?alt=sse)

Every method makes ONE attempt and raises GeminiError on failure. The retry
policy (waiting out rate limits) lives in pipeline.py so the web page can show
"rate limited, retrying in 6 s" while it waits.
"""
from __future__ import annotations

import json
import math
import re
import urllib.error
import urllib.request
from typing import Iterator

from .config import Settings
from .vectors import normalize

BATCH = 25    # texts per embedding request (each text still counts toward the per-minute quota)


class GeminiError(RuntimeError):
    def __init__(self, message: str, status: int | None = None, retry_after: float | None = None):
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after

    @property
    def retryable(self) -> bool:
        return self.status in (429, 500, 502, 503, 504)


def _parse_http_error(exc: urllib.error.HTTPError) -> GeminiError:
    try:
        payload = json.loads(exc.read().decode("utf-8", "replace"))
        err = payload.get("error", {})
        message = err.get("message") or str(exc)
        retry = None
        for detail in err.get("details", []) or []:
            delay = detail.get("retryDelay")
            if delay:
                m = re.match(r"([\d.]+)s", delay)
                retry = float(m.group(1)) if m else None
    except Exception:  # noqa: BLE001 - error bodies are not always JSON
        message, retry = str(exc), None
    if exc.code == 429 and retry is None:
        retry = 8.0
    return GeminiError(f"Gemini HTTP {exc.code}: {message}", exc.code, retry)


class Gemini:
    def __init__(self, settings: Settings):
        self.s = settings
        self._nested_config = False   # flips to True if the API wants embedContentConfig nesting

    # ---------------- low level ----------------
    def _open(self, url: str, body: dict, timeout: float = 60):
        if not self.s.api_key:
            raise GeminiError("No GEMINI_API_KEY set (add it to .env)")
        req = urllib.request.Request(
            url, data=json.dumps(body).encode("utf-8"), method="POST",
            headers={"Content-Type": "application/json", "x-goog-api-key": self.s.api_key})
        try:
            return urllib.request.urlopen(req, timeout=timeout)
        except urllib.error.HTTPError as exc:
            raise _parse_http_error(exc) from None
        except (urllib.error.URLError, OSError) as exc:
            raise GeminiError(f"Network problem reaching Gemini: {getattr(exc, 'reason', exc)}") from None

    def _post_json(self, url: str, body: dict) -> dict:
        with self._open(url, body) as resp:
            return json.loads(resp.read().decode("utf-8"))

    # ---------------- embeddings ----------------
    @property
    def _uses_task_prefix(self) -> bool:
        # gemini-embedding-2 rejects task_type; the task goes into the text instead.
        return "embedding-2" in self.s.embed_model

    def _request_for(self, text: str, task: str) -> dict:
        model = f"models/{self.s.embed_model}"
        if self._uses_task_prefix:
            prefix = "task: question answering | query: " if task == "RETRIEVAL_QUERY" else "text: "
            return {"model": model, "content": {"parts": [{"text": prefix + text}]},
                    "outputDimensionality": self.s.embed_dim}
        config = {"taskType": task, "outputDimensionality": self.s.embed_dim}
        req = {"model": model, "content": {"parts": [{"text": text}]}}
        if self._nested_config:
            req["embedContentConfig"] = config
        else:
            req.update(config)
        return req

    def embed_batch(self, texts: list[str], task: str) -> list[list[float]]:
        """Embed up to BATCH texts in one request. task: RETRIEVAL_DOCUMENT or RETRIEVAL_QUERY."""
        url = f"{self.s.base_url}{self.s.embed_model}:batchEmbedContents"
        try:
            data = self._post_json(url, {"requests": [self._request_for(t, task) for t in texts]})
        except GeminiError as exc:
            # Google has two request shapes in its docs; try the other one once.
            if exc.status == 400 and not self._nested_config and not self._uses_task_prefix:
                self._nested_config = True
                data = self._post_json(url, {"requests": [self._request_for(t, task) for t in texts]})
            else:
                raise
        items = data.get("embeddings") or [r.get("embedding", {}) for r in data.get("responses", [])]
        vectors = [item.get("values") for item in items]
        if len(vectors) != len(texts) or any(not v for v in vectors):
            raise GeminiError(f"Unexpected embedding response shape: keys={list(data)[:5]}")
        for v in vectors:
            if any(not isinstance(x, (int, float)) or not math.isfinite(x) for x in v):
                raise GeminiError("Embedding contained invalid numbers")
        # gemini-embedding-001 vectors shorter than 3072 must be re-normalized; harmless for others.
        return [normalize([float(x) for x in v]) for v in vectors]

    # ---------------- generation ----------------
    def generate_text(self, system: str, user: str, max_tokens: int = 4096, json_mode: bool = True) -> str:
        """One non-streamed answer (used to extract graph facts as JSON)."""
        url = f"{self.s.base_url}{self.s.chat_model}:generateContent"
        config = {"temperature": 0, "maxOutputTokens": max_tokens}
        if json_mode:
            config["responseMimeType"] = "application/json"
        body = {"systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": [{"text": user}]}],
                "generationConfig": config}
        try:
            data = self._post_json(url, body)
        except GeminiError as exc:
            if exc.status == 400 and json_mode:       # model without JSON mode: ask in plain text
                return self.generate_text(system, user, max_tokens, json_mode=False)
            raise
        parts = []
        for cand in data.get("candidates", []) or []:
            parts += [p.get("text", "") for p in (cand.get("content") or {}).get("parts", []) or [] if not p.get("thought")]
        return "".join(parts)

    def open_stream(self, system: str, user: str, max_tokens: int = 1024):
        """Start a streamed answer. Returns the open HTTP response (retry this part)."""
        url = f"{self.s.base_url}{self.s.chat_model}:streamGenerateContent?alt=sse"
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {"temperature": 0.2, "maxOutputTokens": max_tokens},
        }
        return self._open(url, body, timeout=90)

    @staticmethod
    def iter_stream(resp) -> Iterator[dict]:
        """Yield {"text": ...} pieces, then a final {"usage": ..., "finish": ...}."""
        usage, finish = None, None
        with resp:
            for raw in resp:
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                payload = json.loads(line[5:].strip())
                usage = payload.get("usageMetadata") or usage
                for cand in payload.get("candidates", []) or []:
                    finish = cand.get("finishReason") or finish
                    for part in (cand.get("content") or {}).get("parts", []) or []:
                        if part.get("text") and not part.get("thought"):
                            yield {"text": part["text"]}
                if "error" in payload:
                    raise GeminiError(f"Gemini stream error: {payload['error'].get('message')}")
        yield {"usage": usage, "finish": finish}
