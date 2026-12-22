"""Storyboard model: the single source of truth for a video project.

Idea → Script → Storyboard → Characters → Scenes → … all read and write this
shape. It is validated on every write so a bad scene fails early, not after
minutes of rendering.
"""
from __future__ import annotations

import hashlib
import json
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

CameraMove = Literal["static", "pan", "tilt", "zoom_in", "zoom_out", "dolly_in",
                     "dolly_out", "tracking", "orbit", "close_up", "wide_shot"]
Lighting = Literal["natural", "golden_hour", "night", "neon", "cinematic_teal_orange",
                   "low_key", "high_key"]
Transition = Literal["cut", "fade", "dissolve", "slideleft", "slideright", "circleopen", "fadeblack"]
CharacterMotion = Literal["none", "walk_in_left", "walk_in_right", "walk_across", "bob", "rise"]
Format = Literal["cinematic", "anime", "series", "product_ad", "shorts"]
Aspect = Literal["9:16", "16:9", "1:1"]

ASPECT_SIZES = {
    "preview": {"9:16": (720, 1280), "16:9": (1280, 720), "1:1": (720, 720)},
    "final": {"9:16": (1080, 1920), "16:9": (1920, 1080), "1:1": (1080, 1080)},
}


class SceneCharacter(BaseModel):
    character_id: str = Field(..., min_length=1, max_length=64)
    motion: CharacterMotion = "none"
    x: float = Field(0.5, ge=0.0, le=1.0)      # horizontal anchor (fraction of width)
    scale: float = Field(0.45, gt=0.05, le=1.5)  # character height / frame height


class Scene(BaseModel):
    id: str = Field(..., pattern=r"^[a-z0-9_-]{1,40}$")
    title: str = Field(..., min_length=1, max_length=120)
    seconds: float = Field(6.0, ge=1.5, le=20.0)
    plate: str = Field(..., min_length=1, max_length=200)  # background asset name
    camera: CameraMove = "static"
    camera_strength: float = Field(1.0, ge=0.1, le=2.0)
    depth_of_field: bool = False
    lighting: Lighting = "natural"
    flicker: bool = False                    # animated light source (lantern, fire)
    characters: list[SceneCharacter] = Field(default_factory=list, max_length=4)
    narration: str = Field("", max_length=600)
    caption: str = Field("", max_length=200)
    sfx: list[Literal["wind", "chime", "rumble", "none"]] = Field(default_factory=list, max_length=3)
    transition_out: Transition = "dissolve"
    needs: list[str] = Field(default_factory=lambda: ["image_to_video", "camera_control"])


class Storyboard(BaseModel):
    title: str = Field(..., min_length=1, max_length=160)
    logline: str = Field("", max_length=500)
    language: Literal["ar", "en"] = "ar"
    format: Format = "cinematic"
    aspect: Aspect = "9:16"
    transition_seconds: float = Field(0.6, ge=0.0, le=2.0)
    scenes: list[Scene] = Field(..., min_length=1, max_length=40)

    @field_validator("scenes")
    @classmethod
    def _unique_ids(cls, scenes: list[Scene]) -> list[Scene]:
        ids = [s.id for s in scenes]
        if len(ids) != len(set(ids)):
            raise ValueError("scene ids must be unique")
        return scenes

    @model_validator(mode="after")
    def _transitions_fit(self) -> "Storyboard":
        shortest = min(s.seconds for s in self.scenes)
        if len(self.scenes) > 1 and self.transition_seconds >= shortest / 2:
            raise ValueError("transition_seconds must be under half the shortest scene")
        return self

    def total_seconds(self) -> float:
        """Running time after cross-fades overlap neighbouring scenes."""
        overlaps = max(0, len(self.scenes) - 1) * self.transition_seconds
        return round(sum(s.seconds for s in self.scenes) - overlaps, 3)

    def character_ids(self) -> set[str]:
        return {c.character_id for s in self.scenes for c in s.characters}


def scene_cache_key(scene: Scene, *, provider_id: str, quality: str, aspect: str,
                    asset_hashes: dict[str, str], engine_version: str) -> str:
    """Same inputs → same clip. Used to skip duplicate renders."""
    payload = {
        "scene": scene.model_dump(exclude={"narration", "caption", "sfx", "transition_out", "title"}),
        "provider": provider_id, "quality": quality, "aspect": aspect,
        "assets": dict(sorted(asset_hashes.items())), "engine": engine_version,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
