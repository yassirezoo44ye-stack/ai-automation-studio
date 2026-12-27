"""Real acting: characters performed by a generative video model, shot by shot.

Flow's own engines move pictures; they cannot make a person turn, breathe or
speak. This engine sends each scene's acting direction (and its first picture,
so the character keeps its look) to a video model through OpenRouter, and Flow
edits the returned clips like any other scene.

It costs money, so these rules are enforced here:
  * nothing is sent above the amount the owner approved for this project;
  * the price is read from the provider, never guessed, and a price rise stops
    the work until it is approved again;
  * a job's id is saved the moment it exists, so a restart collects the clip
    instead of buying it twice, and a finished clip is kept and reused;
  * a failed or refused clip is never bought again automatically.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from app.core.auth import SESSION_SECRET

API = "https://openrouter.ai/api/v1/videos"
KEY_ENV = "FLOW_ACTING_API_KEY"
PROVIDER = "acting"
MAX_CLIP_BYTES = 30 * 1024 * 1024
POLL_SECONDS = 10.0
MAX_WAIT_SECONDS = 20 * 60
LINK_SECONDS = 2 * 3600
_JOB_ID = re.compile(r"[A-Za-z0-9_-]{1,200}")


@dataclass(frozen=True)
class Actor:
    model: str
    name: str
    seconds: tuple[int, ...]
    sku: str                    # price field per second, clip with sound
    silent_sku: str             # and without sound
    unit: float = 1.0           # 0.01 when the field is in cents
    image_sku: str = ""


ACTORS: dict[str, Actor] = {
    "veo-lite": Actor("google/veo-3.1-lite", "Google Veo 3.1 Lite", (4, 6, 8),
                      "duration_seconds_with_audio_720p", "duration_seconds_without_audio_720p"),
    "veo-fast": Actor("google/veo-3.1-fast", "Google Veo 3.1 Fast", (4, 6, 8),
                      "duration_seconds_with_audio_720p", "duration_seconds_without_audio_720p"),
    "wan": Actor("alibaba/wan-3.0", "Alibaba Wan 3.0", tuple(range(2, 31)),
                 "duration_seconds_720p", "duration_seconds_720p"),
    "grok-lite": Actor("x-ai/grok-imagine-video-1.5-lite", "Grok Imagine 1.5 Lite", tuple(range(1, 16)),
                       "cents_per_video_output_second_720p", "cents_per_video_output_second_720p", 0.01,
                       "cents_per_image_input"),
}


class ActingError(RuntimeError):
    """The message is shown to the project's owner."""


class NeedsApproval(ActingError):
    pass


def configured() -> bool:
    return bool(os.environ.get(KEY_ENV, "").strip())


# ── Prices ───────────────────────────────────────────────────────────────────

_PRICES: tuple[float, dict[str, dict[str, float]]] = (0.0, {})


def read_prices(listing: dict[str, Any]) -> dict[str, dict[str, float]]:
    """Prices of the actors Flow knows; one whose price is unclear is left out."""
    rows = {m.get("id"): m for m in listing.get("data") or [] if isinstance(m, dict)}
    out = {}
    for key, actor in ACTORS.items():
        row = rows.get(actor.model) or {}
        skus = row.get("pricing_skus") or {}
        if "first_frame" not in (row.get("supported_frame_images") or []):
            continue
        try:
            sound, silent = float(skus[actor.sku]) * actor.unit, float(skus[actor.silent_sku]) * actor.unit
            image = float(skus.get(actor.image_sku) or 0) * actor.unit if actor.image_sku else 0.0
        except (KeyError, TypeError, ValueError):
            continue
        if sound > 0 and silent > 0 and image >= 0:
            out[key] = {"sound": round(sound, 6), "silent": round(silent, 6), "image": round(image, 6)}
    return out


