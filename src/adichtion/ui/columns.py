"""One stroke per column of device pixels: what the line through the samples covers there (Qt-free).

A plot with more samples than pixels is right in one way only: every column of pixels shows the stretch from the lowest
to the highest point the line through the samples reaches inside it.  The functions here work that out, from the
samples or from min/max cells much narrower than a column, on a grid of columns that belongs to the zoom
(:class:`PixelGrid`), not to the view: a stretch of the recording gives the same strokes in every pass made at that
zoom, so nothing shimmers when the view moves.

Times are relative to the grid's phase, ``part`` is ``(k, low, high)``: the numbers of the columns one record covers and
the two ends of its stroke in each.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Callable, Optional

import numpy as np

CELLS_PER_COLUMN = 8            # a min/max cell counts as part of the column it begins in, so it has to be this much narrower
_EPS = 1e-6                     # columns and samples; rounding in the times is far below it

Part = tuple[np.ndarray, np.ndarray, np.ndarray]


@dataclass(frozen=True)
class PixelGrid:
    """Columns ``column_s`` seconds wide: column ``k`` covers the file times from ``phase + k * column_s`` up to the next
    one's start.  ``first`` and ``count`` say which of them are meant (:meth:`over`)."""

    column_s: float
    phase: float
    first: int = 0
    count: int = 1

    def over(self, a: float, b: float) -> "PixelGrid":
        """The same grid, the columns that cover file times ``[a, b]``."""
        k0 = int(np.floor((a - self.phase) / self.column_s + _EPS))
        k1 = int(np.ceil((b - self.phase) / self.column_s - _EPS))
        return replace(self, first=k0, count=max(1, k1 - k0))

    @property
    def stop(self) -> int:
        """One past the last column."""
        return self.first + self.count

    @property
    def span(self) -> tuple[float, float]:
        """The file times the columns cover."""
        return self.phase + self.first * self.column_s, self.phase + self.stop * self.column_s


def _in_order(convert: Callable[[np.ndarray], np.ndarray], lo: np.ndarray, hi: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    a, b = convert(lo), convert(hi)
    return np.minimum(a, b), np.maximum(a, b)           # a negative slope swaps them


def from_samples(read: Callable[[int, int], np.ndarray], convert: Callable[[np.ndarray], np.ndarray], start: float,
                 rate: float, n: int, grid: PixelGrid) -> Optional[Part]:
    """The part of a record that begins at ``start`` (relative to the phase) and holds ``n`` samples at ``rate`` Hz:
    for every column the lowest and the highest of its samples and of the line's height at its two borders, which is
    what makes neighbouring strokes meet.  ``read(i, j)`` gives stored samples ``[i, j)``, ``convert`` turns them into
    the values drawn (a linear conversion, so it can wait until the strokes are found)."""
    w = grid.column_s
    k0 = max(grid.first, int(np.floor(start / w)))
    k1 = min(grid.stop, int(np.ceil((start + n / rate) / w)) + 1)
    if k1 <= k0 or n <= 0:
        return None
    k = np.arange(k0, k1 + 1)                                           # the borders, one more than the columns
    at = (k * w - start) * rate                                         # ...in samples
    m = np.clip(np.ceil(at - _EPS), 0, n).astype(np.int64)              # the samples before each border
    first, last = max(0, int(m[0]) - 1), min(n, int(m[-1]) + 1)
    raw = read(first, last)
    have = len(raw)
    if not have:
        return None
    low, high = (np.fmin, np.fmax) if raw.dtype.kind == "f" else (np.minimum, np.maximum)
    after, before = np.clip(m - first, 0, have - 1), np.clip(m - first - 1, 0, have - 1)
    with np.errstate(invalid="ignore", over="ignore"):                  # NaN and infinities are data here
        height = raw[before] + (raw[after].astype(np.float64) - raw[before]) * np.clip(at - (m - 1), 0.0, 1.0)
        lo, hi = low(height[:-1], height[1:]), high(height[:-1], height[1:])
        full = (m[1:] > m[:-1]) & (m[:-1] - first < have)               # the columns with samples of their own
        begin = (m[:-1] - first)[full]
        if len(begin):
            end = min(have, int(m[1:][full][-1]) - first)
            lo[full] = low(lo[full], low.reduceat(raw[:end], begin))
            hi[full] = high(hi[full], high.reduceat(raw[:end], begin))
        lo, hi = _in_order(convert, lo, hi)
    ok = (k[1:] * w > start) & (k[:-1] * w <= start + (n - 1) / rate) & np.isfinite(lo) & np.isfinite(hi)
    return k[:-1][ok], lo[ok], hi[ok]


def from_cells(begin: np.ndarray, lo: np.ndarray, hi: np.ndarray, convert: Callable[[np.ndarray], np.ndarray],
               grid: PixelGrid) -> Optional[Part]:
    """The same from min/max cells in order of time, each ``1 / CELLS_PER_COLUMN`` of a column wide or less and given to
    the column it begins in (``begin``, relative to the phase).  Cells of NaN hold nothing."""
    if not len(begin):
        return None
    k = np.clip(np.floor(begin / grid.column_s + _EPS), grid.first, grid.stop - 1).astype(np.int64)
    at = np.flatnonzero(np.diff(k, prepend=k[0] - 1))
    lo, hi = _in_order(convert, np.fmin.reduceat(lo, at).astype(np.float64), np.fmax.reduceat(hi, at).astype(np.float64))
    k = k[at]
    ok = np.isfinite(lo) & np.isfinite(hi)
    return _meet(k[ok], lo[ok], hi[ok])


def _meet(k: np.ndarray, lo: np.ndarray, hi: np.ndarray) -> Part:
    """Neighbouring columns whose cells do not overlap meet half way: the line between them crosses the border
    somewhere, and a steep flank would otherwise be drawn with holes in it."""
    near = np.flatnonzero(np.diff(k) == 1)
    up, down = near[lo[near + 1] > hi[near]], near[hi[near + 1] < lo[near]]
    middle_up, middle_down = (hi[up] + lo[up + 1]) / 2, (lo[down] + hi[down + 1]) / 2
    lo, hi = lo.copy(), hi.copy()
    hi[up] = np.maximum(hi[up], middle_up)
    lo[up + 1] = np.minimum(lo[up + 1], middle_up)
    lo[down] = np.minimum(lo[down], middle_down)
    hi[down + 1] = np.maximum(hi[down + 1], middle_down)
    return k, lo, hi


def curve(parts: list[Optional[Part]], grid: PixelGrid) -> tuple[np.ndarray, np.ndarray]:
    """``(x, y)`` of the strokes in the form every envelope has: the middle of each column twice, with the low end and
    then the high end, and a NaN between records."""
    held = [p for p in parts if p is not None and len(p[0])]
    if not held:
        return np.zeros(0), np.zeros(0)
    n = sum(2 * len(p[0]) + 1 for p in held) - 1
    x, y = np.full(n, np.nan), np.full(n, np.nan)
    i = 0
    for k, lo, hi in held:
        j = i + 2 * len(k)
        x[i:j] = np.repeat(grid.phase + (k + 0.5) * grid.column_s, 2)
        y[i:j:2], y[i + 1:j:2] = lo, hi
        i = j + 1
    return x, y
