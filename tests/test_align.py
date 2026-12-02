from studio.models import Slide, Transcript
from studio.pipeline.align import align, timing_from_cuts

from .conftest import words

SLIDES = [
    Slide(index=1, title="Intro", notes="welcome robots learning walking"),
    Slide(index=2, title="Simulation", notes="mujoco physics engine simulation contacts"),
    Slide(index=3, title="Results", notes="ninety percent success hardware deployment"),
]


def test_next_markers_cut_after_each_next() -> None:
    t = Transcript(
        duration=9.0,
        words=words(
            [("welcome", 0.5), ("next.", 2.0), ("mujoco", 3.0), ("Next", 5.0), ("hardware", 6.0)]
        ),
    )
    timing = align(t, SLIDES, fps=30)
    assert timing.method == "next-markers"
    assert [s.start_frame for s in timing.slides] == [0, round(2.65 * 30), round(5.65 * 30)]


def test_content_match_finds_topic_changes() -> None:
    spoken = (
        [("welcome", 0.0), ("robots", 0.5), ("learning", 1.0), ("walking", 1.5)]
        + [("mujoco", 3.0), ("physics", 3.5), ("engine", 4.0), ("contacts", 4.5)]
        + [("ninety", 6.0), ("percent", 6.5), ("success", 7.0), ("hardware", 7.5)]
    )
    timing = align(Transcript(duration=8.0, words=words(spoken)), SLIDES, fps=30)
    assert timing.method == "content-match"
    assert 1.8 < timing.slides[1].start < 3.0
    assert 4.8 < timing.slides[2].start < 6.0


def test_frames_cover_audio_exactly() -> None:
    timing = timing_from_cuts([1.01, 2.49], duration=4.333, fps=30, method="manual")
    assert timing.slides[0].start_frame == 0
    assert timing.slides[-1].end_frame == timing.total_frames == round(4.333 * 30)
    assert sum(s.frames for s in timing.slides) == timing.total_frames
    assert all(
        a.end_frame == b.start_frame for a, b in zip(timing.slides, timing.slides[1:], strict=False)
    )


def test_every_slide_gets_at_least_one_frame() -> None:
    timing = timing_from_cuts([1.0, 1.0, 1.0], duration=2.0, fps=30, method="manual")
    assert all(s.frames >= 1 for s in timing.slides)


def test_too_few_words_falls_back_to_proportional() -> None:
    timing = align(Transcript(duration=6.0, words=[]), SLIDES, fps=30)
    assert timing.method.startswith("proportional")
    assert timing.total_frames == 180