async def prices(client: httpx.AsyncClient | None = None) -> dict[str, dict[str, float]]:
    global _PRICES
    if _PRICES[1] and time.time() - _PRICES[0] < 900:
        return _PRICES[1]
    async with _client(client) as http:
        try:
            res = await http.get(f"{API}/models")
            res.raise_for_status()
            found = read_prices(res.json())
        except (httpx.HTTPError, ValueError):
            raise ActingError("The acting service's prices could not be read. Try again later.") from None
    _PRICES = (time.time(), found)
    return found


class _client:
    """The given client, or a new one closed at the end."""

    def __init__(self, given: httpx.AsyncClient | None):
        self.given = given
        self.http = given or httpx.AsyncClient(timeout=httpx.Timeout(60, connect=15), follow_redirects=False)

    async def __aenter__(self) -> httpx.AsyncClient:
        return self.http

    async def __aexit__(self, *_: Any) -> None:
        if self.given is None:
            await self.http.aclose()


# ── What a scene asks for, and what it costs ─────────────────────────────────

def clip_seconds(actor: Actor, wanted: float) -> int:
    return next((s for s in sorted(actor.seconds) if s >= wanted - 0.01), max(actor.seconds))


def choose(state: dict[str, Any], key: str, voice: str, price: dict[str, float]) -> None:
    """Use this actor for the film. Scene lengths become lengths the model can perform."""
    actor = ACTORS[key]
    kept = state.get("actor") or {}
    state["provider"] = PROVIDER
    state["actor"] = {"key": key, "voice": voice, "price": price, "ceiling": kept.get("ceiling", 0.0)}
    for scene in state["scenes"]:
        scene["duration"] = float(clip_seconds(actor, float(scene["duration"])))
    state["duration"] = round(sum(s["duration"] for s in state["scenes"]) - 0.5 * (len(state["scenes"]) - 1), 2)
    state["timed"] = True


def prompt(state: dict[str, Any], scene: dict[str, Any]) -> str:
    cast = [c for c in state["characters"] if c["id"] in scene.get("characters", [])]
    speaks = state["actor"]["voice"] == "actor" and scene.get("dialogue")
    language = "Modern Standard Arabic" if state.get("language", "ar").startswith("ar") else "English"
    if speaks:
        speech = " Then ".join(f'{d["character"]} says in clear {language}: "{d["line"]}"' for d in scene["dialogue"])
        speech += ". Lips match the words. Nobody else speaks."
    else:
        speech = "Nobody speaks; mouths stay closed unless the direction says otherwise."
    return " ".join(filter(None, [
        scene.get("acting") or scene.get("description") or scene.get("title", ""),
        "Natural human performance: eyes lead, then the face, then the body; visible breathing, weight and balance; "
        "real movement of limbs, hair and clothes. It is a performance, never a still picture with a moving camera.",
        speech,
        f"{scene.get('framing', 'medium')} shot, {scene.get('lighting', 'day')} light. {state['storyboard'].get('style', '')}.",
        " ".join(f"Keep {c['signature']}." for c in cast),
        "Original characters. No captions, text, logos or watermarks.",
    ]))[:3500]


def take_key(state: dict[str, Any], scene: dict[str, Any]) -> str:
    """Changes only when the performance itself changes: a new narration or quality reuses the clip."""
    a = state["actor"]
    parts = [a["key"], a["voice"], prompt(state, scene), (scene.get("pictures") or [""])[0],
             clip_seconds(ACTORS[a["key"]], float(scene["duration"])), state["aspect"], scene.get("take_n", 0)]
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()[:32]


def clip_price(state: dict[str, Any], scene: dict[str, Any]) -> float:
    a = state["actor"]
    per = a["price"]["sound" if a["voice"] == "actor" else "silent"]
    return round(per * clip_seconds(ACTORS[a["key"]], float(scene["duration"]))
                 + (a["price"]["image"] if scene.get("pictures") else 0), 4)


def _owned(state: dict[str, Any], scene: dict[str, Any]) -> bool:
    """Already paid for: a kept clip, or a job that is still running."""
    key = take_key(state, scene)
    return (scene.get("take") or {}).get("key") == key or (
        (scene.get("acting_job") or {}).get("key") == key and bool(scene["acting_job"].get("id")))


