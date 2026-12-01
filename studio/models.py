"""Domain models. These JSON shapes are the contract between the agent, the UI and Blender."""

from __future__ import annotations

import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ---------- Deck ----------


class Slide(Strict):
    index: int = Field(description="1-based slide number")
    title: str = ""
    body: list[str] = Field(default_factory=list)
    notes: str = ""
    images: list[str] = Field(default_factory=list, description="Paths relative to the project")


# ---------- Style ----------


class Style(Strict):
    name: str = Field("Midnight Glow", description="Short name for this look")
    mood: str = Field("clean, minimal, modern", description="Words that describe the feel")
    background: str = "#0A0A0F"
    surface: str = Field("#161622", description="Card / panel colour")
    accent: str = "#4F8CFF"
    accent_2: str = Field("#9B6BFF", description="Secondary accent")
    text: str = "#FFFFFF"
    muted: str = Field("#9AA3B5", description="Secondary text colour")
    font: str = Field("Inter", description="Font family name or .ttf path")
    font_bold: str = Field("Inter Bold", description="Bold font family name or .ttf path")
    glow: float = Field(0.6, ge=0, le=2, description="Bloom strength; 0 disables glow")
    ambient: Literal["orbs", "grid", "rings", "none"] = Field(
        "orbs", description="Background decoration behind every shot"
    )
    camera_energy: Literal["calm", "moderate", "dynamic"] = "moderate"

    @field_validator("background", "surface", "accent", "accent_2", "text", "muted")
    @classmethod
    def _hex(cls, v: str) -> str:
        if not HEX.match(v):
            raise ValueError(f"{v!r} is not a #RRGGBB colour")
        return v.upper()


# ---------- Shots (declarative scene spec rendered by blender/lib/elements.py) ----------

EnterAnim = Literal["fade_up", "fade", "scale_in", "build_words", "build_letters", "slide_left"]


class ElementBase(Strict):
    at: float | None = Field(
        None,
        ge=0,
        description="Seconds after shot start when this element starts appearing. "
        "Omit to auto-stagger. Use the shot transcript to sync with the voice.",
    )
    anim: EnterAnim = "fade_up"


class TitleEl(ElementBase):
    type: Literal["title"] = "title"
    text: str
    subtitle: str = ""


class BulletsEl(ElementBase):
    type: Literal["bullets"] = "bullets"
    items: list[str] = Field(min_length=1, max_length=6)


class Card(Strict):
    title: str
    body: str = ""


class CardsEl(ElementBase):
    type: Literal["cards"] = "cards"
    cards: list[Card] = Field(min_length=1, max_length=4)
    layout: Literal["row", "depth"] = Field(
        "row", description="row = side by side; depth = staggered in Z so the camera passes them"
    )


class StatEl(ElementBase):
    type: Literal["stat"] = "stat"
    value: str = Field(description="Big number or short value, e.g. '42%'")
    label: str = ""


class QuoteEl(ElementBase):
    type: Literal["quote"] = "quote"
    text: str
    author: str = ""


class ImageEl(ElementBase):
    type: Literal["image"] = "image"
    path: str = Field(description="Image path relative to the project, e.g. slides_data/...")
    caption: str = ""


Element = Annotated[
    TitleEl | BulletsEl | CardsEl | StatEl | QuoteEl | ImageEl, Field(discriminator="type")
]

CameraMove = Literal["static", "dolly_in", "dolly_out", "orbit", "pan", "push_past"]
Transition = Literal["cut", "fade", "zoom", "slide"]


class Shot(Strict):
    index: int = Field(description="1-based shot number; one shot per slide")
    slide: int
    message: str = Field(description="The one key message of this shot")
    visual: str = Field(description="The 3D visual idea, in words")
    animation: str = Field(description="The one main animation, in words")
    camera: CameraMove = "dolly_in"
    elements: list[Element] = Field(min_length=1, max_length=4)
    transition: Transition = Field("fade", description="How this shot exits into the next")


class ShotList(Strict):
    shots: list[Shot]


# ---------- Audio + timing ----------


class Word(Strict):
    word: str
    start: float
    end: float


class Transcript(Strict):
    duration: float
    language: str = ""
    words: list[Word]


class SlideTiming(Strict):
    slide: int
    start: float
    end: float
    start_frame: int
    end_frame: int = Field(description="Exclusive")

    @property
    def frames(self) -> int:
        return self.end_frame - self.start_frame


class Timing(Strict):
    fps: int
    duration: float
    total_frames: int
    method: str
    slides: list[SlideTiming]


# ---------- Project bookkeeping ----------

VideoMode = Literal["none", "pip"]


class ProjectMeta(Strict):
    name: str
    shot_list_approved: bool = False
    preview_approved: bool = False
    video_mode: VideoMode = "pip"
    final_seconds_per_frame: float | None = None
