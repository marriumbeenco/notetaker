"""Meeting processing.

Live (during the meeting): every ~60 s chunk is transcribed, voices matched
and converted to Roman Urdu, and shown as a rough live transcript.

Final (after "End meeting"): the whole recording is processed again with full
context, which is more accurate. The notes are built only from this pass.
"""
import queue
import threading
import time
import traceback
from pathlib import Path

import numpy as np

from . import backup, config, gemini_tx, speakers, storage
from .audio import SR, channel_energy, load_wav, to_mp3, to_wav16k
from .notes import build_notes
from .romanize import romanize
from .transcribe import is_edge_hallucination, is_filler, transcribe_file

_running: set[str] = set()
_running_lock = threading.Lock()


# ---------------------------------------------------------------- shared helpers


def plan_pieces(turns: list[dict], dur: float, target: float = 120.0, max_len: float = 180.0):
    """Split long audio for the speech API, cutting in pauses between speakers."""
    cuts = []
    if turns:
        merged = []
        for t in sorted(turns, key=lambda t: t["start"]):
            if merged and t["start"] <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], t["end"])
            else:
                merged.append([t["start"], t["end"]])
        cuts = [(a[1] + b[0]) / 2 for a, b in zip(merged, merged[1:]) if b[0] - a[1] >= 0.3]
    pieces, start = [], 0.0
    while dur - start > max_len:
        options = [c for c in cuts if start + target * 0.5 <= c <= start + max_len]
        end = min(options, key=lambda c: abs(c - (start + target))) if options else start + target
        pieces.append((start, end))
        start = end
    pieces.append((start, dur))
    return [p for p in pieces if p[1] - p[0] > 0.5]


SEPARATOR = 0.8   # silence between stitched stretches (same as langid.SEPARATOR)


def plan_transcription(audio, turns, dur, stage, warnings, out: dict | None = None) -> list[dict]:
    """Decide which audio goes to Whisper in which request, and in which language.

    Returns jobs: [{"lang": "en"|"ur"|None, "spans": [(start, end), ...]}].
    With `out`, the language of every turn is stored in out["langs"].
    """
    fixed = config.whisper_language()
    if fixed:                                          # fixed language set in .env
        if out is not None:
            out["langs"] = ["en" if fixed == "en" else "ur"] * len(turns)
        return [{"lang": fixed, "spans": [(s, e)]} for s, e in plan_pieces(turns, dur, 300, 600)]
    try:
        from . import langid
        stage("Detecting English / Urdu")
        # without voice separation, judge the language every 10 s instead of per speaking turn
        units = turns or [{"start": float(s), "end": float(min(s + 10, dur)), "label": None}
                          for s in np.arange(0, dur, 10)]
        langs = langid.label_turns(audio, units, on_progress=stage)
        if out is not None and turns:
            out["langs"] = langs
        return langid.plan_language_jobs(units, langs, dur, max_len=600)
    except Exception as e:
        traceback.print_exc()
        warnings.append(f"Language detection failed ({e}); Whisper guessed the language instead.")
        return [{"lang": None, "spans": [(s, e2)]} for s, e2 in plan_pieces(turns, dur, target=45, max_len=90)]


def stitch(audio: np.ndarray, spans: list[tuple[float, float]], path: Path):
    """Write the spans back to back (with short silences) and return a function
    mapping a time in the stitched file back to the original recording."""
    import soundfile as sf
    gap = np.zeros(int(SEPARATOR * SR), dtype=np.float32)
    parts, table, pos = [], [], 0.0
    for s, e in spans:
        clip = audio[int(s * SR):int(e * SR)]
        parts += [clip, gap]
        length = len(clip) / SR
        table.append((pos, pos + length, s))
        pos += length + SEPARATOR
    sf.write(str(path), np.concatenate(parts), SR, format="FLAC")

    def to_original(t: float) -> float:
        for a, b, orig in table:
            if t < b + SEPARATOR / 2:
                return orig + min(max(t - a, 0.0), b - a)
        a, b, orig = table[-1]
        return orig + (b - a)

    def in_gap(t: float) -> bool:
        """True if t is inside an inserted silence: nothing real was said there."""
        return not any(a - 0.15 <= t <= b + 0.15 for a, b, _ in table)

    def near_edge(t: float, margin: float = 1.0) -> bool:
        return any(abs(t - a) <= margin or abs(t - b) <= margin for a, b, _ in table)
    return to_original, in_gap, near_edge


