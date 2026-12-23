"""Web server. Started by the Notetaker desktop icon (launcher.pyw); then open http://localhost:8000"""
import os
import re
import shutil
import threading
import time
from pathlib import Path

import numpy as np
from fastapi import Body, FastAPI, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from . import backup, config, pipeline, speakers, storage
from .audio import duration, to_wav16k
from .export import render_markdown

app = FastAPI(title="Notetaker")
STATIC = config.ROOT / "static"


@app.on_event("startup")
def _startup():
    threading.Thread(target=speakers.warm_up, daemon=True).start()
    backup.sync_all()
    # meetings that were processing when the server stopped
    for m in storage.list_meetings():
        if m.get("status") == "processing":
            storage.update_meta(m["id"], status="error", stage="",
                                error="Processing was interrupted (server restarted). Click 'Process again'.")


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/favicon.ico")
def favicon():
    return FileResponse(STATIC / "icon.ico", media_type="image/x-icon")


app.mount("/static", StaticFiles(directory=STATIC), name="static")


def _meeting(mid: str) -> dict:
    try:
        meta = storage.get_meta(mid)
    except ValueError:
        meta = None
    if not meta:
        raise HTTPException(404, "Meeting not found")
    return meta


@app.get("/api/status")
def status():
    return {"groq": bool(config.groq_key()), "gemini": bool(config.gemini_key()),
            "hf": bool(config.hf_token()), "live_chunk_seconds": config.live_chunk_seconds(),
            "backup": backup.status()}


@app.post("/api/quit")
def quit_app(force: bool = False):
    """Stop the app (the launcher icon starts it again)."""
    busy = [m["title"] for m in storage.list_meetings() if m.get("status") in ("processing",)]
    if busy and not force:
        raise HTTPException(409, "Still creating notes for: " + ", ".join(busy))
    threading.Timer(0.5, lambda: os._exit(0)).start()
    return {"ok": True}


# ---------------------------------------------------------------- team


@app.get("/api/team")
def get_team():
    out = []
    for m in storage.list_team():
        d = storage.member_dir(m["id"])
        secs = sum(duration(p) for p in d.glob("sample_*.wav"))
        learned = 0
        if (d / "embeddings.npz").exists():
            learned = len({k.split("_")[1] for k in np.load(d / "embeddings.npz").files if k.startswith("learned_")})
        out.append({**m, "sample_seconds": round(secs, 1), "learned_meetings": learned,
                    "has_voice": secs > 0 or learned > 0})
    return out


@app.post("/api/team")
def add_member(body: dict = Body(...)):
    name = (body.get("name") or "").strip()
    if not name:
        raise HTTPException(400, "Name required")
    team = storage.list_team()
    if any(m["name"].lower() == name.lower() for m in team):
        raise HTTPException(400, "This name already exists")
    member = {"id": storage.new_id(), "name": name}
    team.append(member)
    storage.save_team(team)
    return member


@app.delete("/api/team/{member_id}")
def delete_member(member_id: str):
    team = [m for m in storage.list_team() if m["id"] != member_id]
    storage.save_team(team)
    shutil.rmtree(storage.member_dir(member_id), ignore_errors=True)
    return {"ok": True}


@app.post("/api/team/{member_id}/samples")
async def add_sample(member_id: str, file: UploadFile):
    if not storage.get_member(member_id):
        raise HTTPException(404, "Member not found")
    d = storage.member_dir(member_id)
    n = len(list(d.glob("sample_*.wav"))) + 1
    raw = d / f"sample_{n}.webm"
    raw.write_bytes(await file.read())
    wav = d / f"sample_{n}.wav"
    to_wav16k(raw, wav)
    raw.unlink(missing_ok=True)
    secs = duration(wav)
    if secs < 5:
        wav.unlink(missing_ok=True)
        raise HTTPException(400, f"Only {secs:.1f}s of audio: please speak for at least 10 seconds.")
    backup.schedule()
    return {"seconds": round(secs, 1)}


