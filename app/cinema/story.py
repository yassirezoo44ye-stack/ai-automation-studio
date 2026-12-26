"""Story, director, character, camera and lighting engines.

One service plans the whole film; the "agents" in the brief (director,
scriptwriter, character designer, cinematographer) are roles of this module,
not separate processes. An LLM is used when the caller passes one; otherwise
a deterministic writer produces a clean five-act structure so the pipeline
never depends on a paid or unavailable model.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from typing import Any, Awaitable, Callable

from app.cinema import animals, voices
from app.core.ai.skills import compose_skill_system

log = logging.getLogger(__name__)
LLM = Callable[[str, str], Awaitable[str]]   # (system, user) -> text

MODES: dict[str, dict[str, Any]] = {
    "video":      {"aspect": "16:9", "look": "clean natural colour", "render": "cinematic", "pace": 1.0},
    "cinematic":  {"aspect": "16:9", "look": "anamorphic, teal and amber grade, film grain", "render": "cinematic", "pace": 0.9},
    "anime":      {"aspect": "16:9", "look": "hand-drawn anime, cel shading, bold outlines", "render": "anime", "pace": 1.1},
    "action":     {"aspect": "16:9", "look": "anime film still, clean cel shading, dramatic light", "render": "anime", "pace": 1.6},
    "series":     {"aspect": "16:9", "look": "consistent episodic look, cinematic grade", "render": "cinematic", "pace": 1.0},
    "product_ad": {"aspect": "1:1", "look": "studio product lighting, crisp highlights", "render": "product", "pace": 1.2},
    "shorts":     {"aspect": "9:16", "look": "bold vertical framing, high contrast", "render": "cinematic", "pace": 1.3},
}
ASPECTS = {"16:9": (1280, 720), "9:16": (720, 1280), "1:1": (1080, 1080)}
PREVIEW_SCALE = 0.5

CAMERA_MOVES = ("static", "pan", "tilt", "zoom", "dolly", "tracking", "orbit", "close_up", "wide")
LIGHTING = {
    "dawn":    {"sky": ("#1d2b53", "#f6a85b"), "grade": {"warmth": 0.25, "contrast": 1.05, "brightness": 0.0}},
    "day":     {"sky": ("#5aa9e6", "#d8f1ff"), "grade": {"warmth": 0.05, "contrast": 1.0, "brightness": 0.02}},
    "golden":  {"sky": ("#ff9a3c", "#ffd08a"), "grade": {"warmth": 0.35, "contrast": 1.08, "brightness": 0.01}},
    "dusk":    {"sky": ("#2b1d4f", "#e0627a"), "grade": {"warmth": 0.15, "contrast": 1.1, "brightness": -0.02}},
    "night":   {"sky": ("#05070f", "#1b2a4a"), "grade": {"warmth": -0.2, "contrast": 1.15, "brightness": -0.04}},
    "studio":  {"sky": ("#202020", "#5a5a5a"), "grade": {"warmth": 0.0, "contrast": 1.1, "brightness": 0.03}},
}
BEATS = ("setup", "inciting", "rising", "climax", "resolution")
BEAT_SHOTS = {
    "setup":      ("wide", "dolly", "dawn"),
    "inciting":   ("medium", "pan", "day"),
    "rising":     ("medium", "tracking", "golden"),
    "climax":     ("close", "zoom", "dusk"),
    "resolution": ("wide", "orbit", "night"),
}
TRANSITIONS = ("fade", "dissolve", "slideleft", "circleopen", "fadeblack")

_INJECTION = re.compile(r"ignore (?:previous|prior|all) instructions?|you are now|system prompt", re.I)


ACTION_TRANSITIONS = ("fadewhite", "slideleft", "fade", "fadewhite", "fade")
_ACTION_BRIEF = (
    "\nThis is an anime action film. Build it as a fight: arena and stakes, first clash, the hero is outmatched, "
    "the hero finds new strength, one decisive blow, then calm. Lines are short and spoken in a fight: at most 6 "
    "words of dialogue, narration at most one short sentence, and most scenes have only one of the two. "
    "In each description say who does what with which move. Original fighters only. No gore, nobody dies on screen."
)


def _clean(text: str, limit: int) -> str:
    text = _INJECTION.sub("", str(text or ""))
    text = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", text).strip()
    return text[:limit]


def stable_int(*parts: str, mod: int = 2**31 - 1) -> int:
    digest = hashlib.sha256("|".join(parts).encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big") % mod


def _palette(name: str) -> list[str]:
    base = stable_int(name, mod=360)
    out = []
    for shift, sat, light in ((0, 62, 52), (150, 45, 40), (210, 30, 78)):
        h = (base + shift) % 360
        out.append(_hsl_hex(h, sat, light))
    return out


_COLOURS = (
    (r"navy|dark blue|كحلي", "#23345f"), (r"\bblue|أزرق", "#2f6db5"), (r"burgundy|عنابي", "#6d1f33"), (r"\bred|أحمر", "#b8322f"),
    (r"orange|برتقالي", "#e07b28"), (r"yellow|أصفر", "#e8b83a"), (r"green|أخضر", "#2f7d55"), (r"teal|فيروزي", "#1f7f86"),
    (r"purple|بنفسجي", "#6a4a9c"), (r"pink|وردي", "#d9799b"), (r"gr[ea]y|رمادي", "#8b9098"), (r"white|أبيض", "#ece8de"),
    (r"black|أسود", "#2a2c33"), (r"brown|leather|بني", "#7a5234"), (r"sand|beige|بيج", "#d3b27c"),
)


def _palette_from_words(outfit: str, name: str) -> list[str]:
    """The colours named in the outfit, in the order they are written; the name's own colours fill the rest."""
    found = sorted((m.start(), c) for pattern, c in _COLOURS if (m := re.search(pattern, outfit, re.I)))
    colours = list(dict.fromkeys(c for _, c in found))
    return (colours + _palette(name))[:3] if colours else _palette(name)


