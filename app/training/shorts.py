"""Render a 30–60 second vertical MP4 from a user-reviewed JSON storyboard.

Usage: python scripts/render_short.py episode.json episode.mp4
Each scene has "visual" (image or video), "audio" and "caption" fields.
Paths are relative to the storyboard. Optional "sources" are editorial metadata.
Requires FFmpeg with libass and a font that supports Arabic.
For local narration install piper-tts in the CLI environment and pass
--piper-model /path/to/voice.onnx with its adjacent voice.onnx.json.
Scenes without audio use their optional speech field or fall back to caption.
"""
import argparse
import json
import math
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


FLOW_PROMO_SECONDS = (4, 13, 12, 9, 7)

AUDIO_FORMATS = "mp3,wav,mov,aac,ogg,flac,matroska,webm"
VISUAL_FORMATS = "png_pipe,jpeg_pipe,image2,mov,matroska,webm"


class ShortsDurationError(ValueError):
    """The combined narration falls outside the supported video duration."""


class ShortsVisualError(ValueError):
    """A scene has no decodable image or video frame."""


class ShortsAudioError(ValueError):
    """A scene has no usable narration track."""


def validate_visuals(paths):
    for index, path in enumerate(paths, start=1):
        try:
            subprocess.run([
                "ffmpeg", "-nostdin", "-v", "error", "-xerror", "-abort_on", "empty_output",
                "-protocol_whitelist", "file", "-format_whitelist", VISUAL_FORMATS,
                "-threads", "2", "-i", str(path), "-map", "0:v:0",
                "-frames:v", "1", "-f", "null", "-",
            ], check=True, stderr=subprocess.PIPE, timeout=15)
        except subprocess.SubprocessError:
            raise ShortsVisualError(f"Scene {index}: upload a readable PNG, JPEG, MP4 or WebM.") from None


def probe(path):
    return json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json",
        "-protocol_whitelist", "file", "-format_whitelist", AUDIO_FORMATS,
        str(path),
    ], timeout=15))


def timestamp(frame):
    seconds, millis = divmod(round(frame * 1000 / 30), 1000)
    return f"00:{seconds // 60:02d}:{seconds % 60:02d},{millis:03d}"


def render(storyboard, output):
    storyboard = storyboard.resolve()
    output = output.resolve()
    if output.suffix.lower() != ".mp4":
        raise ValueError("Output must be an MP4 file")
    brief = json.loads(storyboard.read_text(encoding="utf-8"))
    scenes = brief["scenes"]
    promo = brief.get("preset") == "flow-promo"
    if promo and len(scenes) != len(FLOW_PROMO_SECONDS):
        raise ValueError("Flow promo requires five scenes")
    width, height = (1080, 1920) if promo else (720, 1280)
    if not 1 <= len(scenes) <= 20:
        raise ValueError("Supply 1–20 scenes")

    assets = []
    for index, scene in enumerate(scenes, start=1):
        visual = (storyboard.parent / scene["visual"]).resolve(strict=True)
        audio = (storyboard.parent / scene["audio"]).resolve(strict=True)
        if output in (visual, audio, storyboard):
            raise ValueError("Output must differ from storyboard and input assets")
        caption = scene["caption"].strip()
        if not caption or len(caption) > 220 or any(not line.strip() for line in caption.splitlines()):
            raise ValueError("Supply a brief caption without blank lines")
        try:
            audio_info = probe(audio)
            track = next(track for track in audio_info["streams"] if track["codec_type"] == "audio")
            duration = float(track.get("duration") or audio_info["format"]["duration"])
        except (subprocess.SubprocessError, StopIteration, KeyError, TypeError, ValueError):
            raise ShortsAudioError(f"Scene {index}: narration has no readable audio track or duration.") from None
        if not math.isfinite(duration) or duration <= 0:
            raise ShortsAudioError(f"Scene {index}: narration duration must be positive and finite.")
        if duration > 60:
            raise ShortsDurationError(f"Scene {index}: narration exceeds 60 seconds.")
        frames = math.ceil(duration * 30)
        if promo:
            scene_seconds = FLOW_PROMO_SECONDS[index - 1]
            if frames > scene_seconds * 30:
                raise ShortsDurationError(
                    f"Scene {index}: shorten the narration to {scene_seconds} seconds or less."
                )
            frames = scene_seconds * 30
        assets.append((visual, audio, caption, frames))

    total_frames = sum(asset[3] for asset in assets)
    if not 900 <= total_frames <= 1800:
        raise ShortsDurationError(
            f"Combined narration is {total_frames / 30:.2f} seconds. Use 30–60 seconds."
        )

    with TemporaryDirectory(dir=output.parent) as folder:
        work = Path(folder)

        def encode(*args):
            subprocess.run(
                ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-filter_threads", "1", *args],
                cwd=work, check=True, timeout=180,
            )

        playlist = []
        captions = []
        start = 0
        for index, (visual, audio, caption, frames) in enumerate(assets):
            clip = f"scene-{index}.mov"
            visual_filter = (
                f"scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
                f"fps=30,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1"
            )
            visual_input = ["-stream_loop", "-1"]
            if promo:
                visual_input = []
                visual_filter += f",tpad=stop_mode=clone:stop_duration={frames / 30}"
            encode(
                *visual_input, "-protocol_whitelist", "file",
                "-format_whitelist", VISUAL_FORMATS,
                "-i", str(visual), "-protocol_whitelist", "file",
                "-format_whitelist", AUDIO_FORMATS, "-i", str(audio),
                "-map", "0:v:0", "-map", "1:a:0",
                "-vf", visual_filter,
                "-af", "apad", "-t", str(frames / 30), "-c:v", "libx264",
                "-threads", "2", "-preset", "fast", "-pix_fmt", "yuv420p",
                "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "1", clip,
            )
            playlist.append(f"file '{clip}'\nduration {frames / 30:.9f}\n")
            end = start + frames
            captions.append(f"{index + 1}\n{timestamp(start)} --> {timestamp(end)}\n{caption}\n\n")
            start = end
        (work / "list.txt").write_text("".join(playlist), encoding="utf-8")
        (work / "captions.srt").write_text("".join(captions), encoding="utf-8")
        encode(
            "-f", "concat", "-safe", "1", "-i", "list.txt",
            "-vf", "subtitles=captions.srt:force_style='FontName=DejaVu Sans,FontSize=16,MarginV=38'",
            "-c:v", "libx264", "-threads", "2", "-preset", "fast", "-pix_fmt", "yuv420p",
            "-t", str(total_frames / 30), "-c:a", "aac", "-movflags", "+faststart", "short.mp4",
        )
        result = probe(work / "short.mp4")
        tracks = {track["codec_type"]: track for track in result["streams"]}
        video = tracks.get("video", {})
        if not (
            (video.get("width"), video.get("height")) == (width, height)
            and "audio" in tracks
            and 30 <= float(result["format"]["duration"]) <= 60
            and (not promo or float(video["duration"]) == sum(FLOW_PROMO_SECONDS))
        ):
            raise ValueError("Export did not meet video, audio or duration requirements")
        encode("-i", "short.mp4", "-f", "null", "-")
        (work / "short.mp4").replace(output)


