import json
from pathlib import Path
import shutil
import subprocess

from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx
import openai
import pytest

from app.training import shorts_endpoint
from app.training.shorts import probe


@pytest.fixture
def client(monkeypatch):
    app = FastAPI()
    app.include_router(shorts_endpoint.router)
    app.dependency_overrides[shorts_endpoint.org_context] = lambda: None
    monkeypatch.setattr(shorts_endpoint, "ai_rate_limit", lambda *args, **kwargs: None)
    monkeypatch.delenv("FLOW_SHORTS_TTS_API_KEY", raising=False)
    with TestClient(app) as client:
        yield client


def test_narration_requires_configuration_and_rejects_mixed_input(client):
    files = {"visuals": ("scene.png", b"image", "image/png")}
    data = {"synthesize": "true", "captions": "مشهد تجريبي"}
    assert client.post("/api/training/shorts/render", data=data, files=files).status_code == 503
    files["narration"] = ("voice.mp3", b"audio", "audio/mpeg")
    assert client.post("/api/training/shorts/render", data=data, files=files).status_code == 422


@pytest.mark.skipif(not all(map(shutil.which, ("ffmpeg", "ffprobe"))), reason="Requires FFmpeg")
def test_provider_audio_and_uploaded_audio_render_real_mp4(client, monkeypatch, tmp_path):
    visual = tmp_path / "scene.jpg"
    audio = tmp_path / "voice.mp3"
    subprocess.run([
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=navy:s=360x640",
        "-frames:v", "1", "-threads", "1", str(visual),
    ], check=True)
    subprocess.run([
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=31",
        str(audio),
    ], check=True)

    caption = "افحص السلعة قبل الدفع"
    provider_requests = []

    def speech(request):
        assert request.url.path == "/v1/audio/speech"
        provider_requests.append(json.loads(request.content)["input"])
        return httpx.Response(200, content=audio.read_bytes())

    sdk = openai.AsyncOpenAI
    monkeypatch.setattr(openai, "AsyncOpenAI", lambda **kwargs: sdk(
        **kwargs, http_client=httpx.AsyncClient(transport=httpx.MockTransport(speech)),
    ))
    monkeypatch.setenv("FLOW_SHORTS_TTS_API_KEY", "test-key")
    for synthesize in (False, True):
        files = {"visuals": (visual.name, visual.read_bytes(), "image/jpeg")}
        if not synthesize:
            files["narration"] = (audio.name, audio.read_bytes(), "audio/mpeg")
        data = {"captions": caption}
        if synthesize:
            data["synthesize"] = "true"
            data["speech_texts"] = "تأكد من حالة السلعة جيدًا قبل أن تدفع ثمنها"
        response = client.post("/api/training/shorts/render", data=data, files=files)
        assert response.status_code == 200, response.text if response.status_code != 200 else ""
        assert response.headers["content-type"] == "video/mp4"
        output = tmp_path / "result.mp4"
        output.write_bytes(response.content)
        info = probe(output)
        streams = {stream["codec_type"]: stream for stream in info["streams"]}
        assert (streams["video"]["width"], streams["video"]["height"]) == (720, 1280)
        assert streams["audio"]["codec_name"] == "aac"
        assert 31 <= float(info["format"]["duration"]) < 32

    assert provider_requests == ["تأكد من حالة السلعة جيدًا قبل أن تدفع ثمنها"]