@app.delete("/api/team/{member_id}/samples")
def clear_samples(member_id: str):
    d = storage.member_dir(member_id)
    for p in list(d.glob("sample_*.wav")) + list(d.glob("embeddings.npz")):
        p.unlink(missing_ok=True)
    return {"ok": True}


@app.get("/api/vocabulary")
def get_vocabulary():
    return storage.read_json(config.DATA / "vocabulary.json", default=[]) or []


@app.put("/api/vocabulary")
def put_vocabulary(body: dict = Body(...)):
    items = [w.strip() for w in re.split(r"[,\n]", body.get("text") or "") if w.strip()]
    items = list(dict.fromkeys(items))[:300]
    storage.write_json(config.DATA / "vocabulary.json", items)
    backup.schedule()
    return items


# ---------------------------------------------------------------- meetings


@app.get("/api/meetings")
def meetings():
    return storage.list_meetings()


@app.post("/api/meetings")
def create_meeting(body: dict = Body(...)):
    mid = storage.new_id()
    storage.meeting_dir(mid).mkdir(parents=True)
    title = (body.get("title") or "").strip() or time.strftime("Meeting %d %b %Y")
    return storage.update_meta(mid, id=mid, title=title, created=time.strftime("%Y-%m-%d %H:%M:%S"),
                               attendees=body.get("attendees") or [], live=bool(body.get("live")),
                               online=bool(body.get("online")), host_member=body.get("host_member") or None,
                               status="recording", stage="")


@app.get("/api/meetings/{mid}")
def get_meeting(mid: str):
    meta = _meeting(mid)
    return {**meta, "running": pipeline.is_running(mid)}


@app.put("/api/meetings/{mid}")
def rename_meeting(mid: str, body: dict = Body(...)):
    """Change the meeting's title (the only editable meeting detail)."""
    _meeting(mid)
    title = (body.get("title") or "").strip()
    if not title:
        raise HTTPException(400, "Title can't be empty")
    meta = storage.update_meta(mid, title=title[:200])
    backup.schedule(mid)
    return meta


@app.get("/api/meetings/{mid}/recording")
def download_recording(mid: str):
    """The meeting recording as an mp3 file named after the meeting."""
    meta = _meeting(mid)
    d = storage.meeting_dir(mid)
    path = d / "playback.mp3"
    if not path.exists():
        src = d / "full.webm"
        if not src.exists():
            raise HTTPException(404, "No recording")
        from .audio import to_mp3
        to_mp3(src, path)
    safe = re.sub(r'[\\/:*?"<>|]+', "", meta["title"]).strip() or "meeting"
    return FileResponse(path, media_type="audio/mpeg",
                        filename=f"{safe} ({meta.get('created', '')[:10]}).mp3")


@app.delete("/api/meetings/{mid}")
def delete_meeting(mid: str):
    _meeting(mid)
    shutil.rmtree(storage.meeting_dir(mid), ignore_errors=True)
    return {"ok": True}


@app.post("/api/meetings/{mid}/audio-chunk")
async def audio_chunk(mid: str, seq: int, request: Request):
    """Continuous recording, appended piece by piece (a backup if the browser crashes)."""
    _meeting(mid)
    data = await request.body()
    path = storage.meeting_dir(mid) / "full.webm"
    with open(path, "wb" if seq == 0 else "ab") as f:
        f.write(data)
    return {"ok": True}


@app.post("/api/meetings/{mid}/audio-full")
async def audio_full(mid: str, file: UploadFile):
    _meeting(mid)
    path = storage.meeting_dir(mid) / "full.webm"
    tmp = path.with_suffix(".upload")
    tmp.write_bytes(await file.read())
    tmp.replace(path)
    return {"ok": True}


@app.put("/api/meetings/{mid}/pauses")
def save_pauses(mid: str, body: dict = Body(...)):
    """Off-the-record pauses: [{at: recorded seconds when paused, started, seconds: length}]."""
    _meeting(mid)
    pauses = []
    for p in body.get("pauses") or []:
        try:
            pauses.append({"at": round(float(p["at"]), 2), "started": str(p.get("started", ""))[:40],
                           "seconds": None if p.get("seconds") is None else int(p["seconds"])})
        except (KeyError, TypeError, ValueError):
            continue
    storage.update_meta(mid, pauses=pauses)
    return {"ok": True}