def estimate(state: dict[str, Any]) -> dict[str, Any]:
    new = [s for s in state["scenes"] if not _owned(state, s)]
    usd = round(sum(clip_price(state, s) for s in new), 4)
    return {"provider": PROVIDER, "seconds": float(sum(clip_seconds(ACTORS[state["actor"]["key"]], s["duration"]) for s in new)),
            "clips": len(new), "usd": usd, "known": True, "needs_approval": usd > 0 and usd > remaining(state) + 1e-6}


def remaining(state: dict[str, Any]) -> float:
    return round(float(state["actor"].get("ceiling", 0)) - float(state["cost"].get("spent_usd", 0)), 4)


# ── A private link the provider can open for two hours ───────────────────────

def _sign(data: str) -> str:
    return hmac.new(f"{SESSION_SECRET}:cinema-frame".encode(), data.encode(), hashlib.sha256).hexdigest()


def frame_token(org: str, user: str, project: str, picture: str) -> str:
    data = base64.urlsafe_b64encode(json.dumps([org, user, project, picture, int(time.time()) + LINK_SECONDS]).encode())
    return f"{data.decode().rstrip('=')}.{_sign(data.decode().rstrip('='))}"


def open_frame_token(token: str) -> tuple[str, str, str, str] | None:
    data, _, signature = token.partition(".")
    if not hmac.compare_digest(_sign(data).encode(), signature.encode()):
        return None
    try:
        org, user, project, picture, until = json.loads(base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)))
    except ValueError:
        return None
    return (org, user, project, picture) if until > time.time() else None


def public_base() -> str:
    base = (os.environ.get("RENDER_EXTERNAL_URL") or os.environ.get("APP_URL") or "").rstrip("/")
    return base if base.startswith("https://") else ""


# ── Buying, waiting for and collecting a clip ────────────────────────────────

def _explain(res: httpx.Response) -> str:
    known = {401: "The acting service refused the key. Check it in the server settings.",
             402: "The acting service account has no credit left. Add credit there, then try again.",
             429: "The acting service is busy. Try again in a few minutes."}
    if res.status_code in known:
        return known[res.status_code]
    try:
        detail = str(res.json()["error"]["message"])[:200]
    except (ValueError, KeyError, TypeError):
        detail = f"error {res.status_code}"
    return f"The acting service did not accept this scene: {detail}"


def _headers() -> dict[str, str]:
    key = os.environ.get(KEY_ENV, "").strip()
    if not key:
        raise ActingError("Real acting is not connected on this server yet.")
    return {"Authorization": f"Bearer {key}"}


async def start(state: dict[str, Any], scene: dict[str, Any], save, picture_url: str | None,
                http: httpx.AsyncClient) -> None:
    """Send the scene once. The amount is reserved and saved before the request leaves."""
    key = take_key(state, scene)
    job = scene.get("acting_job") or {}
    if job.get("key") == key:
        if job.get("id"):
            return
        raise ActingError("Flow stopped while sending this scene, so it may already have been paid for. "
                          "Check the acting service's activity page, then press Regenerate to buy it again.")
    actor_key = state["actor"]["key"]
    live = (await prices(http)).get(actor_key)
    if not live or any(live[k] > state["actor"]["price"][k] + 1e-9 for k in live):
        if live:
            state["actor"]["price"] = live
        raise NeedsApproval("The price changed, so nothing was sent. Approve the new price.")
    usd = clip_price(state, scene)
    if usd > remaining(state) + 1e-6:
        raise NeedsApproval("This scene costs more than the approved amount. Approve the new estimate.")
    actor = ACTORS[actor_key]
    body: dict[str, Any] = {
        "model": actor.model, "prompt": prompt(state, scene), "resolution": "720p", "aspect_ratio": state["aspect"],
        "duration": clip_seconds(actor, float(scene["duration"])), "generate_audio": state["actor"]["voice"] == "actor",
    }
    if picture_url:
        body["frame_images"] = [{"type": "image_url", "image_url": {"url": picture_url}, "frame_type": "first_frame"}]
    headers = _headers()
    scene["acting_job"] = {"key": key, "id": None, "usd": usd}
    state["cost"]["spent_usd"] = round(state["cost"].get("spent_usd", 0) + usd, 4)
    await save()
    try:
        res = await http.post(API, json=body, headers=headers)
    except (httpx.ConnectError, httpx.ConnectTimeout):   # never reached the provider
        _give_back(state, scene)
        await save()
        raise ActingError("The acting service could not be reached. Nothing was spent.") from None
    except httpx.HTTPError:
        raise ActingError("The connection broke while sending this scene. It may have been paid for; check the "
                          "acting service's activity page before pressing Regenerate.") from None
    if res.status_code >= 400:
        _give_back(state, scene)
        await save()
        raise ActingError(_explain(res))
    try:
        job_id = str(res.json()["id"])
    except (ValueError, KeyError, TypeError):
        job_id = ""
    if not _JOB_ID.fullmatch(job_id):
        raise ActingError("The acting service sent an unreadable answer. Check its activity page before regenerating.")
    scene["acting_job"]["id"] = job_id
    await save()