def transcribe_jobs(audio, jobs, tmp: Path, stage, on_wait=None):
    words, segments = [], []
    for i, job in enumerate(jobs, 1):
        name = {"en": "English", "ur": "Urdu"}.get(job["lang"], "auto")
        stage(f"Transcribing part {i} of {len(jobs)} ({name})")
        to_orig, in_gap, near_edge = stitch(audio, job["spans"], tmp)
        r = transcribe_file(tmp, offset=0.0, on_wait=on_wait or stage, language=job["lang"])
        base = len(segments)
        for s in r["segments"]:
            s["start"], s["end"] = to_orig(s["start"]), to_orig(s["end"])
            s["lang"] = job["lang"]
            segments.append(s)
        for w in r["words"]:
            mid = (w["start"] + w["end"]) / 2
            if in_gap(mid) or is_filler(w["word"]) or \
                    (is_edge_hallucination(w["word"]) and near_edge(mid)):
                continue     # invented in silence (e.g. "موسیقی" = [music])
            w["start"], w["end"] = to_orig(w["start"]), to_orig(w["end"])
            w["end"] = max(w["end"], w["start"])
            if w["seg"] is not None:
                w["seg"] += base
            words.append(w)
    tmp.unlink(missing_ok=True)
    words.sort(key=lambda w: w["start"])
    return words, segments


def _speech_overlap(a: float, b: float, turns: list[dict]) -> float:
    return sum(max(0.0, min(b, t["end"]) - max(a, t["start"])) for t in turns)


def build_utterances(words: list[dict], segments: list[dict], turns: list[dict], id_prefix="u"):
    # Whisper text where the voice detector heard no speech at all is very
    # likely invented: drop it.
    if turns:
        for s in segments:
            length = s["end"] - s["start"]
            if length > 1.0 and _speech_overlap(s["start"], s["end"], turns) < 0.1 * length:
                s["drop"] = True
        words = [w for w in words if w["seg"] is None or not segments[w["seg"]]["drop"]]

    def label_for(w):
        if not turns:
            return None
        best, best_ov = None, 0.0
        for t in turns:
            ov = min(w["end"], t["end"]) - max(w["start"], t["start"])
            if ov > best_ov:
                best, best_ov = t["label"], ov
        if best:
            return best
        mid = (w["start"] + w["end"]) / 2
        near = min(turns, key=lambda t: min(abs(mid - t["start"]), abs(mid - t["end"])))
        if min(abs(mid - near["start"]), abs(mid - near["end"])) <= 1.0:
            return near["label"]
        return None

    utts, cur = [], None
    for w in words:
        lbl = label_for(w) or (cur["label"] if cur else None)
        if cur and lbl == cur["label"] and w["start"] - cur["end"] < 1.5 and cur["end"] - cur["start"] < 45:
            cur["words"].append(w)
            cur["end"] = w["end"]
        else:
            cur = {"label": lbl, "start": w["start"], "end": w["end"], "words": [w]}
            utts.append(cur)

    out = []
    for i, u in enumerate(utts, 1):
        unclear_n = sum(1 for w in u["words"] if w["seg"] is not None and segments[w["seg"]]["unclear"])
        out.append({
            "id": f"{id_prefix}{i}", "start": round(u["start"], 2), "end": round(u["end"], 2),
            "label": u["label"], "text": " ".join(w["word"] for w in u["words"]).strip(),
            "unclear": unclear_n > len(u["words"]) / 2,
        })
    return out


