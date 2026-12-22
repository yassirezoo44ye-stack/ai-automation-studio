# Flow Native Video Intelligence

Flow produces video with open models it runs itself. Commercial video APIs
(Sora, Kling, Hailuo, Runway, Veo) stay optional entries in the Provider
Gateway; none is needed to make a film.

## Where it runs

| Piece | Runs in | Why |
|---|---|---|
| Video Factory API, queue, ledger | web image (`Dockerfile`) | light; never imports torch |
| `flow_native` renders | `python -m app.native_video.worker` subprocess | models need 4–6 GB RAM; isolated per scene, time-limited |
| Queue worker | `python -m app.video_factory.worker_loop` (`Dockerfile.native-worker`) | set `VIDEO_FACTORY_EXECUTION=worker` on the API so renders leave the web process |

Enable on a worker host:

```bash
pip install -r requirements.txt -r requirements-native.txt
export FLOW_MODELS_DIR=/models FLOW_NATIVE_VIDEO=1
python -m app.native_video.worker build-t2v     # one-time: download + merge + version (needs ~6.3 GB RAM)
python -m app.native_video.worker profile       # host facts + installed model version
HF_HUB_OFFLINE=1 python -m app.video_factory.worker_loop   # renders need no network afterwards
```

## Implemented and verified (CPU host: 2 cores, 7 GB RAM, AMX-BF16, no GPU)

| Capability | How | Evidence |
|---|---|---|
| Text → video | AnimateDiff-Lightning 4-step on DreamShaper 8, bf16; merged checkpoint versioned by source commits + sha256 | acceptance run below |
| Image → video | Depth-Anything-V2-Small depth + depth-weighted camera warp (dolly, orbit/pan parallax, tilt) | `i2v_depth` scene mode; 19 s, 1.6 GB for 6.5 s at 1080×1920 |
| Super-resolution | Real-ESRGAN ×2 (RRDBNet written in `rrdbnet.py`, no basicsr/torchvision), tiled, bf16 | ~3.7 s per 288×512 frame |
| Frame interpolation / optical flow | OpenCV DIS flow, bidirectional warp with forward-backward confidence | ×6, 16 → 91 frames in ~3 s |
| Artifact repair | measures decoder seams on every edge across all frames, crops identically | `repair` stage in every report |
| Motion tracking | Lucas-Kanade feature tracking: survival rate, drift | `native_motion.tracking` |
| Visual intelligence | sharpness, exposure/clipping, warmth, colourfulness, composition (thirds), depth layers, motion magnitude/direction, flicker, flow-warp error, CLIP prompt alignment | stored per scene in `video_scenes.qa` |
| Camera / lighting / sound / editing | Video Factory engines (FFmpeg, espeak-ng) applied on top | unchanged |
| Re-do failed parts only | scene cache + retries with the next seed; prompt alignment below `VIDEO_MIN_PROMPT_ALIGNMENT` (0.22) fails the scene | pipeline tests |

## Model Lab

`app/native_video/registry.py` lists each model with licence, commercial terms,
size, RAM and GPU needs, read from the model cards. Highlights:

- **Wan 2.1 T2V 1.3B** — Apache-2.0, the cleanest licence for a GPU worker. Its umT5-XXL text encoder (~11 GB) does not fit a 7 GB CPU host.
- **LTX-Video** — free below USD 10M annual revenue; larger companies need a paid licence.
- **HunyuanVideo** — not licensed in the EU, UK or South Korea; separate licence above 100M monthly users.
- **FLUX.1-schnell** — Apache-2.0, gated repo, 12B (GPU).
- **AnimateDiff-Lightning, DreamShaper 8** — CreativeML OpenRAIL-M: commercial use allowed; the use restrictions must be passed on to users.
- **RIFE** — MIT, but weights are not on an official Hugging Face repo and GitHub is unreachable from the build host; Flow uses its own flow interpolator.

## Not done yet (honest list)

| Item | Why not | Next step |
|---|---|---|
| Wan / LTX / Hunyuan generation | need a GPU worker (text encoders > host RAM) | run `Dockerfile.native-worker` on a GPU host; add a Wan adapter to `t2v.py` |
| Character identity across scenes in generated shots | prompt + seed only; no identity conditioning | IP-Adapter (Apache-2.0) on the SD1.5 base; needs ~2.5 GB image encoder |
| Lip sync, facial expressions | needs face/landmark models and a talking-head model | evaluate licences (many are non-commercial) |
| Pose estimation | permissive pose models need downloads from hosts blocked here | MediaPipe (Apache-2.0) on a worker with access |
| Style transfer of existing video | not built | video-to-video with the same AnimateDiff pipeline |
| Model benchmarking dashboard, LoRA fine-tuning, dataset management, quantization | registry and per-run metrics exist; no training | LoRA needs a GPU and an approved dataset |
| Natural Arabic voice | espeak-ng is clear but robotic | Piper (MIT) voices or an open Arabic TTS model, licence-checked |
| Own video model | out of scope until the above runs in production | feasibility study after phase 3 |

No model is trained from scratch without a feasibility study and explicit approval.
