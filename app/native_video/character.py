"""Native Character Engine: original characters and their visual memory.

  create_reference()  draw an original character reference with DreamShaper 8 (txt2img)
  embed()             visual memory: CLIP ViT-H image embedding of a reference image,
                      cached by the image's sha256 (computed in its own process, ~1.5 GB)
  identity_score()    how much frames look like the reference (CLIP B/32 image cosine,
                      a different encoder from the one used to condition, so it is not
                      grading its own homework)

Generation uses the embedding through IP-Adapter (h94/IP-Adapter, Apache-2.0):
see t2v.generate(ip_embeds=...).
"""
from __future__ import annotations

import hashlib
import os
import time
from pathlib import Path

from app.native_video.resources import models_dir_root, require

IP_REPO = "h94/IP-Adapter"
IP_WEIGHTS = "ip-adapter_sd15.safetensors"


def _cache() -> str:
    return os.path.join(models_dir_root(), "hub")


def embeds_dir() -> Path:
    d = Path(models_dir_root()) / "character-embeds"
    d.mkdir(parents=True, exist_ok=True)
    return d


def sha256_file(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def embed_path_for(image: Path) -> Path:
    return embeds_dir() / f"{sha256_file(image)[:32]}.pt"


def create_reference(prompt: str, out: Path, *, seed: int = 0, width: int = 512, height: int = 768,
                     steps: int = 22) -> dict:
    import torch
    from diffusers import DPMSolverMultistepScheduler, StableDiffusionPipeline

    from app.native_video import registry
    base = registry.get("dreamshaper_8")
    require(ram_gb=3.5)
    t0 = time.time()
    pipe = StableDiffusionPipeline.from_pretrained(base.repo, torch_dtype=torch.bfloat16, variant="fp16",
                                                   cache_dir=_cache(), safety_checker=None,
                                                   feature_extractor=None, low_cpu_mem_usage=True)
    pipe.scheduler = DPMSolverMultistepScheduler.from_config(pipe.scheduler.config, algorithm_type="dpmsolver++",
                                                             use_karras_sigmas=True)
    load_s = time.time() - t0
    t1 = time.time()
    img = pipe(prompt=prompt, negative_prompt="text, watermark, deformed, extra limbs, cropped, blurry",
               num_inference_steps=steps, guidance_scale=6.5, width=width, height=height,
               generator=torch.Generator().manual_seed(seed)).images[0]
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out)
    return {"engine": "character_reference", "load_s": round(load_s, 1),
            "generate_s": round(time.time() - t1, 1), "size": [width, height], "seed": seed}


def embed(image: Path) -> Path:
    """Visual memory of a character: IP-Adapter image embedding, cached by image hash."""
    target = embed_path_for(image)
    if target.is_file():
        return target
    import torch
    from PIL import Image
    from transformers import CLIPImageProcessor, CLIPVisionModelWithProjection
    require(ram_gb=2.0)
    enc = CLIPVisionModelWithProjection.from_pretrained(IP_REPO, subfolder="models/image_encoder",
                                                        torch_dtype=torch.bfloat16, cache_dir=_cache(),
                                                        low_cpu_mem_usage=True).eval()
    proc = CLIPImageProcessor()
    pixels = proc(images=Image.open(image).convert("RGB"), return_tensors="pt").pixel_values.to(torch.bfloat16)
    with torch.no_grad():
        emb = enc(pixels).image_embeds            # (1, 1024)
    torch.save(emb.float().unsqueeze(0), target)  # (batch=1, images=1, 1024)
    return target


def identity_score(reference_bgr, frames_bgr, samples: int = 4) -> float:
    """Mean CLIP image-image cosine between the reference and sampled frames (higher = same look)."""
    import cv2
    import numpy as np
    import torch
    from transformers import CLIPModel, CLIPProcessor

    from app.native_video import registry
    card = registry.get("clip_vit_b32")
    model = CLIPModel.from_pretrained(card.repo, cache_dir=_cache()).eval()
    proc = CLIPProcessor.from_pretrained(card.repo, cache_dir=_cache())
    idx = np.linspace(0, len(frames_bgr) - 1, min(samples, len(frames_bgr))).astype(int)
    imgs = [cv2.cvtColor(reference_bgr, cv2.COLOR_BGR2RGB)] + \
           [cv2.cvtColor(frames_bgr[i], cv2.COLOR_BGR2RGB) for i in idx]
    with torch.no_grad():
        e = model.get_image_features(**proc(images=imgs, return_tensors="pt"))
    if not isinstance(e, torch.Tensor):              # newer transformers return an output object
        e = e.pooler_output if getattr(e, "pooler_output", None) is not None else e[0]
    e = e / e.norm(dim=-1, keepdim=True)
    return round(float((e[1:] @ e[0]).mean()), 4)
