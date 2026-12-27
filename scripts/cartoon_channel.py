"""Produce one episode of a cartoon channel, ready for the owner's approval.

    python scripts/cartoon_channel.py check  channels/dars_alasr 1
    python scripts/cartoon_channel.py render channels/dars_alasr 1 --out /tmp/ep1 [--quality preview]

Writes the MP4, the cover and package.json (title, description, tags, checks).
It never publishes.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import secrets
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

os.environ.setdefault("DATABASE_URL", "postgresql://unused@localhost/unused")   # the app checks it on import; this script never connects
os.environ.setdefault("SESSION_SECRET", secrets.token_hex(32))
from app.cinema import episodes, pipeline, sound  # noqa: E402


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=["check", "render"])
    ap.add_argument("channel", type=Path)
    ap.add_argument("number", type=int)
    ap.add_argument("--out", type=Path, default=Path("/tmp/episode"))
    ap.add_argument("--voices", type=Path, help="folder with recorded lines: 3-1.m4a is scene 3, line 1")
    ap.add_argument("--quality", choices=["preview", "final"], default="final")
    args = ap.parse_args()
    channel = episodes.load(args.channel / "channel.json")
    every = [episodes.load(p) for p in sorted((args.channel / "episodes").glob("*.json"))]
    ep = next((e for e in every if e.get("number") == args.number), None)
    if ep is None:
        print(f"episode {args.number} not found", file=sys.stderr)
        return 2
    try:
        episodes.check(ep, channel, [e for e in every if e is not ep])
    except episodes.EpisodeError as exc:
        print(json.dumps({"ok": False, "problems": exc.problems}, ensure_ascii=False, indent=1))
        return 1
    if args.action == "check":
        print(json.dumps({"ok": True}))
        return 0
    if args.voices:
        print(f"{episodes.recordings(ep, args.voices)} recorded lines", file=sys.stderr)
    if sound.tts_backend() != "piper":
        print(json.dumps({"ok": False, "problems": ["the clear Arabic voice is not installed (FLOW_VOICE_MODEL)"]}))
        return 1
    args.out.mkdir(parents=True, exist_ok=True)
    state = episodes.project(ep, channel)
    await pipeline.render(state, pipeline.RenderContext(workdir=args.out / "work", quality=args.quality))
    if state["status"] != "done":
        print(json.dumps({"ok": False, "problems": [e.get("msg", str(e)) if isinstance(e, dict) else str(e)
                                                     for e in state["events"][-4:]]}, ensure_ascii=False, indent=1))
        return 1
    video = args.out / f"{ep['number']:03d}-{ep['slug']}.mp4"
    shutil.copyfile(state["versions"][-1]["path"], video)
    episodes.cover(ep, channel, args.out / f"{ep['number']:03d}-{ep['slug']}-cover.jpg")
    pack = {**episodes.package(ep, channel, state), "video": video.name}
    (args.out / "package.json").write_text(json.dumps(pack, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({"ok": True, "video": str(video), "duration": pack["duration"], "checks": pack["checks"],
                      "seconds": state["metrics"].get("total_seconds"), "peak_mb": state["metrics"].get("peak_rss_mb"),
                      "voice": state["stages"]["voice"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
