"""Authenticated, bounded export of caller-supplied Shorts scenes."""
import asyncio
from importlib.util import find_spec
import json
import logging
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import mkdtemp
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask

from app.core.rate_limit import ai_rate_limit, require_rate_limit
from app.tenancy.context import OrgContext, org_context
from app.training.cinematic import Motion, Orientation, render_sequence
from app.training.shorts import ShortsAudioError, ShortsDurationError, ShortsVisualError, render, render_with_piper, synthesize_piper, validate_visuals

router = APIRouter(prefix="/api/training", tags=["training"])
log = logging.getLogger(__name__)
render_lock = asyncio.Lock()
MAX_BYTES = 40 * 1024 * 1024


def get_piper_model() -> Path:
    model_setting = os.environ.get("FLOW_SHORTS_PIPER_MODEL", "").strip()
    piper_model = Path(model_setting)
    if (
        not model_setting or not piper_model.is_file()
        or not Path(f"{piper_model.resolve()}.json").is_file() or find_spec("piper") is None
    ):
        raise HTTPException(503, "Local Piper narration is unavailable on this server.")
    return piper_model.resolve()


@router.post("/shorts/narration/preview", response_class=FileResponse)
async def preview_narration(
    request: Request,
    text: Annotated[str, Form(max_length=220)],
    ctx: Annotated[OrgContext, Depends(org_context)],
):
    require_rate_limit(request, key_prefix="shorts_narration_preview", max_calls=8)
    speech = text.strip()
    if not speech:
        raise HTTPException(422, "Enter narration text to preview.")
    model = get_piper_model()
    if render_lock.locked():
        raise HTTPException(429, "Video renderer is busy. Retry shortly.")

    async with render_lock:
        directory = Path(mkdtemp(prefix="flow-speech-"))
        output = directory / "narration.wav"
        try:
            await run_media_worker(synthesize_piper, model, Path(f"{model}.json"), speech, output)
            return FileResponse(
                output, media_type="audio/wav", filename="narration.wav",
                headers={"Cache-Control": "private, no-store"},
                background=BackgroundTask(shutil.rmtree, directory, ignore_errors=True),
            )
        except (FileNotFoundError, subprocess.SubprocessError):
            shutil.rmtree(directory, ignore_errors=True)
            log.info("Shorts narration preview failed for organization %s", ctx.org_id)
            raise HTTPException(503, "Local narration preview could not be generated.") from None
        except BaseException:
            shutil.rmtree(directory, ignore_errors=True)
            raise


