"""Speech-to-text through Groq's free Whisper API.

Returns words with timestamps plus Whisper's own confidence signals, so that
later steps can flag unclear audio instead of trusting every word.
"""
import re
import time
from pathlib import Path
from typing import Callable

from groq import Groq, RateLimitError, APIStatusError

from . import config

# Whisper confidence thresholds (same values Whisper itself uses for fallback)
LOW_LOGPROB = -1.0          # below this, the model was guessing
HIGH_NO_SPEECH = 0.6        # above this, the model thinks there was no speech
REPETITIVE = 2.4            # compression ratio above this = repeated/looping text

# Phrases Whisper is known to invent on silence or noise (video-subtitle
# habits). A segment is dropped only if it is short and contains one of these,
# so a real sentence that happens to use the words is kept.
KNOWN_HALLUCINATIONS = (
    "thanks for watching", "thank you for watching", "please subscribe", "like and subscribe",
    "subtitles by", "amara.org", "سبسکرائب کریں", "دیکھنے کا شکریہ",
)


# Labels Whisper writes for non-speech sounds. Always dropped.
SOUND_LABEL = re.compile(r"^\s*[\[(].*[\])]\s*$|^\s*[♪♫]+\s*$")
# Words Whisper invents in silence. Only dropped right at the edge of a stretch
# of audio (where it invents them); a real mid-sentence use is kept.
EDGE_HALLUCINATIONS = {"موسیقی", "موسیقى"}


def is_filler(word: str) -> bool:
    return bool(SOUND_LABEL.match(word))


def is_edge_hallucination(word: str) -> bool:
    return word.strip().strip(".,!?؟۔،") in EDGE_HALLUCINATIONS


class TranscriptionUnavailable(RuntimeError):
    pass


def _client() -> Groq:
    key = config.groq_key()
    if not key:
        raise TranscriptionUnavailable("GROQ_API_KEY is not set in .env")
    return Groq(api_key=key, max_retries=0, timeout=300)


# model -> time.monotonic() until which it is out of free quota
_exhausted: dict[str, float] = {}
MAX_TOTAL_WAIT = 12 * 3600   # give up after waiting this long for free quota


def transcribe_file(path: Path, offset: float = 0.0, prompt: str | None = None,
                    on_wait: Callable[[str], None] | None = None,
                    language: str | None = "config") -> dict:
    """Transcribe one audio file (<= ~10 min). Times are shifted by `offset`.

    language: "en"/"ur" to state it, None to let Whisper detect it,
    "config" (default) to use WHISPER_LANGUAGE from .env.

    Each Whisper model on Groq has its own free daily allowance; when one runs
    out the next is used, and only if all are out does it wait.

    Returns {"words": [...], "segments": [...]} where each segment carries
    `unclear` / `drop` flags and each word carries its segment index.
    """
    client = _client()
    data = path.read_bytes()
    kwargs = dict(
        file=(path.name, data),
        response_format="verbose_json",
        timestamp_granularities=["word", "segment"],
        temperature=0.0,
    )
    lang = config.whisper_language() if language == "config" else language
    if lang:
        kwargs["language"] = lang
    if prompt:
        kwargs["prompt"] = prompt[:800]

    models = config.whisper_models()
    waited, errors_5xx = 0.0, 0
    while True:
        now = time.monotonic()
        ready = [m for m in models if _exhausted.get(m, 0) <= now]
        if not ready:
            wait = min(_exhausted[m] for m in models) - now + 1
            if waited + wait > MAX_TOTAL_WAIT:
                raise RuntimeError("Free speech-to-text allowance used up for today. "
                                   "Click 'Process again' later.")
            if on_wait:
                at = time.strftime("%H:%M", time.localtime(time.time() + wait))
                on_wait(f"Free speech-to-text limit reached; continuing automatically at about {at}. "
                        "Keep the app running.")
            chunk = min(wait, 300)
            time.sleep(chunk)
            waited += chunk
            continue
        model = ready[0]
        try:
            resp = client.audio.transcriptions.create(model=model, **kwargs)
            break
        except RateLimitError as e:
            wait = _retry_after(e, default=60.0)
            if wait <= 90:          # per-minute limit: just wait a moment
                if on_wait:
                    on_wait(f"Speech service busy, waiting {int(wait)}s…")
                time.sleep(wait)
                waited += wait
            else:                   # hourly/daily limit: switch model
                _exhausted[model] = time.monotonic() + wait
        except APIStatusError as e:
            if e.status_code >= 500 and errors_5xx < 5:
                errors_5xx += 1
                time.sleep(5 * errors_5xx)
                continue
            raise
        except Exception:
            # network drop: retry a few times
            errors_5xx += 1
            if errors_5xx > 5:
                raise
            time.sleep(10)

    d = resp.model_dump() if hasattr(resp, "model_dump") else dict(resp)
    segments = []
    for s in d.get("segments") or []:
        text = (s.get("text") or "").strip()
        lp = s.get("avg_logprob", 0.0) or 0.0
        nsp = s.get("no_speech_prob", 0.0) or 0.0
        cr = s.get("compression_ratio", 0.0) or 0.0
        low = text.lower()
        drop = (nsp > HIGH_NO_SPEECH and lp < LOW_LOGPROB) or not text \
            or (len(text.split()) <= 8 and any(h in low for h in KNOWN_HALLUCINATIONS))
        unclear = lp < LOW_LOGPROB or cr > REPETITIVE or nsp > HIGH_NO_SPEECH
        segments.append({
            "start": float(s["start"]) + offset, "end": float(s["end"]) + offset,
            "text": text, "avg_logprob": lp, "no_speech_prob": nsp,
            "compression_ratio": cr, "unclear": bool(unclear), "drop": bool(drop),
        })

    words = []
    for w in d.get("words") or []:
        start, end = float(w["start"]) + offset, float(w["end"]) + offset
        mid = (start + end) / 2
        seg_idx = next((i for i, s in enumerate(segments)
                        if s["start"] - 0.05 <= mid <= s["end"] + 0.05), None)
        words.append({"word": (w.get("word") or "").strip(),
                      "start": start, "end": end, "seg": seg_idx})

    # Fallback: if the API returned no word timings, use segments as "words"
    if not words:
        for i, s in enumerate(segments):
            words.append({"word": s["text"], "start": s["start"], "end": s["end"], "seg": i})

    words = [w for w in words if w["word"] and
             not (w["seg"] is not None and segments[w["seg"]]["drop"])]
    return {"words": words, "segments": segments}


def _retry_after(err: Exception, default: float) -> float:
    try:
        hdr = err.response.headers.get("retry-after")  # type: ignore[attr-defined]
        if hdr:
            return max(float(hdr), 1.0) + 1.0
    except Exception:
        pass
    return default
