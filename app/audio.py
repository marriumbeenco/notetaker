"""Audio conversion helpers built on the ffmpeg binary bundled by imageio-ffmpeg."""
import subprocess
from pathlib import Path

import imageio_ffmpeg
import numpy as np
import soundfile as sf

FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
SR = 16000


def _run(args: list[str]) -> None:
    proc = subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "error", "-y", *args],
                          capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg failed: {proc.stderr.strip()[:500]}")


def to_wav16k(src: Path, dst: Path) -> None:
    """Any audio (e.g. browser webm/opus) -> 16 kHz mono 16-bit wav."""
    _run(["-i", str(src), "-ac", "1", "-ar", str(SR), "-c:a", "pcm_s16le", str(dst)])


def to_mp3(src: Path, dst: Path) -> None:
    """Seekable file for playback in the review screen."""
    _run(["-i", str(src), "-ac", "1", "-c:a", "libmp3lame", "-b:a", "64k", str(dst)])


def channel_energy(src: Path, dst: Path, frame: float = 0.1) -> np.ndarray:
    """Per-frame energy of each channel of a 2-channel recording -> array (frames, 2).
    Used for online meetings: channel 0 = this laptop's microphone, 1 = the meeting tab."""
    _run(["-i", str(src), "-ac", "2", "-ar", str(SR), "-c:a", "pcm_s16le", str(dst)])
    n = int(SR * frame)
    out = []
    try:
        for block in sf.blocks(str(dst), blocksize=n, dtype="float32", always_2d=True):
            if block.shape[1] < 2:
                return np.zeros((0, 2), dtype=np.float32)
            out.append((block[:, :2] ** 2).mean(axis=0))
    finally:
        dst.unlink(missing_ok=True)
    return np.array(out, dtype=np.float32).reshape(-1, 2)


def load_wav(path: Path) -> np.ndarray:
    data, sr = sf.read(str(path), dtype="float32", always_2d=False)
    if data.ndim > 1:
        data = data.mean(axis=1)
    if sr != SR:
        raise ValueError(f"expected {SR} Hz audio, got {sr}")
    return data


def duration(path: Path) -> float:
    info = sf.info(str(path))
    return info.frames / info.samplerate
