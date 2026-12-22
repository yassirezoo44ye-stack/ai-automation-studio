# Flow Native Video (Video Studio)

Flow produces video with its own engines; commercial video APIs are optional
extras that stay off until configured and never run without an approved spend.

Code: `app/cinema/` · API: `/api/cinema/*` · UI: `/video` (Video Studio) ·
Demo: `python scripts/flow_video_demo.py --out /tmp/flow-demo --quality final`.

## Pipeline
Idea → Script → Storyboard → Characters → Keyframes → Motion → Voice → Editing →
Quality review → Export. State is checkpointed after every stage and scene:
resume after a stop or restart, cancel between scenes, bounded retries
(default 2), cache by content fingerprint, regenerate one scene only, versions.

## What runs today (CPU, no GPU needed)
| Engine | Implementation |
|---|---|
| Story / director | LLM through Flow's AI gateway when available, deterministic five-act writer otherwise; shots, camera, lighting, transitions, timing |
| Character | Character bible (appearance, outfit, palette, fixed seed, signature injected into every prompt), reference sheets, colour-signature consistency check, same cast across series episodes |
| Generation | Flow's procedural painter (stylised scenes, controllable elements, characters as separate layers). Not a diffusion model. |
| Motion | MiDaS small depth (ONNX, MIT) → 2.5D parallax camera (pan, tilt, zoom, dolly, tracking, orbit, close-up, wide); character bob/walk; particle physics; OpenCV optical-flow frame interpolation (12 → 24 fps); Lucas-Kanade tracking |
| Sound | eSpeak NG (or Piper if a voice is configured), noise reduction, loudness normalisation, ambience, lip sync driven by the voice envelope for Flow characters |
| Upscale | Real-ESRGAN general x4v3 (BSD-3) converted to ONNX by Flow without PyTorch; keyframes smaller than the shot, and every frame in the "enhanced" render |
| Composer | FFmpeg crossfades, Arabic captions (libass), grading per light, 16:9 / 9:16 / 1:1, H.264 MP4 |
| Quality | Per scene: duration, resolution, black frames, frozen motion, flicker, sharpness, loudness, character drift. Export: duration, codecs, clean decode |

## Ready but not run here (needs a GPU worker with the weights)
Diffusers runners for SD 1.5 and FLUX.1 schnell (keyframes) and Wan2.1 T2V 1.3B
(text-to-video). The Model Lab marks each model runnable only when the host
meets its requirements and the weights are in `FLOW_MODEL_DIR`.

## Not built yet
Pose estimation, learned interpolation (RIFE),
photoreal lip sync, quantisation, LoRA fine-tuning, dataset management, GPU
scheduling, commercial provider network adapters.

## Licences (checked against upstream; re-check per version)
Wan2.1 Apache-2.0 · LTX-Video LTXV Open Weights (conditional, not adopted) ·
HunyuanVideo Tencent community licence (excludes EU/UK/South Korea, not adopted) ·
Real-ESRGAN BSD-3 (adopted, general x4v3) · SD 1.5 CreativeML OpenRAIL-M · FLUX.1 schnell Apache-2.0 (dev is non-commercial,
excluded) · MiDaS MIT · Depth Anything V2 Small Apache-2.0 (Base/Large are
non-commercial) · RIFE MIT · Real-ESRGAN BSD-3 · eSpeak NG GPL-3.0 (separate
program) · Piper MIT (voices vary) · ComfyUI GPL-3.0 and Blender GPL (not adopted).

## Measured (4 vCPU Xeon, no GPU, Dec 22 2026)
30.0 s, 1280×720, 24 fps, five scenes: 150 s to produce (5× real time), peak
memory 786 MB, cost $0. Preview (640×360, 12 fps): 16 s, 311 MB.
Enhanced (animated at 320×180, Real-ESRGAN ×4 on all 720 frames): 313 s,
peak 811 MB, $0; about 0.4 s per frame for the model.
Render's starter plan (512 MB) is too small for final renders; use a worker
with at least 2 GB, or previews only.
