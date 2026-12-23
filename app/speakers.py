"""Who spoke when (diarization) and whose voice it is (identification).

Runs locally with pyannote (open source). Needs a free Hugging Face token with
the pyannote model terms accepted.
"""
import threading

import numpy as np
from scipy.optimize import linear_sum_assignment

from . import config, storage
from .audio import SR, load_wav

_lock = threading.Lock()
_pipeline = None
_embedder = None

TENTATIVE_BAND = 0.10   # within this much below the threshold -> "probably X?"
MIN_MARGIN = 0.05       # best match must beat the runner-up by this much


class SpeakersUnavailable(RuntimeError):
    pass


def available() -> bool:
    return bool(config.hf_token())


def _load():
    global _pipeline, _embedder
    if _pipeline is not None:
        return
    token = config.hf_token()
    if not token:
        raise SpeakersUnavailable("HF_TOKEN is not set in .env")
    import os

    import torch
    from pyannote.audio import Inference, Model, Pipeline
    torch.set_num_threads(os.cpu_count() or 4)
    try:
        pipe = Pipeline.from_pretrained("pyannote/speaker-diarization-3.1", use_auth_token=token)
        model = Model.from_pretrained("pyannote/wespeaker-voxceleb-resnet34-LM", use_auth_token=token)
    except Exception as e:  # usually: model terms not accepted on huggingface.co
        raise SpeakersUnavailable(
            "Could not load the pyannote models. Make sure you clicked 'Agree' on "
            "huggingface.co for pyannote/speaker-diarization-3.1 and "
            f"pyannote/segmentation-3.0. Details: {e}") from e
    if pipe is None or model is None:
        raise SpeakersUnavailable(
            "pyannote models refused the token: accept the model terms on huggingface.co")
    _pipeline = pipe
    _embedder = Inference(model, window="whole")


def warm_up() -> None:
    try:
        with _lock:
            _load()
    except Exception as e:
        print(f"[speakers] not ready yet: {e}")


def _wf(audio: np.ndarray) -> dict:
    import torch
    return {"waveform": torch.from_numpy(np.ascontiguousarray(audio))[None], "sample_rate": SR}


def diarize(audio: np.ndarray, max_speakers: int | None = None, step: float = 2.5) -> list[dict]:
    """Returns speech turns: [{start, end, label}] sorted by start.

    `step`: how far the 10 s analysis window moves each time. pyannote's
    default (1 s) took 3.5x real time on this laptop; measured on 2026-12-21:
    2.5 s = ~0.33x real time with exact speaker changes, 5 s = ~0.16x with
    small errors at speaker changes. Final pass uses 2.5, live uses 5.
    """
    with _lock:
        _load()
        _pipeline._segmentation.step = step
        kwargs = {}
        if max_speakers:
            kwargs = {"min_speakers": 1, "max_speakers": max(1, max_speakers)}
        diar = _pipeline(_wf(audio), **kwargs)
    turns = [{"start": float(t.start), "end": float(t.end), "label": str(lbl)}
             for t, _, lbl in diar.itertracks(yield_label=True)]
    turns.sort(key=lambda t: t["start"])
    return turns


def embed(audio: np.ndarray) -> np.ndarray:
    with _lock:
        _load()
        vec = np.asarray(_embedder(_wf(audio)), dtype=np.float32).reshape(-1)
    return vec / (np.linalg.norm(vec) + 1e-9)


