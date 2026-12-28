"""Real FFmpeg audio processing tests; synthetic test signals, never user audio."""
import io
import math
import struct
import subprocess
import wave

import pytest

from app.video_factory.recordings import RecordingError, effective_board, prepare_recordings
from app.video_factory.renderer import narration_slot
from app.video_factory.storyboard import Storyboard


def sample_recording(*segments: float, gap: float = 2.05) -> bytes:
    """Speech-like test signals (non-musical tones with a modulated envelope)."""
    rate = 16000
    raw = []
    for index, seconds in enumerate(segments):
        if index:
            raw.append(b"\0" * (int(gap * rate) * 2))
        raw.append(b"".join(struct.pack("<h", int(5000 * (0.65 + 0.35 * math.sin(i / 70)) *
                                                 math.sin(i * (0.09 + index * 0.02))))
                            for i in range(int(rate * seconds))))
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(rate)
        f.writeframes(b"".join(raw))
    return buffer.getvalue()


@pytest.mark.parametrize("extension,codec", [("mp3", "libmp3lame"), ("m4a", "aac"), ("ogg", "libvorbis"), ("wav", "pcm_s16le")])
def test_phone_formats_decode_real_audio(tmp_path, extension, codec):
    source, dest = tmp_path / "source.wav", tmp_path / f"recording.{extension}"
    source.write_bytes(sample_recording(1.0))
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(source), "-c:a", codec, str(dest)], check=True)
    result = prepare_recordings(dest.read_bytes(), expected=1, split=False)[0]
    assert 800 <= result.duration_ms <= 1250
    with wave.open(io.BytesIO(result.wav)) as audio:
        assert (audio.getnchannels(), audio.getsampwidth(), audio.getframerate()) == (1, 2, 16000)


def test_six_lines_split_in_order_and_refuse_wrong_count():
    durations = [0.8, 1.0, 1.2, 1.4, 1.6, 1.8]
    data = sample_recording(*durations)
    pieces = prepare_recordings(data, expected=6, split=True)
    assert len(pieces) == 6
    assert [p.duration_ms for p in pieces] == sorted(p.duration_ms for p in pieces)
    assert all(abs(p.duration_ms - target * 1000) < 200 for p, target in zip(pieces, durations))
    with pytest.raises(RecordingError, match="Expected 5 spoken lines, detected 6"):
        prepare_recordings(data, expected=5, split=True)
    with pytest.raises(RecordingError, match="Expected 2 spoken lines, detected 1"):
        prepare_recordings(sample_recording(1, 1, gap=0.4), expected=2, split=True)


def test_individual_recording_preserves_internal_pause():
    piece = prepare_recordings(sample_recording(0.8, 0.9, gap=2.05), expected=1, split=False)[0]
    assert piece.duration_ms > 3500


def test_reject_invalid_silent_and_non_audio_input(tmp_path):
    for data, code in [(b"", 413), (b"not an audio file", 415), (sample_recording(0), 422)]:
        with pytest.raises(RecordingError) as exc:
            prepare_recordings(data, expected=1, split=False)
        assert exc.value.status == code
    path = tmp_path / "video.mp4"
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i", "color=blue:s=64x64:r=5:d=1",
                    "-f", "lavfi", "-i", "sine=frequency=300:duration=1", "-c:v", "libx264", "-c:a", "aac", str(path)], check=True)
    with pytest.raises(RecordingError) as exc:
        prepare_recordings(path.read_bytes(), expected=1, split=False)
    assert exc.value.status == 415


def test_recordings_extend_scene_and_transition_without_changing_storyboard():
    board = Storyboard.model_validate({"title": "T", "scenes": [
        {"id": "one", "title": "One", "plate": "bg", "seconds": 2, "narration": "First"},
        {"id": "two", "title": "Two", "plate": "bg", "seconds": 3, "narration": "Second"},
    ]})
    effective = effective_board(board, {"one": 4200, "two": 800})
    assert board.scenes[0].seconds == 2
    assert narration_slot(effective, 0) >= 4.2
    assert effective.scenes[1].seconds == 3
    assert effective.total_seconds() > board.total_seconds()
    with pytest.raises(RecordingError, match="too long"):
        effective_board(board, {"one": 20000})
