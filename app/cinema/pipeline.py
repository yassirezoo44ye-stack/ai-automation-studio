"""Flow Video Factory: Idea → Script → Storyboard → Characters → Keyframes →
Motion → Voice → Editing → Quality review → Export.

State is one JSON-serialisable dict, checkpointed after every stage and every
scene, so a stopped job resumes where it stopped and only changed or failed
scenes are produced again. All engines used by default are free and local;
the cost ledger stays at zero unless an approved commercial provider is used.
"""
from __future__ import annotations

import asyncio
import shutil
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable, Iterator

from app.cinema import acting, action, cartoon, composer, quality, score, sound, tune, upscale, vision
from app.cinema.generator import Keyframe, ProceduralGenerator, character_sheet, paint_character, pick_image_generator
from app.cinema.model_lab import record_benchmark
from app.cinema.motion import animate, grey, interpolate, track_motion
from app.cinema.resources import measure, peak_rss_mb, release_memory, probe
from app.cinema.story import ASPECTS, MODES, PREVIEW_SCALE, LLM, direct, scene_fingerprint, write_script
from app.cinema import providers

STAGES = ("idea", "script", "storyboard", "characters", "voice", "scenes", "editing", "quality", "export")
EDITABLE = {"title", "description", "narration", "dialogue", "camera", "lighting", "framing", "transition", "prompt",
            "pictures", "acting"}
PARTICLES = {"climax": "sparks", "rising": "dust", "resolution": None, "setup": None, "inciting": None}


def _never() -> bool:
    return False


class Cancelled(Exception):
    pass


class ApprovalRequired(Exception):
    def __init__(self, estimate: dict[str, Any]):
        super().__init__("spend approval required")
        self.estimate = estimate


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _event(state: dict[str, Any], msg: str) -> None:
    state.setdefault("events", []).append({"at": _now(), "msg": msg})
    state["events"] = state["events"][-80:]


def new_project(idea: str, *, mode: str = "cinematic", aspect: str | None = None, language: str = "ar",
                duration: float = 30.0, scenes: int = 5, budget_usd: float = 0.0, title: str = "",
                provider: str = "flow-native", series: dict[str, Any] | None = None) -> dict[str, Any]:
    mode = mode if mode in MODES else "cinematic"
    return {
        "id": str(uuid.uuid4()), "title": title[:80], "idea": idea[:600], "mode": mode,
        "aspect": aspect if aspect in ASPECTS else MODES[mode]["aspect"], "language": language[:8],
        "duration": max(6.0, min(float(duration), 300.0)), "n_scenes": max(1, min(int(scenes), 12)),
        "budget_usd": max(0.0, float(budget_usd)), "provider": provider,
        "status": "draft", "stages": {s: {"status": "pending"} for s in STAGES},
        "characters": [], "scenes": [], "storyboard": {}, "script": {},
        "cost": {"estimated_usd": 0.0, "spent_usd": 0.0, "ledger": []}, "approvals": [],
        "versions": [], "metrics": {}, "events": [], "series": series or {"episode": 1},
        "created_at": _now(),
    }


async def plan(state: dict[str, Any], *, llm: LLM | None = None, previous: dict[str, Any] | None = None) -> dict[str, Any]:
    """Idea → script → storyboard → character bible (no media yet, no cost)."""
    m = state.setdefault("metrics", {})
    state["stages"]["idea"] = {"status": "done"}
    with measure(m, "script"):
        script = await write_script(state["idea"], n_scenes=state["n_scenes"], language=state["language"],
                                    mode=state["mode"], llm=llm, previous=previous, duration=state["duration"])
    state["script"] = {k: script[k] for k in ("title", "logline", "writer", "ai_failed")}
    state["title"] = state["title"] or script["title"]
    state["characters"] = script["characters"]
    state["stages"]["script"] = {"status": "done", "writer": script["writer"]}
    board = direct(script, mode=state["mode"], aspect=state["aspect"], duration=state["duration"],
                   language=state["language"])
    state["storyboard"] = {k: board[k] for k in ("aspect", "resolution", "style", "render_style")}
    state["scenes"] = board["scenes"]
    state["stages"]["storyboard"] = {"status": "done"}
    state["stages"]["characters"] = {"status": "done", "count": len(state["characters"])}
    state["status"] = "planned"
    _event(state, f"Planned {len(state['scenes'])} scenes with {len(state['characters'])} characters ({script['writer']}).")
    return state


