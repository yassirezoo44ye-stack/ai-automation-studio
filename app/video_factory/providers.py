"""Unified Video Provider Gateway.

One catalogue for every video model Flow may route a scene to. Each entry is
honest about what Flow knows: an external provider is only *usable* when an
adapter is implemented AND its credentials/endpoint are configured. Prices,
limits and durations for external providers are never assumed — they are
read from operator configuration (``VIDEO_PROVIDER_OVERRIDES`` JSON) and stay
``None`` ("unknown") until set. A provider with unknown cost can never be
auto-selected for paid work.

The built-in ``flow_local`` renderer is real and free: it turns still plates
and character layers into moving shots with FFmpeg (camera moves, parallax,
lighting, depth of field). It is not a generative video model, and the
catalogue says so.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
from dataclasses import asdict, dataclass, field
from typing import Any

log = logging.getLogger(__name__)

# Statuses a provider can report.
READY = "ready"                          # usable now
NOT_CONFIGURED = "not_configured"        # adapter exists, credentials missing
ADAPTER_MISSING = "adapter_not_implemented"  # catalogued only
UNAVAILABLE = "unavailable"              # configured but failing health checks

QUALITY_TIERS = ("preview", "final")


@dataclass
class ProviderRecord:
    id: str
    name: str
    kind: str                       # "local" | "hosted_api" | "self_hosted"
    capabilities: list[str]         # e.g. text_to_video, image_to_video, camera_control
    cost_per_second_usd: float | None = None   # None = unknown, never assumed
    max_seconds_per_clip: float | None = None
    resolutions: list[str] = field(default_factory=list)
    typical_latency_s: float | None = None
    rate_limit: str | None = None
    hardware: str | None = None
    terms_url: str | None = None
    credential_env: str | None = None   # env var holding the key/endpoint
    adapter: bool = False               # True only when Flow can call it
    status: str = ADAPTER_MISSING
    status_detail: str = ""
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def native_status() -> tuple[str, str]:
    """flow_native is usable when this host opted in and the T2V model is built.

    Checked without importing torch so the web process stays light.
    """
    if os.getenv("FLOW_NATIVE_VIDEO", "").lower() not in ("1", "true", "yes"):
        return NOT_CONFIGURED, ("Set FLOW_NATIVE_VIDEO=1 on a worker host with the native requirements "
                                "(requirements-native.txt) and >= 6 GB RAM or a GPU.")
    models = os.getenv("FLOW_MODELS_DIR", os.path.expanduser("~/.cache/flow-models"))
    if not os.path.isfile(os.path.join(models, "flow-t2v-merged", "flow_version.json")):
        return NOT_CONFIGURED, "Run: python -m app.native_video.worker build-t2v"
    if shutil.which("ffmpeg") is None:
        return UNAVAILABLE, "ffmpeg not found on PATH"
    return READY, ""


def native_model_version() -> str:
    models = os.getenv("FLOW_MODELS_DIR", os.path.expanduser("~/.cache/flow-models"))
    try:
        with open(os.path.join(models, "flow-t2v-merged", "flow_version.json")) as f:
            return json.load(f)["weights_sha256"][:16]
    except (OSError, ValueError, KeyError):
        return "none"


def _catalogue() -> list[ProviderRecord]:
    local_ok = shutil.which("ffmpeg") is not None
    native_status_, native_detail = native_status()
    return [
        ProviderRecord(
            id="flow_local", name="Flow local renderer (FFmpeg)", kind="local",
            capabilities=["image_to_video", "camera_control", "parallax_motion",
                          "lighting_grade", "depth_of_field", "transitions"],
            cost_per_second_usd=0.0, max_seconds_per_clip=20.0,
            resolutions=["720x1280", "1080x1920", "1280x720", "1920x1080", "1080x1080"],
            typical_latency_s=None, hardware="CPU + FFmpeg (no GPU)",
            adapter=True, status=READY if local_ok else UNAVAILABLE,
            status_detail="" if local_ok else "ffmpeg not found on PATH",
            notes="Procedural camera/parallax motion from still plates. "
                  "Not a generative model: it cannot invent new character animation.",
        ),
        ProviderRecord(
            id="flow_native", name="Flow native (open models)", kind="local",
            capabilities=["text_to_video", "image_to_video", "depth_parallax", "camera_control",
                          "super_resolution", "frame_interpolation"],
            cost_per_second_usd=0.0, max_seconds_per_clip=20.0,
            resolutions=["generates 288x512 / 512x288, upscaled x2, exported up to 1080x1920"],
            typical_latency_s=220.0, hardware="CPU with bf16 (AMX/AVX512-BF16) and >= 6 GB RAM, or a GPU",
            adapter=True, status=native_status_, status_detail=native_detail,
            notes="AnimateDiff-Lightning on DreamShaper 8 (OpenRAIL-M), Depth-Anything-V2 (Apache-2.0), "
                  "Real-ESRGAN x2 (BSD-3), optical-flow interpolation. No commercial API.",
        ),
        ProviderRecord(id="sora", name="Sora (OpenAI)", kind="hosted_api",
                       capabilities=["text_to_video", "image_to_video"],
                       credential_env="SORA_API_KEY", terms_url="https://openai.com/policies"),
        ProviderRecord(id="veo", name="Veo (Google)", kind="hosted_api",
                       capabilities=["text_to_video", "image_to_video"],
                       credential_env="VEO_API_KEY", terms_url="https://ai.google.dev/terms"),
        ProviderRecord(id="kling", name="Kling", kind="hosted_api",
                       capabilities=["text_to_video", "image_to_video"],
                       credential_env="KLING_API_KEY"),
        ProviderRecord(id="hailuo", name="Hailuo AI (MiniMax)", kind="hosted_api",
                       capabilities=["text_to_video", "image_to_video"],
                       credential_env="HAILUO_API_KEY"),
        ProviderRecord(id="runway", name="Runway", kind="hosted_api",
                       capabilities=["text_to_video", "image_to_video"],
                       credential_env="RUNWAY_API_KEY", terms_url="https://runwayml.com/terms-of-use"),
        ProviderRecord(id="ltx_video", name="LTX-Video (open weights)", kind="self_hosted",
                       capabilities=["text_to_video", "image_to_video"],
                       credential_env="LTX_VIDEO_ENDPOINT", hardware="NVIDIA GPU server"),
        ProviderRecord(id="wan", name="Wan (open weights)", kind="self_hosted",
                       capabilities=["text_to_video", "image_to_video"],
                       credential_env="WAN_ENDPOINT", hardware="NVIDIA GPU server"),
        ProviderRecord(id="hunyuan_video", name="HunyuanVideo (open weights)", kind="self_hosted",
                       capabilities=["text_to_video", "image_to_video"],
                       credential_env="HUNYUAN_VIDEO_ENDPOINT", hardware="NVIDIA GPU server (high VRAM)"),
        ProviderRecord(id="comfyui", name="ComfyUI (workflow server)", kind="self_hosted",
                       capabilities=["text_to_video", "image_to_video", "workflow"],
                       credential_env="COMFYUI_URL", hardware="GPU server running ComfyUI"),
    ]


def _apply_overrides(records: list[ProviderRecord]) -> None:
    """Operator-supplied facts (pricing, limits) from VIDEO_PROVIDER_OVERRIDES.

    Example: {"kling": {"cost_per_second_usd": 0.1, "max_seconds_per_clip": 10}}
    Only known fields are applied; nothing is invented when a key is absent.
    """
    raw = os.getenv("VIDEO_PROVIDER_OVERRIDES", "").strip()
    if not raw:
        return
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        log.warning("VIDEO_PROVIDER_OVERRIDES is not valid JSON; ignored")
        return
    allowed = {"cost_per_second_usd", "max_seconds_per_clip", "resolutions",
               "typical_latency_s", "rate_limit", "terms_url"}
    for rec in records:
        for key, value in (data.get(rec.id) or {}).items():
            if key in allowed:
                setattr(rec, key, value)


def _resolve_status(rec: ProviderRecord) -> None:
    if rec.kind == "local" or rec.id == "flow_native":
        return
    has_cred = bool(rec.credential_env and os.getenv(rec.credential_env))
    if not rec.adapter:
        rec.status = ADAPTER_MISSING
        rec.status_detail = ("Catalogued only: no adapter has been implemented and verified "
                             "against this provider's official API.")
        if has_cred:
            rec.status_detail += f" ({rec.credential_env} is set but unused.)"
    elif not has_cred:
        rec.status = NOT_CONFIGURED
        rec.status_detail = f"Set {rec.credential_env}."
    else:
        rec.status = READY


class ProviderGateway:
    """Lists providers, tracks health, and chooses one per scene."""

    def __init__(self) -> None:
        self._unhealthy: dict[str, str] = {}

    def records(self) -> list[ProviderRecord]:
        recs = _catalogue()
        _apply_overrides(recs)
        for rec in recs:
            _resolve_status(rec)
            if rec.id in self._unhealthy and rec.status == READY:
                rec.status = UNAVAILABLE
                rec.status_detail = self._unhealthy[rec.id]
        return recs

    def get(self, provider_id: str) -> ProviderRecord | None:
        return next((r for r in self.records() if r.id == provider_id), None)

    # Health is tracked in-process: a provider that just failed is skipped
    # until mark_healthy() (or a restart) so retries fall back instead of
    # hammering a down service.
    def mark_unhealthy(self, provider_id: str, reason: str) -> None:
        self._unhealthy[provider_id] = reason[:300]

    def mark_healthy(self, provider_id: str) -> None:
        self._unhealthy.pop(provider_id, None)

    def select(
        self,
        *,
        needs: list[str],
        seconds: float,
        quality: str = "final",
        budget_left_usd: float | None = None,
        preferred: str | None = None,
        exclude: set[str] | None = None,
    ) -> tuple[ProviderRecord, list[dict[str, str]]]:
        """Pick the cheapest ready provider that can do the scene.

        Returns (chosen, rejected) where rejected explains every skip.
        Raises NoEligibleProvider with the same explanations if none fits.
        """
        if quality not in QUALITY_TIERS:
            raise ValueError(f"quality must be one of {QUALITY_TIERS}")
        exclude = exclude or set()
        rejected: list[dict[str, str]] = []
        eligible: list[tuple[float, int, ProviderRecord]] = []
        for rec in self.records():
            reason = None
            if rec.id in exclude:
                reason = "excluded after failure"
            elif rec.status != READY:
                reason = f"{rec.status}: {rec.status_detail}".strip(": ")
            elif missing := [n for n in needs if n not in rec.capabilities]:
                reason = "missing capability: " + ", ".join(missing)
            elif rec.max_seconds_per_clip is not None and seconds > rec.max_seconds_per_clip:
                reason = f"clip too long ({seconds:.1f}s > {rec.max_seconds_per_clip}s)"
            elif rec.cost_per_second_usd is None:
                reason = "cost unknown: set it in VIDEO_PROVIDER_OVERRIDES before paid use"
            else:
                cost = rec.cost_per_second_usd * seconds
                if budget_left_usd is not None and cost > budget_left_usd + 1e-9:
                    reason = f"over budget (needs ${cost:.2f}, ${budget_left_usd:.2f} left)"
                else:
                    rank = 0 if rec.id == preferred else 1
                    eligible.append((rank, cost, rec))
            if reason:
                rejected.append({"provider": rec.id, "reason": reason})
        if not eligible:
            raise NoEligibleProvider(rejected)
        eligible.sort(key=lambda t: (t[0], t[1]))
        return eligible[0][2], rejected


class NoEligibleProvider(RuntimeError):
    def __init__(self, rejected: list[dict[str, str]]):
        self.rejected = rejected
        super().__init__("No provider can render this scene: " +
                         "; ".join(f"{r['provider']} ({r['reason']})" for r in rejected))


class ProviderUnavailable(RuntimeError):
    """A provider call failed in a way that justifies trying another provider."""


_gateway = ProviderGateway()


def get_gateway() -> ProviderGateway:
    return _gateway
