import asyncio

import pytest

from studio.models import ShotList, Style, TitleEl
from studio.pipeline.reporter import NullReporter
from studio.pipeline.service import PREVIEW, Pipeline, PipelineError
from studio.projects import Project

from .conftest import make_tone, needs_blender, needs_ffmpeg


def test_extract_reads_titles_body_and_notes(project: Project, pipeline: Pipeline) -> None:
    slides = pipeline.extract(project)
    assert [s.title for s in slides] == ["Robots That Learn", "Three Pillars", "Results"]
    assert slides[1].body[0] == "Simulation: MuJoCo physics"
    assert "pillars" in slides[1].notes
    assert project.slides_json.exists()


def test_draft_plan_writes_one_shot_per_slide(project: Project, pipeline: Pipeline) -> None:
    pipeline.extract(project)
    shots = pipeline.draft_plan(project)
    assert [s.slide for s in shots.shots] == [1, 2, 3]
    assert shots.shots[1].elements[1].type == "cards"
    assert shots.shots[2].elements[1].type == "stat"
    assert project.shot_list_md.read_text().startswith("# Shot list")
    assert project.style() == Style()


def test_save_shots_rejects_missing_slides(project: Project, pipeline: Pipeline) -> None:
    pipeline.extract(project)
    shots = pipeline.draft_plan(project)
    with pytest.raises(PipelineError, match="one shot per slide"):
        pipeline.save_shots(project, ShotList(shots=shots.shots[:2]))


def test_saving_shots_resets_approval(project: Project, pipeline: Pipeline) -> None:
    pipeline.extract(project)
    shots = pipeline.draft_plan(project)
    pipeline.approve(project, "shot_list")
    assert project.meta().shot_list_approved
    shots.shots[0].elements = [TitleEl(text="New title")]
    pipeline.save_shots(project, shots)
    assert not project.meta().shot_list_approved


def test_style_rejects_bad_colours() -> None:
    with pytest.raises(ValueError):
        Style(accent="blue-ish")


def test_final_requires_approved_preview(project: Project, pipeline: Pipeline) -> None:
    pipeline.extract(project)
    pipeline.draft_plan(project)
    make_tone(project.root / "voiceover.wav", 6)
    asyncio.run(pipeline.compute_timing(project, NullReporter()))
    with pytest.raises(PipelineError, match="Approve the preview"):
        asyncio.run(pipeline.render(project, "final", NullReporter()))


@needs_ffmpeg
def test_timing_uses_audio_length_and_next_markers(project: Project, pipeline: Pipeline) -> None:
    pipeline.extract(project)
    make_tone(project.root / "voiceover.wav", 6)
    timing = asyncio.run(pipeline.compute_timing(project, NullReporter()))
    assert timing.method == "next-markers"
    assert timing.total_frames == 180
    assert len(timing.slides) == 3


@needs_blender
@needs_ffmpeg
def test_preview_render_is_in_sync_and_cached(project: Project, pipeline: Pipeline) -> None:
    pipeline.extract(project)
    pipeline.draft_plan(project)
    make_tone(project.root / "voiceover.wav", 6)
    asyncio.run(pipeline.compute_timing(project, NullReporter()))

    out = asyncio.run(pipeline.render(project, "preview", NullReporter()))
    assert out == project.preview_mp4
    v = pipeline.media.duration(out, "v:0")
    assert abs(v - 6.0) <= 1 / 30 + 1e-3

    # Nothing changed: Blender's fingerprint plan says no frame needs rendering.
    assert set(asyncio.run(pipeline.plan(project, "preview")).values()) == {0}

    # Rename shot 2's third card: frames before that card fades in are untouched.
    shots = project.shots()
    assert shots is not None
    shots.shots[1].elements[1].cards[2].title = "Deploy"  # type: ignore[union-attr]
    pipeline.save_shots(project, shots)
    plan = asyncio.run(pipeline.plan(project, "preview"))
    timing = project.timing()
    assert timing is not None
    shot2_rendered = len(range(1, timing.slides[1].frames + 1, PREVIEW.step))
    assert plan[1] == 0 and plan[3] == 0
    assert 0 < plan[2] < shot2_rendered  # only frames where the third card is visible