def edit_scene(state: dict[str, Any], scene_id: str, patch: dict[str, Any]) -> dict[str, Any]:
    scene = next((s for s in state["scenes"] if s["id"] == scene_id), None)
    if scene is None:
        raise KeyError(scene_id)
    for k, v in patch.items():
        if k in EDITABLE:
            scene[k] = v
    scene["version"] = int(scene.get("version", 1)) + 1
    scene["status"] = "planned"
    scene["attempts"] = 0
    _event(state, f"Edited scene {scene_id}; only this scene will be produced again.")
    return scene


def set_voice(state: dict[str, Any], character_id: str, voice: str) -> dict[str, Any]:
    """Change one character's voice; only the scenes where they speak are produced again."""
    char = next((c for c in state["characters"] if c["id"] == character_id), None)
    if char is None:
        raise KeyError(character_id)
    if char.get("voice") != voice:
        char["voice"] = voice
        for scene in state["scenes"]:
            if any(d.get("character") == char["name"] for d in scene.get("dialogue", [])):
                edit_scene(state, scene["id"], {})
        _event(state, f"{char['name']} has a new voice.")
    return char


def mark_for_regeneration(state: dict[str, Any], scene_id: str) -> None:
    edit_scene(state, scene_id, {})
    scene = next(s for s in state["scenes"] if s["id"] == scene_id)
    scene["seed"] = (int(scene.get("seed", 0)) * 1103515245 + 12345) % (2**31 - 1)
    scene["take_n"] = int(scene.get("take_n", 0)) + 1     # a new performance, bought again when it is a paid one


def estimate(state: dict[str, Any]) -> dict[str, Any]:
    """Cost of producing the planned scenes with the chosen provider."""
    seconds = sum(float(s["duration"]) for s in state["scenes"] if s.get("status") != "done")
    if state.get("provider", "flow-native") == "flow-native":
        return {"provider": "flow-native", "seconds": round(seconds, 2), "usd": 0.0, "known": True,
                "needs_approval": False}
    if state["provider"] == acting.PROVIDER:
        return acting.estimate(state)
    est = providers.estimate(state["provider"], seconds)
    est["needs_approval"] = True
    return est


def _music(state: dict[str, Any], ctx: RenderContext) -> Path | None:
    """Flow's own background tune, for cartoons."""
    if state["storyboard"]["render_style"] != "cartoon":
        return None
    seconds = sum(float(s["duration"]) for s in state["scenes"])
    return tune.compose(seconds, ctx.workdir / "music.wav", seed=int(state.get("series", {}).get("episode", 1)))


def _approved(state: dict[str, Any], est: dict[str, Any]) -> bool:
    if not est.get("needs_approval"):
        return True
    if est.get("usd") is None:
        return False
    return any(a["provider"] == est["provider"] and float(a["usd"]) >= est["usd"] and not a.get("used")
               for a in state.get("approvals", []))


@dataclass
class RenderContext:
    workdir: Path
    checkpoint: Callable[[dict[str, Any]], Awaitable[None]] | None = None
    cancelled: Callable[[], bool] = _never
    quality: str = "preview"
    max_retries: int = 2
    generator: Any = None                  # override (tests, or a forced model)
    keep_frames: bool = False
    load_take: Callable[[str], Awaitable[bytes | None]] | None = None      # finished paid clips, kept in the database
    save_take: Callable[[str, bytes], Awaitable[None]] | None = None
    picture_link: Callable[[str], str | None] | None = None                # a private link the provider can open
    http: Any = None                       # tests: a stand-in for the acting service
    log: list[str] = field(default_factory=list)


async def _save(state: dict[str, Any], ctx: RenderContext) -> None:
    if ctx.checkpoint:
        await ctx.checkpoint(state)


def _check(ctx: RenderContext) -> None:
    if ctx.cancelled():
        raise Cancelled()


def _out_size(state: dict[str, Any], quality_mode: str) -> tuple[int, int]:
    w, h = state["storyboard"]["resolution"]
    if quality_mode == "enhanced" and not upscale.available():
        quality_mode = "final"
    if quality_mode == "preview":
        w, h = int(w * PREVIEW_SCALE) // 2 * 2, int(h * PREVIEW_SCALE) // 2 * 2
    return w, h