def cluster_embeddings(audio: np.ndarray, turns: list[dict], max_seconds: float = 60.0) -> dict[str, np.ndarray]:
    """One voice embedding per diarized speaker, from their clearest turns."""
    out = {}
    for label in sorted({t["label"] for t in turns}):
        mine = [t for t in turns if t["label"] == label and t["end"] - t["start"] >= 1.0]
        others = [t for t in turns if t["label"] != label]

        def overlap(t):
            return sum(max(0.0, min(t["end"], o["end"]) - max(t["start"], o["start"])) for o in others)

        # prefer long turns where nobody else is talking over them
        clean = [t for t in mine if overlap(t) < 0.3 * (t["end"] - t["start"])] or mine
        clean.sort(key=lambda t: t["end"] - t["start"], reverse=True)
        vecs, weights, total = [], [], 0.0
        for t in clean:
            if total >= max_seconds:
                break
            seg = audio[int(t["start"] * SR):int(min(t["end"], t["start"] + 15.0) * SR)]
            if len(seg) < SR:
                continue
            vecs.append(embed(seg))
            weights.append(len(seg) / SR)
            total += weights[-1]
        if vecs:
            v = np.average(np.stack(vecs), axis=0, weights=weights)
            out[label] = v / (np.linalg.norm(v) + 1e-9)
    return out


# ---------------------------------------------------------------- team voiceprints


def member_voiceprint(member_id: str) -> np.ndarray | None:
    """Mean of all enrollment-sample embeddings (+ voices confirmed in meetings)."""
    d = storage.member_dir(member_id)
    emb_file = d / "embeddings.npz"
    cache = dict(np.load(emb_file)) if emb_file.exists() else {}
    changed = False
    for wav in sorted(d.glob("sample_*.wav")):
        if wav.stem not in cache:
            cache[wav.stem] = embed(load_wav(wav))
            changed = True
    if changed:
        np.savez(emb_file, **cache)
    if not cache:
        return None
    v = np.mean(np.stack(list(cache.values())), axis=0)
    return v / (np.linalg.norm(v) + 1e-9)


def learn_voice(member_id: str, vec: np.ndarray, source: str) -> None:
    d = storage.member_dir(member_id)
    emb_file = d / "embeddings.npz"
    cache = dict(np.load(emb_file)) if emb_file.exists() else {}
    cache[f"learned_{source}"] = vec.astype(np.float32)
    np.savez(emb_file, **cache)


def forget_voice(source: str) -> None:
    """Remove a voice learned from one meeting speaker from everyone (name was corrected)."""
    for m in storage.list_team():
        emb_file = storage.member_dir(m["id"]) / "embeddings.npz"
        if emb_file.exists():
            cache = dict(np.load(emb_file))
            if f"learned_{source}" in cache:
                del cache[f"learned_{source}"]
                np.savez(emb_file, **cache)


def identify(cluster_vecs: dict[str, np.ndarray], member_ids: list[str] | None = None) -> dict[str, dict]:
    """Match each diarized speaker to at most one enrolled team member.

    status: "confident" (above threshold and clearly better than the runner-up),
            "tentative" (close: shown as "Name?" for the reviewer to confirm),
            "unknown"   (no good match: shown as "Speaker N").
    """
    team = storage.list_team()
    if member_ids:
        team = [m for m in team if m["id"] in member_ids]
    cands = []
    for m in team:
        vp = member_voiceprint(m["id"])
        if vp is not None:
            cands.append((m, vp))

    labels = list(cluster_vecs)
    result = {lbl: {"name": None, "member_id": None, "similarity": None, "status": "unknown"}
              for lbl in labels}
    if not cands or not labels:
        return result

    sim = np.array([[float(np.dot(cluster_vecs[l], vp)) for _, vp in cands] for l in labels])
    rows, cols = linear_sum_assignment(-sim)
    thr = config.speaker_threshold()
    for r, c in zip(rows, cols):
        s = sim[r, c]
        others = np.delete(sim[r], c)
        runner_up = float(others.max()) if len(others) else -1.0
        m = cands[c][0]
        if s >= thr and s - runner_up >= MIN_MARGIN:
            status = "confident"
        elif s >= thr - TENTATIVE_BAND:
            status = "tentative"
        else:
            continue
        result[labels[r]] = {"name": m["name"], "member_id": m["id"],
                             "similarity": round(float(s), 3), "status": status}
    return result
