"""Filesystem-backed project storage. One folder per deck; the folder is the database."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel

from studio.models import ProjectMeta, ShotList, Slide, Style, Timing, Transcript

M = TypeVar("M", bound=BaseModel)

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
AUDIO_EXTS = (".wav", ".mp3", ".m4a", ".flac", ".ogg")
VIDEO_EXTS = (".mp4", ".mov", ".mkv", ".webm")
MEDIA_VIDEO = (".mp4", ".webm", ".gif", ".mov")
MEDIA_IMAGE = (".png", ".jpg", ".jpeg", ".webp")
UPLOAD_KINDS = {"deck": (".pptx",), "audio": AUDIO_EXTS, "video": VIDEO_EXTS}


class ProjectError(ValueError):
    pass


def slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9_-]+", "-", name.strip().lower()).strip("-")
    if not NAME_RE.match(slug):
        raise ProjectError(f"Invalid project name: {name!r}")
    return slug


class Project:
    """Typed access to one project's files. Knows paths, not pipeline logic."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.name = root.name

    # ---- paths ----
    @property
    def deck(self) -> Path:
        return self.root / "presentation.pptx"

    @property
    def slides_dir(self) -> Path:
        return self.root / "slides_data"

    @property
    def slides_json(self) -> Path:
        return self.slides_dir / "slides.json"

    @property
    def style_json(self) -> Path:
        return self.root / "style.json"

    @property
    def shots_json(self) -> Path:
        return self.root / "shots.json"

    @property
    def shot_list_md(self) -> Path:
        return self.root / "shot_list.md"

    @property
    def transcript_json(self) -> Path:
        return self.root / "transcript.json"

    @property
    def timing_json(self) -> Path:
        return self.root / "timing.json"

    @property
    def blend(self) -> Path:
        return self.root / "project.blend"

    @property
    def previews_dir(self) -> Path:
        return self.root / "previews"

    @property
    def render_dir(self) -> Path:
        return self.root / "render"

    @property
    def preview_mp4(self) -> Path:
        return self.root / "preview.mp4"

    @property
    def final_mp4(self) -> Path:
        return self.root / "final.mp4"

    @property
    def chat_json(self) -> Path:
        return self.root / "chat.json"

    @property
    def meta_json(self) -> Path:
        return self.root / "project.json"

    @property
    def assets_dir(self) -> Path:
        return self.root / "assets"

    @property
    def live_json(self) -> Path:
        return self.root / ".live.json"

    def find_input(self, kind: str) -> Path | None:
        if kind == "deck":
            return self.deck if self.deck.exists() else None
        stem = "voiceover" if kind == "audio" else "video"
        for ext in UPLOAD_KINDS[kind]:
            p = self.root / f"{stem}{ext}"
            if p.exists():
                return p
        return None

    def resolve(self, rel: str) -> Path:
        """Resolve a project-relative path, refusing anything that escapes the project."""
        target = (self.root / rel).resolve()
        if not target.is_relative_to(self.root.resolve()):
            raise ProjectError(f"Path escapes project: {rel}")
        return target

    # ---- typed read/write ----
    def read(self, path: Path, model: type[M]) -> M | None:
        if not path.exists():
            return None
        return model.model_validate_json(path.read_text())

    def write(self, path: Path, value: BaseModel) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(value.model_dump_json(indent=2))
        tmp.replace(path)

    def slides(self) -> list[Slide]:
        if not self.slides_json.exists():
            return []
        return [Slide.model_validate(s) for s in json.loads(self.slides_json.read_text())]

    def write_slides(self, slides: Iterable[Slide]) -> None:
        self.slides_dir.mkdir(parents=True, exist_ok=True)
        self.slides_json.write_text(json.dumps([s.model_dump() for s in slides], indent=2))

    def style(self) -> Style | None:
        return self.read(self.style_json, Style)

    def shots(self) -> ShotList | None:
        return self.read(self.shots_json, ShotList)

    def transcript(self) -> Transcript | None:
        return self.read(self.transcript_json, Transcript)

    def timing(self) -> Timing | None:
        return self.read(self.timing_json, Timing)

    def meta(self) -> ProjectMeta:
        return self.read(self.meta_json, ProjectMeta) or ProjectMeta(name=self.name)

    def save_meta(self, meta: ProjectMeta) -> None:
        self.write(self.meta_json, meta)

    def save_upload(self, kind: str, filename: str, chunks: Iterable[bytes]) -> Path:
        if kind == "asset":  # any extra file: logos, images, notes, for the agent to use
            name = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(filename).name).lstrip(".")
            if not name:
                raise ProjectError("Missing file name")
            self.assets_dir.mkdir(exist_ok=True)
            return _write_chunks(self.assets_dir / name, chunks)
        exts = UPLOAD_KINDS.get(kind)
        if exts is None:
            raise ProjectError(f"Unknown upload kind: {kind}")
        ext = Path(filename).suffix.lower()
        if ext not in exts:
            raise ProjectError(
                f"{kind} must be one of {', '.join(exts)}; got {ext or 'no extension'}"
            )
        old = self.find_input(kind)
        if old and kind != "deck":
            old.unlink()
        dest = (
            self.deck
            if kind == "deck"
            else self.root / (("voiceover" if kind == "audio" else "video") + ext)
        )
        return _write_chunks(dest, chunks)

    def media(self) -> list[Path]:
        """Videos and pictures worth showing in the Output tab, newest first: the preview/final
        videos plus anything rendered under renders/ (sketches, turntables, comparisons).
        Frame sequences are skipped: a folder with more than a few images is raw frames."""
        found = [f for f in (self.preview_mp4, self.final_mp4) if f.exists()]
        renders = self.root / "renders"
        if renders.is_dir():
            for f in renders.rglob("*"):
                ext = f.suffix.lower()
                if f.name.startswith(("_", ".")) or ".part" in f.name or not f.is_file():
                    continue
                if _is_scratch(f.relative_to(renders)):
                    continue
                if ext in MEDIA_VIDEO or (ext in MEDIA_IMAGE and _few_images(f.parent)):
                    found.append(f)
        return sorted(found, key=lambda f: f.stat().st_mtime, reverse=True)

    def cover(self) -> Path | None:
        """The picture that stands for the project: the first shot's still, else the newest
        render (a video's first frame is taken by the caller), else nothing."""
        stills = sorted(self.previews_dir.glob("shot_*.png"))
        if stills:
            return stills[0]
        media = self.media()
        return media[0] if media else None

    def status(self) -> dict[str, object]:
        meta = self.meta()
        shots = self.shots()
        return {
            "name": self.name,
            "inputs": {k: (p.name if (p := self.find_input(k)) else None) for k in UPLOAD_KINDS},
            "extracted": self.slides_json.exists(),
            "slide_count": len(self.slides()),
            "has_style": self.style_json.exists(),
            "shot_count": len(shots.shots) if shots else 0,
            "shot_list_approved": meta.shot_list_approved,
            "has_timing": self.timing_json.exists(),
            "built": self.blend.exists(),
            "stills": sorted(p.name for p in self.previews_dir.glob("shot_*.png")),
            "preview": self.preview_mp4.exists(),
            "preview_approved": meta.preview_approved,
            "final": self.final_mp4.exists(),
            "video_mode": meta.video_mode,
            "assets": sorted(p.name for p in self.assets_dir.glob("*") if p.is_file()),
        }


