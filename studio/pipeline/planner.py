"""Deterministic first-draft shot list: the app works without Claude, and Claude gets a start."""

from __future__ import annotations

import re

from studio.models import (
    BulletsEl,
    CameraMove,
    Card,
    CardsEl,
    Element,
    ImageEl,
    Shot,
    ShotList,
    Slide,
    StatEl,
    TitleEl,
    Transition,
)

CAMERAS: list[CameraMove] = ["dolly_in", "orbit", "pan", "push_past", "dolly_out"]
TRANSITIONS: list[Transition] = ["fade", "zoom", "slide", "fade"]
STAT = re.compile(r"^\s*([$€£]?\d[\d.,]*\s*[%xkKmMbB+]?)\s*[-:–]?\s*(.*)$")


def _shot_for(slide: Slide, n: int) -> Shot:
    title = slide.title or f"Slide {slide.index}"
    body = [b for b in slide.body if b][:6]
    stat = next((m for b in body if (m := STAT.match(b)) and len(b) < 60), None)
    elements: list[Element]

    if n == 1 or (not body and not slide.images):
        elements = [TitleEl(text=title, subtitle=body[0] if body else "", anim="build_letters")]
        visual, anim = "Title floats in a soft-lit void", "Title builds in letter by letter"
    elif slide.images:
        elements = [
            TitleEl(text=title),
            ImageEl(path=slide.images[0], caption=body[0] if body else ""),
        ]
        visual, anim = (
            "Slide image on a floating panel",
            "Panel rises into frame while camera drifts",
        )
    elif stat:
        elements = [
            TitleEl(text=title),
            StatEl(value=stat.group(1).strip(), label=stat.group(2)[:60], anim="scale_in"),
        ]
        visual, anim = "One big glowing number", "Number scales in with a glow pulse"
    elif 2 <= len(body) <= 4 and all(len(b) < 90 for b in body):
        cards = [
            Card(title=b.split(":")[0][:40], body=b.split(":", 1)[1].strip() if ":" in b else "")
            for b in body
        ]
        layout = "depth" if len(body) == 3 else "row"
        elements = [TitleEl(text=title), CardsEl(cards=cards, layout=layout, anim="fade_up")]
        visual, anim = (
            f"{len(body)} floating cards",
            "Cards reveal one by one as the camera moves past",
        )
    else:
        elements = [TitleEl(text=title), BulletsEl(items=[b[:110] for b in body], anim="fade_up")]
        visual, anim = "Clean list on a dark stage", "Points rise in one at a time"

    return Shot(
        index=slide.index,
        slide=slide.index,
        message=title,
        visual=visual,
        animation=anim,
        camera=CAMERAS[(slide.index - 1) % len(CAMERAS)],
        elements=elements,
        transition=TRANSITIONS[(slide.index - 1) % len(TRANSITIONS)],
    )


def draft_shot_list(slides: list[Slide]) -> ShotList:
    return ShotList(shots=[_shot_for(s, s.index) for s in slides])


def shot_list_markdown(shots: ShotList, slides: list[Slide]) -> str:
    titles = {s.index: s.title for s in slides}
    lines = ["# Shot list", ""]
    for s in shots.shots:
        lines += [
            f"## Shot {s.index:02d}: {titles.get(s.slide) or s.message}",
            f"- **Key message:** {s.message}",
            f"- **Visual:** {s.visual}",
            f"- **Animation:** {s.animation} (camera: `{s.camera}`)",
            f"- **Elements:** {', '.join(e.type for e in s.elements)}",
            f"- **Transition out:** `{s.transition}`",
            "",
        ]
    return "\n".join(lines)
