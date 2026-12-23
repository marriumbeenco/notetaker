"""Spoken-language detection (English vs Urdu), run locally on this laptop.

Used to plan transcription: long stretches in the same language are sent to
Whisper in one request with the language stated. That is more accurate than
letting Whisper guess per piece (which can translate English into Urdu or the
other way round) and uses far fewer free-tier requests.

Model: speechbrain/lang-id-voxlingua107-ecapa (public, no token needed).
Spoken Urdu and Hindi sound almost identical, so "hi" counts as Urdu.
"""
import threading

import numpy as np

from . import config
from .audio import SR

_lock = threading.Lock()
_clf = None
_idx: dict[str, list[int]] = {}

MIN_TURN = 1.5      # shorter turns are too short to judge; they take a neighbour's language
CROP = 6.0          # seconds of each turn used for detection


def _load():
    global _clf, _idx
    if _clf is not None:
        return
    import torch
    from speechbrain.inference.classifiers import EncoderClassifier
    from speechbrain.utils.fetching import LocalStrategy
    torch.set_num_threads(__import__("os").cpu_count() or 4)
    clf = EncoderClassifier.from_hparams(
        source="speechbrain/lang-id-voxlingua107-ecapa",
        savedir=str(config.MODELS_DIR / "langid"),
        run_opts={"device": "cpu"}, local_strategy=LocalStrategy.COPY)
    lab2ind = clf.hparams.label_encoder.lab2ind
    _idx = {"en": [i for k, i in lab2ind.items() if k.split(":")[0] == "en"],
            "ur": [i for k, i in lab2ind.items() if k.split(":")[0] in ("ur", "hi")]}
    _clf = clf


def detect(audio: np.ndarray) -> str:
    """'en' or 'ur' for one clip."""
    import torch
    with _lock:
        _load()
        clip = audio[: int(CROP * SR)]
        logp = _clf.classify_batch(torch.from_numpy(np.ascontiguousarray(clip))[None])[0][0]
        en = max(float(logp[i]) for i in _idx["en"])
        ur = max(float(logp[i]) for i in _idx["ur"])
    return "en" if en > ur else "ur"


def label_turns(audio: np.ndarray, turns: list[dict], on_progress=None) -> list[str]:
    """Language for every turn (same order as `turns`)."""
    long_ones = [i for i, t in enumerate(turns) if t["end"] - t["start"] >= MIN_TURN]
    result: list[str | None] = [None] * len(turns)
    for n, i in enumerate(long_ones):
        if on_progress and n % 50 == 0:
            on_progress(f"Detecting English / Urdu ({n} of {len(long_ones)} speaking turns)")
        t = turns[i]
        result[i] = detect(audio[int(t["start"] * SR):int(t["end"] * SR)])
    # Short turns are too short to judge. Take the language of the same
    # person's nearest judged turn (people usually keep going in the language
    # they started in); if there is none, the nearest judged turn of anyone.
    judged = [i for i, l in enumerate(result) if l]
    for i, l in enumerate(result):
        if l is not None:
            continue
        if not judged:
            result[i] = "ur"
            continue
        same = [j for j in judged if turns[j].get("label") == turns[i].get("label")
                and turns[i].get("label") is not None]
        pool = same or judged
        j = min(pool, key=lambda j: min(abs(turns[j]["start"] - turns[i]["end"]),
                                        abs(turns[i]["start"] - turns[j]["end"])))
        result[i] = result[j]
    return result  # type: ignore[return-value]


SEPARATOR = 0.8   # seconds of silence between stitched stretches


def plan_language_jobs(turns: list[dict], langs: list[str], dur: float,
                       max_len: float = 600.0, absorb: float = 0.0) -> list[dict]:
    """Transcription jobs: each job is ONE language and a list of stretches of
    the recording (in time order) that will be stitched together, <= max_len.

    Every English stretch is sent as English and every Urdu stretch as Urdu,
    no matter how often people switch. (Tested 2026-12-21: sending an Urdu
    sentence inside an "English" request makes Whisper silently translate it.)
    Stitching makes the number of requests independent of how often people
    switch, so nothing is merged across languages (absorb=0). Short turns get
    their language in label_turns (from the same speaker's nearby turns).

    Returns [{"lang": "en"|"ur", "spans": [(start, end), ...]}]. Together the
    spans cover the whole recording, so nothing is skipped.
    """
    if not turns:
        return [{"lang": None, "spans": [(0.0, dur)]}]
    order = sorted(range(len(turns)), key=lambda i: turns[i]["start"])
    seq = [(turns[i]["start"], turns[i]["end"], langs[i]) for i in order]
    runs: list[list] = []
    for s, e, l in seq:
        if runs and (runs[-1][2] == l or e - s < absorb):
            runs[-1][1] = max(runs[-1][1], e)
        else:
            runs.append([s, e, l])
    if len(runs) > 1 and runs[0][1] - runs[0][0] < absorb:
        runs[1][0] = runs[0][0]
        runs.pop(0)
    # merge again: absorbing can make neighbours the same language
    merged: list[list] = []
    for r in runs:
        if merged and merged[-1][2] == r[2]:
            merged[-1][1] = max(merged[-1][1], r[1])
        else:
            merged.append(r)
    pieces = _split(merged, seq, dur, max_len)        # (start, end, lang), contiguous, <= max_len
    jobs: list[dict] = []
    for lang in ("ur", "en"):
        cur, total = None, 0.0
        for s, e, l in pieces:
            if l != lang:
                continue
            length = e - s + SEPARATOR
            if cur is None or total + length > max_len:
                cur, total = {"lang": lang, "spans": []}, 0.0
                jobs.append(cur)
            cur["spans"].append((s, e))
            total += length
    return jobs


def _split(runs, seq, dur, max_len):
    """Turn runs into pieces covering the whole recording, cut in pauses, <= max_len."""
    # boundaries between runs: middle of the pause between them
    bounds = [0.0]
    for a, b in zip(runs, runs[1:]):
        bounds.append(max(a[1], min(b[0], (a[1] + b[0]) / 2)))
    bounds.append(dur)
    speech_gaps = [(a[1] + b[0]) / 2 for a, b in zip(seq, seq[1:]) if b[0] - a[1] >= 0.3]
    pieces = []
    for (s, e), r in zip(zip(bounds, bounds[1:]), runs):
        start = s
        while e - start > max_len:
            options = [c for c in speech_gaps if start + max_len * 0.5 <= c <= start + max_len]
            cut = max(options) if options else start + max_len
            pieces.append((start, cut, r[2]))
            start = cut
        pieces.append((start, e, r[2]))
    return [p for p in pieces if p[1] - p[0] > 0.5]