def whisper_per_turn(words: list[dict], segments: list[dict], turns: list[dict]) -> tuple[list[str], list[bool]]:
    """Whisper's words for each turn (each word goes to the turn it overlaps most)."""
    texts: list[list[str]] = [[] for _ in turns]
    unclear = [0] * len(turns)
    order = sorted(range(len(turns)), key=lambda i: turns[i]["start"])
    for w in words:
        if w["seg"] is not None and segments[w["seg"]].get("drop"):
            continue
        best, best_ov = None, 0.0
        for i in order:
            t = turns[i]
            if t["start"] > w["end"] + 1.0:
                break
            ov = min(w["end"], t["end"]) - max(w["start"], t["start"])
            if ov > best_ov:
                best, best_ov = i, ov
        if best is not None:
            texts[best].append(w["word"])
            if w["seg"] is not None and segments[w["seg"]].get("unclear"):
                unclear[best] += 1
    return ([" ".join(x).strip() for x in texts],
            [bool(texts[i]) and unclear[i] > len(texts[i]) / 2 for i in range(len(turns))])


def utterances_from_turns(turns: list[dict], results: list[dict], whisper_unclear: list[bool]) -> list[dict]:
    """One line per speaking turn (Gemini transcript); quiet neighbouring turns of
    the same person are joined, but a line marked for checking stays on its own."""
    items = []
    for i in sorted(range(len(turns)), key=lambda i: turns[i]["start"]):
        r, t = results[i], turns[i]
        if not r["text"].strip():
            continue
        unclear = bool(r["check"]) or (r["source"] == "whisper" and whisper_unclear[i])
        items.append({"label": t["label"], "start": t["start"], "end": t["end"], "text": r["text"].strip(),
                      "check": r["check"], "alt": r["alt"], "source": r["source"], "unclear": unclear})
    merged = []
    for it in items:
        p = merged[-1] if merged else None
        if (p and p["label"] == it["label"] and not p["check"] and not it["check"] and p["source"] == it["source"]
                and it["start"] - p["end"] < 1.5 and it["end"] - p["start"] < 45):
            p["text"] += " " + it["text"]
            p["end"] = it["end"]
            p["unclear"] = p["unclear"] or it["unclear"]
        else:
            merged.append(dict(it))
    for n, u in enumerate(merged, 1):
        u.update(id=f"u{n}", start=round(u["start"], 2), end=round(u["end"], 2))
    return merged


def apply_names(utterances: list[dict], ident: dict[str, dict]) -> dict[str, dict]:
    """Set u['speaker'] from identification; unknown voices become Speaker 1, 2…"""
    speakers_info, n = {}, 0
    for u in utterances:
        lbl = u["label"]
        if lbl not in speakers_info:
            info = dict(ident.get(lbl) or {"name": None, "member_id": None, "similarity": None, "status": "unknown"})
            if lbl is None:
                info["display"] = "Unknown speaker"
            elif info["status"] in ("confident", "confirmed"):
                info["display"] = info["name"]
            elif info["status"] == "tentative":
                info["display"] = info["name"] + "?"
            else:
                n += 1
                info["display"] = f"Speaker {n}"
            speakers_info[lbl] = info
        u["speaker"] = speakers_info[lbl]["display"]
        u["speaker_status"] = speakers_info[lbl]["status"] if lbl is not None else "unknown"
    return {str(k): v for k, v in speakers_info.items()}


def host_labels(energy: np.ndarray, turns: list[dict], frame: float = 0.1,
                min_share: float = 0.8) -> set:
    """Online meetings: voices whose sound comes mostly from this laptop's microphone
    (channel 0) rather than from the meeting tab (channel 1) are the host's.
    With headphones the others are never on the microphone, so this is reliable."""
    if not len(energy):
        return set()
    mic, tab = {}, {}
    for t in turns:
        a, b = int(t["start"] / frame), max(int(t["start"] / frame) + 1, int(t["end"] / frame))
        seg = energy[a:b]
        if len(seg):
            mic[t["label"]] = mic.get(t["label"], 0.0) + float(seg[:, 0].sum())
            tab[t["label"]] = tab.get(t["label"], 0.0) + float(seg[:, 1].sum())
    return {lbl for lbl in mic if mic[lbl] / (mic[lbl] + tab[lbl] + 1e-12) >= min_share}


def team_names(member_ids: list[str] | None = None) -> list[str]:
    team = storage.list_team()
    if member_ids:
        team = [m for m in team if m["id"] in member_ids]
    return [m["name"] for m in team]


# ---------------------------------------------------------------- final processing


