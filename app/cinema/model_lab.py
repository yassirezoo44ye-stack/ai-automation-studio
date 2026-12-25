"""Flow Model Lab — registry, licences, requirements, versions and benchmarks.

Every open-source model Flow may run is listed with its licence and the
hardware it needs. ``status_for`` combines that with the live host check, so
the studio only offers what can actually run. Licence notes summarise the
upstream licence at the version listed; re-check them before adopting a new
version, because several (LTX-Video, HunyuanVideo) change terms per release.
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from app.cinema.resources import HostResources, check_requirements, probe


@dataclass(frozen=True)
class ModelSpec:
    id: str
    name: str
    task: str                      # text-to-video, image-to-video, text-to-image, depth, interpolation, upscale, tts
    version: str
    license: str
    commercial_use: str            # "yes", "conditional", "no"
    licence_note: str
    source: str                    # where Flow fetches the weights from
    weights: str                   # file or folder name under FLOW_MODEL_DIR
    runtime: str                   # onnxruntime, diffusers, ffmpeg, subprocess
    requirements: dict[str, Any] = field(default_factory=dict)
    adopted: bool = False          # chosen for Flow's default pipeline
    decision: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


MODELS: tuple[ModelSpec, ...] = (
    ModelSpec(
        "midas-small", "MiDaS v2.1 small", "depth", "2.1",
        "MIT", "yes", "Permissive; keep the copyright notice.",
        "https://github.com/isl-org/MiDaS/releases/download/v2_1/model-small.onnx",
        "midas_small.onnx", "onnxruntime",
        {"min_ram_gb": 1, "disk_gb": 0.1, "tools": ["onnxruntime"]},
        True, "Runs on CPU in about a second per frame; powers 2.5D parallax camera moves.",
    ),
    ModelSpec(
        "depth-anything-v2-small", "Depth Anything V2 Small", "depth", "2.0",
        "Apache-2.0", "yes", "Small only. Base and Large are CC-BY-NC-4.0 (non-commercial).",
        "huggingface.co/depth-anything/Depth-Anything-V2-Small", "depth_anything_v2_small.onnx",
        "onnxruntime", {"min_ram_gb": 2, "disk_gb": 0.2, "tools": ["onnxruntime"]},
        False, "Sharper depth than MiDaS; adopt once its ONNX export is placed in the model folder.",
    ),
    ModelSpec(
        "wan2.1-t2v-1.3b", "Wan2.1 T2V 1.3B", "text-to-video", "2.1",
        "Apache-2.0", "yes", "Permissive. Upstream README lists about 8.19 GB VRAM for 480p.",
        "huggingface.co/Wan-AI/Wan2.1-T2V-1.3B-Diffusers", "Wan2.1-T2V-1.3B-Diffusers", "diffusers",
        {"min_vram_gb": 8.2, "min_ram_gb": 16, "disk_gb": 30, "tools": ["torch", "diffusers"]},
        True, "First choice for real text-to-video: permissive licence and the smallest GPU need.",
    ),
    ModelSpec(
        "wan2.1-i2v-14b-480p", "Wan2.1 I2V 14B 480P", "image-to-video", "2.1",
        "Apache-2.0", "yes", "Permissive.",
        "huggingface.co/Wan-AI/Wan2.1-I2V-14B-480P-Diffusers", "Wan2.1-I2V-14B-480P-Diffusers", "diffusers",
        {"min_vram_gb": 40, "min_ram_gb": 64, "disk_gb": 80, "tools": ["torch", "diffusers"]},
        False, "Best open image-to-video quality here, but needs a large data-centre GPU.",
    ),
    ModelSpec(
        "ltx-video-2b", "LTX-Video 2B", "text-to-video", "0.9.x",
        "LTXV Open Weights License", "conditional",
        "Terms differ per release; commercial use has conditions. Review the exact version before use.",
        "huggingface.co/Lightricks/LTX-Video", "LTX-Video", "diffusers",
        {"min_vram_gb": 12, "min_ram_gb": 16, "disk_gb": 20, "tools": ["torch", "diffusers"]},
        False, "Fast, but held back until the licence for the chosen release is reviewed.",
    ),
    ModelSpec(
        "hunyuanvideo", "HunyuanVideo", "text-to-video", "1.0",
        "Tencent Hunyuan Community License", "conditional",
        "Excludes the EU, UK and South Korea; large-user caps apply.",
        "huggingface.co/tencent/HunyuanVideo", "HunyuanVideo", "diffusers",
        {"min_vram_gb": 45, "min_ram_gb": 64, "disk_gb": 60, "tools": ["torch", "diffusers"]},
        False, "Territory limits and very high GPU need; not adopted.",
    ),
    ModelSpec(
        "sd-1.5", "Stable Diffusion 1.5", "text-to-image", "1.5",
        "CreativeML OpenRAIL-M", "yes", "Commercial use allowed with the licence's use restrictions.",
        "huggingface.co/stable-diffusion-v1-5/stable-diffusion-v1-5", "stable-diffusion-v1-5", "diffusers",
        {"min_ram_gb": 8, "disk_gb": 5, "tools": ["torch", "diffusers"]},
        True, "Keyframe generator that can also run on CPU (slowly) when weights are present.",
    ),
    ModelSpec(
        "flux.1-schnell", "FLUX.1 schnell", "text-to-image", "1.0",
        "Apache-2.0", "yes", "Permissive. (FLUX.1 dev is non-commercial and is not listed.)",
        "huggingface.co/black-forest-labs/FLUX.1-schnell", "FLUX.1-schnell", "diffusers",
        {"min_vram_gb": 16, "min_ram_gb": 32, "disk_gb": 35, "tools": ["torch", "diffusers"]},
        False, "High-quality keyframes on a GPU worker.",
    ),
    ModelSpec(
        "rife", "RIFE (Practical-RIFE)", "interpolation", "4.x",
        "MIT", "yes", "Permissive.", "github.com/hzwer/Practical-RIFE", "rife", "torch",
        {"min_ram_gb": 4, "disk_gb": 0.1, "tools": ["torch"]},
        False, "Learned interpolation for a GPU worker; Flow's OpenCV optical-flow interpolation is the CPU default.",
    ),
    ModelSpec(
        "real-esrgan-general-x4v3", "Real-ESRGAN general x4v3", "upscale", "0.2.5",
        "BSD-3-Clause", "yes", "Permissive; keep the copyright notice.",
        "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/realesr-general-x4v3.pth",
        "realesr-general-x4v3.pth", "onnxruntime",
        {"min_ram_gb": 1, "disk_gb": 0.1, "tools": ["onnxruntime"]},
        True, "Learned x4 upscaling without PyTorch: Flow converts the official weights to ONNX. "
              "About a second per small image on CPU, so it enhances keyframes; whole videos need a GPU.",
    ),
    ModelSpec(
        "espeak-ng", "eSpeak NG", "tts", "1.5x",
        "GPL-3.0", "yes", "Run as a separate program, never linked into Flow.",
        "system package espeak-ng", "", "subprocess", {"tools": ["espeak_ng"]},
        True, "Free Arabic voice fallback; robotic but always available.",
    ),
    ModelSpec(
        "piper", "Piper TTS", "tts", "1.x",
        "GPL-3.0 (engine); voice ar_JO-clartts CC BY 4.0", "yes",
        "Run as a separate program. Credit ClArTTS (clartts.com) with the film.",
        "github.com/OHF-Voice/piper1-gpl", "", "subprocess", {"tools": ["piper"]},
        True, "Clear Arabic voice when FLOW_VOICE_MODEL points at an approved voice.",
    ),
)

# Gradual Model Lab capabilities and their honest status.
LAB_CAPABILITIES: dict[str, str] = {
    "model_registry": "ready",
    "licence_review": "ready",
    "resource_check": "ready",
    "benchmarking": "ready",
    "versioning": "ready",
    "gpu_resource_management": "partial: detection and admission only; no GPU scheduler yet",
    "quantization": "planned: needs a GPU worker",
    "lora_fine_tuning": "planned: needs a GPU worker and your approval per run",
    "dataset_management": "planned",
    "inference_optimization": "partial: low-res previews, caching and per-scene regeneration",
    "training_from_scratch": "not planned: needs a feasibility study and your explicit approval",
}


def model_dir() -> Path:
    return Path(os.environ.get("FLOW_MODEL_DIR") or "/var/lib/flow/models")


def get_model(model_id: str) -> ModelSpec | None:
    return next((m for m in MODELS if m.id == model_id), None)


def weights_path(spec: ModelSpec) -> Path | None:
    if not spec.weights:
        return None
    path = model_dir() / spec.weights
    return path if path.exists() else None


def status_for(spec: ModelSpec, host: HostResources | None = None) -> dict[str, Any]:
    host = host or probe()
    feas = check_requirements(spec.requirements, host)
    installed = bool(weights_path(spec)) if spec.weights else feas.runnable
    reasons = list(feas.reasons)
    if spec.weights and not installed:
        reasons.append(f"weights not found in model folder ({spec.weights})")
    return {
        **spec.to_dict(),
        "installed": installed,
        "runnable": feas.runnable and installed,
        "reasons": reasons,
    }


def registry(host: HostResources | None = None) -> dict[str, Any]:
    host = host or probe()
    return {
        "host": host.to_dict(),
        "models": [status_for(m, host) for m in MODELS],
        "capabilities": LAB_CAPABILITIES,
    }


# ── Benchmarks ────────────────────────────────────────────────────────────────

def _bench_file() -> Path:
    return Path(os.environ.get("FLOW_VIDEO_WORKDIR") or "/tmp/flow-video") / "benchmarks.jsonl"


def record_benchmark(model_id: str, task: str, metrics: dict[str, Any]) -> dict[str, Any]:
    spec = get_model(model_id)
    entry = {
        "model_id": model_id, "version": spec.version if spec else "n/a", "task": task,
        "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), **metrics,
    }
    path = _bench_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return entry


def benchmarks(limit: int = 50) -> list[dict[str, Any]]:
    path = _bench_file()
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()[-limit:]
    out = []
    for line in lines:
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out