@pytest.mark.skipif(not all(map(shutil.which, ("ffmpeg", "ffprobe"))), reason="Requires FFmpeg")
@pytest.mark.parametrize("seconds", [28, 30, 60, 62])
def test_export_reports_duration_and_accepts_inclusive_limits(client, tmp_path, seconds):
    visual = tmp_path / "scene.jpg"
    voice = tmp_path / "voice.wav"
    subprocess.run([
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=navy:s=360x640",
        "-frames:v", "1", "-threads", "1", str(visual),
    ], check=True)
    subprocess.run([
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"sine=duration={seconds // 2}",
        str(voice),
    ], check=True)
    files = [
        ("visuals", (visual.name, visual.read_bytes(), "image/jpeg")),
        ("narration", (voice.name, voice.read_bytes(), "audio/wav")),
    ] * 2
    if seconds == 30:
        for scene_index, extension in enumerate(("webm", "flac")):
            recording = tmp_path / f"recording.{extension}"
            # Opus container duration can include encoder delay.
            duration = ["-t", "14.98"] if extension == "webm" else []
            subprocess.run([
                "ffmpeg", "-v", "error", "-i", str(voice), *duration, str(recording),
            ], check=True)
            files[2 * scene_index + 1] = (
                "narration", (recording.name, recording.read_bytes(), f"audio/{extension}"),
            )
        broken_files = files.copy()
        broken_files[-1] = ("narration", ("broken.flac", b"invalid recording", "audio/flac"))
        rejected = client.post(
            "/api/training/shorts/render", files=broken_files,
            data={"captions": ["المشهد الأول", "المشهد الثاني"]},
        )
        assert rejected.status_code == 422
        assert rejected.json()["detail"].startswith("Scene 2: narration")
    response = client.post(
        "/api/training/shorts/render", files=files,
        data={"captions": ["المشهد الأول", "المشهد الثاني"]},
    )
    if not 30 <= seconds <= 60:
        assert response.status_code == 422
        assert response.json()["detail"] == (
            f"Combined narration is {seconds:.2f} seconds. Use 30–60 seconds."
        )
        return
    assert response.status_code == 200, response.text if response.status_code != 200 else ""
    output = tmp_path / "limit.mp4"
    output.write_bytes(response.content)
    info = probe(output)
    assert float(info["format"]["duration"]) == seconds
    assert {stream["codec_type"] for stream in info["streams"]} == {"audio", "video"}


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="Requires FFmpeg")
def test_invalid_second_visual_does_not_request_paid_narration(client, monkeypatch, tmp_path):
    from unittest.mock import AsyncMock

    visual = tmp_path / "scene.jpg"
    subprocess.run([
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=navy:s=360x640",
        "-frames:v", "1", "-threads", "1", str(visual),
    ], check=True)
    narration = AsyncMock()
    monkeypatch.setattr(shorts_endpoint, "generate_narration", narration)
    monkeypatch.setenv("FLOW_SHORTS_TTS_API_KEY", "test-key")
    response = client.post(
        "/api/training/shorts/render",
        files=[
            ("visuals", ("scene.jpg", visual.read_bytes(), "image/jpeg")),
            ("visuals", ("scene.jpg", b"corrupt image", "image/jpeg")),
        ],
        data={"captions": ["المشهد الأول", "المشهد الثاني"], "synthesize": "true"},
    )
    assert response.status_code == 422
    assert response.json()["detail"].startswith("Scene 2:")
    narration.assert_not_awaited()


def test_local_piper_selection_requires_local_configuration(client, monkeypatch):
    monkeypatch.delenv("FLOW_SHORTS_PIPER_MODEL", raising=False)
    monkeypatch.setenv("FLOW_SHORTS_TTS_API_KEY", "test-key")
    response = client.post(
        "/api/training/shorts/render",
        files={"visuals": ("scene.png", b"image", "image/png")},
        data={"captions": "مشهد تجريبي", "synthesize": "true", "speech_provider": "piper"},
    )
    assert response.status_code == 503
    assert "Local Piper" in response.json()["detail"]


def test_narration_preview_rejects_invalid_text_and_requires_piper(client, monkeypatch):
    monkeypatch.delenv("FLOW_SHORTS_PIPER_MODEL", raising=False)
    url = "/api/training/shorts/narration/preview"
    for invalid in ("  ", "ص" * 221):
        assert client.post(url, data={"text": invalid}).status_code == 422
    assert client.post(url, data={"text": "افحص البطارية"}).status_code == 503