class PictureGenerator:
    """Uses a picture the owner uploaded as the scene's keyframe."""
    id = "your-pictures"

    def __init__(self, picture: Any):
        self.picture = picture

    def keyframe(self, scene: dict[str, Any], characters: list[dict[str, Any]], *, size: tuple[int, int],
                 style: str, overscan: float = 1.3) -> Keyframe:
        from PIL import Image  # noqa: PLC0415

        return Keyframe(Image.fromarray(action.load_picture(self.picture, size)), generator=self.id,
                        seed=int(scene.get("seed", 0)))


def _pictures(scene: dict[str, Any], ctx: RenderContext) -> list[Any]:
    from PIL import Image  # noqa: PLC0415

    out = []
    for pid in scene.get("pictures") or []:
        path = ctx.workdir / "pictures" / f"{pid}.jpg"
        if not path.is_file():
            raise FileNotFoundError("a picture of this scene is missing; upload it again")
        with Image.open(path) as img:
            out.append(img.convert("RGB"))
    return out


def _produce_scene(state: dict[str, Any], scene: dict[str, Any], ctx: RenderContext, size: tuple[int, int],
                   lines: dict[str, Any], refs: dict[str, Any], generator: Any) -> dict[str, Any]:
    """Blocking: keyframe → motion → voice mix → encode → QA for one scene."""
    work = ctx.workdir / "scenes" / scene["id"]
    work.mkdir(parents=True, exist_ok=True)
    chars = state["characters"]
    style = state["storyboard"]["render_style"]
    metrics: dict[str, Any] = {}
    notes: list[str] = []
    if style == "cartoon":
        return _produce_cartoon(state, scene, ctx, size, lines, work)
    pictures = _pictures(scene, ctx)
    fight = state["mode"] == "action"
    with measure(metrics, "keyframe"):
        try:
            if pictures:   # the owner's own pictures come before anything Flow draws
                generator = PictureGenerator(pictures[0])
            kf = generator.keyframe(scene, chars, size=size, style=style, overscan=1.3)
        except Exception as exc:  # noqa: BLE001 — provider outage: fall back to Flow's own painter
            notes.append(f"{getattr(generator, 'id', 'generator')} failed ({type(exc).__name__}); used flow-procedural")
            kf = ProceduralGenerator().keyframe(scene, chars, size=size, style=style, overscan=1.3)
    need = (int(size[0] * 1.3), int(size[1] * 1.3))
    if (kf.background.width < need[0] * 0.75 or kf.background.height < need[1] * 0.75) and upscale.available():
        with measure(metrics, "keyframe_upscale"):   # e.g. a 512 px diffusion keyframe for a 720p shot
            from PIL import Image  # noqa: PLC0415
            import numpy as np  # noqa: PLC0415

            kf.background = Image.fromarray(upscale.upscale(np.asarray(kf.background.convert("RGB")))).resize(
                need, Image.LANCZOS)
        notes.append("keyframe upscaled with Real-ESRGAN")
    kf.flatten().save(work / "keyframe.png")
    shots: list[action.Shot] = []
    if fight:
        pictures = pictures or [kf.flatten()]
        shots = action.cut(float(scene["duration"]), len(pictures), scene.get("beat", ""), int(scene.get("seed", 0)))
        scene["shots"] = len(shots)
    with measure(metrics, "voice_mix"):
        audio = sound.mix_scene(scene, lines, work, action.cues(shots, scene.get("beat", "")) if fight else None)
    enhanced = ctx.quality == "enhanced" and upscale.available() and not fight
    final = ctx.quality == "final" or enhanced
    # A final film draws every one of its 24 frames. Guessing every second frame from
    # its neighbours took three times the memory and looked worse.
    fps = 24 if final and not enhanced else 12
    # "enhanced": animate at a quarter of the size, then Real-ESRGAN brings every
    # frame back to full size (a learned model in the video path, on CPU).
    motion_size = (size[0] // upscale.SCALE, size[1] // upscale.SCALE) if enhanced else size
    # Frames go straight to the encoder one at a time. Holding a whole scene in
    # memory (hundreds of MB) is more than a small server has.
    frames: Iterator[Any] = animate(kf, move=scene["camera"], duration=float(scene["duration"]), fps=fps,
                                    out_size=motion_size, envelope=audio["envelope"], speakers=audio["speakers"],
                                    particles=PARTICLES.get(scene.get("beat", "")))
    if fight:
        frames = action.frames(pictures, shots, size, duration=float(scene["duration"]), beat=scene.get("beat", ""),
                               seed=int(scene.get("seed", 0)))
        fps = action.FPS
    elif enhanced:   # upscaling costs seconds a frame, so half of the frames are interpolated
        frames = interpolate(frames, 2)
        fps = 24
    if enhanced:
        frames = (upscale.upscale(f) for f in frames)
        notes.append("Real-ESRGAN x4 upscaling on every frame")
    release_memory()   # the painter's and mixer's leftovers, before the encoder needs its share
    sample: list[Any] = []
    every = max(1, int(float(scene["duration"]) * fps) // 24)
    count = 0

    def watched() -> Iterator[Any]:
        nonlocal count
        for frame in frames:
            if count % every == 0:
                sample.append(grey(frame[::2, ::2]))   # half size is plenty for tracking
            count += 1
            yield frame

    clip = work / f"clip-v{scene.get('version', 1)}.mp4"
    with measure(metrics, "motion_and_encode"):
        composer.encode_clip(watched(), size, Path(audio["path"]), clip, fps=fps, duration=float(scene["duration"]),
                             lighting=scene["lighting"], style=style, preview=not final)
    tracking = track_motion(sample)
    sims = {}
    for sp in kf.sprites:
        ref = refs.get(sp.character_id)
        if ref is not None:
            sims[sp.character_id] = round(vision.signature_similarity(ref, vision.colour_signature(
                __import__("numpy").asarray(sp.image))), 3)
    qa = quality.check_scene(scene, clip, size, audio, sims)
    qa["metrics"]["motion_tracking"] = tracking
    return {"clip": str(clip), "keyframe": str(work / "keyframe.png"), "audio": {k: v for k, v in audio.items() if k != "envelope"},
            "qa": qa, "metrics": metrics, "notes": notes, "generator": kf.generator, "fps": fps, "frames": count}


def _produce_cartoon(state: dict[str, Any], scene: dict[str, Any], ctx: RenderContext, size: tuple[int, int],
                     lines: dict[str, Any], work: Path) -> dict[str, Any]:
    """Blocking: voice mix → acted puppet animation → encode → QA for one cartoon scene."""
    from PIL import Image  # noqa: PLC0415

    metrics: dict[str, Any] = {}
    with measure(metrics, "voice_mix"):
        audio = sound.mix_scene(scene, lines, work)
    for turn, line in zip(audio["turns"], cartoon.spoken(scene)):
        turn["focus"] = float(line.get("focus", 0.0))
    engine = cartoon.CartoonEngine(scene, state["characters"], size, audio)
    Image.fromarray(engine.frame(float(scene["duration"]) / 2)).save(work / "keyframe.png")
    fps = 12 if ctx.quality == "preview" else cartoon.FPS
    clip = work / f"clip-v{scene.get('version', 1)}.mp4"
    with measure(metrics, "motion_and_encode"):
        composer.encode_clip(engine.frames(fps), size, Path(audio["path"]), clip, fps=fps,
                             duration=float(scene["duration"]), lighting=scene["lighting"], style="cartoon",
                             preview=ctx.quality == "preview")
    qa = quality.check_scene(scene, clip, size, audio)
    return {"clip": str(clip), "keyframe": str(work / "keyframe.png"),
            "audio": {k: v for k, v in audio.items() if k != "envelope"}, "qa": qa, "metrics": metrics, "notes": [],
            "generator": engine.id, "fps": fps, "frames": int(round(float(scene["duration"]) * fps))}


async def _collect_takes(state: dict[str, Any], ctx: RenderContext) -> None:
    """Buy the missing performances (all sent first, so they are made side by side) and gather every clip."""
    import httpx  # noqa: PLC0415

    folder = ctx.workdir / "takes"

    async def save() -> None:
        await _save(state, ctx)

    waiting = []
    http = ctx.http or httpx.AsyncClient(timeout=httpx.Timeout(60, connect=15))
    problem: acting.ActingError | None = None
    try:
        for scene in state["scenes"]:
            _check(ctx)
            key = acting.take_key(state, scene)
            path = folder / f"{key}.mp4"
            if not path.is_file() and ctx.load_take:
                data = await ctx.load_take(key)
                if data:
                    folder.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(data)
            if path.is_file():
                continue
            if (scene.get("take") or {}).get("key") == key:
                scene.pop("take")      # the kept clip is gone; the money check below decides what happens
            link = None
            if scene.get("pictures"):
                link = ctx.picture_link(scene["pictures"][0]) if ctx.picture_link else None
                if not link:
                    raise acting.ActingError("This server has no public https address, so the scene's picture can't be sent.")
            try:
                await acting.start(state, scene, save, link, http)
            except acting.ActingError as exc:   # collect what was already bought before stopping
                problem = exc
                break
            _event(state, f"Scene {scene['id']} was sent to {acting.ACTORS[state['actor']['key']].name}.")
            waiting.append((scene, path, key))
        for scene, path, key in waiting:
            try:
                await acting.finish(state, scene, save, path, lambda: _check(ctx), http)
            except acting.ActingError as exc:
                problem = problem or exc
                continue
            if ctx.save_take:
                await ctx.save_take(key, path.read_bytes())
            await save()
    finally:
        if ctx.http is None:
            await http.aclose()
    if isinstance(problem, acting.NeedsApproval):
        _event(state, str(problem))
        state["status"] = "awaiting_approval"
        await save()
        raise ApprovalRequired(estimate(state))
    if problem:
        raise problem


def _edit_take(state: dict[str, Any], scene: dict[str, Any], ctx: RenderContext, size: tuple[int, int],
               lines: dict[str, Any]) -> dict[str, Any]:
    """Blocking: fit a performed clip to the film and mix its sound with Flow's narration."""
    work = ctx.workdir / "scenes" / scene["id"]
    work.mkdir(parents=True, exist_ok=True)
    raw = ctx.workdir / "takes" / f"{acting.take_key(state, scene)}.mp4"
    metrics: dict[str, Any] = {}
    with measure(metrics, "voice_mix"):
        audio = sound.mix_scene(scene, lines, work)
    clip = work / f"clip-v{scene.get('version', 1)}.mp4"
    with measure(metrics, "motion_and_encode"):
        heard = composer.fit_take(raw, Path(audio["path"]), size, clip, duration=float(scene["duration"]),
                                  own_sound=state["actor"]["voice"] == "actor", narrated=bool(lines["parts"]),
                                  preview=ctx.quality == "preview")
    notes = [] if heard or state["actor"]["voice"] != "actor" else ["The performed clip came without sound."]
    qa = quality.check_scene({**scene, "shots": 1, "camera": "performed"}, clip, size, audio)
    return {"clip": str(clip), "audio": {k: v for k, v in audio.items() if k != "envelope"}, "qa": qa, "metrics": metrics,
            "notes": notes, "generator": acting.ACTORS[state["actor"]["key"]].model, "fps": composer.FPS}


async def render(state: dict[str, Any], ctx: RenderContext, *, only: set[str] | None = None) -> dict[str, Any]:
    """Produce every scene that is new, changed or failed, then edit and export."""
    started = time.perf_counter()
    ctx.workdir.mkdir(parents=True, exist_ok=True)
    m = state.setdefault("metrics", {})
    m["host"] = probe().to_dict()
    est = estimate(state)
    state["cost"]["estimated_usd"] = est["usd"]
    if not _approved(state, est):
        state["status"] = "awaiting_approval"
        _event(state, "Waiting for your approval before any paid generation.")
        await _save(state, ctx)
        raise ApprovalRequired(est)
    performed = state.get("provider") == acting.PROVIDER
    if state.get("provider", "flow-native") != "flow-native" and not performed:
        state["status"] = "failed"
        _event(state, f"{state['provider']} has no adapter yet; switch to flow-native.")
        await _save(state, ctx)
        raise RuntimeError("commercial provider adapter not available")
    state["status"] = "running"
    state["render_quality"] = ctx.quality
    await _save(state, ctx)
    size = _out_size(state, ctx.quality)
    generator = ctx.generator or pick_image_generator()
    state["metrics"]["generator"] = acting.ACTORS[state["actor"]["key"]].name if performed else getattr(generator, "id", "unknown")
    try:
        # Characters: reference sheets are the visual memory for consistency checks.
        refs = {}
        with measure(m, "characters"):
            (ctx.workdir / "characters").mkdir(exist_ok=True)
            for ch in state["characters"]:
                sheet = ctx.workdir / "characters" / f"{ch['id']}.png"
                if state["storyboard"]["render_style"] == "cartoon":
                    cartoon.sheet(ch).save(sheet)      # the rig cannot drift, so there is nothing to compare
                    ch["sheet"] = str(sheet)
                    continue
                character_sheet(ch, style=state["storyboard"]["render_style"]).save(sheet)
                ch["sheet"] = str(sheet)
                import numpy as np  # noqa: PLC0415

                refs[ch["id"]] = vision.colour_signature(np.asarray(paint_character(
                    ch, 240, style=state["storyboard"]["render_style"])))
        _check(ctx)
        # Voice first, so scene lengths follow the speech.
        voice_lines: dict[str, dict[str, Any]] = {}
        with measure(m, "voice"):
            for s in state["scenes"]:
                voice_lines[s["id"]] = await asyncio.to_thread(
                    sound.synthesize_lines, {**s, "dialogue": []} if performed and state["actor"]["voice"] == "actor" else s,
                    state["characters"], ctx.workdir / "voice" / s["id"],
                    language=state["language"])
            n = len(state["scenes"])
            total = state["duration"] + composer.TRANSITION_SECONDS * (n - 1)
            if not state["versions"] and not state.get("timed"):
                # First cut: scene lengths follow the speech. Later cuts keep them,
                # so editing one scene never forces the others to be produced again.
                fitted = sound.fit_durations([voice_lines[s["id"]]["speech_seconds"] for s in state["scenes"]], total)
                for s, d in zip(state["scenes"], fitted):
                    s["duration"] = d
                state["timed"] = True   # a resumed render keeps the lengths of its finished scenes
            # A sentence must never be cut: the film gets longer instead.
            planned = [float(s["duration"]) for s in state["scenes"]]
            roomy = sound.make_room_for_speech(
                planned, [voice_lines[s["id"]]["speech_seconds"] for s in state["scenes"]])
            if roomy != planned and not performed:   # a performed scene lasts as long as its clip
                for s, d in zip(state["scenes"], roomy):
                    s["duration"] = d
                state["duration"] = round(sum(roomy) - composer.TRANSITION_SECONDS * (n - 1), 2)
                _event(state, f"The film is now {state['duration']:.0f}s long, so every line is heard in full.")
        backend = next((v["voice_backend"] for v in voice_lines.values() if v["voice_backend"]), None)
        state["stages"]["voice"] = {"status": "done", "backend": backend or "none"}
        voice_credit = sound.NEURAL_CREDIT if backend == "piper" else ""
        await _save(state, ctx)
        if performed:
            await _collect_takes(state, ctx)
        # Scenes: skip unchanged scenes whose clip still exists (cache / resume).
        with measure(m, "scenes"):
            for scene in state["scenes"]:
                _check(ctx)
                fp = scene_fingerprint(scene, state["characters"], ctx.quality)
                if voice_lines[scene["id"]]["voice_backend"] == "piper":   # scenes voiced by the old engine are redone
                    fp += "+piper"
                if performed:
                    fp += acting.take_key(state, scene)
                clip = Path(scene.get("clip") or "")
                if scene.get("status") == "done" and scene.get("fingerprint") == fp and clip.is_file():
                    scene["cached"] = True
                    continue
                if only is not None and scene["id"] not in only and scene.get("status") == "done" and clip.is_file():
                    continue
                scene["cached"] = False
                while True:
                    scene["attempts"] = int(scene.get("attempts", 0)) + 1
                    scene["status"] = "rendering"
                    await _save(state, ctx)
                    try:
                        if performed:
                            out = await asyncio.to_thread(_edit_take, state, scene, ctx, size, voice_lines[scene["id"]])
                        else:
                            out = await asyncio.to_thread(_produce_scene, state, scene, ctx, size,
                                                          voice_lines[scene["id"]], refs, generator)
                    except Cancelled:
                        raise
                    except Exception as exc:  # noqa: BLE001
                        out = {"qa": {"passed": False, "issues": [f"{type(exc).__name__}: {exc}"[:200]]}}
                    scene.update({k: out[k] for k in ("clip", "keyframe", "audio", "metrics", "notes", "generator", "fps", "frames") if k in out})
                    scene["qa"] = out["qa"]
                    if out["qa"]["passed"]:
                        scene["status"] = "done"
                        scene["fingerprint"] = fp
                        break
                    if performed or scene["attempts"] > ctx.max_retries:   # the same clip would fail the same way
                        scene["status"] = "failed"
                        _event(state, f"Scene {scene['id']} failed after {scene['attempts']} attempts: "
                                      + "; ".join(out["qa"]["issues"]))
                        break
                    _event(state, f"Scene {scene['id']} retry: " + "; ".join(out["qa"]["issues"]))
                    scene["seed"] = (int(scene.get("seed", 0)) * 1103515245 + 12345) % (2**31 - 1)
                await _save(state, ctx)
                release_memory()
        failed = [s["id"] for s in state["scenes"] if s["status"] != "done"]
        state["stages"]["scenes"] = {"status": "failed" if failed else "done", "failed": failed}
        if failed:
            state["status"] = "failed"
            _event(state, "Export stopped: fix or regenerate " + ", ".join(failed) + ".")
            await _save(state, ctx)
            return state
        _check(ctx)
        # Editing and export.
        version = len(state["versions"]) + 1
        out_path = ctx.workdir / f"{state['id'][:8]}-v{version}.mp4"
        music = None
        if state["mode"] == "action" or performed:
            music = ctx.workdir / "music.wav"
            await asyncio.to_thread(score.music, state["scenes"], composer.start_times(state["scenes"]),
                                    state["duration"], music)
        else:
            music = await asyncio.to_thread(_music, state, ctx)
        with measure(m, "editing"):
            result = await asyncio.to_thread(composer.assemble, [Path(s["clip"]) for s in state["scenes"]],
                                             state["scenes"], size, out_path,
                                             preview=ctx.quality == "preview", credit=voice_credit, music=music)
        state["stages"]["editing"] = {"status": "done"}
        with measure(m, "quality"):
            qa = await asyncio.to_thread(quality.check_export, out_path, target_seconds=state["duration"], size=size)
        state["stages"]["quality"] = {"status": "done" if qa["passed"] else "failed", "issues": qa["issues"]}
        state["versions"].append({
            "n": version, "path": str(out_path), "quality": ctx.quality, "duration": result["duration"],
            "bytes": qa["metrics"].get("bytes"), "passed": qa["passed"], "qa": qa, "created_at": _now(),
            "scene_versions": {s["id"]: s.get("version", 1) for s in state["scenes"]},
        })
        state["stages"]["export"] = {"status": "done" if qa["passed"] else "failed"}
        state["status"] = "done" if qa["passed"] else "failed"
        m["total_seconds"] = round(time.perf_counter() - started, 2)
        m["peak_rss_mb"] = peak_rss_mb()
        state["cost"].setdefault("ledger", []).append({"at": _now(), "provider": "flow-native", "usd": 0.0,
                                        "seconds": result["duration"], "note": "local engines"})
        record_benchmark(state["metrics"]["generator"], f"render-{ctx.quality}", {
            "seconds_of_video": result["duration"], "wall_seconds": m["total_seconds"],
            "realtime_factor": round(m["total_seconds"] / max(result["duration"], 0.1), 2),
            "peak_rss_mb": m["peak_rss_mb"], "resolution": f"{size[0]}x{size[1]}",
        })
        _event(state, f"Exported version {version} ({result['duration']:.1f}s) in {m['total_seconds']:.0f}s.")
        await _save(state, ctx)
        return state
    except Cancelled:
        state["status"] = "cancelled"
        for s in state["scenes"]:
            if s.get("status") == "rendering":
                s["status"] = "planned"
        _event(state, "Cancelled. Finished scenes are kept; resume continues from here.")
        await _save(state, ctx)
        return state


def cleanup(workdir: Path) -> None:
    shutil.rmtree(workdir, ignore_errors=True)