def synthesize_piper(model: Path, config: Path, speech: str, wav: Path) -> None:
    raw = wav.with_suffix(".raw.wav")
    subprocess.run([
        sys.executable, "-m", "piper", "-m", str(model), "-c", str(config), "-f", str(raw),
    ], input=speech, text=True, encoding="utf-8", check=True, timeout=120)
    subprocess.run([
        "ffmpeg", "-nostdin", "-v", "error", "-i", str(raw),
        "-af", "loudnorm=I=-17:TP=-2:LRA=7,apad=pad_dur=0.30",
        "-ar", "48000", "-ac", "1", str(wav),
    ], check=True, timeout=30)


def render_with_piper(storyboard: Path, output: Path, model: Path) -> None:
    """Generate missing narration locally from a storyboard's speech or caption."""
    storyboard = storyboard.resolve()
    model = model.resolve(strict=True)
    config = Path(f"{model}.json").resolve(strict=True)
    brief = json.loads(storyboard.read_text(encoding="utf-8"))
    scenes = brief["scenes"]
    if not 1 <= len(scenes) <= 20:
        raise ValueError("Supply 1–20 scenes")
    if output.resolve() in (storyboard, model, config):
        raise ValueError("Output must differ from storyboard and model")

    with TemporaryDirectory(prefix="flow-piper-") as directory:
        work = Path(directory)
        for index, scene in enumerate(scenes, start=1):
            scene["visual"] = str((storyboard.parent / scene["visual"]).resolve(strict=True))
            if scene.get("audio"):
                scene["audio"] = str((storyboard.parent / scene["audio"]).resolve(strict=True))
                continue
            speech = (scene.get("speech") or scene["caption"]).strip()
            if not 1 <= len(speech) <= 220:
                raise ValueError(f"Scene {index}: provide 1–220 characters of narration")
            wav = work / f"{index}.wav"
            synthesize_piper(model, config, speech, wav)
            scene["audio"] = str(wav)
        staged = work / "storyboard.json"
        staged.write_text(json.dumps(brief, ensure_ascii=False), encoding="utf-8")
        render(staged, output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("storyboard", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--piper-model", type=Path, help="Local Piper ONNX voice for scenes without audio")
    args = parser.parse_args()
    if args.piper_model:
        render_with_piper(args.storyboard, args.output, args.piper_model)
    else:
        render(args.storyboard, args.output)
