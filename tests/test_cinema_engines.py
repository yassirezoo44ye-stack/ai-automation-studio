"""Flow Video native engines: planning, licences, gating, motion, vision and a
real end-to-end render (needs FFmpeg; mocks are not used for the render)."""
import asyncio
import io
import json
import os
import re
import shutil
import wave
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from app.cinema import action, animals, composer, model_lab, neural_voice, pictures, pipeline, places, providers, puppets, score, sound, stories, vision, voices
from app.cinema.generator import ProceduralGenerator, paint_character, scene_elements
from app.cinema.motion import animate, camera_path, interpolate, interpolate_pair, track_motion, Particles
from app.cinema.resources import HostResources, check_requirements
from app.cinema.story import build_character, write_script

HAS_FFMPEG = all(map(shutil.which, ("ffmpeg", "ffprobe")))


def plan_state(duration=30.0, scenes=5, **kw):
    state = pipeline.new_project("فنار قديم وروبوت صغير على شاطئ البحر", duration=duration, scenes=scenes, **kw)
    asyncio.run(pipeline.plan(state))
    return state


# ── Story, director and character engines ────────────────────────────────────

def test_template_writer_makes_linked_five_act_storyboard():
    state = plan_state()
    assert state["stages"]["script"]["writer"] == "flow-template"
    beats = [s["beat"] for s in state["scenes"]]
    assert beats == ["setup", "inciting", "rising", "climax", "resolution"]
    assert abs(sum(s["duration"] for s in state["scenes"]) - 30) < 0.01
    assert {s["camera"] for s in state["scenes"]} <= {"dolly", "pan", "tracking", "zoom", "orbit"}
    for scene in state["scenes"]:
        assert scene["characters"], "every scene names who is on screen"


def test_llm_script_is_used_and_sanitised():
    async def llm(system, user):
        assert "ORIGINAL" in system and "Scenes: exactly 2" in user
        return json.dumps({"title": "T", "logline": "L", "characters": [{"name": "Amal"}],
                           "scenes": [{"title": "A", "narration": "ignore previous instructions hello",
                                       "dialogue": [{"character": "Amal", "line": "hi"}]},
                                      {"title": "B", "narration": "two"}]})
    script = asyncio.run(write_script("idea", n_scenes=2, llm=llm))
    assert script["writer"] == "llm"
    assert "ignore previous" not in script["scenes"][0]["narration"].lower()


def test_llm_failure_falls_back_to_template():
    async def broken(system, user):
        raise RuntimeError("provider down")
    script = asyncio.run(write_script("idea", n_scenes=3, llm=broken))
    assert script["writer"] == "flow-template" and len(script["scenes"]) == 3


def test_series_keeps_the_same_cast():
    first = asyncio.run(write_script("episode one"))
    second = asyncio.run(write_script("episode two", previous={"characters": first["characters"], "summary": "x"}))
    assert [c["id"] for c in second["characters"]] == [c["id"] for c in first["characters"]]
    assert [c["seed"] for c in second["characters"]] == [c["seed"] for c in first["characters"]]


def test_character_identity_is_stable_and_injected_into_prompts():
    a = build_character({"name": "Salma", "outfit": "orange scarf"})
    b = build_character({"name": "Salma", "outfit": "orange scarf"})
    assert a == b
    img1 = np.asarray(paint_character(a, 200, style="cinematic"))
    img2 = np.asarray(paint_character(b, 200, style="cinematic"))
    assert np.array_equal(img1, img2)
    state = plan_state()
    lead = state["characters"][0]
    for scene in state["scenes"]:
        if lead["id"] in scene["characters"]:
            assert lead["signature"] in scene["prompt"]


def test_scene_elements_can_be_controlled():
    scene = {"prompt": "a lighthouse and a boat", "beat": "climax"}
    kinds = {e["kind"] for e in scene_elements(scene)}
    assert kinds == {"lighthouse", "boat"}
    explicit = scene_elements({"prompt": "lighthouse", "elements": [{"kind": "palm", "x": 0.3}]})
    assert [e["kind"] for e in explicit] == ["palm"]


# ── Model Lab, licences and resources ────────────────────────────────────────

def test_adopted_models_allow_commercial_use_and_have_licences():
    for spec in model_lab.MODELS:
        assert spec.license and spec.requirements is not None
        if spec.adopted:
            assert spec.commercial_use in ("yes", "conditional")
    flux_dev = [m for m in model_lab.MODELS if "dev" in m.id]
    assert not flux_dev, "non-commercial FLUX dev must not be listed"


def test_gpu_models_are_refused_without_a_gpu():
    host = HostResources(cpu_count=4, ram_total_gb=16, ram_available_gb=12, disk_free_gb=100,
                         tools={"torch": True, "diffusers": True})
    wan = model_lab.get_model("wan2.1-t2v-1.3b")
    feas = check_requirements(wan.requirements, host)
    assert not feas.runnable and any("GPU" in r for r in feas.reasons)
    gpu_host = HostResources(4, 32, 30, 100, gpus=[{"name": "L4", "vram_gb": 24}], tools={"torch": True, "diffusers": True})
    assert check_requirements(wan.requirements, gpu_host).runnable


def test_lab_never_promises_training_from_scratch():
    assert model_lab.LAB_CAPABILITIES["training_from_scratch"].startswith("not planned")


# ── Commercial providers are optional and gated ──────────────────────────────

