"""Image similarity (pure numpy, so it runs inside Blender and in the test suite)."""

import numpy as np


def _box(a: np.ndarray, k: int) -> np.ndarray:
    """Mean over every k×k window in O(pixels), via an integral image (summed-area table).

    Must be float64: the running sums reach ~pixels × 1, and float32 keeps only ~7 digits, so
    E[x²] − E[x]² (the variance) would be cancellation noise, not signal.
    """
    c = np.pad(a.astype(np.float64), ((1, 0), (1, 0))).cumsum(0).cumsum(1)
    return (c[k:, k:] - c[:-k, k:] - c[k:, :-k] + c[:-k, :-k]) / (k * k)


def ssim(x: np.ndarray, y: np.ndarray, k: int = 8, tile: int = 32) -> tuple[float, float]:
    """Structural similarity of two grayscale images in [0, 1]: (mean, worst tile).

    The worst 32×32 tile stops a small broken detail (a vanished stem) from hiding inside a
    large unchanged background, which a plain average would let through.
    """
    c1, c2 = 0.01**2, 0.03**2
    mx, my = _box(x, k), _box(y, k)
    vx = np.maximum(_box(x * x, k) - mx * mx, 0)
    vy = np.maximum(_box(y * y, k) - my * my, 0)
    cxy = _box(x * y, k) - mx * my
    m = ((2 * mx * my + c1) * (2 * cxy + c2)) / ((mx * mx + my * my + c1) * (vx + vy + c2))
    th, tw = max(m.shape[0] // tile, 1), max(m.shape[1] // tile, 1)
    t = min(tile, m.shape[0], m.shape[1])
    tiles = m[: th * t, : tw * t].reshape(th, t, tw, t).mean(axis=(1, 3))
    return float(m.mean()), float(tiles.min())
