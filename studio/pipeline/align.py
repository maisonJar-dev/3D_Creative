"""Transcript + slides -> slide boundaries.

Strategy:
1. If the speaker said "next" exactly (slides - 1) times, cut right after each "next".
2. Otherwise segment the word stream into contiguous, in-order chunks (one per slide) that best
   match each slide's vocabulary. This is a classic 1-D segmentation DP made O(slides x words)
   with prefix sums and a running max. Pauses and stray "next"s add a bonus for cutting there.
"""

from __future__ import annotations

import math
import re
from collections import Counter

from studio.models import Slide, SlideTiming, Timing, Transcript, Word

STOPWORDS = frozenset(
    """a an and are as at be but by for from has have i in is it its of on or so that the this to
    was we were will with you your our us they them their there here what which who how why can
    do does just like um uh okay ok then now also about into over more very""".split()  # noqa: SIM905
)
NEXT_BONUS = 5.0
PAUSE_BONUS_PER_SECOND = 1.0


def _norm(token: str) -> str:
    t = token.lower().strip("'")
    if t.endswith("'s"):
        t = t[:-2]
    if len(t) > 4 and t.endswith("s") and not t.endswith("ss"):
        t = t[:-1]
    return t


def tokens(text: str) -> list[str]:
    out = [_norm(t) for t in re.findall(r"[A-Za-z0-9']+", text)]
    return [t for t in out if len(t) > 1 and t not in STOPWORDS]


def _is_next(w: Word) -> bool:
    return re.sub(r"[^a-z]", "", w.word.lower()) == "next"


def _gap_time(words: list[Word], k: int) -> float:
    """Cut time between word k-1 and word k."""
    return (words[k - 1].end + words[k].start) / 2


def _segment(words: list[Word], slides: list[Slide]) -> list[int]:
    """Return the start word index of slides 2..n."""
    n_slides, n_words = len(slides), len(words)
    vocab = [Counter(tokens(f"{s.title} {' '.join(s.body)} {s.notes}")) for s in slides]
    df = Counter(t for v in vocab for t in v)
    idf = {t: math.log(1 + n_slides / c) for t, c in df.items()}

    word_tokens = [tokens(w.word) for w in words]
    prefix = [[0.0] * (n_words + 1) for _ in range(n_slides)]
    for i, toks in enumerate(word_tokens):
        raw = [sum(idf[t] for t in toks if t in vocab[j]) for j in range(n_slides)]
        mean = sum(raw) / n_slides
        for j in range(n_slides):
            prefix[j][i + 1] = prefix[j][i] + raw[j] - mean

    bonus = [0.0] * (n_words + 1)
    for k in range(1, n_words):
        gap = max(0.0, words[k].start - words[k - 1].end)
        bonus[k] = PAUSE_BONUS_PER_SECOND * min(gap, 2.0) + (
            NEXT_BONUS if _is_next(words[k - 1]) else 0
        )

    m = max(1, n_words // (n_slides * 4))
    neg = -math.inf
    dp = [[neg] * (n_words + 1) for _ in range(n_slides)]
    back = [[0] * (n_words + 1) for _ in range(n_slides)]
    for i in range(m, n_words + 1):
        dp[0][i] = prefix[0][i]
    for j in range(1, n_slides):
        best, best_k = neg, 0
        k = j * m
        for i in range((j + 1) * m, n_words + 1):
            while k <= i - m:
                cand = dp[j - 1][k] - prefix[j][k] + bonus[k]
                if cand > best:
                    best, best_k = cand, k
                k += 1
            if best > neg:
                dp[j][i] = prefix[j][i] + best
                back[j][i] = best_k

    starts: list[int] = []
    i = n_words
    for j in range(n_slides - 1, 0, -1):
        i = back[j][i]
        starts.append(i)
    return starts[::-1]


def _proportional(slides: list[Slide], duration: float) -> list[float]:
    weights = [
        max(len(tokens(s.notes + " " + s.title + " " + " ".join(s.body))), 1) for s in slides
    ]
    total, acc, cuts = sum(weights), 0.0, []
    for w in weights[:-1]:
        acc += w
        cuts.append(duration * acc / total)
    return cuts


def timing_from_cuts(cuts: list[float], duration: float, fps: int, method: str) -> Timing:
    """Cut times (n-1 seconds) -> frame-exact timing whose frames sum to the audio length."""
    total = round(duration * fps)
    n = len(cuts) + 1
    if total < n:
        raise ValueError(f"Audio is {duration:.2f}s; too short for {n} slides")
    frames = [0, *(round(c * fps) for c in sorted(cuts)), total]
    for i in range(1, n):
        frames[i] = max(frames[i], frames[i - 1] + 1)
    for i in range(n - 1, 0, -1):
        frames[i] = min(frames[i], frames[i + 1] - 1)
    slides = [
        SlideTiming(
            slide=i + 1,
            start=frames[i] / fps,
            end=frames[i + 1] / fps if i + 1 < n else duration,
            start_frame=frames[i],
            end_frame=frames[i + 1],
        )
        for i in range(n)
    ]
    return Timing(fps=fps, duration=duration, total_frames=total, method=method, slides=slides)


def align(transcript: Transcript, slides: list[Slide], fps: int) -> Timing:
    if not slides:
        raise ValueError("No slides to align")
    words, n = transcript.words, len(slides)
    if n == 1:
        return timing_from_cuts([], transcript.duration, fps, "single-slide")
    if len(words) < n:
        return timing_from_cuts(
            _proportional(slides, transcript.duration),
            transcript.duration,
            fps,
            "proportional (too few words)",
        )
    next_idx = [i for i, w in enumerate(words) if _is_next(w) and i + 1 < len(words)]
    if len(next_idx) == n - 1:
        cuts = [_gap_time(words, i + 1) for i in next_idx]
        return timing_from_cuts(cuts, transcript.duration, fps, "next-markers")
    cuts = [_gap_time(words, k) for k in _segment(words, slides)]
    return timing_from_cuts(cuts, transcript.duration, fps, "content-match")