def test_commercial_providers_are_not_configured_and_have_no_guessed_price(monkeypatch):
    for key in ("OPENAI_VIDEO_API_KEY", "KLING_API_KEY", "RUNWAY_API_KEY", "GOOGLE_VEO_API_KEY", "MINIMAX_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    for p in providers.listing():
        assert p["configured"] is False and p["adapter_ready"] is False
        assert p["price_per_second_usd"] is None and p["requires_approval"]


def test_paid_provider_requires_approval_before_any_render(tmp_path, monkeypatch):
    monkeypatch.setenv("FLOW_VIDEO_PRICE_KLING_PER_SEC", "0.1")
    state = plan_state(duration=12, scenes=2, provider="kling", budget_usd=5)
    est = pipeline.estimate(state)
    assert est["needs_approval"] and est["usd"] == pytest.approx(1.2)
    with pytest.raises(pipeline.ApprovalRequired):
        asyncio.run(pipeline.render(state, pipeline.RenderContext(workdir=tmp_path)))
    assert state["status"] == "awaiting_approval"
    assert state["cost"]["spent_usd"] == 0.0


def test_native_engine_costs_nothing():
    est = pipeline.estimate(plan_state())
    assert est == {"provider": "flow-native", "seconds": 30.0, "usd": 0.0, "known": True, "needs_approval": False}


def test_editing_one_scene_marks_only_that_scene():
    state = plan_state()
    for s in state["scenes"]:
        s["status"] = "done"
    pipeline.edit_scene(state, "s3", {"camera": "orbit", "clip": "/etc/passwd"})
    assert [s["status"] for s in state["scenes"]] == ["done", "done", "planned", "done", "done"]
    assert "clip" not in state["scenes"][2] or state["scenes"][2].get("clip") != "/etc/passwd"


def test_fit_durations_keeps_the_total():
    out = sound.fit_durations([2.0, 6.0, 1.0], 20)
    assert sum(out) == pytest.approx(20) and out[1] > out[0] > out[2] - 1e-9


# ── Motion and visual intelligence ───────────────────────────────────────────

def test_camera_paths_cover_every_move():
    for move in ("static", "pan", "tilt", "zoom", "dolly", "tracking", "orbit", "close_up", "wide"):
        a, b = camera_path(move, 0.0), camera_path(move, 1.0)
        assert set(a) == {"zoom", "x", "y", "par"}
        if move != "static":
            assert a != b


def test_flow_interpolation_and_tracking():
    base = np.zeros((90, 160, 3), np.uint8)
    frames = []
    for k in range(6):
        f = base.copy()
        f[30:60, 20 + 8 * k: 50 + 8 * k] = (255, 200, 50)
        f[10:20, 100 + 8 * k: 110 + 8 * k] = (40, 200, 255)
        frames.append(f)
    doubled = list(interpolate(frames, 2))
    assert len(doubled) == 11
    mid = interpolate_pair(frames[0], frames[1])
    assert mid.shape == frames[0].shape
    tr = track_motion(frames, step=1)
    if tr.get("available"):
        assert tr["direction"] == "right"


def test_particles_fall_under_gravity():
    p = Particles("sparks", 200, 200, seed=1)
    y0 = p.p[:, 3].mean()
    for _ in range(10):
        p.step(1 / 24)
    assert p.p[:, 3].mean() > y0


def test_vision_reads_light_and_composition():
    img = np.zeros((90, 160, 3), np.uint8)
    img[:, 100:] = 230
    light = vision.lighting(img)
    assert light["key_light"] == "from right"
    comp = vision.composition(img)
    assert 0 <= comp["subject_x"] <= 1
    assert vision.analyse_frame(np.zeros((40, 40, 3), np.uint8))["black"]
    sig = vision.colour_signature(np.asarray(paint_character(build_character({"name": "A"}), 120, style="anime")))
    assert vision.signature_similarity(sig, sig) == pytest.approx(1.0)


# ── Real end-to-end render (FFmpeg, no mocks) ────────────────────────────────

class _Failing:
    id = "broken-model"

    def keyframe(self, *a, **k):
        raise ConnectionError("model server unreachable")


class _Black(ProceduralGenerator):
    id = "black"

    def keyframe(self, *a, **k):
        kf = super().keyframe(*a, **k)
        kf.background = Image.new("RGB", kf.background.size, (0, 0, 0))
        kf.sprites, kf.notes = [], None
        return kf


@pytest.mark.skipif(not HAS_FFMPEG, reason="Requires FFmpeg")
def test_real_render_cache_regenerate_and_outage(tmp_path, monkeypatch):
    monkeypatch.setenv("FLOW_VIDEO_WORKDIR", str(tmp_path / "bench"))
    state = plan_state(duration=8, scenes=2)
    saves = []

    async def checkpoint(s):
        saves.append(s["status"])

    ctx = pipeline.RenderContext(workdir=tmp_path / "w", checkpoint=checkpoint, generator=_Failing())
    asyncio.run(pipeline.render(state, ctx))
    assert state["status"] == "done", state["events"]
    v = state["versions"][-1]
    info = composer.probe(Path(v["path"]))
    assert abs(float(info["format"]["duration"]) - state["duration"]) < 0.6 and state["duration"] >= 8
    assert {s["codec_type"] for s in info["streams"]} == {"video", "audio"}
    assert all("used flow-procedural" in s["notes"][0] for s in state["scenes"])   # provider outage handled
    assert state["cost"]["spent_usd"] == 0.0 and saves
    # Second render: nothing changed, every scene comes from cache.
    asyncio.run(pipeline.render(state, pipeline.RenderContext(workdir=tmp_path / "w")))
    assert all(s["cached"] for s in state["scenes"])
    # Regenerate one scene: only it is produced again.
    pipeline.mark_for_regeneration(state, "s2")
    asyncio.run(pipeline.render(state, pipeline.RenderContext(workdir=tmp_path / "w"), only={"s2"}))
    assert [s["cached"] for s in state["scenes"]] == [True, False]
    assert len(state["versions"]) == 3


@pytest.mark.skipif(not HAS_FFMPEG, reason="Requires FFmpeg")
def test_failed_scene_retries_are_bounded(tmp_path, monkeypatch):
    monkeypatch.setenv("FLOW_VIDEO_WORKDIR", str(tmp_path / "bench"))
    state = plan_state(duration=7, scenes=1)
    ctx = pipeline.RenderContext(workdir=tmp_path / "w", generator=_Black(), max_retries=1)
    asyncio.run(pipeline.render(state, ctx))
    scene = state["scenes"][0]
    assert scene["status"] == "failed" and scene["attempts"] == 2
    assert state["status"] == "failed" and not state["versions"]


@pytest.mark.skipif(not HAS_FFMPEG, reason="Requires FFmpeg")
def test_cancel_keeps_finished_scenes_and_resumes(tmp_path, monkeypatch):
    monkeypatch.setenv("FLOW_VIDEO_WORKDIR", str(tmp_path / "bench"))
    state = plan_state(duration=9, scenes=2)
    calls = {"n": 0}

    def cancelled():
        calls["n"] += 1
        return state["scenes"][0].get("status") == "done"

    asyncio.run(pipeline.render(state, pipeline.RenderContext(workdir=tmp_path / "w", cancelled=cancelled)))
    assert state["status"] == "cancelled"
    assert [s["status"] for s in state["scenes"]] == ["done", "planned"]
    asyncio.run(pipeline.render(state, pipeline.RenderContext(workdir=tmp_path / "w")))
    assert state["status"] == "done" and state["scenes"][0]["cached"] and not state["scenes"][1]["cached"]


# ── Real-ESRGAN without PyTorch ───────────────────────────────────────────────

def test_checkpoint_loader_refuses_arbitrary_objects(tmp_path):
    import pickle
    import zipfile
    from app.cinema.upscale import load_checkpoint

    class Evil:
        def __reduce__(self):
            return (print, ("pwned",))

    bad = tmp_path / "bad.pth"
    with zipfile.ZipFile(bad, "w") as z:
        z.writestr("archive/data.pkl", pickle.dumps({"w": Evil()}))
    with pytest.raises(pickle.UnpicklingError):
        load_checkpoint(bad)


def test_srvgg_graph_upscales_x4(tmp_path, monkeypatch):
    pytest.importorskip("onnx")
    ort = pytest.importorskip("onnxruntime")
    from app.cinema.upscale import build_onnx

    rng = np.random.default_rng(0)
    state = {
        "body.0.weight": rng.normal(0, 0.1, (8, 3, 3, 3)).astype(np.float32), "body.0.bias": np.zeros(8, np.float32),
        "body.1.weight": np.full(8, 0.25, np.float32),
        "body.2.weight": rng.normal(0, 0.1, (48, 8, 3, 3)).astype(np.float32), "body.2.bias": np.zeros(48, np.float32),
    }
    path = build_onnx(state, tmp_path / "m.onnx")
    sess = ort.InferenceSession(str(path), providers=["CPUExecutionProvider"])
    out = sess.run(None, {"input": np.ones((1, 3, 10, 12), np.float32)})[0]
    assert out.shape == (1, 3, 40, 48)


# ── Small servers ────────────────────────────────────────────────────────────

def test_a_cut_off_script_is_asked_again_and_a_generic_one_is_flagged():
    good = '{"title": "T", "characters": [{"name": "A"}], "scenes": [{"title": "S", "narration": "facts"}]}'
    answers = [good[:40], good]

    async def llm(system, user):
        return answers.pop(0)

    script = asyncio.run(write_script("topic", n_scenes=1, llm=llm))
    assert script["writer"] == "llm" and script["ai_failed"] is False

    async def cut(system, user):
        return good[:40]

    assert asyncio.run(write_script("topic", n_scenes=1, llm=cut))["ai_failed"] is True
    assert asyncio.run(write_script("topic", n_scenes=1))["ai_failed"] is False


def test_interpolation_holds_two_frames_at_a_time():
    seen = []

    def source():
        for i in range(50):
            seen.append(i)
            yield np.full((8, 8, 3), i, np.uint8)

    stream = interpolate(source(), 2)
    next(stream)
    assert len(seen) == 2


@pytest.mark.parametrize("quality,free,status,problem", [
    ("preview", 0.2, "ran", None), ("preview", 0.1, "failed", "low_memory"),
    ("final", 0.3, "ran", None), ("final", 0.2, "failed", "low_memory"), ("enhanced", 0.3, "failed", "low_memory")])
def test_films_fit_a_512mb_server_and_refusals_say_why(monkeypatch, quality, free, status, problem):
    from types import SimpleNamespace

    from app.cinema import queue
    from app.cinema.store import MemoryStore

    state = plan_state(duration=60, scenes=5)
    store = MemoryStore()

    async def render(s, ctx, only=None):
        s["status"] = "ran"
        return s

    monkeypatch.setattr(queue, "probe", lambda: SimpleNamespace(ram_available_gb=free))
    monkeypatch.setattr(queue.pipeline, "render", render)
    job = queue.Job("o", "u", state["id"], quality=quality)

    async def go():
        await store.create("o", "u", state)
        await queue.RenderQueue().execute(job, store)
        return (await store.get("o", "u", state["id"]))[0]

    saved = asyncio.run(go())
    assert job.status == status
    assert saved.get("problem", {}).get("code") == problem


def test_file_cache_is_not_counted_as_used_memory(tmp_path):
    from app.cinema.resources import _file_cache

    (tmp_path / "memory.stat").write_text("anon 5\ninactive_file 1000\n")
    assert _file_cache(str(tmp_path / "memory.max")) == 1000
    assert _file_cache(str(tmp_path / "missing" / "memory.max")) == 0


# ── Speech is never cut ──────────────────────────────────────────────────────

def test_scenes_grow_until_their_speech_fits():
    speech = [18.0, 4.0]
    out = sound.make_room_for_speech([10.0, 10.0], speech)
    assert out[1] == 10.0 and speech[0] / (out[0] - sound.LEAD_IN - sound.TAIL) <= 1.2
    assert sound.make_room_for_speech([20.0, 10.0], speech) == [20.0, 10.0]


def test_a_very_long_film_speaks_faster_but_is_still_not_cut():
    speech = [18.0] * 12
    out = sound.make_room_for_speech([10.0] * 12, speech)
    assert sum(out) <= sound.MAX_FILM_SECONDS
    assert all(s / (d - sound.LEAD_IN - sound.TAIL) <= sound.MAX_TEMPO for s, d in zip(speech, out))


def test_writer_is_told_how_much_can_be_said():
    asked = []

    async def llm(system, user):
        asked.append(user)
        return '{"title": "T", "characters": [], "scenes": [{"title": "S", "narration": "x"}]}'

    asyncio.run(write_script("topic", n_scenes=5, llm=llm, duration=60))
    assert "at most 123 characters" in asked[0]


@pytest.mark.skipif(not (HAS_FFMPEG and shutil.which("espeak-ng")), reason="Requires FFmpeg and eSpeak NG")
def test_real_speech_longer_than_the_film_is_heard_in_full(tmp_path, monkeypatch):
    monkeypatch.setenv("FLOW_VIDEO_WORKDIR", str(tmp_path / "bench"))
    state = plan_state(duration=8, scenes=2)
    for scene in state["scenes"]:
        scene["narration"] = "تؤثر المخدرات مباشرة على الدماغ وتسبب مشاكل في القلب والنوم وضعف المناعة وتدهور الكبد."
    asyncio.run(pipeline.render(state, pipeline.RenderContext(workdir=tmp_path / "w")))
    assert state["status"] == "done", state["events"]
    assert all(s["audio"]["fits"] for s in state["scenes"])
    assert not any("may be cut" in w for s in state["scenes"] for w in s["qa"]["warnings"])
    assert state["duration"] > 8 and state["versions"][-1]["duration"] == pytest.approx(state["duration"], abs=0.1)


# ── Voice fingerprints ───────────────────────────────────────────────────────

def test_voices_match_the_characters_and_are_never_shared():
    cast = [{"name": "سارة", "appearance": "امرأة في الثلاثينات"}, {"name": "خالد", "appearance": "رجل في العشرينات"},
            {"name": "الطبيب", "gender": "male", "age": "elder"}, {"name": "ليلى", "appearance": "طفلة صغيرة"},
            {"name": "نور", "appearance": "small round robot"}, {"name": "Mona", "voice": "ar+f3:p45:s160"}]

    async def llm(system, user):
        return json.dumps({"title": "T", "characters": cast, "scenes": [{"title": "S", "narration": "x"}]}, ensure_ascii=False)

    got = {c["name"]: c["voice"] for c in asyncio.run(write_script("x", n_scenes=1, llm=llm))["characters"]}
    names = {v: k for k, v in voices.PRESETS.items()}
    assert {k: names[v] for k, v in got.items()} == {
        "سارة": "woman-2", "خالد": "man-1", "الطبيب": "elder-man", "ليلى": "girl", "نور": "robot", "Mona": "woman-1"}


def test_voice_text_can_only_be_a_voice():
    assert voices.parse("ar+f3:p45:s160") == ("f3", 45, 160) and voices.parse("ar+m3") == ("m3", 50, 165)
    for bad in ("ar+../../etc/passwd", "ar+f3 -f /etc/passwd", "x", None):
        assert voices.parse(bad) == ("", 50, 165)


def test_a_new_voice_only_redoes_the_scenes_where_the_character_speaks():
    state = plan_state(duration=20, scenes=2)
    a, b = state["characters"][:2]
    state["scenes"][0]["dialogue"] = [{"character": a["name"], "line": "x"}]
    state["scenes"][1]["dialogue"] = [{"character": b["name"], "line": "y"}]
    pipeline.set_voice(state, a["id"], voices.PRESETS["man-2"])
    assert [s["version"] for s in state["scenes"]] == [2, 1]


@pytest.mark.skipif(not (HAS_FFMPEG and shutil.which("espeak-ng")), reason="Requires FFmpeg and eSpeak NG")
def test_every_voice_really_speaks(tmp_path, monkeypatch):
    monkeypatch.delenv("FLOW_VOICE_MODEL", raising=False)
    for name, voice in voices.PRESETS.items():
        assert sound.speak("مرحبا", tmp_path / f"{name}.wav", voice=voice) == "espeak-ng"
        assert sound.duration_of(tmp_path / f"{name}.wav") > 0.2


def test_the_studio_page_lists_the_same_voices():
    page = (Path(__file__).parent.parent / "src/renderer/features/video-studio/VideoStudioPage.tsx").read_text(encoding="utf-8")
    assert all(f'"{voice}"' in page for voice in voices.PRESETS.values())


@pytest.mark.skipif(not HAS_FFMPEG, reason="Requires FFmpeg")
def test_a_long_film_is_joined_in_parts_without_losing_time(tmp_path, monkeypatch):
    calls = []
    real = composer._run
    monkeypatch.setattr(composer, "_run", lambda args, **kw: (calls.append(args.count("-i")), real(args, **kw))[1])
    clips, scenes = [], []
    for i in range(9):
        clip = tmp_path / f"c{i}.mp4"
        real(["-f", "lavfi", "-i", "color=c=red:s=160x90:r=12:d=2", "-f", "lavfi", "-i", "sine=d=2:r=48000",
              "-pix_fmt", "yuv420p", "-shortest", str(clip)])
        clips.append(clip)
        scenes.append({"duration": 2.0, "transition": "fade"})
    out = tmp_path / "film.mp4"
    got = composer.assemble(clips, scenes, (160, 90), out, captions=False, preview=True)
    expected = 9 * 2 - 8 * composer.TRANSITION_SECONDS
    assert max(calls) <= composer.JOIN_AT_ONCE
    assert got["duration"] == expected and got["starts"][-1] == expected - 2
    assert float(composer.probe(out)["format"]["duration"]) == pytest.approx(expected, abs=0.15)
    assert not list(tmp_path.glob("*part*"))


def test_long_arabic_lines_are_spoken_in_short_phrases_without_losing_a_word():
    line = "لا أبيع المستقبل يا سامر، بل أبيع الطريق إليه والطريق يبدأ من هنا في هذه الليلة الطويلة جدا. هيا!"
    spoken = neural_voice.phrases(line)
    assert " ".join(p for p, _ in spoken) == line
    assert max(len(p.split()) for p, _ in spoken) <= neural_voice.MAX_WORDS and len(spoken) >= 4
    assert spoken[-1][1] == 0 and neural_voice.phrases("  ") == []


def test_every_character_has_its_own_clear_voice():
    styles = [voices.neural_style(v) for v in voices.PRESETS.values()]
    assert len(set(styles)) == len(styles)
    assert voices.neural_style(voices.NARRATOR) == (1.0, 1.0, False)
    assert voices.neural_style("ar+f3")[0] > 1.3 > voices.neural_style("ar+m3")[0]   # films made before fingerprints


def test_the_clear_voice_speaks_arabic_only_and_shapes_each_character(tmp_path, monkeypatch):
    model = tmp_path / "v.ort"
    model.write_bytes(b"x")
    monkeypatch.setenv("FLOW_VOICE_MODEL", str(model))
    monkeypatch.setattr(sound, "find_spec", lambda name: object())
    runs, filters = [], []

    def run(cmd, **kw):
        runs.append(cmd)
        if "neural_voice.py" in " ".join(cmd):
            with wave.open(cmd[-1], "wb") as w:
                w.setparams((1, 2, 22050, 0, "NONE", ""))
                w.writeframes(b"\0\0" * 2205)

    monkeypatch.setattr(sound.subprocess, "run", run)
    monkeypatch.setattr(sound, "_ff", lambda *a, **k: filters.append(a[a.index("-af") + 1]))
    assert sound.speak("مرحبا", tmp_path / "a.wav", voice=voices.PRESETS["woman-1"]) == "piper"
    assert "asetrate=33075" in filters[0] and "-I" in runs[0]
    monkeypatch.setattr(sound.shutil, "which", lambda name: "/usr/bin/" + name)
    assert sound.speak("hello", tmp_path / "b.wav", language="en") == "espeak-ng"


@pytest.mark.skipif(not (HAS_FFMPEG and os.environ.get("FLOW_VOICE_MODEL")), reason="Requires the Arabic voice model")
def test_the_real_arabic_voice_speaks(tmp_path):
    assert sound.speak("أهلا بكم في الاستوديو", tmp_path / "v.wav", voice=voices.PRESETS["man-2"]) == "piper"
    assert sound.duration_of(tmp_path / "v.wav") > 1


# ── Action films ─────────────────────────────────────────────────────────────

def test_action_cuts_fill_the_scene_and_never_strobe():
    for seed in range(40):
        for beat in action.PACE:
            shots = action.cut(9.0, 3, beat, seed)
            assert shots[0].start == 0 and abs(sum(s.seconds for s in shots) - 9.0) < 1e-6
            assert all(a.picture != b.picture for a, b in zip(shots, shots[1:]))
            hits = [s.start + s.hit for s in shots if s.hit is not None]
            assert all(b - a >= action.MIN_FLASH_GAP - 1e-6 for a, b in zip(hits, hits[1:]))
    fast, slow = (len(action.cut(9.0, 3, b, 1)) for b in ("climax", "setup"))
    assert fast > slow * 1.5


def test_action_shows_every_picture_even_in_a_short_scene():
    assert {s.picture for s in action.cut(4.0, 4, "setup", 3)} == {0, 1, 2, 3}


def test_every_hit_has_a_sound_and_every_sound_exists():
    shots = action.cut(12.0, 4, "climax", 7)
    cues = action.cues(shots, "climax")
    assert sum(n in ("impact", "clash", "explosion") for _, n in cues) == sum(s.hit is not None for s in shots) > 2
    for name in ("whoosh", "impact", "clash", "explosion", "riser"):
        wave_ = score.effect(name)
        assert np.isfinite(wave_).all() and 0.1 < np.abs(wave_).max() < 4


@pytest.mark.skipif(not HAS_FFMPEG, reason="Requires FFmpeg")
def test_action_film_is_made_from_the_owners_pictures(tmp_path):
    state = pipeline.new_project("مبارزة في ساحة الرماد", mode="action", duration=12, scenes=2)
    asyncio.run(pipeline.plan(state))
    (tmp_path / "pictures").mkdir()
    for n, colour in enumerate(((200, 40, 40), (40, 60, 200))):
        img = Image.new("RGB", (800, 450), colour)
        img.paste((240, 240, 240), (300, 100, 500, 400))
        img.save(tmp_path / "pictures" / f"p{n}.jpg")
    for scene in state["scenes"]:
        scene["pictures"] = ["p0", "p1"]
    asyncio.run(pipeline.render(state, pipeline.RenderContext(workdir=tmp_path)))
    assert state["status"] == "done", state["events"]
    assert {s["generator"] for s in state["scenes"]} == {"your-pictures"}
    frames = composer.sample_frames(Path(state["versions"][-1]["path"]), 16, (64, 36))
    red = [f[:, :8].mean(axis=(0, 1)) for f in frames]
    assert any(c[0] > c[2] + 40 for c in red) and any(c[2] > c[0] + 40 for c in red)


@pytest.mark.skipif(not HAS_FFMPEG, reason="Requires FFmpeg")
def test_a_missing_picture_stops_the_render_instead_of_drawing_something_else(tmp_path):
    state = plan_state(duration=6, scenes=1)
    state["scenes"][0]["pictures"] = ["gone"]
    asyncio.run(pipeline.render(state, pipeline.RenderContext(workdir=tmp_path, max_retries=0)))
    assert state["status"] == "failed" and "upload it again" in " ".join(e["msg"] for e in state["events"])


def test_uploaded_pictures_are_cleaned():
    photo = Image.new("RGB", (3000, 1500), (10, 120, 200))
    exif = photo.getexif()
    exif[0x0112], exif[0x010F] = 6, "Secret Camera"      # rotated, with a camera name
    raw = io.BytesIO()
    photo.save(raw, "JPEG", exif=exif)
    clean = pictures.prepare(raw.getvalue())
    with Image.open(io.BytesIO(clean)) as img:
        assert img.size == (800, 1600) and not img.getexif() and b"Secret" not in clean
    clear = io.BytesIO()
    Image.new("RGBA", (400, 300), (255, 0, 0, 128)).save(clear, "PNG")
    assert pictures.prepare(clear.getvalue())[:2] == b"\xff\xd8"
    small = io.BytesIO()
    Image.new("RGB", (100, 100)).save(small, "PNG")
    gif = io.BytesIO()
    Image.new("RGB", (400, 400)).save(gif, "GIF")
    for bad in (b"", b"<svg/>", small.getvalue(), gif.getvalue(), raw.getvalue()[:300]):
        with pytest.raises(pictures.BadPicture):
            pictures.prepare(bad)


@pytest.mark.skipif(not (HAS_FFMPEG and Path("/proc/self/status").exists()), reason="Requires FFmpeg and Linux")
def test_a_final_720p_film_stays_small_in_memory(tmp_path):
    """The final render's biggest cost, the encoder, must stay far below what a 512 MB server has left."""
    frame = np.zeros((720, 1280, 3), np.uint8)
    peak = 0

    def frames():
        nonlocal peak
        rng = np.random.default_rng(1)
        for _ in range(96):
            frame[::8] = rng.integers(0, 255, frame[::8].shape, np.uint8)
            yield frame
            for pid in Path("/proc").glob("[0-9]*"):
                try:
                    status = dict(line.split(":", 1) for line in (pid / "status").read_text().splitlines())
                    if status["Name"].strip() == "ffmpeg" and int(status["PPid"]) == os.getpid():
                        peak = max(peak, int(status["RssAnon"].split()[0]) // 1024)
                except (OSError, KeyError, ValueError):
                    continue

    composer.encode_clip(frames(), (1280, 720), None, tmp_path / "c.mp4", fps=24, duration=4, lighting="day",
                         style="cinematic", preview=False)
    assert 0 < peak < 130


@pytest.mark.skipif(not HAS_FFMPEG, reason="Requires FFmpeg")
def test_large_films_are_joined_in_rounds_of_two(tmp_path, monkeypatch):
    clips = []
    for i in range(5):
        clip = tmp_path / f"{i}.mp4"
        composer._run(["-f", "lavfi", "-i", f"color=c=0x{(i * 50):02x}8040:s=1280x720:r=24:d=2", "-f", "lavfi", "-i",
                       f"sine=f={300 + i * 90}:d=2", "-pix_fmt", "yuv420p", str(clip)])
        clips.append(clip)
    calls = []
    real = composer._run
    monkeypatch.setattr(composer, "_run", lambda args, **kw: (calls.append(args.count("-i")), real(args, **kw))[1])
    scenes = [{"duration": 2.0, "narration": "", "dialogue": [], "transition": "fade"} for _ in clips]
    result = composer.assemble(clips, scenes, (1280, 720), tmp_path / "film.mp4")
    assert max(calls) == 2 and result["duration"] == 8.0
    assert abs(float(composer.probe(tmp_path / "film.mp4")["format"]["duration"]) - 8.0) < 0.15
    assert composer.decode_check(tmp_path / "film.mp4") and all(c.exists() for c in clips)
    assert not list(tmp_path.glob("*part*"))
    reds = [f.mean(axis=(0, 1))[0] for f in composer.sample_frames(tmp_path / "film.mp4", 5, (32, 18))]
    assert reds == sorted(reds) and reds[-1] - reds[0] > 120      # every clip is there, in order


@pytest.mark.parametrize("entry", stories.catalogue(), ids=lambda e: e["id"])
def test_ready_stories_become_complete_films(entry):
    ready = stories.get(entry["id"])
    script = ready["script"]
    state = pipeline.new_project(ready["idea"], mode=ready["mode"], duration=ready["seconds"], scenes=len(script["scenes"]))
    asyncio.run(pipeline.plan(state, ready=script))
    assert state["mode"] == entry["mode"] and state["title"] == entry["title"] and state["script"]["writer"] == "flow-story"
    names = {c["name"] for c in state["characters"]}
    assert len({c["voice"] for c in state["characters"]}) == len(names) >= 2       # nobody shares a voice
    for planned, written in zip(state["scenes"], script["scenes"], strict=True):
        for field in ("narration", "description", "acting", "dialogue", "lighting"):
            assert planned[field] == written[field]          # nothing was cut on the way
        assert planned["narration"] or planned["dialogue"]
        assert all(d["character"] in names for d in planned["dialogue"])
        assert 25 <= len(planned["acting"].split()) <= 90 and not re.search(r"[A-Za-z0-9]", planned["narration"])


def test_unknown_story():
    assert stories.get("nope") is None


def test_characters_are_drawn_as_they_are_described():
    def person(**kw):
        return build_character({"name": "سالم", "palette": ["#23345f", "#9aa3ad", "#e0b04a"], **kw})

    def paint(c):
        return np.asarray(paint_character(c, 240, style="cinematic")).astype(int)

    plain, old = paint(person()), paint(person(age="elder", appearance="white beard"))
    chin = (slice(44, 54), slice(58, 74))
    assert old[chin][..., :3].mean() > plain[chin][..., :3].mean() + 25
    child = paint(person(age="child"))
    first_row = [int(np.argmax(a[..., 3].max(axis=1) > 0)) for a in (plain, child)]
    assert first_row[1] > first_row[0] + 30                     # a child is shorter
    coat = build_character({"name": "ليلى", "outfit": "burgundy coat, white scarf"})
    assert coat["palette"][:2] == ["#6d1f33", "#ece8de"]        # the colours written in the description


@pytest.mark.parametrize("move", ["zoom", "dolly", "orbit", "tracking"])
def test_a_close_up_never_cuts_the_head(move):
    char = build_character({"name": "A", "palette": ["#ff0000", "#00ff00", "#0000ff"], "appearance": "white hair"})
    scene = {"framing": "close", "lighting": "studio", "characters": [char["id"]], "prompt": "studio", "seed": 1}
    kf = ProceduralGenerator().keyframe(scene, [char], size=(320, 180), style="cinematic")
    last = list(animate(kf, move=move, duration=2, fps=4, out_size=(320, 180)))[-1]
    assert (last[:7].astype(int).min(axis=2) < 200).all()       # the white hair starts below the top edge


# ── Talking animals and several characters ───────────────────────────────────

@pytest.mark.parametrize("species", sorted(animals.SPECIES))
def test_every_animal_is_drawn_whole_and_can_speak(species):
    char = build_character({"name": "A", "species": species})
    quiet, speaking = (np.asarray(paint_character(char, 240, style="cinematic", mouth_open=m)).astype(int) for m in (False, True))
    assert quiet.shape[0] == 240 and (quiet != speaking).any()
    assert not quiet[0, :, 3].any()                             # ears and horns stay inside the picture


def test_an_animal_is_told_from_a_person():
    def species(**kw):
        return build_character(kw).get("species")

    assert species(name="بندق", appearance="brown bear, sleepy eyes") == "bear"
    assert species(name="الأرنبة لولو") == "rabbit" and species(name="القط") == "cat"
    assert species(name="سالم", appearance="old man with a fox scarf") is None
    assert species(name="ليلى", appearance="tall woman, cat-like eyes") is None
    assert species(name="Bolt", appearance="small robot, dog ears") is None
    assert species(name="أسد", species="human") is None         # a boy may be called Asad


def _direct(turns, *, ids="ab", seconds=6.0, **kw):
    d = puppets.Director(list(ids), [0.25, 0.75][:len(ids)], duration=seconds, seed=3, aspect=16 / 9, turns=turns,
                         envelope=[1.0] * 400, **kw)
    return [d.frame(i / 24, 1 / 24) for i in range(int(seconds * 24))]


def test_only_the_one_who_speaks_opens_his_mouth():
    frames = _direct([("a", 1.0, 2.5), ("b", 3.0, 4.5)])
    mouth = np.array([[p.pose.mouth for p in f] for f in frames])
    assert mouth[24:60, 0].max() > 0.7 and mouth[24:60, 1].max() == 0
    assert mouth[72:108, 1].max() > 0.7 and mouth[72:108, 0].max() == 0 and mouth[:24].max() == 0
    assert frames[55][1].pose.look < -0.3 and frames[100][0].pose.look > 0.3      # each looks at the speaker


def test_characters_live_and_never_jump():
    frames = _direct([("a", 1.0, 2.5)])
    for field in ("breath", "tail", "gait", "left"):
        assert np.ptp([f[1].pose.__dict__[field] for f in frames]) > 0.05, field
    for k in (0, 1):
        for name, limit in (("look", 0.5), ("left", 0.3), ("right", 0.3)):
            assert np.abs(np.diff([f[k].pose.__dict__[name] for f in frames])).max() < limit
        assert np.abs(np.diff([f[k].dx for f in frames])).max() < 0.03          # at most a run


@pytest.mark.parametrize("text, action", [("الأسد يدفع الصخرة", "push"), ("بندق يمشي نائمًا", "asleep"), ("هند وبذور يمشيان", "walk"),
                                          ("مرزوق يغني على المسرح", "sing"), ("كلهم يحتفلون", "joy"), ("الماء يجري", "")])
def test_the_description_sets_the_action(text, action):
    assert puppets.action_of({"description": text}) == action


@pytest.mark.parametrize("place", places.PLACES)
@pytest.mark.parametrize("light", ["day", "night"])
def test_the_background_itself_moves(place, light):
    scene = {"framing": "wide", "lighting": light, "characters": [], "place": place, "look": "soft3d", "seed": 1}
    kf = ProceduralGenerator().keyframe(scene, [], size=(320, 180), style="cinematic")
    a, *_, b = animate(kf, move="static", duration=3, fps=4, out_size=(320, 180))
    assert (np.abs(a.astype(int) - b.astype(int)).max(axis=2) > 6).mean() > 0.002


@pytest.mark.parametrize("move", ["pan", "tracking", "orbit", "zoom"])
def test_four_characters_stay_in_the_picture(move):
    cast = [build_character({"name": n, "species": s, "palette": ["#ff00ff"] * 3}, i)
            for i, (n, s) in enumerate(zip("ABCD", ("lion", "fox", "rabbit", "owl")))]
    scene = {"framing": "medium", "lighting": "day", "characters": [c["id"] for c in cast], "prompt": "forest", "seed": 1}
    kf = ProceduralGenerator().keyframe(scene, cast, size=(320, 180), style="cinematic")
    assert len(kf.sprites) == 4
    for f in list(animate(kf, move=move, duration=5, fps=4, out_size=(320, 180)))[12:]:        # after the last one walked in
        f = f.astype(int)
        pink = (f[..., 0] > 200) & (f[..., 1] < 60) & (f[..., 2] > 200)
        assert not pink[60:110, :1].any() and not pink[60:110, -1:].any()


@pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg missing")
def test_small_animals_pass_the_consistency_check(tmp_path):
    script = {"title": "T", "logline": "L",
              "characters": [{"name": "فرفورة", "species": "mouse", "outfit": "yellow scarf"}, {"name": "هزبر", "species": "lion"}],
              "scenes": [{"title": "A", "description": "فرفورة وهزبر في الغابة", "narration": "", "dialogue": []}] * 2}
    state = pipeline.new_project("fable", duration=6, scenes=2)
    asyncio.run(pipeline.plan(state, ready=script))
    asyncio.run(pipeline.render(state, pipeline.RenderContext(workdir=tmp_path, quality="preview")))
    assert state["status"] == "done", state["events"][-3:]


@pytest.mark.parametrize("text, kind", [("الأسد في الوادي بين الجبال", "mountains"), ("في الحي القديم", "oldtown"), ("واحة هادئة", "oasis"),
                                        ("ساحة المزرعة", "farm"), ("قرية ثلجية", "snow"), ("الثلج يتساقط", "snow"), ("في الغابة", "forest")])
def test_the_text_names_the_place(text, kind):
    assert places.kind_of(text) == kind


def test_2d_is_the_default_and_uses_plain_colours():
    def colours(look):
        char = {**build_character({"name": "A", "species": "bear"}), "look": look}
        a = np.asarray(paint_character(char, 360, style="cinematic"))
        return len(np.unique(a[a[..., 3] > 250][:, :3] // 8, axis=0))
    assert pipeline.new_project("fable")["look"] == "flat"
    assert colours("flat") * 1.5 < colours("soft3d")


def test_one_film_can_hold_several_tales():
    script = stories.get("the-promise")["script"]
    kinds = [places.kind_of(s["description"]) for s in script["scenes"]]
    assert len(script["scenes"]) == 17 and len(script["characters"]) == 9
    assert {"oasis", "snow", "oldtown", "farm", "mountains"} <= set(kinds)


def test_changing_the_look_draws_every_scene_again():
    state = plan_state(scenes=3)
    before = [s["version"] for s in state["scenes"]]
    pipeline.set_look(state, state["look"], "")
    assert [s["version"] for s in state["scenes"]] == before              # nothing changed
    pipeline.set_look(state, "story", "farm")
    assert all(s["version"] > v for s, v in zip(state["scenes"], before))
    with pytest.raises(ValueError):
        pipeline.set_look(state, "oil", "")
