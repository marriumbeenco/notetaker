"""Transcription with Gemini, one speaking turn per audio clip, checked automatically.

Whisper is weak on Pakistani Urdu and on Urdu/English mixed within a sentence.
Gemini (tested on a real team clip on 2026-12-22) writes these far more
accurately and directly in Roman Urdu. Its risk is different: it may quietly
translate Urdu into English, or invent a plausible sentence where the audio is
unclear. So every turn goes through checks, and only the turns that still look
wrong are marked for the reviewer:

1. Translation check: a turn the local language detector heard as Urdu (and
   long enough to judge) that comes back with a whole English sentence is sent
   again with a strict "do not translate" instruction. Only if it is still
   entirely English is it marked.
2. English check: on turns heard as English, Whisper (good at English) must
   roughly agree with Gemini, otherwise the turn is marked and Whisper's
   version is kept alongside.
3. Gemini's own [unclear] markers, and too many words for the time, are marked.
4. If Gemini heard nothing where Whisper heard real words, Whisper's words are
   used and marked.

Every turn is its own clip, so Gemini cannot move words from one speaker to
another, and times and speakers stay exactly as the voice separation found them.
If Gemini's free allowance runs out, the remaining turns use Whisper's text
(marked), so processing never stops.
"""
import difflib
import re
import tempfile
from pathlib import Path
from typing import Callable

import numpy as np
import soundfile as sf
from pydantic import BaseModel

from . import config, storage
from .audio import SR, _run
from .llm import LLMUnavailable, generate_json

MIN_JUDGED = 1.5          # seconds; shorter turns are too short for the language check (langid.MIN_TURN)
MAX_CLIPS = 40            # clips per request
MAX_AUDIO = 300.0         # seconds of audio per request
PAD = 0.15                # seconds added around each clip so first/last syllables aren't cut

URDU_MARKERS = set("""hai hain hoon huun hun ka ki ke ko se mein mai hum ham aap tum kya kia nahi nahin bhi aur yeh ye
woh wo tha thi kar karo karein karen karna raha rahe rahi gaya gayi acha achha theek thik ji koi kuch sab bohot bohat
bahut agar lekin phir abhi hua hoga sakte sakta sakti wala wali wale apne apna apni iss unhon kaise kab kahan kyun
hogi jayega jaye jata jati karenge karega dekhe dekhein hisab hisaab wahi yahi yehi yahan wahan matlab yaani toh haan
nai kyunke kyunki chahiye""".split())

SYSTEM = """You are a verbatim transcriber for meetings in Pakistan. People speak Urdu, English, or both mixed
within one sentence. Rules:
- Write exactly the words spoken in each clip, in the language they were spoken in.
- Urdu words: Roman Urdu with common Pakistani spelling (kya, hai, theek, karenge, nahi, bohot, hum log).
- English words: in English, exactly as spoken (e.g. "research papers", "daily problems", "integrate").
- NEVER translate Urdu into English or English into Urdu. NEVER summarise, complete, or correct what was said.
- Keep short words like "acha", "haan", "hmm" only if they were spoken.
- If part of a clip is not clearly audible, write [unclear] for that part instead of guessing.
- If a clip has no speech, return an empty text.
Names that may be spoken: {names}.
Words and terms this team uses: {vocab}."""

STRICT = (" These clips are spoken mainly in URDU (perhaps with some English words). Write each in Roman Urdu "
          "exactly as spoken. Do NOT translate into English; only English words that were really spoken stay English.")


class ClipText(BaseModel):
    clip: int
    text: str


def words(text: str) -> list[str]:
    return re.findall(r"[a-zA-Z']+", text.lower())


def urdu_share(text: str) -> float:
    w = words(text)
    return sum(x in URDU_MARKERS for x in w) / len(w) if w else 0.0


def has_english_sentence(text: str) -> bool:
    """A sentence of 4+ words without a single Urdu word."""
    return any(len(words(s)) >= 4 and urdu_share(s) == 0 for s in re.split(r"(?<=[.?!])\s+", text) if s.strip())


def english_disagrees(gemini: str, whisper: str) -> bool:
    """On a turn heard as English, Whisper is reliable: if it heard something quite
    different, the line is worth a listen. Lines with some Urdu in them get more
    leeway, because Whisper (asked for English) writes those parts differently."""
    g, w = words(gemini), words(whisper)
    if len(g) < 3 or len(w) < 3:
        return False
    share = urdu_share(gemini)
    if share >= 0.5:
        return False                       # mostly Urdu: Whisper-in-English isn't a fair judge
    sim = difflib.SequenceMatcher(None, g, w).ratio()
    return sim < (0.5 if share == 0 else 0.35)


def vocabulary() -> list[str]:
    return storage.read_json(config.DATA / "vocabulary.json", default=[]) or []


