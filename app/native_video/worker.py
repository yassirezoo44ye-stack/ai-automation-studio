"""Flow native video worker (separate process; the web server never imports torch).

    python -m app.native_video.worker profile
    python -m app.native_video.worker build-t2v
    python -m app.native_video.worker scene job.json      # prints one JSON line

A scene job:
  {"mode": "t2v" | "i2v", "prompt": "...", "negative": "", "seed": 7,
   "gen_size": [288, 512], "frames": 16, "image": "plate.png" (i2v),
   "upscale": true, "interpolate": 6, "seconds": 6.48, "size": [1080, 1920],
   "camera": "dolly_in", "camera_strength": 1.0, "lighting": "natural", "flicker": false,
   "out": "scene.mp4", "work": "workdir", "measure": true}
"""
from __future__ import annotations

import gc
import json
import resource
import subprocess
import sys
import time
from pathlib import Path


def _rss_gb() -> float:
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e6, 2)


def run_scene(job: dict) -> dict:
    import cv2

    from app.native_video import intelligence, vision
    from app.video_factory.engines import camera_filter, lighting_chain

    work = Path(job["work"])
    raw, done = work / "raw", work / "frames"
    stages: dict[str, dict] = {}

    def stage(name: str, t0: float, **extra):
        stages[name] = {"seconds": round(time.time() - t0, 2), "peak_rss_gb": _rss_gb(), **extra}

    t0 = time.time()
    depth = None
    if job["mode"] == "t2v":
        from app.native_video import t2v
        gw, gh = job.get("gen_size", [288, 512])
        ip = None
        if job.get("character_ref") and not job.get("identity_only_for_scoring"):
            t_e = time.time()
            ip = _embed_in_child(Path(job["character_ref"]))
            stage("character_memory", t_e, embeds=ip.name)
            t0 = time.time()
        facts = t2v.generate(job["prompt"], raw, negative=job.get("negative", ""), width=gw, height=gh,
                             frames=job.get("frames", 16), seed=job.get("seed", 0), ip_embeds=ip,
                             ip_scale=float(job.get("ip_scale", 0.40)))
        gc.collect()
        stage("generate", t0, **facts)
        frames = vision.read_frames(raw)
    elif job["mode"] == "i2v":
        image = cv2.imread(job["image"], cv2.IMREAD_COLOR)
        if image is None:
            raise RuntimeError("i2v image could not be read")
        eng = vision.DepthEngine()
        depth = eng(image)
        del eng
        stage("depth", t0)
        t0 = time.time()
        frames = vision.depth_parallax(image, depth, frames=job.get("frames", 48),
                                       move=job.get("camera", "dolly_in"),
                                       strength=job.get("parallax_strength", 1.0))
        stage("parallax", t0, frames=len(frames))
    else:
        raise ValueError("mode must be t2v or i2v")

    t0 = time.time()
    frames, trimmed = vision.repair_edges(frames)
    stage("repair", t0, trimmed_px=trimmed)

    if job.get("upscale"):
        t0 = time.time()
        up = vision.Upscaler()
        frames = [up(f) for f in frames]
        del up
        gc.collect()
        stage("upscale", t0, size=[frames[0].shape[1], frames[0].shape[0]])

    native_motion = intelligence.clip_facts(frames, depth=depth) if job.get("measure", True) else None
    factor = int(job.get("interpolate", 1))
    if factor > 1:
        t0 = time.time()
        frames = vision.interpolate(frames, factor)
        stage("interpolate", t0, frames=len(frames))
    vision.write_frames(frames, done)

    # Encode: frames spread over the scene length, then Flow's camera + lighting at 30 fps.
    t0 = time.time()
    w, h = job["size"]
    sec = float(job["seconds"])
    rate = len(frames) / sec
    vf = (f"scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,crop={w}:{h},"
          f"{camera_filter(job.get('camera', 'static'), job.get('camera_strength', 0.6), w, h, sec)},"
          f"{lighting_chain(job.get('lighting', 'natural'), job.get('flicker', False))},fps=30,format=yuv420p")
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-framerate", f"{rate:.5f}",
                    "-i", str(done / "f%04d.png"), "-vf", vf, "-t", f"{sec:.3f}", "-c:v", "libx264",
                    "-preset", "veryfast", "-crf", "19", "-an", job["out"]], check=True, timeout=900)
    stage("encode", t0)

    report = {"ok": True, "mode": job["mode"], "stages": stages, "peak_rss_gb": _rss_gb(),
              "native_motion": native_motion}
    if job.get("measure", True) and job.get("prompt"):
        t0 = time.time()
        report["prompt_alignment"] = intelligence.PromptAlignment()(frames, job["prompt"])
        if job.get("character_ref"):
            from app.native_video.character import identity_score
            report["identity_score"] = identity_score(cv2.imread(job["character_ref"]), frames)
        stage("evaluate", t0)
    return report


def _embed_in_child(image: Path) -> Path:
    """Character memory in its own process (keeps the ViT-H encoder out of this one)."""
    from app.native_video.character import embed_path_for
    target = embed_path_for(image)
    if not target.is_file():
        subprocess.run([sys.executable, "-m", "app.native_video.worker", "embed", str(image)],
                       check=True, timeout=600, capture_output=True)
    return target


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    cmd = argv[0]
    if cmd == "profile":
        from app.native_video import registry, t2v
        from app.native_video.resources import host_profile
        print(json.dumps({"host": host_profile(), "t2v_installed": t2v.installed_version(),
                          "models": [m.to_dict() for m in registry.MODELS]}, indent=2))
        return 0
    if cmd == "embed":
        from app.native_video.character import embed
        print(json.dumps({"ok": True, "embeds": str(embed(Path(argv[1]))), "peak_rss_gb": _rss_gb()}))
        return 0
    if cmd == "character-ref":
        from app.native_video.character import create_reference
        job = json.loads(Path(argv[1]).read_text())
        facts = create_reference(job["prompt"], Path(job["out"]), seed=job.get("seed", 0))
        print(json.dumps({"ok": True, **facts, "peak_rss_gb": _rss_gb()}))
        return 0
    if cmd == "build-t2v":
        from app.native_video import t2v
        print(json.dumps({"ok": True, **t2v.build(), "peak_rss_gb": _rss_gb()}))
        return 0
    if cmd == "scene":
        job = json.loads(Path(argv[1]).read_text())
        try:
            print(json.dumps(run_scene(job)))
            return 0
        except Exception as exc:  # the parent turns this into a scene failure
            from app.native_video.resources import InsufficientResources
            kind = "resources" if isinstance(exc, InsufficientResources) else "crash"
            print(json.dumps({"ok": False, "kind": kind, "error": f"{type(exc).__name__}: {exc}"[:800],
                              "peak_rss_gb": _rss_gb()}))
            return 1
    print(f"unknown command {cmd}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