def start_final(meeting_id: str, mode: str = "all") -> bool:
    """mode: "all" (whole recording), "notes" (notes from transcript), "summary" (quick summary only)."""
    with _running_lock:
        if meeting_id in _running:
            return False
        _running.add(meeting_id)
    t = threading.Thread(target=_final_thread, args=(meeting_id, mode), daemon=True)
    t.start()
    return True


def is_running(meeting_id: str) -> bool:
    return meeting_id in _running


def _final_thread(meeting_id: str, mode: str):
    try:
        if mode == "notes":
            regenerate_notes(meeting_id)
        elif mode == "summary":
            regenerate_summary(meeting_id)
        else:
            process_final(meeting_id)
    except Exception as e:
        traceback.print_exc()
        storage.update_meta(meeting_id, status="error", stage="", error=f"{type(e).__name__}: {e}")
    finally:
        with _running_lock:
            _running.discard(meeting_id)


def process_final(meeting_id: str) -> None:
    d = storage.meeting_dir(meeting_id)
    meta = storage.get_meta(meeting_id)

    def stage(msg):
        storage.update_meta(meeting_id, status="processing", stage=msg, error="")

    stage("Preparing audio")
    src = d / "full.webm"
    if not src.exists():
        raise RuntimeError("No recording found for this meeting.")
    wav = d / "audio.wav"
    to_wav16k(src, wav)
    to_mp3(wav, d / "playback.mp3")
    audio = load_wav(wav)
    dur = len(audio) / SR
    attendees = meta.get("attendees") or []

    turns, warnings = [], []
    if speakers.available():
        stage("Separating voices (runs on this laptop, can take a while)")
        # No limit on the number of voices: a cap could silently merge two
        # people (e.g. extra guests) under one name. Without it, the worst case
        # is one person split in two, which shows up as an extra "Speaker N".
        turns = speakers.diarize(audio)
    else:
        warnings.append("Speaker names unavailable: HF_TOKEN not set in .env.")

    plan: dict = {}
    jobs = plan_transcription(audio, turns, dur, stage, warnings, plan)
    words, segments = transcribe_jobs(audio, jobs, d / "piece.flac", stage)

    use_gemini = bool(turns) and config.transcriber() == "gemini" and bool(config.gemini_key()) \
        and len(plan.get("langs") or []) == len(turns)
    if use_gemini:
        # Gemini writes the transcript (much better on Urdu); Whisper's words check it
        # and stand in where Gemini is unavailable. See gemini_tx.py.
        for s in segments:
            length = s["end"] - s["start"]
            if length > 1.0 and _speech_overlap(s["start"], s["end"], turns) < 0.1 * length:
                s["drop"] = True
        w_text, w_unclear = whisper_per_turn(words, segments, turns)
        results, w2 = gemini_tx.transcribe_turns(audio, turns, plan["langs"], w_text, team_names(), stage)
        warnings += w2
        utterances = utterances_from_turns(turns, results, w_unclear)
    else:
        utterances = build_utterances(words, segments, turns)

    ident = {}
    if turns:
        stage("Matching voices to team members")
        cvecs = speakers.cluster_embeddings(audio, turns)
        np.savez(d / "voices.npz", **cvecs)
        hosts, host = set(), None
        if meta.get("online"):
            hosts = host_labels(channel_energy(src, d / "stereo.wav"), turns)
            host = storage.get_member(meta.get("host_member") or "")
        others = {k: v for k, v in cvecs.items() if k not in hosts}
        candidates = attendees or None                      # None = whole team
        if host:
            candidates = [m for m in (attendees or [x["id"] for x in storage.list_team()]) if m != host["id"]]
        ident = speakers.identify(others, candidates) if others and candidates != [] else {}
        for lbl in hosts:
            if host:
                ident[lbl] = {"name": host["name"], "member_id": host["id"], "similarity": None, "status": "confirmed"}
                speakers.learn_voice(host["id"], cvecs[lbl], source=f"{meeting_id}_{lbl}")
            else:
                ident[lbl] = {"name": "Host (this laptop)", "member_id": None, "similarity": None, "status": "confirmed"}
    speakers_info = apply_names(utterances, ident)

    names = team_names()
    stage("Writing Urdu in Roman Urdu")
    try:
        romanize(utterances, names, on_wait=stage)
    except Exception as e:
        warnings.append(f"Roman Urdu conversion failed: {e}")

    storage.write_json(d / "transcript.json", {"utterances": utterances, "speakers": speakers_info,
                                               "pauses": meta.get("pauses") or [],
                                               "warnings": warnings, "duration": dur})
    storage.update_meta(meeting_id, duration=dur, warnings=warnings)
    wav.unlink(missing_ok=True)   # large working copy; recreated from full.webm if processed again
    regenerate_notes(meeting_id)


