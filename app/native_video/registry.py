"""Flow Model Lab: registry of open models Flow can run itself.

Facts here (license, size, hardware) were read from each model's own card or
license file on Hugging Face (Dec 2026). `verified_on` says where Flow has
actually run the model; anything else is a candidate, not a capability.
Pin `revision` before production use: weights under a branch name can change.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class ModelCard:
    id: str
    repo: str
    tasks: tuple[str, ...]
    license: str
    commercial: str                 # plain-language summary of commercial terms
    params: str
    min_ram_gb: float               # CPU RAM to run it in Flow's way (bf16)
    gpu_required: bool
    verified_on: tuple[str, ...] = ()   # hosts where Flow ran it end to end
    files: tuple[str, ...] = ()         # specific files, when the repo holds many
    notes: str = ""
    revision: str = "main"

    def to_dict(self) -> dict:
        return asdict(self)


MODELS: tuple[ModelCard, ...] = (
    ModelCard(
        id="animatediff_lightning_4step", repo="ByteDance/AnimateDiff-Lightning",
        tasks=("text_to_video",), license="creativeml-openrail-m",
        commercial="Allowed, with the OpenRAIL-M use restrictions passed on to users.",
        params="~0.45B motion module", min_ram_gb=4.5, gpu_required=False,
        verified_on=("cpu-2core-7gb-amx-bf16",),
        files=("animatediff_lightning_4step_diffusers.safetensors",),
        notes="Distilled 4-step motion module for SD1.5 bases; 16-frame clips."),
    ModelCard(
        id="dreamshaper_8", repo="Lykon/dreamshaper-8", tasks=("text_to_image", "base_for_motion"),
        license="creativeml-openrail-m",
        commercial="Allowed, with the OpenRAIL-M use restrictions passed on to users.",
        params="~0.86B UNet (SD1.5)", min_ram_gb=3.0, gpu_required=False,
        verified_on=("cpu-2core-7gb-amx-bf16",)),
    ModelCard(
        id="depth_anything_v2_small", repo="depth-anything/Depth-Anything-V2-Small-hf",
        tasks=("depth_estimation",), license="apache-2.0", commercial="Allowed (Apache-2.0).",
        params="~25M", min_ram_gb=0.6, gpu_required=False, verified_on=("cpu-2core-7gb-amx-bf16",)),
    ModelCard(
        id="clip_vit_b32", repo="openai/clip-vit-base-patch32", tasks=("prompt_alignment",),
        license="MIT (openai/CLIP code); card has no license tag",
        commercial="Code MIT; OpenAI's card states the model is for research. Used only to score, not to generate.",
        params="~151M", min_ram_gb=0.8, gpu_required=False, verified_on=("cpu-2core-7gb-amx-bf16",)),
    ModelCard(
        id="ip_adapter_sd15", repo="h94/IP-Adapter", tasks=("character_identity",),
        license="apache-2.0", commercial="Allowed (Apache-2.0).",
        params="~22M adapter + ViT-H image encoder (~0.63B, used once per character)", min_ram_gb=2.0,
        gpu_required=False, verified_on=("cpu-2core-7gb-amx-bf16",),
        files=("models/ip-adapter_sd15.safetensors", "models/image_encoder"),
        notes="Character visual memory: the reference image is embedded once and cached by sha256."),
    ModelCard(
        id="piper_ar_clartts", repo="rhasspy/piper-voices", tasks=("text_to_speech_ar",),
        license="Piper runtime MIT; voice trained on ClArTTS, CC BY 4.0",
        commercial="Allowed with attribution (credit is written into each export's metadata).",
        params="~63 MB ONNX (VITS)", min_ram_gb=0.3, gpu_required=False, verified_on=("cpu-2core-7gb-amx-bf16",),
        files=("ar/ar_JO/clartts/medium/ar_JO-clartts-medium.onnx",),
        notes="Classical-Arabic reading style with full case endings. The ar_JO 'kareem' voice was not "
              "adopted: its dataset licence could not be verified from this host."),
    ModelCard(
        id="wan2_1_t2v_1_3b", repo="Wan-AI/Wan2.1-T2V-1.3B-Diffusers", tasks=("text_to_video",),
        license="apache-2.0", commercial="Allowed (Apache-2.0).",
        params="1.3B DiT + umT5-XXL text encoder (~11 GB bf16)", min_ram_gb=24.0, gpu_required=True,
        notes="Best licence fit for a GPU worker. The text encoder alone exceeds a 7 GB CPU host."),
    ModelCard(
        id="ltx_video_2b", repo="Lightricks/LTX-Video", tasks=("text_to_video", "image_to_video"),
        license="LTX-Video Open Weights License 0.X",
        commercial="Free below USD 10M annual revenue; larger companies need Lightricks' paid licence.",
        params="2B (13B variants exist) + T5-XXL encoder", min_ram_gb=24.0, gpu_required=True),
    ModelCard(
        id="hunyuan_video", repo="tencent/HunyuanVideo", tasks=("text_to_video",),
        license="Tencent Hunyuan Community License",
        commercial="Not licensed in the EU, UK or South Korea; separate licence above 100M monthly users.",
        params="13B", min_ram_gb=60.0, gpu_required=True, notes="Needs a large GPU (high VRAM)."),
    ModelCard(
        id="flux_1_schnell", repo="black-forest-labs/FLUX.1-schnell", tasks=("text_to_image",),
        license="apache-2.0", commercial="Allowed (Apache-2.0). Repo is gated: accept terms on Hugging Face.",
        params="12B", min_ram_gb=32.0, gpu_required=True),
    ModelCard(
        id="real_esrgan_x2", repo="ai-forever/Real-ESRGAN", tasks=("super_resolution",),
        license="BSD-3-Clause (upstream xinntao/Real-ESRGAN); repo card has no tag",
        commercial="Allowed under upstream BSD-3-Clause.", params="~16.7M", min_ram_gb=1.5,
        gpu_required=False, files=("RealESRGAN_x2.pth",)),
    ModelCard(
        id="rife", repo="(not mirrored on an official Hugging Face repo)", tasks=("frame_interpolation",),
        license="MIT (upstream hzwer/Practical-RIFE)", commercial="Allowed (MIT).", params="~10M",
        min_ram_gb=1.0, gpu_required=False,
        notes="Upstream weights are on GitHub/Drive, unreachable from this host. Flow uses its own "
              "optical-flow interpolator (OpenCV DIS) instead."),
)


def get(model_id: str) -> ModelCard:
    for m in MODELS:
        if m.id == model_id:
            return m
    raise KeyError(model_id)
