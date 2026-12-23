"""Copy meetings to a second folder, normally inside Google Drive for desktop.

The laptop copy (MOM_DATA_DIR / data) stays the main one, so the app works at
full speed and offline. Every time a meeting changes, it is copied to
MOM_BACKUP_DIR in a layout that is easy to browse from a phone:

    <backup>/Meetings/2026-12-21 Launch planning (a1b2c3)/
        Recording.mp3
        Quick summary.md
        Detailed notes.md
        Transcript.txt
        _app_data/   (the app's own files, to restore everything if needed)
    <backup>/_team_voices/   (voice samples, so another laptop can use them)

Deleting a meeting in the app does NOT delete its copy in Drive (it is a backup).
"""
import re
import shutil
import threading
import time
import traceback
from pathlib import Path

from . import config, storage
from .export import render_markdown, render_transcript

APP_FILES = ("meta.json", "transcript.json", "notes.json", "live.json", "voices.npz")
_pending: set[str] = set()
_lock = threading.Lock()
_sync_lock = threading.Lock()


def backup_root() -> Path | None:
    p = config.env("MOM_BACKUP_DIR")
    return Path(p) if p else None


def status() -> dict:
    root = backup_root()
    if not root:
        return {"enabled": False}
    return {"enabled": True, "path": str(root), "reachable": root.exists() or root.parent.exists()}


def _safe(name: str) -> str:
    name = re.sub(r'[\\/:*?"<>|\r\n\t]+', " ", name)
    return re.sub(r"\s+", " ", name).strip()[:80] or "Meeting"


def _copy_if_changed(src: Path, dst: Path) -> None:
    if not src.exists():
        return
    if dst.exists() and dst.stat().st_size == src.stat().st_size and dst.stat().st_mtime >= src.stat().st_mtime:
        return
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".part")
    shutil.copy2(src, tmp)
    tmp.replace(dst)


def _write_if_changed(dst: Path, text: str) -> None:
    if dst.exists() and dst.read_text(encoding="utf-8") == text:
        return
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(text, encoding="utf-8")


def sync_meeting(mid: str) -> None:
    root = backup_root()
    if not root:
        return
    meta = storage.get_meta(mid)
    if not meta or meta.get("status") in ("recording", "processing"):
        return
    src = storage.meeting_dir(mid)
    tag = f"({mid[-6:]})"
    meetings = root / "Meetings"
    meetings.mkdir(parents=True, exist_ok=True)
    name = f"{meta.get('created', '')[:10]} {_safe(meta.get('title', 'Meeting'))} {tag}"
    target = meetings / name
    # the title may have changed since the last copy: rename the folder
    existing = [p for p in meetings.iterdir() if p.is_dir() and p.name.endswith(tag)]
    if existing and existing[0] != target and not target.exists():
        existing[0].rename(target)

    _copy_if_changed(src / "playback.mp3", target / "Recording.mp3")
    notes = storage.read_json(src / "notes.json")
    tr = storage.read_json(src / "transcript.json")
    if notes and tr:
        _write_if_changed(target / "Quick summary.md", render_markdown(meta, notes, tr, "summary"))
        _write_if_changed(target / "Detailed notes.md", render_markdown(meta, notes, tr, "detailed"))
    if tr:
        _write_if_changed(target / "Transcript.txt", render_transcript(meta, tr))
    for f in APP_FILES:
        _copy_if_changed(src / f, target / "_app_data" / f)
    storage.update_meta(mid, backed_up_at=time.strftime("%Y-%m-%d %H:%M"), backup_error="")


def sync_team() -> None:
    root = backup_root()
    if not root:
        return
    for p in storage.TEAM_DIR.rglob("*"):
        if p.is_file() and not p.name.endswith(".tmp"):
            _copy_if_changed(p, root / "_team_voices" / p.relative_to(storage.TEAM_DIR))


def _run(mid: str | None):
    time.sleep(3)                      # let a burst of edits settle first
    with _lock:
        _pending.discard(mid or "__team__")
    with _sync_lock:
        try:
            if mid:
                sync_meeting(mid)
            else:
                sync_team()
        except Exception as e:
            traceback.print_exc()
            if mid:
                try:
                    storage.update_meta(mid, backup_error=f"{type(e).__name__}: {e}")
                except Exception:
                    pass


def schedule(mid: str | None = None) -> None:
    """Copy a meeting (or, with no id, the team voices) in the background."""
    if not backup_root():
        return
    key = mid or "__team__"
    with _lock:
        if key in _pending:
            return
        _pending.add(key)
    threading.Thread(target=_run, args=(mid,), daemon=True).start()


def sync_all() -> None:
    """At startup: copy anything not yet copied (e.g. made while Drive was off)."""
    if not backup_root():
        return

    def go():
        with _sync_lock:
            try:
                sync_team()
                for m in storage.list_meetings():
                    try:
                        sync_meeting(m["id"])
                    except Exception as e:
                        storage.update_meta(m["id"], backup_error=f"{type(e).__name__}: {e}")
            except Exception:
                traceback.print_exc()
    threading.Thread(target=go, daemon=True).start()
