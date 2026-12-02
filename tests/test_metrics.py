import importlib.util
from pathlib import Path

import numpy as np

_spec = importlib.util.spec_from_file_location(
    "metrics", Path(__file__).parents[1] / "blender" / "lib" / "metrics.py"
)
metrics = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(metrics)  # type: ignore[union-attr]


def scene(h: int = 540, w: int = 960) -> np.ndarray:
    """A bright, textured, full-size frame: the case where float32 sums lost all precision."""
    yy, xx = np.mgrid[0:h, 0:w]
    return 0.6 + 0.3 * np.sin(xx / 7.0) * np.cos(yy / 11.0)


def test_identical_images_score_one() -> None:
    mean, worst = metrics.ssim(scene(), scene())
    assert abs(mean - 1) < 1e-9 and abs(worst - 1) < 1e-9


def test_scores_stay_in_range_on_full_size_frames() -> None:
    rng = np.random.default_rng(0)
    noisy = scene() + rng.normal(0, 0.02, scene().shape)
    mean, worst = metrics.ssim(scene(), noisy)
    assert 0 < worst <= mean < 1


def test_small_local_damage_shows_in_worst_tile_not_mean() -> None:
    damaged = scene()
    damaged[100:130, 200:230] = 0.0  # a 30×30 patch goes black (a lost detail)
    mean, worst = metrics.ssim(scene(), damaged)
    assert mean > 0.98  # the average barely notices...
    assert worst < 0.5  # ...the worst tile does


def test_flat_backdrop_regression() -> None:
    """Renders are mostly flat backdrop. With float32 sums this near-identical pair scored
    mean 1.076 (impossible) and worst tile 0.25, so good optimizations were rejected."""
    a = np.full((540, 960), 0.8)
    a[200:340, 400:560] = 0.1
    b = a + np.random.default_rng(1).normal(0, 0.002, a.shape)
    mean, worst = metrics.ssim(a, b)
    assert mean <= 1 and worst > 0.98
