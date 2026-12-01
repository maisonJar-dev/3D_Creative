"""PowerPoint -> slides_data/ (slides.json + image files)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE
from pptx.shapes.base import BaseShape

from studio.models import Slide


def _walk(shapes: object) -> Iterator[BaseShape]:
    for shape in shapes:  # type: ignore[attr-defined]
        if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
            yield from _walk(shape.shapes)
        else:
            yield shape


def extract_deck(pptx: Path, out_dir: Path, project_root: Path) -> list[Slide]:
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("slide_*_img_*"):
        old.unlink()

    slides: list[Slide] = []
    for i, s in enumerate(Presentation(str(pptx)).slides, start=1):
        title_shape = s.shapes.title
        title = title_shape.text_frame.text.strip() if title_shape is not None else ""
        body: list[str] = []
        images: list[str] = []
        for shape in _walk(s.shapes):
            if title_shape is not None and shape.shape_id == title_shape.shape_id:
                continue
            if shape.has_text_frame:
                body += [p.text.strip() for p in shape.text_frame.paragraphs if p.text.strip()]
            elif getattr(shape, "has_table", False) and shape.has_table:
                for row in shape.table.rows:
                    cells = [c.text.strip() for c in row.cells if c.text.strip()]
                    if cells:
                        body.append(" | ".join(cells))
            if shape.shape_type == MSO_SHAPE_TYPE.PICTURE:
                img = shape.image
                dest = out_dir / f"slide_{i:02d}_img_{len(images) + 1}.{img.ext}"
                dest.write_bytes(img.blob)
                images.append(dest.relative_to(project_root).as_posix())
        notes = ""
        if s.has_notes_slide and s.notes_slide.notes_text_frame is not None:
            notes = s.notes_slide.notes_text_frame.text.strip()
        if not title and body:
            title, body = body[0], body[1:]
        slides.append(Slide(index=i, title=title, body=body, notes=notes, images=images))
    return slides
