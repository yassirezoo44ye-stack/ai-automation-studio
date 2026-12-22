"""Run Flow's native video pipeline end to end on this machine.

    python scripts/flow_video_demo.py --out /tmp/flow-demo [--quality final]

Uses only local, free engines. Writes the MP4, keyframes, character sheets
and report.json (timings, memory, quality metrics, cost) into --out.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.cinema import pipeline  # noqa: E402
from app.cinema.model_lab import registry  # noqa: E402
from app.cinema.story import build_character  # noqa: E402

IDEA = "فانوس البحّار: طفلة وروبوت صغير يرجّعون النور لفنار مهجور قبل ما يوصل القارب"

# An original five-scene script written for this test (no existing characters or story).
SCRIPT = [
    ("الفنار المطفي", "على شاطئ هادئ عند الفجر، فنار قديم مطفي من سنين.", [("سلمى", "يقولون الفنار انطفى من زمان")]),
    ("إشارة من البحر", "فجأة، ضوء صغير يومض من قارب بعيد في البحر.", [("نور", "قارب يطلب المساعدة")]),
    ("صعود الدرج", "يركضون فوق درج الفنار الطويل والريح قوية.", [("سلمى", "يلا يا نور، لا توقف")]),
    ("الشرارة", "عند القمة، يشحن نور المصباح بآخر طاقته.", [("نور", "كل طاقتي لك يا فنار")]),
    ("النور يرجع", "يرجع النور للفنار، والقارب يوصل بأمان.", [("سلمى", "رجع النور، وصلوا بالسلامة")]),
]


def build_state(duration: float) -> dict:
    state = pipeline.new_project(IDEA, mode="cinematic", aspect="16:9", language="ar", duration=duration,
                                 scenes=len(SCRIPT), title="فانوس البحّار")
    return state


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=Path("/tmp/flow-demo"))
    ap.add_argument("--quality", choices=["preview", "final", "enhanced"], default="final")
    ap.add_argument("--duration", type=float, default=30.0)
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    state = build_state(args.duration)
    await pipeline.plan(state)
    # Replace the template script with the original test script, keeping the director's shots.
    hero = build_character({"name": "سلمى", "role": "lead", "appearance": "warm brown eyes, curly black hair",
                            "outfit": "sand jacket with an orange scarf", "voice": "ar+f3"}, 0)
    robot = build_character({"name": "نور", "role": "guide", "appearance": "small round robot with one blue eye",
                             "outfit": "white shell with a navy stripe", "voice": "ar+m3"}, 1)
    state["characters"] = [hero, robot]
    ids = {"سلمى": hero["id"], "نور": robot["id"]}
    for scene, (title, narration, lines) in zip(state["scenes"], SCRIPT):
        scene.update({"title": title, "description": f"seaside lighthouse, {title}", "narration": narration,
                      "dialogue": [{"character": c, "line": l} for c, l in lines],
                      "characters": list(dict.fromkeys(ids[c] for c, _ in lines))})
        scene["prompt"] = f"seaside lighthouse at sea, {title}, {scene['framing']} shot, camera {scene['camera']}"
        lit = scene["beat"] in ("climax", "resolution")
        scene["elements"] = [{"kind": "lighthouse", "x": 0.8, "on": lit}]
        if scene["beat"] in ("inciting", "resolution"):   # the boat in the story
            scene["elements"].append({"kind": "boat", "x": 0.25 if scene["beat"] == "inciting" else 0.55, "on": True})
    ctx = pipeline.RenderContext(workdir=args.out / "work", quality=args.quality)

    async def save(s):
        (args.out / "state.json").write_text(json.dumps(s, ensure_ascii=False, indent=1, default=str), encoding="utf-8")

    ctx.checkpoint = save
    await pipeline.render(state, ctx)
    report = {"status": state["status"], "metrics": state["metrics"], "cost": state["cost"],
              "versions": state["versions"], "events": state["events"],
              "scenes": [{k: s.get(k) for k in ("id", "title", "duration", "camera", "lighting", "status",
                                                "attempts", "generator", "fps", "frames", "metrics", "qa", "audio",
                                                "notes")} for s in state["scenes"]],
              "model_lab": registry()}
    (args.out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(json.dumps({"status": state["status"], "video": state["versions"][-1]["path"] if state["versions"] else None,
                      "seconds": state["metrics"].get("total_seconds"), "peak_rss_mb": state["metrics"].get("peak_rss_mb")},
                     ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(main())