def regenerate_notes(meeting_id: str) -> None:
    d = storage.meeting_dir(meeting_id)
    meta = storage.get_meta(meeting_id)
    tr = storage.read_json(d / "transcript.json")
    if not tr:
        raise RuntimeError("No transcript yet.")

    def stage(msg):
        storage.update_meta(meeting_id, status="processing", stage=msg, error="")

    notes = build_notes(tr["utterances"], meta.get("title", "Meeting"), team_names(), on_stage=stage,
                        pauses=tr.get("pauses") or meta.get("pauses") or [])
    notes["generated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    storage.write_json(d / "notes.json", notes)
    storage.update_meta(meeting_id, status="ready", stage="", error="", approved=False, notes_outdated=False)
    backup.schedule(meeting_id)


def regenerate_summary(meeting_id: str) -> None:
    """Rebuild only the quick summary, from the detailed notes as edited by the reviewer."""
    from .notes import build_quick
    d = storage.meeting_dir(meeting_id)
    notes = storage.read_json(d / "notes.json")
    if not notes:
        raise RuntimeError("No notes yet.")

    def stage(msg):
        storage.update_meta(meeting_id, status="processing", stage=msg, error="")

    stage("Writing the quick summary")
    notes = build_quick(notes, on_wait=stage)
    storage.write_json(d / "notes.json", notes)
    storage.update_meta(meeting_id, status="ready", stage="", error="", approved=False)
    backup.schedule(meeting_id)


# ---------------------------------------------------------------- live


class LiveWorker:
    """Processes live chunks one by one in the background."""

    def __init__(self, meeting_id: str):
        self.meeting_id = meeting_id
        self.q: queue.Queue = queue.Queue()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def submit(self, index: int, start: float, path: Path):
        self.q.put((index, start, path))

    def _run(self):
        while True:
            item = self.q.get()
            if item is None:
                return
            try:
                self._process(*item)
            except Exception as e:
                traceback.print_exc()
                self._append([], error=f"Live chunk {item[0] + 1} failed: {type(e).__name__}: {e}")

    def _append(self, utts: list[dict], error: str | None = None):
        path = storage.meeting_dir(self.meeting_id) / "live.json"
        live = storage.read_json(path, {"utterances": [], "errors": []})
        live["utterances"].extend(utts)
        if error:
            live["errors"].append(error)
        storage.write_json(path, live)

    def _process(self, index: int, start: float, path: Path):
        wav = path.with_suffix(".wav")
        to_wav16k(path, wav)
        audio = load_wav(wav)
        if len(audio) < SR:
            return
        meta = storage.get_meta(self.meeting_id) or {}
        attendees = meta.get("attendees") or []
        turns, ident = [], {}
        if speakers.available():
            try:
                turns = speakers.diarize(audio, step=5.0)
            except Exception as e:
                self._append([], error=f"Live voice matching off: {e}")
        r = transcribe_file(wav, offset=0.0, language=None)   # live: Whisper guesses
        utts = build_utterances(r["words"], r["segments"], turns, id_prefix=f"L{index}-")
        if turns:
            try:
                ident = speakers.identify(speakers.cluster_embeddings(audio, turns, max_seconds=20), attendees or None)
            except Exception:
                ident = {}
        apply_names(utts, ident)
        for u in utts:
            if u["speaker"].startswith("Speaker "):
                u["speaker"] = "Unrecognised voice"
            u["start"] = round(u["start"] + start, 2)
            u["end"] = round(u["end"] + start, 2)
        try:
            romanize(utts, team_names())
        except Exception:
            pass
        self._append(utts)


_live: dict[str, LiveWorker] = {}


def live_worker(meeting_id: str) -> LiveWorker:
    if meeting_id not in _live:
        _live[meeting_id] = LiveWorker(meeting_id)
    return _live[meeting_id]