@router.post("/shorts/render", response_class=FileResponse)
async def render_short(
    request: Request,
    visuals: Annotated[list[UploadFile], File()],
    captions: Annotated[list[str], Form()],
    ctx: Annotated[OrgContext, Depends(org_context)],
    narration: Annotated[list[UploadFile] | None, File()] = None,
    synthesize: Annotated[bool, Form()] = False,
    speech_texts: Annotated[list[str] | None, Form()] = None,
    speech_provider: Annotated[Literal["openai", "piper"], Form()] = "openai",
    preview_audio: Annotated[list[UploadFile] | None, File()] = None,
    preview_scene: Annotated[list[int] | None, Form()] = None,
):
    ai_rate_limit(request, max_calls=5)
    narration = narration or []
    if not 1 <= len(visuals) == len(captions) <= 6:
        raise HTTPException(422, "Provide matching visuals and captions for 1–6 scenes")
    if (synthesize and narration) or (not synthesize and len(narration) != len(visuals)):
        raise HTTPException(422, "Choose either uploaded narration for every scene or AI narration")
    captions = [caption.strip() for caption in captions]
    if any(not caption or len(caption) > 220 or any(not line.strip() for line in caption.splitlines())
           for caption in captions):
        raise HTTPException(422, "Supply a brief caption without blank lines for each scene")
    use_piper = synthesize and speech_provider == "piper"
    preview_audio = preview_audio or []
    preview_scene = preview_scene or []
    if (
        len(preview_audio) != len(preview_scene)
        or len(set(preview_scene)) != len(preview_scene)
        or any(not 0 <= index < len(visuals) for index in preview_scene)
        or (preview_audio and not use_piper)
    ):
        raise HTTPException(422, "Provide one Piper preview per valid, unique scene index.")
    previews = dict(zip(preview_scene, preview_audio))
    assets = visuals + narration + preview_audio
    if sum(file.size or 0 for file in assets) > MAX_BYTES:
        raise HTTPException(413, "Scene assets exceed 40 MiB combined")
    if speech_texts is not None and (
        not synthesize or len(speech_texts) != len(captions)
        or any(len(text.strip()) > 220 for text in speech_texts)
    ):
        raise HTTPException(422, "Provide up to 220 characters of AI narration text per scene")
    speech_inputs = [
        text.strip() or caption for text, caption in zip(speech_texts or captions, captions)
    ]
    speech_key = os.environ.get("FLOW_SHORTS_TTS_API_KEY", "").strip()
    needs_piper = use_piper and len(previews) < len(visuals)
    piper_model = get_piper_model() if needs_piper else None
    if synthesize and not use_piper and not speech_key:
        raise HTTPException(503, "AI narration is unavailable. Upload recorded narration instead.")
    if render_lock.locked():
        raise HTTPException(429, "Video renderer is busy. Retry shortly.")

    async with render_lock:
        directory = Path(mkdtemp(prefix="flow-short-"))
        try:
            scenes = []
            remaining = MAX_BYTES
            for index, (visual, caption) in enumerate(zip(visuals, captions)):
                scene = {"caption": caption}
                uploads = [("visual", visual)]
                if not synthesize:
                    uploads.append(("audio", narration[index]))
                elif index in previews:
                    uploads.append(("audio", previews[index]))
                for field, uploaded in uploads:
                    name = f"{index}-{field}"
                    with (directory / name).open("wb") as handle:
                        while chunk := await uploaded.read(1024 * 1024):
                            remaining -= len(chunk)
                            if remaining < 0:
                                raise HTTPException(413, "Scene assets exceed 40 MiB combined")
                            handle.write(chunk)
                    scene[field] = name
                scenes.append(scene)
            await run_media_worker(validate_visuals, [directory / scene["visual"] for scene in scenes])
            if use_piper:
                for scene, speech in zip(scenes, speech_inputs):
                    scene["speech"] = speech
            elif synthesize:
                await generate_narration(speech_key, directory, scenes, speech_inputs)
            brief = directory / "storyboard.json"
            brief.write_text(json.dumps({"scenes": scenes}), encoding="utf-8")
            output = directory / "short.mp4"

            if piper_model is not None:
                await run_media_worker(render_with_piper, brief, output, piper_model)
            else:
                await run_media_worker(render, brief, output)
            return FileResponse(
                output, media_type="video/mp4", filename="short.mp4",
                headers={"Cache-Control": "private, no-store"},
                background=BackgroundTask(shutil.rmtree, directory, ignore_errors=True),
            )
        except FileNotFoundError:
            shutil.rmtree(directory, ignore_errors=True)
            raise HTTPException(503, "Video renderer is unavailable") from None
        except (ShortsAudioError, ShortsDurationError, ShortsVisualError) as exc:
            shutil.rmtree(directory, ignore_errors=True)
            raise HTTPException(422, str(exc)) from None
        except (ValueError, subprocess.SubprocessError):
            shutil.rmtree(directory, ignore_errors=True)
            log.info("Short rendering failed for organization %s", ctx.org_id)
            raise HTTPException(422, "Could not render these assets. Check media, captions and duration.") from None
        except BaseException:
            shutil.rmtree(directory, ignore_errors=True)
            raise

