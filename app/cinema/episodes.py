"""Cartoon channel: an episode file in, a checked video package out.

An episode is one JSON file (script, acting, YouTube text). ``check`` refuses
what would hurt the channel before any time is spent on rendering: repeated
openings, copied scripts, wrong length, missing text. Nothing here publishes;
the package is handed to a publisher after the owner's approval.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from app.cinema import cartoon, pipeline
from app.cinema.story import build_character

SIZE = (1080, 1920)
MAX_SECONDS = 175.0            # a YouTube Short may last three minutes
SPOKEN_PER_SECOND = 8.4      # unhurried; faster speech is harder to understand
SIMILAR = 0.45
AUDIO = {".wav", ".m4a", ".mp3", ".aac", ".ogg", ".opus", ".flac"}
CAMERAS = {"static", "pan", "dolly", "zoom", "wide", "close_up", "tracking"}
_WORD = re.compile(r"[\u0621-\u064a]+")
_MARKS = re.compile("[\u064b-\u0652]")


class EpisodeError(ValueError):
    """The episode must be rewritten; ``problems`` says exactly why."""

    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


def load(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def recordings(ep: dict[str, Any], folder: Path) -> int:
    """Use the owner's own voice where a file is named after its line: ``3-1.m4a`` is scene 3, line 1."""
    found = 0
    for i, scene in enumerate(ep["scenes"], 1):
        for k, line in enumerate(scene["dialogue"], 1):
            match = next((p for p in sorted(folder.glob(f"{i}-{k}.*")) if p.suffix.lower() in AUDIO), None)
            if match:
                line["recording"] = str(match.resolve())
                found += 1
    return found


def spoken_text(ep: dict[str, Any]) -> str:
    return _MARKS.sub("", " ".join(ln["line"] for s in ep["scenes"] for ln in s["dialogue"]))


def _pairs(text: str) -> set[tuple[str, str]]:
    words = _WORD.findall(_MARKS.sub("", text))
    return set(zip(words, words[1:]))


def similarity(a: str, b: str) -> float:
    """Shared word pairs, 0 to 1. Two different stories score close to 0."""
    x, y = _pairs(a), _pairs(b)
    return len(x & y) / max(1, min(len(x), len(y)))


def check(ep: dict[str, Any], channel: dict[str, Any], earlier: list[dict[str, Any]]) -> None:
    bad: list[str] = []
    for key in ("number", "slug", "title", "issue", "description", "tags", "scenes", "cover"):
        if not ep.get(key):
            bad.append(f"missing {key}")
    if bad:
        raise EpisodeError(bad)
    if len(ep["title"]) > 100:
        bad.append("title is over YouTube's 100 characters")
    if len(ep["description"]) > 4500:
        bad.append("description is too long")
    if sum(len(t) + 1 for t in ep["tags"]) > 480:
        bad.append("tags are too long")
    if not re.fullmatch(r"[a-z0-9-]{3,60}", ep["slug"]):
        bad.append("slug must be a-z, 0-9 and dashes")
    if not 4 <= len(ep["scenes"]) <= 14:
        bad.append("an episode has 4 to 14 scenes")
    names = {c["name"] for c in channel["characters"]} | {c["name"] for c in ep.get("guests", [])}
    for i, s in enumerate(ep["scenes"], 1):
        stage = s.get("stage", {})
        if stage.get("place") not in cartoon.PLACES:
            bad.append(f"scene {i}: unknown place {stage.get('place')}")
        if s.get("camera", "static") not in CAMERAS:
            bad.append(f"scene {i}: unknown camera {s['camera']}")
        if not s.get("dialogue"):
            bad.append(f"scene {i}: nobody speaks")
        if stage.get("place") == "letter" and not stage.get("text"):
            bad.append(f"scene {i}: the letter is empty")
        for line in s.get("dialogue", []):
            if line.get("character") not in names:
                bad.append(f"scene {i}: unknown speaker {line.get('character')}")
        for a in [*stage.get("cast", []), *stage.get("cues", [])]:
            if (a.get("name") or a.get("who")) not in names:
                bad.append(f"scene {i}: unknown character {a.get('name') or a.get('who')}")
            if a.get("gesture", "idle") not in cartoon.GESTURES or a.get("mood", "neutral") not in cartoon.MOODS:
                bad.append(f"scene {i}: unknown gesture or mood for {a.get('name') or a.get('who')}")
    if not bad:
        text = spoken_text(ep)
        if not 25 <= len(text) / SPOKEN_PER_SECOND <= MAX_SECONDS:
            bad.append("the script does not fit a Short")
        hook = ep["scenes"][0]["dialogue"][0]["line"]
        for old in earlier:
            if old["number"] == ep["number"] or old["slug"] == ep["slug"]:
                bad.append(f"number or slug already used by episode {old['number']}")
            if similarity(hook, old["scenes"][0]["dialogue"][0]["line"]) > 0.6:
                bad.append(f"same opening line as episode {old['number']}")
            if similarity(text, spoken_text(old)) > SIMILAR:
                bad.append(f"too close to the script of episode {old['number']}")
    if bad:
        raise EpisodeError(bad)


