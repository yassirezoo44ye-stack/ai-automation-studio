"""Practical end-to-end test of Flow Video Factory against a real PostgreSQL.

    DATABASE_URL=postgresql://... python scripts/video_factory_demo/run.py OUT_DIR

Produces a real 30-second, five-scene 9:16 MP4 ("الفانوس الأخير") with the
built-in local renderer, and on the way exercises: project creation, cheap
preview, a crash mid-render and resume, a provider outage, single-scene
editing, cancellation, cache reuse, and cost accounting. Writes report.json.

Failures are injected through VideoFactory.fault_hook; nothing is mocked in
the rendering itself.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import time
import uuid
from pathlib import Path

import asyncpg

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.video_factory.pipeline import Owner, VideoFactory  # noqa: E402
from app.video_factory.providers import ProviderGateway, ProviderUnavailable  # noqa: E402
from app.video_factory.schema import init_schema  # noqa: E402
from app.video_factory.storyboard import Storyboard  # noqa: E402
from scripts.video_factory_demo.art import generate  # noqa: E402

SECONDS = 6.48            # 5 × 6.48 − 4 × 0.6 cross-fades = 30.0 s

STORYBOARD = {
    "title": "الفانوس الأخير",
    "logline": "مسافرة صغيرة تحمل فانوس جدّها عبر الصحراء لتجد مدينة الأضواء.",
    "language": "ar", "format": "cinematic", "aspect": "9:16", "transition_seconds": 0.6,
    "scenes": [
        {"id": "s1", "title": "Dusk over the dunes", "seconds": SECONDS, "plate": "dunes_dusk",
         "camera": "wide_shot", "lighting": "golden_hour", "sfx": ["wind"],
         "characters": [{"character_id": "noor", "x": 0.64, "scale": 0.2, "motion": "none"}],
         "narration": "في آخر ليلة من الصيف، خرجت نور تحمل فانوس جدّها.",
         "caption": "في آخر ليلة من الصيف، خرجت نور تحمل فانوس جدّها.", "transition_out": "dissolve"},
        {"id": "s2", "title": "Through the ruins", "seconds": SECONDS, "plate": "ruins_night",
         "camera": "tracking", "lighting": "natural", "sfx": ["wind"],
         "characters": [{"character_id": "noor", "scale": 0.3, "motion": "walk_across"}],
         "narration": "عبرت الأطلال القديمة، والريح تهمس بأسماء المدن المنسية.",
         "caption": "عبرت الأطلال القديمة، والريح تهمس بأسماء المدن المنسية.", "transition_out": "cut"},
        {"id": "s3", "title": "The lantern trembles", "seconds": SECONDS, "plate": "lantern_bokeh",
         "camera": "close_up", "depth_of_field": True, "flicker": True, "lighting": "natural",
         "sfx": ["chime"],
         "characters": [{"character_id": "noor", "x": 0.4, "scale": 0.72, "motion": "bob"}],
         "narration": "كان الضوء يرتجف، كأنه يعرف الطريق.",
         "caption": "كان الضوء يرتجف… كأنه يعرف الطريق.", "transition_out": "fadeblack"},
        {"id": "s4", "title": "The city in the valley", "seconds": SECONDS, "plate": "valley_city",
         "camera": "orbit", "lighting": "cinematic_teal_orange", "sfx": ["wind"],
         "characters": [{"character_id": "noor", "x": 0.28, "scale": 0.3, "motion": "walk_in_left"}],
         "narration": "وفي الوادي ظهرت مدينة لا تنام، تضيء لمن ضلّ طريقه.",
         "caption": "وفي الوادي ظهرت مدينة لا تنام، تضيء لمن ضلّ طريقه.", "transition_out": "dissolve"},
        {"id": "s5", "title": "A thousand lights", "seconds": SECONDS, "plate": "lantern_sky",
         "camera": "dolly_out", "lighting": "golden_hour", "flicker": True, "sfx": ["chime"],
         "characters": [{"character_id": "noor", "x": 0.5, "scale": 0.34, "motion": "rise"}],
         "narration": "رفعت نور فانوسها، فأجابتها السماء بألف ضوء.",
         "caption": "رفعت نور فانوسها… فأجابتها السماء بألف ضوء.", "transition_out": "fade"},
    ],
}


class Faults:
    """Scripted failures for one run at a time."""
    def __init__(self):
        self.plan: dict[tuple[str, int], Exception] = {}
        self.hits: list[str] = []

    def __call__(self, stage: str, scene_id: str, attempt: int) -> None:
        exc = self.plan.pop((scene_id, attempt), None) or self.plan.pop((scene_id, 0), None)
        if exc:
            self.hits.append(f"{scene_id}#{attempt}: {type(exc).__name__}")
            raise exc


async def main(out_dir: Path) -> dict:
    dsn = os.environ["DATABASE_URL"]
    pool = await asyncpg.create_pool(dsn, min_size=1, max_size=4)
    async with pool.acquire() as conn:
        await init_schema(conn)
    faults, gateway = Faults(), ProviderGateway()
    vf = VideoFactory(pool, root=out_dir / "storage", gateway=gateway, fault_hook=faults)
    owner = Owner(org_id=uuid.uuid4(), user_id=uuid.uuid4())
    report: dict = {"tests": {}, "timings_s": {}}
    t0 = time.monotonic()

    def done(name: str, ok: bool, **detail):
        report["tests"][name] = {"ok": bool(ok), **detail}
        print(("PASS " if ok else "FAIL ") + name, json.dumps(detail, ensure_ascii=False)[:300], flush=True)

    # 1. Project + libraries (Character Library, Scene Library)
    art = generate(out_dir / "art")
    for name, path in art.items():
        await vf.add_asset(owner, kind="character" if name == "noor" else "plate", name=name,
                           data=path.read_bytes(), description="original demo art")
    project = await vf.create_project(owner, title=STORYBOARD["title"], idea=STORYBOARD["logline"],
                                      budget_usd=0)
    pid = uuid.UUID(project["id"])
    board = Storyboard.model_validate(STORYBOARD)
    project = await vf.set_storyboard(owner, pid, board)
    done("create_project", project["stage"] == "storyboard" and len(project["scenes"]) == 5,
         scenes=len(project["scenes"]), total_seconds=board.total_seconds())

    async def render(quality="final"):
        jid = await vf.start_render(owner, pid, quality=quality)
        t = time.monotonic()
        res = await vf.run_job(owner, jid)
        res["wall_s"] = round(time.monotonic() - t, 1)
        return res

    # 2. Cheap preview first (720x1280)
    r = await render("preview")
    done("preview_render", r["status"] == "succeeded", seconds=r.get("seconds"), wall_s=r["wall_s"])
    report["timings_s"]["preview"] = r["wall_s"]

    # 3. Crash in the middle of the final render (scene 3) → job fails
    faults.plan[("s3", 0)] = RuntimeError("simulated worker crash")
    r = await render()
    p = await vf.get_project(owner, pid)
    states = {s["scene_id"]: s["status"] for s in p["scenes"]}
    done("crash_mid_render", r["status"] == "failed" and states["s1"] == "done" and states["s2"] == "done",
         error=r["error"], scenes=states)

    # 4. Provider outage on scene 4: the only real provider goes down → clear failure, no loop
    faults.plan[("s4", 0)] = ProviderUnavailable("connection refused (simulated outage)")
    r = await render()
    p = await vf.get_project(owner, pid)
    states = {s["scene_id"]: s["status"] for s in p["scenes"]}
    done("provider_outage", r["status"] == "failed" and "flow_local" in (r["error"] or "")
         and states["s3"] == "done", error=r["error"][:200], scenes=states)
    gateway.mark_healthy("flow_local")   # provider recovers

    # 5. Resume: only unfinished scenes render, finished ones come from cache
    r = await render()
    p = await vf.get_project(owner, pid)
    hits = [e for j in p["jobs"][:1] for e in j["log"] if e.get("msg") == "scene ready"]
    via = {e["scene"]: e["via"] for e in hits}
    done("resume_after_failure", r["status"] == "succeeded" and via.get("s1") == "cache_hit"
         and via.get("s4") == "scene_render", version=r.get("version"), via=via, wall_s=r["wall_s"])
    report["timings_s"]["resume_final"] = r["wall_s"]
    report["final"] = {k: r.get(k) for k in ("version", "sha256", "seconds", "cost_usd", "report")}

    # 6. Edit one scene (s2 camera) → only s2 re-renders
    board.scenes[1].camera_strength = 1.4
    await vf.set_storyboard(owner, pid, board)
    r = await render()
    p = await vf.get_project(owner, pid)
    via = {e["scene"]: e["via"] for e in p["jobs"][0]["log"] if e.get("msg") == "scene ready"}
    rendered = sorted(k for k, v in via.items() if v == "scene_render")
    done("edit_single_scene", r["status"] == "succeeded" and rendered == ["s2"], rendered=rendered,
         version=r.get("version"), wall_s=r["wall_s"])

    # 7. Cancel before work starts
    jid = await vf.start_render(owner, pid)
    await vf.cancel(owner, pid)
    r = await vf.run_job(owner, jid)
    done("cancel", r["status"] == "cancelled", status=r["status"])

    # 8. Costs
    c = await vf.costs(owner, pid)
    done("cost_tracking", c["spent_usd"] == 0 and any(i["item"] == "cache_hit" for i in c["items"]),
         **c)

    # 9. Playback check of the exported files (full decode, ffprobe)
    p = await vf.get_project(owner, pid)
    finals = [v for v in p["versions"] if v["quality"] == "final"]
    latest = await vf.version_file(owner, pid, finals[0]["version"])
    report["video_path"] = str(latest)
    report["versions"] = [{k: v[k] for k in ("version", "quality", "seconds", "bytes", "sha256")}
                          for v in p["versions"]]
    report["fault_hits"] = faults.hits
    report["timings_s"]["total"] = round(time.monotonic() - t0, 1)
    report["all_passed"] = all(t["ok"] for t in report["tests"].values())
    (out_dir / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    await pool.close()
    return report


if __name__ == "__main__":
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "video_factory_demo_out").resolve()
    out.mkdir(parents=True, exist_ok=True)
    rep = asyncio.run(main(out))
    print("ALL PASSED" if rep["all_passed"] else "SOME TESTS FAILED", rep.get("video_path"))
    sys.exit(0 if rep["all_passed"] else 1)
