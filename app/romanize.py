"""Urdu script (and Hindi script, if Whisper mistook Urdu for Hindi) -> Roman Urdu.

Spelling only: no translation, no rewording. Every conversion is checked: any
word that was already in Latin script (English) must survive unchanged, and the
length must stay comparable. If a check fails, the original text is kept and
the line is flagged for review.
"""
import re
from difflib import SequenceMatcher
from typing import Callable

from pydantic import BaseModel

from . import config
from .llm import generate_json

NON_LATIN = re.compile(r"[\u0600-\u06FF\u0750-\u077F\uFB50-\uFDFF\uFE70-\uFEFF\u0900-\u097F]")
LATIN_WORD = re.compile(r"[A-Za-z][A-Za-z'’-]*")

SYSTEM = """You are a transliteration engine for meeting transcripts from Pakistan.
Convert each line into Roman Urdu exactly as Pakistanis commonly type it (e.g. "hum isko kal tak kar dein ge").

Rules:
- Urdu (Arabic script) and Hindi (Devanagari) words -> Roman Urdu spelling.
- English words written phonetically in Urdu/Hindi script (e.g. میٹنگ, ڈیڈلائن, لانچ) -> the normal English spelling (meeting, deadline, launch).
- Words already in Latin script must be copied EXACTLY, unchanged.
- Do NOT translate, summarize, fix grammar, reorder, add or remove words. Keep fillers and repetitions.
- Keep numbers and punctuation.
- Spell these people's names exactly like this: {names}.
Return every input id exactly once."""


class _Line(BaseModel):
    id: str
    roman: str


def needs_romanizing(text: str) -> bool:
    return bool(NON_LATIN.search(text))


# Consonant "sound skeleton" used to catch translation disguised as
# transliteration: Roman Urdu keeps the consonants of the Urdu original,
# a translation does not. Vowels, h, w/v and y are ignored because their
# spelling varies too much.
URDU_SOUND = {
    "ب": "b", "پ": "p", "ت": "t", "ٹ": "t", "ط": "t", "ث": "s", "س": "s", "ص": "s",
    "ج": "j", "چ": "c", "خ": "k", "د": "d", "ڈ": "d", "ذ": "z", "ز": "z", "ض": "z",
    "ظ": "z", "ژ": "z", "ر": "r", "ڑ": "r", "ش": "s", "غ": "g", "ف": "f", "ق": "k",
    "ک": "k", "ك": "k", "گ": "g", "ل": "l", "م": "m", "ن": "n", "ں": "n",
}
DEVANAGARI = re.compile(r"[\u0900-\u097F]")


def _latin_skeleton(text: str) -> str:
    s = text.lower()
    for a, b in (("ch", "C"), ("kh", "k"), ("sh", "s"), ("gh", "g"), ("ph", "f"), ("zh", "z"),
                 ("q", "k"), ("x", "ks"), ("c", "k"), ("C", "c")):   # "C" keeps ch apart from c->k
        s = s.replace(a, b)
    return re.sub(r"[^bcdfgjklmnprstz0-9]", "", s)


def _skeleton_original(text: str) -> str:
    out = []
    for word in text.split():
        if LATIN_WORD.fullmatch(word.strip(".,!?;:\"'()")) or word.isdigit():
            out.append(_latin_skeleton(word))
        else:
            out.append("".join(URDU_SOUND.get(ch, ch if ch.isdigit() else "") for ch in word))
    return "".join(out)


def _check(original: str, roman: str) -> bool:
    if not roman.strip() or NON_LATIN.search(roman):
        return False
    orig_latin = [w.lower() for w in LATIN_WORD.findall(original)]
    roman_words = {w.lower() for w in LATIN_WORD.findall(roman)}
    if any(w not in roman_words for w in orig_latin):
        return False
    n_orig = len(original.split())
    n_rom = len(roman.split())
    if not (0.6 * n_orig - 2 <= n_rom <= 1.6 * n_orig + 2):
        return False
    if DEVANAGARI.search(original):
        return True   # no sound table for Hindi script; the checks above still apply
    a, b = _skeleton_original(original), _latin_skeleton(roman)
    if len(a) < 4:
        return True
    return SequenceMatcher(None, a, b, autojunk=False).ratio() >= 0.65


def romanize(utterances: list[dict], names: list[str],
             on_wait: Callable[[str], None] | None = None, batch_size: int = 80) -> None:
    """In place: sets u['text'] to Roman Urdu, keeps u['text_original']."""
    todo = [u for u in utterances if needs_romanizing(u["text"])]
    for u in utterances:
        u.setdefault("text_original", u["text"])
    system = SYSTEM.format(names=", ".join(names) or "(none)")
    for i in range(0, len(todo), batch_size):
        batch = todo[i:i + batch_size]
        prompt = "Lines to convert (JSON):\n" + "\n".join(
            f'{{"id": "{u["id"]}", "text": {_q(u["text_original"])}}}' for u in batch)
        try:
            out = generate_json(prompt, list[_Line], system, models=config.gemini_fast_models(),
                                on_wait=on_wait)
        except Exception as e:
            for u in batch:
                u["roman_status"] = f"failed: {type(e).__name__}"
            continue
        by_id = {o["id"]: o["roman"] for o in out if isinstance(o, dict)}
        for u in batch:
            roman = by_id.get(u["id"], "")
            if _check(u["text_original"], roman):
                u["text"] = roman.strip()
                u["roman_status"] = "ok"
            else:
                u["roman_status"] = "check_failed"   # original script kept


def _q(s: str) -> str:
    import json
    return json.dumps(s, ensure_ascii=False)
