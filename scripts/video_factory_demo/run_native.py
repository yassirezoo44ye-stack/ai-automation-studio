"""Acceptance run for Flow native video: a fully generated 30 s, 5-scene film.

    FLOW_NATIVE_VIDEO=1 FLOW_MODELS_DIR=... HF_HUB_OFFLINE=1 DATABASE_URL=... \
        python scripts/video_factory_demo/run_native.py OUT_DIR

Every scene is text-to-video from an open model (flow_native); no commercial API.
HF_HUB_OFFLINE=1 proves the render needs no network once models are installed.
Writes report.json with timings, peak memory and quality metrics per scene.
"""
from __future__ import annotations

import asyncio
import json
import os
import resource
import sys
import time
import uuid
from pathlib import Path

import asyncpg

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.video_factory.pipeline import Owner, VideoFactory  # noqa: E402
from app.video_factory.providers import ProviderGateway  # noqa: E402
from app.video_factory.schema import init_schema  # noqa: E402
from app.video_factory.storyboard import Storyboard  # noqa: E402
from scripts.video_factory_demo.run import STORYBOARD as DRAWN  # noqa: E402

STYLE = ("cinematic, desert at night, warm lantern light, volumetric haze, "
         "muted teal and amber palette, highly detailed")
NEG = "text, watermark, logo, border, frame, letterbox, deformed, extra limbs, blurry, cartoon"
HERO = "a traveller in a dark brown hooded cloak"      # identity anchor repeated in every shot
PROMPTS = {
    "s1": (f"{HERO} holding a glowing lantern on a desert dune at dusk, wind blowing sand, wide shot", "dolly_in"),
    "s2": (f"{HERO} with a lantern walking through ancient stone ruins under a full moon", "tracking"),
    "s3": ("close-up of an old brass lantern with a flickering flame held in a gloved hand, warm bokeh lights",
           "close_up"),
    "s4": (f"a glowing city of lights in a desert valley at night seen from a hill, {HERO} watching from afar",
           "orbit"),
    "s5": (f"a night sky filled with many small glowing paper lanterns floating upward over desert dunes, "
           f"{HERO} raising a lantern, wide shot", "dolly_out"),
}


def native_board() -> Storyboard:
    scenes = []
    for s in DRAWN["scenes"]:
        prompt, camera = PROMPTS[s["id"]]
        scenes.append({"id": s["id"], "title": s["title"], "seconds": s["seconds"], "mode": "t2v",
                       "prompt": f"{prompt}, {STYLE}", "negative_prompt": NEG, "seed": 11,
                       "camera": camera, "camera_strength": 0.5, "flicker": s["id"] in ("s3", "s5"),
                       "narration": s["narration"], "caption": s["caption"], "sfx": s["sfx"],
                       "transition_out": s["transition_out"]})
    return Storyboard.model_validate({**{k: v for k, v in DRAWN.items() if k != "scenes"},
                                      "title": "الفانوس الأخير (توليد أصلي)", "scenes": scenes})


async def main(out: Path, resume: bool = False) -> dict:
    pool = await asyncpg.create_pool(os.environ["DATABASE_URL"], min_size=1, max_size=4)
    async with pool.acquire() as conn:
        await init_schema(conn)
    gateway = ProviderGateway()
    native = gateway.get("flow_native")
    if native.status != "ready":
        raise SystemExit(f"flow_native not ready: {native.status_detail}")
    vf = VideoFactory(pool, root=out / "storage", gateway=gateway)
    board = native_board()
    if resume:   # continue the newest project of this demo after a failure
        async with pool.acquire() as conn:
            row = await conn.fetchrow("SELECT id, organization_id, user_id FROM video_projects "
                                      "WHERE title=$1 ORDER BY created_at DESC LIMIT 1", board.title)
        owner, pid = Owner(row["organization_id"], row["user_id"]), row["id"]
    else:
        owner = Owner(uuid.uuid4(), uuid.uuid4())
        p = await vf.create_project(owner, title=board.title, budget_usd=0)
        pid = uuid.UUID(p["id"])
        await vf.set_storyboard(owner, pid, board)
    jid = await vf.start_render(owner, pid, quality="final")
    t0 = time.time()
    result = await vf.run_job(owner, jid)
    wall = round(time.time() - t0, 1)
    proj = await vf.get_project(owner, pid)
    async with pool.acquire() as conn:
        rows = await conn.fetch("SELECT scene_id, provider_id, qa FROM video_scenes WHERE project_id=$1 "
                                "ORDER BY position", pid)
    scenes = []
    for r in rows:
        qa = json.loads(r["qa"]) if r["qa"] else {}
        nat = qa.get("native") or {}
        scenes.append({"scene": r["scene_id"], "provider": r["provider_id"],
                       "stages_s": {k: v["seconds"] for k, v in (nat.get("stages") or {}).items()},
                       "peak_rss_gb": nat.get("peak_rss_gb"), "prompt_alignment": nat.get("prompt_alignment"),
                       "motion": {k: (nat.get("native_motion") or {}).get(k)
                                  for k in ("mean_motion_px", "flicker", "warp_error", "tracking")},
                       "first_frame": (nat.get("native_motion") or {}).get("first_frame"),
                       "clip_qa": {k: qa.get(k) for k in ("ok", "duration", "black_seconds")}})
    log = proj["jobs"][0]["log"]
    via = {e["scene"]: e["via"] for e in log if e.get("msg") == "scene ready"}
    report = {"status": result["status"], "error": result.get("error"), "wall_s": wall, "resumed": resume,
              "scene_source": via,
              "offline": os.getenv("HF_HUB_OFFLINE") == "1",
              "providers_used": sorted({s["provider"] for s in scenes}),
              "orchestrator_peak_rss_gb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e6, 2),
              "scenes": scenes, "final": {k: result.get(k) for k in ("version", "sha256", "seconds", "cost_usd", "report")}}
    if result["status"] == "succeeded":
        report["video_path"] = str(await vf.version_file(owner, pid, result["version"]))
    report["costs"] = await vf.costs(owner, pid)
    report["stage_log"] = proj["jobs"][0]["log"]
    (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    await pool.close()
    return report


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    out = Path(args[0] if args else "native_demo_out").resolve()
    out.mkdir(parents=True, exist_ok=True)
    rep = asyncio.run(main(out, resume="--resume" in sys.argv))
    print(json.dumps({k: rep[k] for k in ("status", "error", "wall_s", "providers_used", "offline", "scene_source")},
                     ensure_ascii=False))
    print(rep.get("video_path"))