def project(ep: dict[str, Any], channel: dict[str, Any], size: tuple[int, int] = SIZE) -> dict[str, Any]:
    """The pipeline's project for this episode, with the author's own staging."""
    cast = [build_character(c, i) for i, c in enumerate([*channel["characters"], *ep.get("guests", [])])]
    ids = {c["name"]: c["id"] for c in cast}
    state = pipeline.new_project(ep["issue"], mode="cartoon", aspect="9:16", duration=30, scenes=12, title=ep["title"][:80],
                                 series={"episode": ep["number"], "series_title": channel["name"]})
    state["characters"] = cast
    state["storyboard"] = {"aspect": "9:16", "resolution": size, "style": "Flow Cartoon", "render_style": "cartoon"}
    state["scenes"] = []
    for i, s in enumerate(ep["scenes"]):
        on_stage = [a["name"] for a in s["stage"].get("cast", [])]
        state["scenes"].append({
            "id": f"s{i + 1}", "index": i, "title": s.get("title", ""), "narration": "", "dialogue": s["dialogue"],
            "stage": s["stage"], "camera": s.get("camera", "static"), "lighting": "day", "framing": "medium",
            "bed": 0.12, "lead_in": 0.55,      # the first word starts after the crossfade
            "transition": s.get("transition", "fade"), "prompt": f"{channel['name']} {ep['slug']} {i + 1}",
            "characters": [ids[n] for n in dict.fromkeys([*on_stage, *(d["character"] for d in s["dialogue"])])],
            "duration": 5.0, "seed": i + 3, "status": "planned", "attempts": 0, "version": 1,
        })
    # Lengths follow the speech exactly: no filler and no rushing.
    chars = sum(len(ln["line"]) for s in ep["scenes"] for ln in s["dialogue"])
    state["duration"] = max(6.0, min(chars / SPOKEN_PER_SECOND, MAX_SECONDS))
    for name in ("idea", "script", "storyboard", "characters"):
        state["stages"][name] = {"status": "done"}
    return state


def cover(ep: dict[str, Any], channel: dict[str, Any], out: Path, size: tuple[int, int] = SIZE) -> Path:
    """The cover picture: one drawn moment and two short lines."""
    from PIL import Image, ImageDraw  # noqa: PLC0415

    cast = [build_character(c, i) for i, c in enumerate([*channel["characters"], *ep.get("guests", [])])]
    engine = cartoon.CartoonEngine({"duration": 4, "camera": "static", "seed": 5, "stage": ep["cover"]["stage"]}, cast, size)
    img = Image.fromarray(engine.frame(0.6))
    d = ImageDraw.Draw(img)
    w, h = size
    y = int(h * 0.055)
    for text, px, color in ((ep["cover"]["line1"], 0.125, "#FFFFFF"), (ep["cover"]["line2"], 0.125, "#FFD87F")):
        font = cartoon._font(int(w * px))
        while font.getlength(text) > w * 0.9:
            font = cartoon._font(int(font.size * 0.94))
        d.text((w / 2, y), text, font=font, fill=color, anchor="ma", stroke_width=int(font.size / 9), stroke_fill="#2A2130")
        y += int(font.size * 1.12)
    img.save(out, quality=92)
    return out


def package(ep: dict[str, Any], channel: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
    """Everything a publisher needs besides the video itself."""
    credit = "الصوت: Piper / ClArTTS (clartts.com)، رخصة CC BY 4.0."
    return {
        "number": ep["number"], "slug": ep["slug"], "title": ep["title"], "issue": ep["issue"],
        "description": f"{ep['description'].strip()}\n\n{channel['about']}\n\n"
                       f"كرتون أصلي من إنتاج استوديو Flow. {credit}",
        "tags": ep["tags"], "first_comment": ep.get("first_comment", ""), "language": "ar",
        "made_for_kids": False, "privacy": "public", "category": channel.get("category", "EDUCATION"),
        "duration": state["versions"][-1]["duration"], "video": Path(state["versions"][-1]["path"]).name,
        "checks": {"export": state["versions"][-1]["qa"]["issues"],
                   "scenes": {s["id"]: s["qa"].get("warnings", []) for s in state["scenes"]}},
        "approved": False,      # only the channel owner changes this
    }