def _batches(idx: list[int], turns: list[dict]) -> list[list[int]]:
    out, cur, secs = [], [], 0.0
    for i in idx:
        d = turns[i]["end"] - turns[i]["start"]
        if cur and (len(cur) >= MAX_CLIPS or secs + d > MAX_AUDIO):
            out.append(cur)
            cur, secs = [], 0.0
        cur.append(i)
        secs += d
    if cur:
        out.append(cur)
    return out


def _ask(audio: np.ndarray, turns: list[dict], idx: list[int], system: str, extra: str, tmp: Path,
         on_wait: Callable[[str], None] | None) -> dict[int, str]:
    from google.genai import types
    parts: list = [f"Below are {len(idx)} clips from one meeting, in time order. Each clip is one person's speaking "
                   "turn. Transcribe each clip separately; never move words from one clip to another. "
                   "Return one item per clip, numbered as given." + extra]
    for k, i in enumerate(idx, 1):
        t = turns[i]
        seg = audio[max(0, int((t["start"] - PAD) * SR)):int((t["end"] + PAD) * SR)]
        sf.write(tmp / "clip.wav", seg, SR)
        _run(["-i", str(tmp / "clip.wav"), "-ac", "1", "-c:a", "libmp3lame", "-b:a", "48k", str(tmp / "clip.mp3")])
        parts += [f"Clip {k} ({t['end'] - t['start']:.1f} s):",
                  types.Part.from_bytes(data=(tmp / "clip.mp3").read_bytes(), mime_type="audio/mp3")]
    res = generate_json(parts, list[ClipText], system, models=config.gemini_fast_models(), on_wait=on_wait, rounds=3)
    return {idx[r["clip"] - 1]: (r.get("text") or "").strip()
            for r in res if isinstance(r, dict) and 1 <= int(r.get("clip", 0)) <= len(idx)}


def transcribe_turns(audio: np.ndarray, turns: list[dict], langs: list[str], whisper_text: list[str],
                     names: list[str], stage: Callable[[str], None]) -> tuple[list[dict], list[str]]:
    """Returns (one result per turn, warnings). Result: {"text", "check" (reason or ""), "source", "alt"}."""
    system = SYSTEM.format(names=", ".join(names) or "(none)", vocab=", ".join(vocabulary()) or "(none)")
    warnings: list[str] = []
    got: dict[int, str] = {}
    out_of_quota = False
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        batches = _batches(list(range(len(turns))), turns)
        for n, b in enumerate(batches, 1):
            stage(f"Writing the transcript with Gemini (part {n} of {len(batches)})")
            try:
                got.update(_ask(audio, turns, b, system, "", tmp, stage))
            except LLMUnavailable as e:
                out_of_quota = True
                warnings.append(f"Gemini was unavailable ({str(e)[:120]}), so Whisper's transcript is used from "
                                f"{_fmt(turns[b[0]]['start'])} on. Those lines are marked; use 'Process again' later "
                                "for Gemini's more accurate version.")
                break

        # 1) translation check: heard as Urdu, written with a whole English sentence -> ask again strictly
        suspects = [i for i, t in enumerate(turns) if i in got and langs[i] == "ur"
                    and t["end"] - t["start"] >= MIN_JUDGED and has_english_sentence(got[i])]
        retried: dict[int, str] = {}
        if suspects and not out_of_quota:
            stage(f"Double-checking {len(suspects)} line(s) for translation")
            for b in _batches(suspects, turns):
                try:
                    retried.update(_ask(audio, turns, b, system, STRICT, tmp, stage))
                except LLMUnavailable:
                    break

    results = []
    for i, t in enumerate(turns):
        w = whisper_text[i]
        secs = max(t["end"] - t["start"], 0.5)
        if i not in got:
            results.append({"text": w, "check": "Written by Whisper (Gemini unavailable): check it" if w else "",
                            "source": "whisper", "alt": ""})
            continue
        g, check, alt = got[i], "", ""
        if i in retried:
            g2 = retried[i]
            if g2 and len(words(g2)) >= 3 and urdu_share(g2) == 0:
                check = "Heard as Urdu but written in English twice: may be translated"
            g = g2 or g
        if not g and len(words(w)) + len(re.findall(r"[\u0600-\u06FF]+", w)) >= 3:
            results.append({"text": w, "check": "Gemini heard no speech here; this is Whisper's version",
                            "source": "whisper", "alt": ""})
            continue
        if not check and langs[i] == "en" and english_disagrees(g, w):
            check, alt = "Gemini and Whisper heard this differently", w
        if not check and len(words(g)) / secs > 6:
            check, alt = "Too many words for the time: may be invented", w
        if not check and "[unclear]" in g.lower():
            check = "Part of this is unclear"
        results.append({"text": g, "check": check, "source": "gemini", "alt": alt})
    return results, warnings


def _fmt(sec: float) -> str:
    sec = int(sec)
    return f"{sec // 3600}:{sec % 3600 // 60:02d}:{sec % 60:02d}" if sec >= 3600 else f"{sec // 60:02d}:{sec % 60:02d}"
