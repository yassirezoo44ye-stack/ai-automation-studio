"""Bounded local audio decoding, pause-based splitting and narration timing.

Only normalized mono PCM is persisted; the original upload stays temporary.
Silence detection is energy-based, not speech recognition or lip sync.
"""
from __future__ import annotations

import hashlib
import io
import json
import math
import shutil
import subprocess
import sys
import tempfile
import threading
import wave
from array import array
from dataclasses import dataclass
from pathlib import Path

from app.video_factory.renderer import VOICE_LEAD_IN, narration_slot
from app.video_factory.storyboard import Storyboard

MAX_UPLOAD_BYTES = 16 * 1024 * 1024
MAX_EPISODE_SECONDS = 180
RATE = 16000
FRAME = RATE // 50  # 20 ms
PAUSE_FRAMES = 90   # 1.8 s permits a slightly imperfect two-second pause
MAX_SCENE_SECONDS = 20
_decode_slots = threading.BoundedSemaphore(2)


class RecordingError(ValueError):
    def __init__(self, message: str, status: int = 422):
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class Recording:
    wav: bytes
    duration_ms: int


def narration_hash(text: str) -> str:
    return hashlib.sha256(text.strip().encode()).hexdigest()


def effective_seconds(board: Storyboard, index: int, duration_ms: int) -> float:
    """Keep normal scene lengths, or add room for the unaccelerated recording."""
    scene = board.scenes[index]
    if duration_ms / 1000 <= narration_slot(board, index):
        return scene.seconds
    overlap = board.transition_seconds if index < len(board.scenes) - 1 else 0
    seconds = math.ceil((duration_ms / 1000 + overlap + VOICE_LEAD_IN + 0.15) * 10) / 10
    if seconds > MAX_SCENE_SECONDS:
        raise RecordingError(f"Recording for {scene.title} is too long for one 20-second scene; split the line")
    return seconds


def effective_board(board: Storyboard, durations: dict[str, int]) -> Storyboard:
    scenes = [s.model_copy(update={"seconds": effective_seconds(board, i, durations[s.id])})
              if s.id in durations else s for i, s in enumerate(board.scenes)]
    return board.model_copy(update={"scenes": scenes})


def _run(args: list[str]) -> str:
    try:
        result = subprocess.run(args, capture_output=True, text=True, timeout=45, check=True)
        return result.stdout
    except FileNotFoundError:
        raise RecordingError("Audio processing is unavailable on this server", 503) from None
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
        raise RecordingError("Could not decode this recording as supported audio", 415) from None


def _decode(data: bytes) -> array:
    if not data or len(data) > MAX_UPLOAD_BYTES:
        raise RecordingError("Recording must be 1 byte to 16 MB", 413)
    if not all(shutil.which(tool) for tool in ("ffmpeg", "ffprobe")):
        raise RecordingError("Audio processing is unavailable on this server", 503)
    # Restrict input containers and protocols, irrespective of filename/MIME.
    settings = ["-protocol_whitelist", "file,pipe", "-format_whitelist", "wav,mp3,ogg,mov,mp4,m4a,3gp,3g2,mj2"]
    with tempfile.TemporaryDirectory(prefix="flow-voice-") as directory:
        source, decoded = Path(directory) / "upload", Path(directory) / "decoded.wav"
        source.write_bytes(data)
        facts = json.loads(_run(["ffprobe", "-v", "error", *settings, "-show_streams", "-of", "json", str(source)]))
        streams = facts.get("streams", [])
        if (sum(s.get("codec_type") == "audio" for s in streams) != 1 or
                any(s.get("codec_type") != "audio" and not s.get("disposition", {}).get("attached_pic") for s in streams)):
            raise RecordingError("Upload a single audio track, not a video or document", 415)
        _run(["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-y", *settings, "-threads", "1", "-i", str(source),
              "-map", "0:a:0", "-vn", "-sn", "-dn", "-t", str(MAX_EPISODE_SECONDS + 1),
              "-af", "highpass=f=70,afftdn=nf=-35", "-ac", "1", "-ar", str(RATE), "-c:a", "pcm_s16le", str(decoded)])
        with wave.open(str(decoded), "rb") as file:
            if file.getnframes() > MAX_EPISODE_SECONDS * RATE:
                raise RecordingError("Recording cannot exceed 180 seconds", 413)
            samples = array("h", file.readframes(file.getnframes()))
    if sys.byteorder != "little":
        samples.byteswap()
    return samples


def _rms(samples: array) -> float:
    return math.sqrt(sum(v * v for v in samples) / max(len(samples), 1))


def _normalized(samples: array) -> Recording:
    # Bound gain to avoid amplifying quiet background noise; prevent clipping.
    peak = max(abs(v) for v in samples)
    gain = min(4.0, 2800 / max(_rms(samples), 1), 29000 / max(peak, 1))
    normalized = array("h", (round(v * gain) for v in samples))
    if sys.byteorder != "little":
        normalized.byteswap()
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(RATE)
        out.writeframes(normalized.tobytes())
    return Recording(buffer.getvalue(), math.ceil(len(samples) * 1000 / RATE))


def prepare_recordings(data: bytes, *, expected: int, split: bool) -> list[Recording]:
    """Exactly one segment per line; never guess when pause count is incorrect."""
    if not _decode_slots.acquire(blocking=False):
        raise RecordingError("Audio processor is busy; try again shortly", 429)
    try:
        return _prepare(data, expected=expected, split=split)
    finally:
        _decode_slots.release()


def _prepare(data: bytes, *, expected: int, split: bool) -> list[Recording]:
    samples = _decode(data)
    levels = [_rms(samples[i:i + FRAME]) for i in range(0, len(samples), FRAME)]
    threshold = max(65, min(350, max(levels, default=0) * 0.045))
    active = [i for i, level in enumerate(levels) if level >= threshold]
    if len(active) < 5:
        raise RecordingError("No clear recording was detected")
    spans = []
    start = previous = active[0]
    for index in active[1:]:
        if split and index - previous - 1 >= PAUSE_FRAMES:
            spans.append((start, previous))
            start = index
        previous = index
    spans.append((start, previous))
    if len(spans) != expected:
        raise RecordingError(f"Expected {expected} spoken lines, detected {len(spans)}; pause for two seconds between lines")
    # Preserve 80 ms before and after detected sound; retain shorter internal pauses.
    pieces = [samples[max(0, start - 4) * FRAME:min(len(samples), (end + 5) * FRAME)] for start, end in spans]
    if any(len(p) < RATE // 5 for p in pieces):
        raise RecordingError("A recording segment is too short; record the full line")
    return [_normalized(p) for p in pieces]
