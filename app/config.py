"""Settings. Values come from the .env file in the project root.

The .env file is re-read on every access, so keys added while the server is
running take effect without a restart.
"""
import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env", override=True)

# Where meetings and voice samples are stored. Set MOM_DATA_DIR in .env to a
# folder inside Google Drive for desktop (e.g. G:\My Drive\Notetaker) to keep
# everything in Google Drive. Read once at startup: restart the app after changing it.
DATA = Path(os.getenv("MOM_DATA_DIR", "").strip() or (ROOT / "data"))
TEAM_DIR = DATA / "team"
MEETINGS_DIR = DATA / "meetings"
# AI model files stay on this computer (large, and not worth syncing).
MODELS_DIR = ROOT / "models"
for _d in (DATA, TEAM_DIR, MEETINGS_DIR, MODELS_DIR):
    _d.mkdir(parents=True, exist_ok=True)


def env(name: str, default: str = "") -> str:
    load_dotenv(ROOT / ".env", override=True)
    return os.getenv(name, default).strip()


def groq_key() -> str:
    return env("GROQ_API_KEY")


def gemini_key() -> str:
    return env("GEMINI_API_KEY")


def hf_token() -> str:
    return env("HF_TOKEN")


def whisper_models() -> list[str]:
    """In order of preference. Each has its own free daily allowance on Groq
    (100 requests/day each, checked 2026-12-21)."""
    return [m.strip() for m in env("GROQ_WHISPER_MODELS",
                                   "whisper-large-v3,whisper-large-v3-turbo").split(",") if m.strip()]


def whisper_language() -> str | None:
    # Auto-detect by default. Tested 2026-12-21: forcing "ur" makes Whisper
    # translate English speech into (wrong) Urdu, e.g. "everyone" -> "jamhooriyon".
    # Audio is sent in short pieces so detection can follow language switches.
    val = env("WHISPER_LANGUAGE", "")
    return val or None


def transcriber() -> str:
    """Who writes the final transcript: "gemini" (default; far better on Urdu and mixed
    Urdu/English, checked against Whisper) or "whisper" (the older method)."""
    return env("TRANSCRIBER", "gemini").lower()


def _model_list(name: str, default: str) -> list[str]:
    return [m.strip() for m in env(name, default).split(",") if m.strip()]


def gemini_models() -> list[str]:
    """For notes and fact-checking: best first, fallbacks after."""
    # Measured 2026-12-21 on the free tier: the bigger models were often busy
    # (503), out of quota (429) or hung for minutes (3.8); the lite models
    # answered in 2-3 s. Busy models fail fast, so they are tried first; the
    # slow-hanging one is last.
    return _model_list("GEMINI_MODELS",
                       "gemini-3.5-flash,gemini-3.6-flash,gemini-3.7-flash,"
                       "gemini-3.5-flash-lite,gemini-3.1-flash-lite,gemini-3.8-flash")


def gemini_fast_models() -> list[str]:
    """For Roman Urdu conversion: fast models first."""
    return _model_list("GEMINI_FAST_MODELS",
                       "gemini-3.1-flash-lite,gemini-3.5-flash-lite,gemini-3.5-flash")


def speaker_threshold() -> float:
    return float(env("SPEAKER_MATCH_THRESHOLD", "0.45"))


def live_chunk_seconds() -> int:
    return int(env("LIVE_CHUNK_SECONDS", "90"))
