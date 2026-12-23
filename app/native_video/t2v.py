"""Native text-to-video: AnimateDiff-Lightning (4-step) on a DreamShaper 8 base.

Two steps, each run in its own process by the worker:
  build()    one-time: merge base UNet + motion module into a bf16 UNetMotionModel
             and save it, versioned by the source repos' commit hashes. Peak ~6 GB.
  generate() load only the merged model (+ text encoder, VAE), ~3.5 GB, and render.
On CPUs without bf16 support this still runs, much slower.
"""
from __future__ import annotations

import gc
import hashlib
import json
import os
import time
from pathlib import Path

from app.native_video import registry
from app.native_video.resources import models_dir_root, require

BASE = registry.get("dreamshaper_8")
MOTION = registry.get("animatediff_lightning_4step")


def _hub_cache() -> str:
    return os.path.join(models_dir_root(), "hub")


def merged_dir() -> Path:
    return Path(models_dir_root()) / "flow-t2v-merged"


def installed_version() -> dict | None:
    meta = merged_dir() / "flow_version.json"
    return json.loads(meta.read_text()) if meta.is_file() else None


def build() -> dict:
    """Download sources (if needed), merge in bf16, save, write version metadata."""
    import torch
    from diffusers import MotionAdapter, UNet2DConditionModel, UNetMotionModel
    from huggingface_hub import HfApi, hf_hub_download
    from safetensors.torch import load_file

    require(ram_gb=6.3)
    t0 = time.time()
    api = HfApi()
    base_sha = api.model_info(BASE.repo, revision=BASE.revision).sha
    motion_sha = api.model_info(MOTION.repo, revision=MOTION.revision).sha
    with torch.device("meta"):
        adapter = MotionAdapter()
    path = hf_hub_download(MOTION.repo, MOTION.files[0], revision=motion_sha, cache_dir=_hub_cache())
    sd = {k: v.to(torch.bfloat16) for k, v in load_file(path).items()}
    adapter.load_state_dict(sd, assign=True)
    del sd
    unet2d = UNet2DConditionModel.from_pretrained(BASE.repo, subfolder="unet", variant="fp16", revision=base_sha,
                                                 torch_dtype=torch.bfloat16, cache_dir=_hub_cache(),
                                                 low_cpu_mem_usage=True)
    torch.set_default_dtype(torch.bfloat16)   # from_unet2d builds in the default dtype
    try:
        unet = UNetMotionModel.from_unet2d(unet2d, adapter)
    finally:
        torch.set_default_dtype(torch.float32)
    del unet2d, adapter
    gc.collect()
    out = merged_dir()
    out.mkdir(parents=True, exist_ok=True)
    unet.save_pretrained(out / "unet", safe_serialization=True)
    weights = next((out / "unet").glob("*.safetensors"))
    h = hashlib.sha256()
    with weights.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 22), b""):
            h.update(chunk)
    version = {"base": {"repo": BASE.repo, "sha": base_sha}, "motion": {"repo": MOTION.repo, "sha": motion_sha},
               "dtype": "bfloat16", "weights_sha256": h.hexdigest(), "built_s": round(time.time() - t0, 1)}
    (out / "flow_version.json").write_text(json.dumps(version, indent=2))
    return version


def generate(prompt: str, out_dir: Path, *, negative: str = "", width: int = 288, height: int = 512,
             frames: int = 16, seed: int = 0, ip_embeds: Path | None = None, ip_scale: float = 0.40) -> dict:
    """Render `frames` PNGs (8 fps motion) into out_dir; returns timing/memory facts."""
    import torch
    from diffusers import AnimateDiffPipeline, EulerDiscreteScheduler, UNetMotionModel

    ver = installed_version()
    if not ver:
        raise RuntimeError("native text-to-video is not built yet; run: python -m app.native_video.worker build-t2v")
    if width % 8 or height % 8:
        raise ValueError("width and height must be multiples of 8")
    require(ram_gb=4.5)
    torch.set_num_threads(max(1, os.cpu_count() or 1))
    t0 = time.time()
    unet = UNetMotionModel.from_pretrained(merged_dir() / "unet", torch_dtype=torch.bfloat16, low_cpu_mem_usage=True)
    pipe = AnimateDiffPipeline.from_pretrained(
        BASE.repo, revision=ver["base"]["sha"], unet=unet, motion_adapter=None, torch_dtype=torch.bfloat16,
        variant="fp16", cache_dir=_hub_cache(), safety_checker=None, feature_extractor=None,
        low_cpu_mem_usage=True)
    pipe.scheduler = EulerDiscreteScheduler.from_config(pipe.scheduler.config, timestep_spacing="trailing",
                                                        beta_schedule="linear")
    pipe.vae.enable_slicing()
    extra = {}
    if ip_embeds is not None:
        # Character identity: IP-Adapter conditioned on a precomputed embedding, so the
        # 1.3 GB image encoder never loads alongside the video model.
        from app.native_video.character import IP_REPO, IP_WEIGHTS
        pipe.load_ip_adapter(IP_REPO, subfolder="models", weight_name=IP_WEIGHTS, image_encoder_folder=None,
                             cache_dir=_hub_cache())
        pipe.set_ip_adapter_scale(ip_scale)
        extra["ip_adapter_image_embeds"] = [torch.load(ip_embeds, weights_only=True).to(torch.bfloat16)]
    load_s = time.time() - t0
    t1 = time.time()
    result = pipe(prompt=prompt, negative_prompt=negative or None, guidance_scale=1.0, num_inference_steps=4,
                  num_frames=frames, width=width, height=height,
                  generator=torch.Generator().manual_seed(seed), **extra)
    gen_s = time.time() - t1
    out_dir.mkdir(parents=True, exist_ok=True)
    for i, img in enumerate(result.frames[0]):
        img.save(out_dir / f"f{i:04d}.png")
    return {"engine": "t2v", "model_version": ver["weights_sha256"][:16], "load_s": round(load_s, 1),
            "generate_s": round(gen_s, 1), "frames": frames, "size": [width, height], "seed": seed,
            "identity_conditioning": {"ip_scale": ip_scale} if ip_embeds is not None else None}