@app.post("/api/meetings/{mid}/live-chunk")
async def live_chunk(mid: str, index: int, start: float, file: UploadFile):
    if not _meeting(mid).get("live"):
        return {"ok": False, "reason": "live transcript is off for this meeting"}
    d = storage.meeting_dir(mid) / "live"
    d.mkdir(exist_ok=True)
    path = d / f"chunk_{index:04d}.webm"
    path.write_bytes(await file.read())
    if config.groq_key():
        pipeline.live_worker(mid).submit(index, start, path)
    return {"ok": True}


@app.get("/api/meetings/{mid}/live")
def live(mid: str, after: int = 0):
    _meeting(mid)
    data = storage.read_json(storage.meeting_dir(mid) / "live.json", {"utterances": [], "errors": []})
    return {"utterances": data["utterances"][after:], "total": len(data["utterances"]),
            "errors": data["errors"]}


@app.post("/api/meetings/{mid}/finish")
def finish(mid: str):
    _meeting(mid)
    if not (storage.meeting_dir(mid) / "full.webm").exists():
        raise HTTPException(400, "No audio was recorded")
    storage.update_meta(mid, status="processing", stage="Starting", ended=time.strftime("%Y-%m-%d %H:%M:%S"))
    pipeline.start_final(mid)
    return {"ok": True}


@app.post("/api/meetings/{mid}/reprocess")
def reprocess(mid: str):
    _meeting(mid)
    storage.update_meta(mid, status="processing", stage="Starting", error="")
    if not pipeline.start_final(mid):
        raise HTTPException(409, "Already processing")
    return {"ok": True}


@app.post("/api/meetings/{mid}/regenerate-notes")
def regenerate(mid: str):
    _meeting(mid)
    storage.update_meta(mid, status="processing", stage="Starting", error="")
    if not pipeline.start_final(mid, mode="notes"):
        raise HTTPException(409, "Already processing")
    return {"ok": True}


@app.post("/api/meetings/{mid}/regenerate-summary")
def regenerate_summary(mid: str):
    _meeting(mid)
    storage.update_meta(mid, status="processing", stage="Starting", error="")
    if not pipeline.start_final(mid, mode="summary"):
        raise HTTPException(409, "Already processing")
    return {"ok": True}


@app.get("/api/meetings/{mid}/transcript")
def transcript(mid: str):
    _meeting(mid)
    tr = storage.read_json(storage.meeting_dir(mid) / "transcript.json")
    if not tr:
        raise HTTPException(404, "No transcript yet")
    return tr


@app.put("/api/meetings/{mid}/utterances/{uid}")
def edit_utterance(mid: str, uid: str, body: dict = Body(...)):
    _meeting(mid)
    path = storage.meeting_dir(mid) / "transcript.json"
    tr = storage.read_json(path)
    for u in tr["utterances"]:
        if u["id"] == uid:
            text = (body.get("text") or "").strip()
            changed = text != u["text"]
            u["text"] = text
            u["unclear"] = False
            u["check"] = ""
            if changed:
                u["edited"] = True
            elif body.get("confirm"):
                u["confirmed"] = True        # reviewer listened and it's right as written
            storage.write_json(path, tr)
            if changed:
                storage.update_meta(mid, notes_outdated=True)
            backup.schedule(mid)
            return u
    raise HTTPException(404, "Line not found")


