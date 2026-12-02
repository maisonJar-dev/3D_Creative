from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from pptx import Presentation

from studio.config import get_settings
from studio.models import Transcript, Word
from studio.pipeline.blender import BlenderRunner
from studio.pipeline.media import Media
from studio.pipeline.reporter import Reporter
from studio.pipeline.service import Pipeline
from studio.projects import Project, ProjectStore

SLIDES = [
    ("Robots That Learn", [], "Welcome. Today: how our robots learn to walk in simulation."),
    (
        "Three Pillars",
        ["Simulation: MuJoCo physics", "Learning: PPO policies", "Transfer: sim to real"],
        "Three pillars: simulation, learning and transfer.",
    ),
    ("Results", ["94% success rate on real hardware"], "Ninety four percent success on hardware."),
]

needs_blender = pytest.mark.skipif(
    shutil.which(get_settings().blender_bin) is None, reason="Blender not installed"
)
needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")


def make_deck(path: Path) -> None:
    prs = Presentation()
    for title, body, notes in SLIDES:
        slide = prs.slides.add_slide(prs.slide_layouts[1 if body else 0])
        slide.shapes.title.text = title
        if body:
            tf = slide.placeholders[1].text_frame
            tf.text = body[0]
            for line in body[1:]:
                tf.add_paragraph().text = line
        slide.notes_slide.notes_text_frame.text = notes
    prs.save(str(path))


class FakeTranscriber:
    """Returns a scripted transcript, so timing tests don't need Whisper."""

    def __init__(self, transcript: Transcript) -> None:
        self.transcript = transcript

    def transcribe(self, audio: Path, hint: str, reporter: Reporter) -> Transcript:
        return self.transcript


def words(spec: list[tuple[str, float]]) -> list[Word]:
    return [Word(word=w, start=t, end=t + 0.3) for w, t in spec]


@pytest.fixture
def project(tmp_path: Path) -> Project:
    p = ProjectStore(tmp_path).create("test")
    make_deck(p.deck)
    return p


@pytest.fixture
def pipeline() -> Pipeline:
    s = get_settings()
    transcript = Transcript(
        duration=6.0,
        words=words(
            [
                ("welcome", 0.2),
                ("robots", 0.8),
                ("next", 1.6),
                ("three", 2.2),
                ("pillars", 2.6),
                ("simulation", 3.0),
                ("next", 3.6),
                ("ninety", 4.2),
                ("percent", 4.8),
                ("hardware", 5.3),
            ]
        ),
    )
    return Pipeline(
        s,
        FakeTranscriber(transcript),
        BlenderRunner(s.blender_bin, s.blender_scripts),
        Media(s.ffmpeg_bin, s.ffprobe_bin),
    )


def make_tone(path: Path, seconds: float) -> None:
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=220:duration={seconds}",
            str(path),
        ],
        check=True,
    )