@router.post("/cinematic-shot/render", response_class=FileResponse)
async def render_cinematic_shot(
    request: Request,
    image: Annotated[list[UploadFile], File()],
    motion: Annotated[list[Motion], Form()],
    orientation: Annotated[Orientation, Form()],
    seconds: Annotated[list[int], Form()],
    ctx: Annotated[OrgContext, Depends(org_context)],
    start: Annotated[list[int] | None, Form()] = None,
):
    ai_rate_limit(request, max_calls=5)
    if not 1 <= len(image) == len(motion) == len(seconds) <= 3:
        raise HTTPException(422, "Provide matching media, moves and durations for 1–3 shots.")
    if any(not 4 <= duration <= 10 for duration in seconds):
        raise HTTPException(422, "Every shot must last 4–10 seconds.")
    starts = start if start is not None else [0] * len(image)
    if len(starts) != len(image) or any(not 0 <= offset <= 3600 for offset in starts):
        raise HTTPException(422, "Provide a start time between 0 and 3600 seconds for each shot.")
    max_bytes = 40 * 1024 * 1024
    if sum(upload.size or 0 for upload in image) > max_bytes:
        raise HTTPException(413, "Media must total at most 40 MiB.")
    if render_lock.locked():
        raise HTTPException(429, "Video renderer is busy. Retry shortly.")

    async with render_lock:
        directory = Path(mkdtemp(prefix="flow-shot-"))
        output = directory / "cinematic-shot.mp4"
        try:
            remaining = max_bytes
            shots = []
            for index, (upload, move, duration, offset) in enumerate(zip(image, motion, seconds, starts, strict=True)):
                content = await upload.read(remaining + 1)
                remaining -= len(content)
                if remaining < 0:
                    raise HTTPException(413, "Media must total at most 40 MiB.")
                if content.startswith(b"\x89PNG\r\n\x1a\n"):
                    image_format = "png_pipe"
                elif content.startswith(b"\xff\xd8\xff"):
                    image_format = "jpeg_pipe"
                elif content[4:8] == b"ftyp":
                    image_format = "mov"
                elif content.startswith(b"\x1a\x45\xdf\xa3"):
                    image_format = "matroska"
                else:
                    raise HTTPException(422, f"Shot {index + 1} needs a JPEG, PNG, MP4 or WebM file.")
                source = directory / f"image-{index}"
                source.write_bytes(content)
                shots.append((source, image_format, move, duration, offset))
            await run_media_worker(render_sequence, shots, output, orientation)
        except FileNotFoundError:
            shutil.rmtree(directory, ignore_errors=True)
            raise HTTPException(503, "Video renderer is unavailable.") from None
        except (ValueError, subprocess.SubprocessError):
            shutil.rmtree(directory, ignore_errors=True)
            log.info("Cinematic render failed for organization %s", ctx.org_id)
            raise HTTPException(422, "Could not render the shot. Check the media and start time.") from None
        except BaseException:
            shutil.rmtree(directory, ignore_errors=True)
            raise
        return FileResponse(
            output, media_type="video/mp4", filename=output.name,
            headers={"Cache-Control": "private, no-store"},
            background=BackgroundTask(shutil.rmtree, directory, ignore_errors=True),
        )


async def run_media_worker(operation, *args):
    worker = asyncio.create_task(asyncio.to_thread(operation, *args))
    try:
        await asyncio.shield(worker)
    except asyncio.CancelledError:
        await asyncio.gather(worker, return_exceptions=True)
        raise


async def generate_narration(
    api_key: str, directory: Path, scenes: list[dict[str, str]], speech_inputs: list[str],
) -> None:
    from openai import APIError, AsyncOpenAI

    try:
        async with AsyncOpenAI(api_key=api_key, timeout=25, max_retries=0) as client:
            for index, (scene, speech_input) in enumerate(zip(scenes, speech_inputs)):
                name = f"{index}-speech.mp3"
                async with client.audio.speech.with_streaming_response.create(
                    model="gpt-4o-mini-tts", voice="alloy", input=speech_input,
                    response_format="mp3",
                ) as response:
                    size = 0
                    with (directory / name).open("wb") as handle:
                        async for chunk in response.iter_bytes(chunk_size=65536):
                            size += len(chunk)
                            if size > 2 * 1024 * 1024:
                                raise HTTPException(502, "AI narration response exceeded the size limit")
                            handle.write(chunk)
                    if not size:
                        raise HTTPException(502, "AI narration returned empty audio")
                scene["audio"] = name
    except APIError as exc:
        log.warning("Shorts narration provider failed: %s", type(exc).__name__)
        raise HTTPException(502, "AI narration failed. Try again or upload recorded narration.") from None