@app.post("/api/meetings/{mid}/speakers/{label}")
def rename_speaker(mid: str, label: str, body: dict = Body(...)):
    """Correct who a voice belongs to. Optionally remember the voice for next time."""
    _meeting(mid)
    d = storage.meeting_dir(mid)
    tr = storage.read_json(d / "transcript.json")
    name = (body.get("name") or "").strip()
    member_id = body.get("member_id")
    if member_id:
        m = storage.get_member(member_id)
        if not m:
            raise HTTPException(404, "Member not found")
        name = m["name"]
    if not name or label not in tr["speakers"]:
        raise HTTPException(400, "Bad request")
    added = False
    if not member_id and body.get("learn"):
        # a new name: use the team member with that name, or add them to the team,
        # so their voice is remembered and recognised in later meetings
        team = storage.list_team()
        m = next((x for x in team if x["name"].lower() == name.lower()), None)
        if not m:
            m = {"id": storage.new_id(), "name": name}
            team.append(m)
            storage.save_team(team)
            added = True
        member_id, name = m["id"], m["name"]
    info = tr["speakers"][label]
    old = info.get("display")
    info.update(display=name, name=name, member_id=member_id, status="confirmed")
    for u in tr["utterances"]:
        if str(u["label"]) == label:
            u["speaker"] = name
            u["speaker_status"] = "confirmed"
    storage.write_json(d / "transcript.json", tr)
    _rename_in_notes(d, old, name)
    learned = False
    speakers.forget_voice(f"{mid}_{label}")     # a corrected name: un-learn the old guess
    if body.get("learn") and member_id and (d / "voices.npz").exists():
        voices = dict(np.load(d / "voices.npz"))
        if label in voices:
            speakers.learn_voice(member_id, voices[label], source=f"{mid}_{label}")
            learned = True
    backup.schedule(mid)
    backup.schedule()
    return {"ok": True, "learned": learned, "added": added, "name": name}


def _rename_in_notes(d: Path, old: str | None, new: str) -> None:
    """Carry a corrected speaker name into the existing notes, without rewriting them."""
    notes = storage.read_json(d / "notes.json")
    if not notes or not old or old == new:
        return
    pattern = re.compile(r"(?<!\w)" + re.escape(old) + r"(?!\w)")
    quick = notes.get("quick") or {}
    for q in quick.get("overview", []) + list(quick.get("gists", {}).values()) + quick.get("removed", []):
        q["text"] = pattern.sub(new, q["text"])
    for it in [i for sec in notes["sections"].values() for i in sec] + notes.get("removed", []):
        it["text"] = pattern.sub(new, it["text"])
        for key in ("owner", "person"):
            if it.get(key) == old:
                it[key] = new
        for ev in it.get("evidence", []):
            if ev.get("speaker") == old:
                ev["speaker"] = new
    storage.write_json(d / "notes.json", notes)


@app.get("/api/meetings/{mid}/notes")
def get_notes(mid: str):
    _meeting(mid)
    notes = storage.read_json(storage.meeting_dir(mid) / "notes.json")
    if not notes:
        raise HTTPException(404, "No notes yet")
    return notes


@app.put("/api/meetings/{mid}/notes")
def save_notes(mid: str, body: dict = Body(...)):
    _meeting(mid)
    storage.write_json(storage.meeting_dir(mid) / "notes.json", body)
    storage.update_meta(mid, approved=False)
    backup.schedule(mid)
    return {"ok": True}


@app.post("/api/meetings/{mid}/approve")
def approve(mid: str):
    _meeting(mid)
    meta = storage.update_meta(mid, approved=True, approved_at=time.strftime("%Y-%m-%d %H:%M:%S"))
    backup.schedule(mid)
    return meta


@app.get("/api/meetings/{mid}/audio")
def audio(mid: str):
    _meeting(mid)
    path = storage.meeting_dir(mid) / "playback.mp3"
    if not path.exists():
        raise HTTPException(404, "No audio yet")
    return FileResponse(path, media_type="audio/mpeg")


@app.get("/api/meetings/{mid}/export.md", response_class=PlainTextResponse)
def export_md(mid: str, kind: str = "detailed"):
    """kind: "summary" (quick, one page) or "detailed" (full record with quotes)."""
    meta = _meeting(mid)
    notes = storage.read_json(storage.meeting_dir(mid) / "notes.json")
    tr = storage.read_json(storage.meeting_dir(mid) / "transcript.json") or {"utterances": []}
    if not notes:
        raise HTTPException(404, "No notes yet")
    return render_markdown(meta, notes, tr, kind)