def _give_back(state: dict[str, Any], scene: dict[str, Any], actual: float = 0.0) -> None:
    job = scene.pop("acting_job", None) or {}
    state["cost"]["spent_usd"] = round(max(0.0, state["cost"].get("spent_usd", 0) - job.get("usd", 0) + actual), 4)


async def finish(state: dict[str, Any], scene: dict[str, Any], save, out: Path, check, http: httpx.AsyncClient) -> None:
    """Wait for the scene's clip and download it to ``out``."""
    job = scene["acting_job"]
    url = f"{API}/{job['id']}"
    until = time.monotonic() + MAX_WAIT_SECONDS
    misses = 0
    while True:
        check()
        try:
            res = await http.get(url, headers=_headers())
            status = res.json() if res.status_code == 200 else {}
        except (httpx.HTTPError, ValueError):
            status = {}
        misses = 0 if status else misses + 1
        cost = (status.get("usage") or {}).get("cost")
        if status.get("status") == "completed":
            break
        if status.get("status") in ("failed", "cancelled", "expired"):
            _give_back(state, scene, float(cost or 0))
            await save()
            raise ActingError(f"The acting service could not make this scene: {str(status.get('error') or 'no reason given')[:200]}")
        if misses > 12 or time.monotonic() > until:
            raise ActingError("The clip is taking too long. It is kept: produce the film again later to collect it at no extra cost.")
        await asyncio.sleep(POLL_SECONDS)
    out.parent.mkdir(parents=True, exist_ok=True)
    part = out.with_suffix(".part")
    size = 0
    try:
        async with http.stream("GET", f"{url}/content", params={"index": 0}, headers=_headers(),
                               follow_redirects=True) as res:
            if res.status_code != 200:
                raise ActingError("The clip is ready but could not be downloaded. Produce the film again to collect it.")
            with part.open("wb") as handle:
                async for chunk in res.aiter_bytes():
                    size += len(chunk)
                    if size > MAX_CLIP_BYTES:
                        raise ActingError("The clip is larger than Flow can keep.")
                    handle.write(chunk)
    except httpx.HTTPError:
        raise ActingError("The clip is ready but could not be downloaded. Produce the film again to collect it.") from None
    part.replace(out)
    _give_back(state, scene, float(cost) if cost is not None else job["usd"])
    scene["take"] = {"key": job["key"], "usd": round(float(cost), 4) if cost is not None else job["usd"]}
    state["cost"].setdefault("ledger", []).append({
        "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "provider": ACTORS[state["actor"]["key"]].model,
        "usd": scene["take"]["usd"], "seconds": clip_seconds(ACTORS[state["actor"]["key"]], float(scene["duration"])),
        "note": f"acting, scene {scene['id']}"})
