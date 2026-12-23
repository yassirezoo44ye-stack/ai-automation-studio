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
| Text → video | AnimateDiff-Lightning 4-step on DreamShaper 8, bf16; merged checkpoint versioned by source commits + sha256 | acceptance run above |
| Image → video | Depth-Anything-V2-Small depth + depth-weighted camera warp (dolly, orbit/pan parallax, tilt) | `i2v_depth` scene mode; 19 s, 1.6 GB for 6.5 s at 1080×1920 |
| Super-resolution | Real-ESRGAN ×2 (RRDBNet written in `rrdbnet.py`, no basicsr/torchvision), tiled, bf16 | ~3.7 s per 288×512 frame |
| Frame interpolation / optical flow | OpenCV DIS flow, bidirectional warp with forward-backward confidence | ×6, 16 → 91 frames in ~3 s |
| Artifact repair | measures decoder seams on every edge across all frames, crops identically | `repair` stage in every report |
| Motion tracking | Lucas-Kanade feature tracking: survival rate, drift | `native_motion.tracking` |
| Visual intelligence | sharpness, exposure/clipping, warmth, colourfulness, composition (thirds), depth layers, motion magnitude/direction, flicker, flow-warp error, CLIP prompt alignment | stored per scene in `video_scenes.qa` |
| Camera / lighting / sound / editing | Video Factory engines (FFmpeg, espeak-ng) applied on top | unchanged |
| Character creation | DreamShaper 8 txt2img reference (512×768, 22 steps); `POST /api/video-factory/characters`, "Create with AI" in the library | 119 s, 3.9 GB |
| Character visual memory + identity | IP-Adapter (Apache-2.0): reference embedded once with ViT-H, cached by sha256, conditions every generated scene that lists the character | A/B below |
| Arabic voice | Piper `ar_JO-clartts-medium` (ClArTTS, CC BY 4.0, credit written into each MP4's metadata); espeak-ng fallback | 0.3–0.5 s per line |
| Re-do failed parts only | scene cache + retries with the next seed; prompt alignment below `VIDEO_MIN_PROMPT_ALIGNMENT` (0.22) fails the scene | pipeline tests |

## Acceptance run (22 Dec 2026, real, not mocked)

`scripts/video_factory_demo/run_native.py` against PostgreSQL 16, `HF_HUB_OFFLINE=1`
(no network during rendering), every scene `mode: t2v` on `flow_native`:
"الفانوس الأخير": 30.0 s, 5 scenes, 1080×1920, H.264 + AAC, cost $0.00.

| Per scene (CPU, 2 cores) | Measured |
|---|---|
| Generate 16 frames, 288×512, 4 steps | 117–136 s |
| Real-ESRGAN ×2 (16 frames) | 54–68 s |
| Flow interpolation ×6 (16 → 91 frames) | 3.1–3.7 s |
| Edge repair, encode, evaluate | ~8 s |
| Peak RAM, worker process | 4.63–4.73 GB |
| Peak RAM, orchestrator (web-side) | 0.06 GB |
| Whole film, first run | 1216 s (20.3 min) |

| Quality (second run) | s3 | s4 | s5 | Reading |
|---|---|---|---|---|
| Prompt alignment (CLIP) | 0.340 | 0.351 | 0.350 | ≥0.30 is on-topic |
| Mean motion (px/frame, native) | 3.6 | 5.5 | 9.0 | real motion, not a still |
| Flow-warp error | 2.9 | 3.0 | 2.2 | low = temporally steady |
| Tracking survival | 1.00 | 0.95 | 0.97 | features persist across frames |
| Soundtrack | −16.8 LUFS integrated | | | target −16 |

What the runs exposed and fixed:
- A prompt asking for "film still / 35mm" made the model paint a frame border:
  edge repair now detects painted bands, and prompts avoid those words.
- Cropping could leave odd frame sizes and broke Real-ESRGAN: sizes are kept even.
- That engine error was retried with new seeds three times (~6 min wasted):
  engine crashes, worker deaths and timeouts are now **not retried**; only quality
  failures get the next seed.
- Resume after the fix reused scenes 1–2 from cache and rendered only 3–5 (606 s).

Visible limits in the output: the hero's look still drifts between shots (prompt
anchor only), one shot shows two moons, "many lanterns" came out as a few.

## Character identity A/B (23 Dec 2026)

Same prompt and seed per scene, hero described only as "a hooded traveller".
Identity = CLIP ViT-B/32 image similarity between the reference and the frames
(a different encoder from the ViT-H used for conditioning).

| Scene | Identity, no conditioning | IP-Adapter 0.55 | IP-Adapter 0.40 | Prompt alignment (none / 0.55 / 0.40) |
|---|---|---|---|---|
| s1 dune | 0.587 | 0.765 | – | 0.352 / 0.337 / – |
| s2 ruins | 0.667 | 0.813 | 0.769 | 0.331 / 0.341 / 0.376 |
| s5 lanterns | 0.529 | 0.754 | 0.745 | 0.352 / 0.345 / 0.318 |

Without conditioning the hero often disappeared (the model drew a lantern or a
building). With it, the same character appears in every shot. At 0.55 the
reference's teal leaked into the lantern and backgrounds lost detail; **0.40 is
the default** (`VIDEO_IDENTITY_STRENGTH`). Extra cost: ~0.1 GB RAM, no extra time.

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
| Several characters in one generated shot | IP-Adapter takes one identity per scene here | multi-reference IP-Adapter with masks |
| Lip sync, facial expressions | needs face/landmark models and a talking-head model | evaluate licences (many are non-commercial) |
| Pose estimation | permissive pose models need downloads from hosts blocked here | MediaPipe (Apache-2.0) on a worker with access |
| Style transfer of existing video | not built | video-to-video with the same AnimateDiff pipeline |
| Model benchmarking dashboard, LoRA fine-tuning, dataset management, quantization | registry and per-run metrics exist; no training | LoRA needs a GPU and an approved dataset |
| Gulf-dialect voice | the verified Arabic voice reads classical Arabic | a dialect dataset with a clear licence, then a Piper fine-tune |
| Own video model | out of scope until the above runs in production | feasibility study after phase 3 |

No model is trained from scratch without a feasibility study and explicit approval.
