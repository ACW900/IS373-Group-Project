"""Settings, read from environment variables or a local .env file.

The API key stays on the server. The browser never sees it.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
CORPORA = DATA / "corpora"


def load_dotenv(path: Path = ROOT / ".env") -> None:
    """Tiny .env reader: KEY=VALUE lines, # comments. Real env vars win."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


@dataclass(frozen=True)
class Settings:
    api_key: str
    embed_model: str
    chat_model: str
    embed_dim: int
    port: int
    base_url: str = "https://generativelanguage.googleapis.com/v1beta/models/"
    embed_per_minute: int = 90   # free tier counts EVERY text as one request (limit 100/min)
    chat_per_minute: int = 10    # graph extraction calls per minute (free tier is small)

    @property
    def has_key(self) -> bool:
        return bool(self.api_key)


def read_api_key() -> str:
    """GEMINI_API_KEY_FILE (a mounted secret file) wins over GEMINI_API_KEY.
    On the server the key lives only in a root-owned file, never in an environment
    variable, so `docker inspect` and the container's process environment don't show it."""
    path = os.environ.get("GEMINI_API_KEY_FILE", "").strip()
    if path:
        try:
            return Path(path).read_text(encoding="utf-8").strip()
        except OSError:
            return ""   # missing or unreadable: run in offline mode rather than crash
    return os.environ.get("GEMINI_API_KEY", "").strip()


def get_settings() -> Settings:
    load_dotenv()
    return Settings(
        api_key=read_api_key(),
        embed_model=os.environ.get("GEMINI_EMBED_MODEL", "gemini-embedding-001"),
        chat_model=os.environ.get("GEMINI_CHAT_MODEL", "gemini-3.5-flash-lite"),
        embed_dim=int(os.environ.get("GEMINI_EMBED_DIM", "768")),
        port=int(os.environ.get("PORT", "8000")),
        # only change this for tests (tests/fake_gemini.py)
        base_url=os.environ.get("GEMINI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/models/"),
        embed_per_minute=int(os.environ.get("GEMINI_EMBED_PER_MINUTE", "90")),
        chat_per_minute=int(os.environ.get("GEMINI_CHAT_PER_MINUTE", "10")),
    )
