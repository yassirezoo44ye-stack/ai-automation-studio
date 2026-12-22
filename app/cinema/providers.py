"""Optional commercial video providers — extras, never the base of Flow.

Flow produces video with its own engines. These entries let an operator add a
paid provider later: each one is "not configured" until its key is set, and
even then Flow never calls it without an approved spend for that request.
No network adapter is shipped yet, so ``adapter_ready`` is False for all of
them; the registry exists so cost and approval rules are in place first.
Prices are never guessed: an operator sets FLOW_VIDEO_PRICE_<ID>_PER_SEC
from the provider's own price page, otherwise the cost shows as unknown.
"""
from __future__ import annotations

import os
from typing import Any

COMMERCIAL = {
    "sora":   {"name": "OpenAI Sora",  "env": "OPENAI_VIDEO_API_KEY", "modes": ["text-to-video", "image-to-video"]},
    "veo":    {"name": "Google Veo",   "env": "GOOGLE_VEO_API_KEY",   "modes": ["text-to-video", "image-to-video"]},
    "kling":  {"name": "Kling",        "env": "KLING_API_KEY",        "modes": ["text-to-video", "image-to-video"]},
    "hailuo": {"name": "Hailuo AI (MiniMax)", "env": "MINIMAX_API_KEY", "modes": ["text-to-video", "image-to-video"]},
    "runway": {"name": "Runway",       "env": "RUNWAY_API_KEY",       "modes": ["text-to-video", "image-to-video", "video-to-video"]},
}


def price_per_second(provider_id: str) -> float | None:
    raw = os.environ.get(f"FLOW_VIDEO_PRICE_{provider_id.upper()}_PER_SEC", "").strip()
    try:
        return float(raw) if raw else None
    except ValueError:
        return None


def listing() -> list[dict[str, Any]]:
    out = []
    for pid, p in COMMERCIAL.items():
        configured = bool(os.environ.get(p["env"], "").strip())
        out.append({
            "id": pid, "name": p["name"], "modes": p["modes"], "kind": "commercial-optional",
            "configured": configured, "adapter_ready": False,
            "status": "not configured" if not configured else "key set; adapter not built yet",
            "price_per_second_usd": price_per_second(pid),
            "requires_approval": True,
        })
    return out


def estimate(provider_id: str, seconds: float) -> dict[str, Any]:
    price = price_per_second(provider_id)
    return {"provider": provider_id, "seconds": round(seconds, 2),
            "usd": round(price * seconds, 4) if price is not None else None,
            "known": price is not None}