def test_reuses_single_scene_preview_without_loading_piper(client, monkeypatch):
    from pathlib import Path

    def render_preview(storyboard, output):
        scene = json.loads(storyboard.read_text())["scenes"][0]
        assert (storyboard.parent / Path(scene["audio"])).read_bytes() == b"preview-audio"
        output.write_bytes(b"video")

    monkeypatch.delenv("FLOW_SHORTS_PIPER_MODEL", raising=False)
    monkeypatch.setattr(shorts_endpoint, "validate_visuals", lambda paths: None)
    monkeypatch.setattr(shorts_endpoint, "render", render_preview)
    files = {"visuals": ("scene.png", b"image", "image/png"),
             "preview_audio": ("preview.wav", b"preview-audio", "audio/wav")}
    data = {"captions": "افحص البطارية", "synthesize": "true", "speech_provider": "piper"}
    url = "/api/training/shorts/render"
    assert client.post(url, data={**data, "preview_scene": "1"}, files=files).status_code == 422
    assert client.post(url, data={**data, "preview_scene": "0"}, files=files).content == b"video"


@pytest.mark.skipif(not all(map(shutil.which, ("ffmpeg", "ffprobe"))), reason="Requires FFmpeg")
def test_exports_two_reviewed_samples_without_piper(client, monkeypatch, tmp_path):
    monkeypatch.delenv("FLOW_SHORTS_PIPER_MODEL", raising=False)
    visual = tmp_path / "scene.jpg"
    audio = tmp_path / "preview.wav"
    subprocess.run([
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=navy:s=360x640",
        "-frames:v", "1", "-threads", "1", str(visual),
    ], check=True)
    subprocess.run([
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=15", str(audio),
    ], check=True)
    files = [
        ("visuals", (visual.name, visual.read_bytes(), "image/jpeg")),
        ("preview_audio", (audio.name, audio.read_bytes(), "audio/wav")),
    ] * 2
    data = {"captions": ["المشهد الأول", "المشهد الثاني"], "synthesize": "true",
            "speech_provider": "piper"}
    url = "/api/training/shorts/render"
    bad = client.post(url, data={**data, "preview_scene": ["0", "0"]}, files=files)
    assert bad.status_code == 422
    result = client.post(url, data={**data, "preview_scene": ["0", "1"]}, files=files)
    assert result.status_code == 200, result.text if result.status_code != 200 else ""
    output = tmp_path / "short.mp4"
    output.write_bytes(result.content)
    assert float(probe(output)["format"]["duration"]) == 30


@pytest.mark.skipif(not all(map(shutil.which, ("ffmpeg", "ffprobe"))), reason="Requires FFmpeg")
def test_flow_promo_exports_fixed_45_second_timeline(client, tmp_path):
    visual = tmp_path / "scene.jpg"
    clip = tmp_path / "clip.mp4"
    voice = tmp_path / "voice.wav"
    subprocess.run([
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=navy:s=360x640",
        "-frames:v", "1", "-threads", "1", str(visual),
    ], check=True)
    subprocess.run([
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=360x640:d=2",
        "-c:v", "libx264", "-threads", "1", str(clip),
    ], check=True)
    subprocess.run([
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=3",
        str(voice),
    ], check=True)
    files = [
        ("visuals", (visual.name, visual.read_bytes(), "image/jpeg")),
        ("narration", (voice.name, voice.read_bytes(), "audio/wav")),
    ] * 5
    opening = Path(__file__).resolve().parents[1] / "public" / "flow-promo-opening.jpg"
    files[0] = ("visuals", (opening.name, opening.read_bytes(), "image/jpeg"))
    files[2] = ("visuals", (clip.name, clip.read_bytes(), "video/mp4"))
    data = {"captions": ["ابدأ بفكرتك", "مساعدي الذكي", "مشروع جديد", "الأتمتة", "جرّب Flow"],
            "preset": "flow-promo"}
    url = "/api/training/shorts/render"
    assert client.post(url, data=data, files=files[:-2]).status_code == 422

    response = client.post(url, data=data, files=files)
    assert response.status_code == 200, response.text if response.status_code != 200 else ""
    output = tmp_path / "flow-promo.mp4"
    output.write_bytes(response.content)
    info = probe(output)
    tracks = {stream["codec_type"]: stream for stream in info["streams"]}
    assert (tracks["video"]["width"], tracks["video"]["height"]) == (1080, 1920)
    assert tracks["video"]["nb_frames"] == "1350"
    assert float(info["format"]["duration"]) == 45
    assert tracks["audio"]["codec_name"] == "aac"