def _hsl_hex(h: float, s: float, lum: float) -> str:
    s, lum = s / 100, lum / 100
    c = (1 - abs(2 * lum - 1)) * s
    x = c * (1 - abs((h / 60) % 2 - 1))
    m = lum - c / 2
    r, g, b = [(c, x, 0), (x, c, 0), (0, c, x), (0, x, c), (x, 0, c), (c, 0, x)][int(h // 60) % 6]
    return "#{:02x}{:02x}{:02x}".format(*(round((v + m) * 255) for v in (r, g, b)))


# ── Character engine ──────────────────────────────────────────────────────────

def build_character(raw: dict[str, Any], index: int = 0) -> dict[str, Any]:
    name = _clean(raw.get("name") or f"Character {index + 1}", 40)
    appearance = _clean(raw.get("appearance") or "calm eyes, short dark hair", 160)
    outfit = _clean(raw.get("outfit") or "plain jacket", 120)
    palette = [c for c in (raw.get("palette") or []) if re.fullmatch(r"#[0-9a-fA-F]{6}", str(c))][:3]
    species = animals.species_of({**raw, "name": name, "appearance": appearance})
    if species:
        fur = animals.SPECIES[species]
        palette = palette if len(palette) == 3 else [fur.fur, fur.belly, *(palette or _palette_from_words(outfit, name))][:3]
    palette = palette or _palette_from_words(outfit, name)
    cid = raw.get("id") or f"char-{stable_int(name, mod=10**8):08d}"
    signature = f"{name}: {appearance}; wearing {outfit}; colours {', '.join(palette)}"
    return {
        "id": cid,
        "name": name,
        "role": _clean(raw.get("role") or ("lead" if index == 0 else "support"), 40),
        "appearance": appearance,
        "outfit": outfit,
        "palette": palette,
        **({"species": species} if species else {}),
        "voice": _clean(raw.get("voice") or voices.choose(raw, set()), 20),
        **{k: str(raw[k])[:12] for k in ("gender", "age") if raw.get(k)},
        "expressions": ["neutral", "smile", "surprised", "determined"],
        "seed": stable_int(cid, name),
        "signature": signature,
    }


def character_prompt_tokens(char: dict[str, Any]) -> str:
    """Fixed tokens injected into every prompt that features this character."""
    return f"[{char['signature']}] (seed {char['seed']})"


# ── Story engine ─────────────────────────────────────────────────────────────

_SYSTEM = (
    "You are Flow's scriptwriter and director. Write an ORIGINAL short film plan. "
    "Never reuse existing characters, brands, songs or copyrighted scripts. "
    "Reply with one JSON object only: {\"title\": str, \"logline\": str, "
    "\"characters\": [{\"name\", \"role\", \"appearance\", \"outfit\", "
    "\"gender\": male|female, \"age\": child|adult|elder, "
    "\"species\": human, robot or one of " + ", ".join(animals.SPECIES) + "}], "
    "\"scenes\": [{\"title\", \"description\", \"narration\", \"dialogue\": [{\"character\", \"line\"}], \"mood\", \"acting\"}]}. "
    "Narration and dialogue in the requested language, each line under 140 characters. "
    "\"acting\" is the performance direction for that scene, in English whatever the film's language, 40 to 90 words, "
    "written by the acting skill below. "
    "Use two to five characters who talk to each other: most scenes hold an exchange of two or three short lines between "
    "different characters. Fables and children's stories may have talking animals. "
    "Name the place in every description, for example a mountain valley, old quarter, farm, oasis, snowy village, forest, "
    "seashore, desert or city. "
    "Every scene must be about the idea. If the idea is a subject rather than a story (health, history, science, "
    "safety), make an informative film: accurate, specific facts about that subject in the narration, spread over "
    "the scenes, with no invented numbers. For drugs, crime or other dangers, cover harm, warning signs and getting "
    "help, never how to do it. Keep descriptions under 200 characters."
)


def _fallback_script(idea: str, n_scenes: int, language: str, mode: str) -> dict[str, Any]:
    idea = idea or "رحلة قصيرة"
    ar = language.startswith("ar")
    hero = {"name": "سلمى" if ar else "Salma", "role": "lead",
            "gender": "female", "appearance": "warm brown eyes, curly black hair tied back",
            "outfit": "sand-coloured jacket with an orange scarf"}
    guide = {"name": "نور" if ar else "Noor", "role": "guide",
             "appearance": "small glowing round robot with one blue eye",
             "outfit": "matte white shell with a navy stripe"}
    lines_ar = [
        ("البداية", f"في صباح هادئ، تبدأ الحكاية: {idea}.", "كل شي يبدأ بخطوة."),
        ("الشرارة", "يظهر شي غير متوقع ويغيّر الخطة.", "شفت هذا؟ لازم نلحقه."),
        ("الطريق", "الطريق أصعب مما توقعوا، لكنهم يكملون.", "ما راح نوقف الحين."),
        ("الذروة", "في اللحظة الحاسمة، يواجهون التحدي الأكبر.", "الحين أو أبداً!"),
        ("الختام", "ومع نهاية اليوم، يتغير كل شي للأفضل.", "كانت رحلة تستاهل."),
    ]
    lines_en = [
        ("The start", f"On a quiet morning, the story begins: {idea}.", "Every journey starts with a step."),
        ("The spark", "Something unexpected changes the plan.", "Did you see that? Let's follow it."),
        ("The road", "The road is harder than they thought, but they keep going.", "We're not stopping now."),
        ("The peak", "At the decisive moment, they face the biggest challenge.", "Now or never!"),
        ("The end", "As the day ends, everything changes for the better.", "It was worth it."),
    ]
    beats = lines_ar if ar else lines_en
    scenes = []
    for i in range(n_scenes):
        title, narration, line = beats[min(i * len(beats) // max(n_scenes, 1), len(beats) - 1)]
        speaker = hero["name"] if i % 2 == 0 else guide["name"]
        scenes.append({
            "title": title, "description": f"{idea} — {title}",
            "narration": narration, "dialogue": [{"character": speaker, "line": line}],
            "mood": BEATS[min(i * len(BEATS) // max(n_scenes, 1), len(BEATS) - 1)],
        })
    return {"title": idea[:60], "logline": idea, "characters": [hero, guide], "scenes": scenes,
            "writer": "flow-template"}


def _parse_json(text: str) -> dict[str, Any] | None:
    match = re.search(r"\{.*\}", text or "", re.S)
    if not match:
        return None
    try:
        data = json.loads(match.group())
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict) or not isinstance(data.get("scenes"), list) or not data["scenes"]:
        return None
    return data


MAX_READY_SCENES = 20        # a finished collection of tales may be longer than what the AI writer is asked for


async def write_script(
    idea: str, *, n_scenes: int = 5, language: str = "ar", mode: str = "cinematic",
    llm: LLM | None = None, previous: dict[str, Any] | None = None, duration: float = 60.0,
    ready: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return a script dict. ``previous`` continues a series with the same cast; ``ready`` is a finished script."""
    idea = _clean(idea, 600)
    n_scenes = max(1, min(int(n_scenes), MAX_READY_SCENES if ready else 12))
    script = {**ready, "writer": "flow-story"} if ready else None
    if script is None and llm is not None:
        cont = ""
        if previous:
            cast = ", ".join(c["name"] for c in previous.get("characters", []))
            cont = f"\nThis is the next episode. Keep the cast ({cast}). Previously: {previous.get('summary', '')[:500]}"
        user = f"Idea: {idea}\nMode: {mode}\nLanguage: {language}\nScenes: exactly {n_scenes}.{cont}"
        if mode == "action":
            user += _ACTION_BRIEF
        # The voice reads about 10 characters a second.
        spoken = max(60, int((float(duration) / n_scenes - 0.8) * 11))
        user += f"\nIn each scene, narration plus all dialogue together: at most {spoken} characters."
        system = compose_skill_system(_SYSTEM, ["flow-acting-direction"]) or _SYSTEM
        for attempt in range(2):
            try:
                text = await llm(system, user)
            except Exception as exc:   # noqa: BLE001 — any LLM failure falls back to the template writer
                log.warning("script writer failed: %s", type(exc).__name__)
                break
            script = _parse_json(text)
            if script:
                break
            log.warning("script writer returned unusable JSON (attempt %d, %d characters)", attempt + 1, len(text or ""))
        if script:
            script["writer"] = "llm"
    if not script:
        script = _fallback_script(idea, n_scenes, language, mode)
    if previous:   # series continuity: the cast is the previous cast, never re-invented
        script["characters"] = previous.get("characters", script.get("characters", []))
    scenes = []
    for s in script["scenes"][:n_scenes]:
        dialogue = [
            {"character": _clean(d.get("character"), 40), "line": _clean(d.get("line"), 140)}
            for d in (s.get("dialogue") or []) if isinstance(d, dict) and d.get("line")
        ][:3]
        scenes.append({
            "title": _clean(s.get("title"), 80) or "Scene",
            "description": _clean(s.get("description"), 400),
            "narration": _clean(s.get("narration"), 220),
            "dialogue": dialogue,
            "mood": _clean(s.get("mood"), 40),
            "acting": _clean(s.get("acting"), 700),
            **({"lighting": s["lighting"]} if s.get("lighting") in LIGHTING else {}),
        })
    while len(scenes) < n_scenes:   # LLM returned too few scenes
        scenes.append(dict(_fallback_script(idea, n_scenes, language, mode)["scenes"][len(scenes)]))
    raw_cast = [c for c in (script.get("characters") or []) if isinstance(c, dict)][:10 if ready else 6]
    cast = [build_character(c, i) for i, c in enumerate(raw_cast)]
    voices.assign(cast, raw_cast)
    return {
        "title": _clean(script.get("title"), 80) or idea[:60],
        "logline": _clean(script.get("logline"), 300),
        "characters": cast,
        "scenes": scenes,
        "writer": script.get("writer", "flow-template"),
        # The template knows nothing about the idea; the studio tells the user.
        "ai_failed": llm is not None and script.get("writer") not in ("llm", "flow-story"),
    }


# ── Director, camera and lighting engines ────────────────────────────────────

def _durations(total: float, n: int) -> list[float]:
    # Climax gets a little more time; resolution a little less.
    weights = [1.0] * n
    if n >= 4:
        weights[-2] = 1.25
        weights[0] = 1.1
    s = sum(weights)
    raw = [round(total * w / s, 2) for w in weights]
    raw[-1] = round(total - sum(raw[:-1]), 2)
    return raw


def direct(script: dict[str, Any], *, mode: str, aspect: str | None, duration: float,
           language: str = "ar") -> dict[str, Any]:
    """Turn a script into a storyboard: shots, camera, lighting, transitions, prompts."""
    preset = MODES.get(mode, MODES["cinematic"])
    aspect = aspect if aspect in ASPECTS else preset["aspect"]
    chars = script["characters"]
    by_name = {c["name"]: c for c in chars}
    n = len(script["scenes"])
    cuts = ACTION_TRANSITIONS if mode == "action" else TRANSITIONS
    scenes = []
    for i, (s, dur) in enumerate(zip(script["scenes"], _durations(duration, n))):
        beat = BEATS[min(i * len(BEATS) // n, len(BEATS) - 1)]
        framing, camera, light = BEAT_SHOTS[beat]
        light = s.get("lighting") or light
        in_scene = [by_name[d["character"]]["id"] for d in s["dialogue"] if d["character"] in by_name]
        if not in_scene and chars:
            in_scene = [chars[0]["id"]]
        seen = f"{s.get('description', '')} {s.get('narration', '')}"      # present although silent
        in_scene += [c["id"] for c in chars if any(
            re.search(rf"(?<!\w)[ولبف]?{re.escape(w)}(?!\w)", seen)
            for w in {c["name"], *(p for p in c["name"].split() if len(p) > 3)})]
        in_scene = list(dict.fromkeys(in_scene))[:4]
        cast = [c for c in chars if c["id"] in in_scene]
        prompt = ", ".join(filter(None, [
            s["description"] or s["title"], f"{framing} shot", f"camera {camera}",
            f"{light} lighting", preset["look"], *[character_prompt_tokens(c) for c in cast],
        ]))
        scenes.append({
            "id": f"s{i + 1}",
            "index": i,
            "beat": beat,
            **s,
            "duration": dur,
            "framing": framing,
            "camera": camera,
            "lighting": light,
            "transition": cuts[i % len(cuts)] if i < n - 1 else "fadeblack",
            "characters": in_scene,
            "prompt": prompt,
            "pictures": [],
            "negative_prompt": "blurry, deformed hands, extra limbs, text artefacts, watermark, logo",
            "seed": stable_int(script["title"], str(i)),
            "status": "planned",
            "attempts": 0,
            "version": 1,
        })
    return {"aspect": aspect, "resolution": ASPECTS[aspect], "style": preset["look"],
            "render_style": preset["render"], "scenes": scenes}


def scene_fingerprint(scene: dict[str, Any], characters: list[dict[str, Any]], quality: str) -> str:
    """Content hash used to skip unchanged scenes and de-duplicate work."""
    keys = ("prompt", "camera", "lighting", "duration", "narration", "dialogue", "framing", "seed", "version", "pictures")
    payload = {k: scene.get(k) for k in keys}
    payload["chars"] = [[c["signature"], c.get("voice")] for c in characters if c["id"] in scene.get("characters", [])]
    payload["quality"] = quality
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:20]