def _is_scratch(rel: Path) -> bool:
    """Working files of sketch/optimize/go: frame folders and the optimizer's test renders.
    Their results (the .mp4s, compare.png, alt_*.png) are what the user wants to see."""
    folders = rel.parts[:-1]
    if any(part.endswith((".sketch", ".render")) for part in folders):
        return True
    return any(part.endswith(".optimize") for part in folders[:-1])  # deeper than the .optimize/


def _few_images(folder: Path, limit: int = 6) -> bool:
    count = 0
    for f in folder.iterdir():
        if f.suffix.lower() in MEDIA_IMAGE:
            count += 1
            if count > limit:
                return False
    return True


def _write_chunks(dest: Path, chunks: Iterable[bytes]) -> Path:
    tmp = dest.with_suffix(dest.suffix + ".part")
    with tmp.open("wb") as f:
        for chunk in chunks:
            f.write(chunk)
    tmp.replace(dest)
    return dest


class ProjectStore:
    def __init__(self, root: Path) -> None:
        self.root = root
        root.mkdir(parents=True, exist_ok=True)

    def list(self) -> list[str]:
        return sorted(p.name for p in self.root.iterdir() if p.is_dir() and NAME_RE.match(p.name))

    def create(self, name: str) -> Project:
        slug = slugify(name)
        path = self.root / slug
        if path.exists():
            raise ProjectError(f"Project {slug!r} already exists")
        path.mkdir(parents=True)
        project = Project(path)
        project.save_meta(ProjectMeta(name=slug))
        return project

    def get(self, name: str) -> Project:
        if not NAME_RE.match(name) or not (self.root / name).is_dir():
            raise ProjectError(f"No project named {name!r}")
        return Project(self.root / name)
