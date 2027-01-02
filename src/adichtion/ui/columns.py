"""One stroke per column of device pixels: what the line through the samples covers there (Qt-free).

A plot with more samples than pixels is right in one way only: every column of pixels shows the stretch from the lowest
to the highest point the line through the samples reaches inside it.  The functions here work that out, from the
samples or from min/max cells much narrower than a column, on a grid of columns that belongs to the zoom
(:class:`PixelGrid`), not to the view: a stretch of the recording gives the same strokes in every pass made at that
zoom, so nothing shimmers when the view moves.

Times are relative to the grid's phase, and :data:`Strokes` are four arrays ``(k, low, high, record)``: the number of the
column, the two ends of the stroke in it and the record it belongs to, in order of record and column.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Callable

import numpy as np

CELLS_PER_COLUMN = 8            # a min/max cell counts as part of the column it begins in, so it has to be this much narrower
_EPS = 1e-6                     # columns and samples; rounding in the times is far below it

Strokes = tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]
NOTHING: Strokes = np.zeros(0, dtype=np.int64), np.zeros(0), np.zeros(0), np.zeros(0, dtype=np.int64)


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


def converted(strokes: Strokes, convert: Callable[[np.ndarray], np.ndarray]) -> Strokes:
    """Strokes of stored values in the units ``convert`` gives (a linear conversion, so it can wait until they have been
    found), without those that have no end."""
    k, lo, hi, rec = strokes
    a, b = convert(lo), convert(hi)
    lo, hi = np.minimum(a, b), np.maximum(a, b)         # a negative slope swaps them
    ok = np.isfinite(lo) & np.isfinite(hi)
    return (k, lo, hi, rec) if ok.all() else (k[ok], lo[ok], hi[ok], rec[ok])


def from_samples(read: Callable[[int, int], np.ndarray], record: int, start: float, rate: float, n: int, grid: PixelGrid) -> Strokes:
    """The strokes of a record that begins at ``start`` (relative to the phase) and holds ``n`` samples at ``rate`` Hz:
    for every column the lowest and the highest of its samples and of the line's height at its two borders, which is
    what makes neighbouring strokes meet.  ``read(i, j)`` gives stored samples ``[i, j)``, and the strokes have the stored
    values."""
    w = grid.column_s
    k0 = max(grid.first, int(np.floor(start / w)))
    k1 = min(grid.stop, int(np.ceil((start + n / rate) / w)) + 1)
    if k1 <= k0 or n <= 0:
        return NOTHING
    k = np.arange(k0, k1 + 1)                                           # the borders, one more than the columns
    at = (k * w - start) * rate                                         # ...in samples
    m = np.clip(np.ceil(at - _EPS), 0, n).astype(np.int64)              # the samples before each border
    first, last = max(0, int(m[0]) - 1), min(n, int(m[-1]) + 1)
    raw = read(first, last)
    have = len(raw)
    if not have:
        return NOTHING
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
    ok = (k[1:] * w > start) & (k[:-1] * w <= start + (n - 1) / rate)
    return k[:-1][ok], lo[ok], hi[ok], np.full(np.count_nonzero(ok), record)


def from_cells(store, r0: int, r1: int, start: np.ndarray, rate: np.ndarray, pieces: tuple[np.ndarray, np.ndarray],
               count: np.ndarray, grid: PixelGrid) -> Strokes:
    """The same for a run of records at once, records ``r0`` to ``r1 - 1``, from min/max cells that are each
    ``1 / CELLS_PER_COLUMN`` of a column wide or less and given to the column they begin in.  ``start`` and ``rate`` are of
    these records; the cells come in the rows of ``store`` (:class:`~adichtion.file.ChannelSummaries`), ``pieces`` and ``count`` being
    its buckets or its finer cells.  The strokes have the stored values, each record's to be converted (:func:`converted`).

    Neighbouring columns whose cells do not overlap meet half way: the line between them crosses the border somewhere, and a
    steep flank would otherwise be drawn with holes in it.  They do not where the line is broken: with NaN at the border."""
    w, size = grid.column_s, np.diff(store.samples[r0:r1 + 1])
    with np.errstate(divide="ignore", invalid="ignore"):
        k0 = np.maximum(grid.first, np.floor(start / w)).astype(np.int64)
        k1 = np.minimum(grid.stop, np.ceil(np.where(size > 0, (start + size / rate) / w, -np.inf)) + 1)
    borders = np.where(k1 > k0, k1 - k0 + 1, 0).astype(np.int64)        # one more than the columns
    ends = np.cumsum(borders)
    if not len(ends) or not ends[-1]:
        return NOTHING
    rec = np.repeat(np.arange(r1 - r0), borders)
    k = np.arange(ends[-1]) + np.repeat(k0 - (ends - borders), borders)
    # the samples before each border, and the block it falls in
    m = np.clip(np.ceil((k * w - start[rec]) * rate[rec] - _EPS), 0, size[rec]).astype(np.int64) + store.samples[r0:r1][rec]
    b = np.minimum(np.searchsorted(store.bounds, m, side="right"), store.first[r0 + 1:r1 + 1][rec]) - 1
    # the cells before each border, over all the rows: the first one that begins at that sample or after it
    row = pieces[0].shape[1]
    cell = b * row + np.minimum(-(-(m - store.bounds[b]) * count[b] // np.maximum(store.n[b], 1)), row)
    full = (cell[1:] > cell[:-1]) & (rec[1:] == rec[:-1])
    begin, end = cell[:-1][full], cell[1:][full]
    if not len(begin):
        return NOTHING
    lows, highs = pieces[0].reshape(-1), pieces[1].reshape(-1)
    lo = np.fmin.reduceat(lows[:end[-1]], begin).astype(np.float64)
    hi = np.fmax.reduceat(highs[:end[-1]], begin).astype(np.float64)
    k, rec = k[:-1][full], rec[:-1][full]

    near = np.flatnonzero((np.diff(k) == 1) & (rec[1:] == rec[:-1]))
    near = near[(lo[near + 1] > hi[near]) | (hi[near + 1] < lo[near])]
    last = end[near] - 1                                                # the cell before the border ...
    of = last // row                                                    # ... of a block that may not fill its row
    last = np.where(end[near] % row == 0, of * row + np.maximum(count[of], 1) - 1, last)
    near = near[np.isfinite(lows[last]) & np.isfinite(lows[begin[near + 1]])]
    up, down = near[lo[near + 1] > hi[near]], near[hi[near + 1] < lo[near]]
    middle_up, middle_down = (hi[up] + lo[up + 1]) / 2, (lo[down] + hi[down + 1]) / 2
    hi[up], lo[up + 1], lo[down], hi[down + 1] = middle_up, middle_up, middle_down, middle_down
    return k, lo, hi, rec + r0


def curve(strokes: Strokes, grid: PixelGrid) -> tuple[np.ndarray, np.ndarray]:
    """``(x, y)`` of the strokes in the form every envelope has: the middle of each column twice, with the low end and
    then the high end, and a NaN between records."""
    k, lo, hi, rec = strokes
    if not len(k):
        return np.zeros(0), np.zeros(0)
    at = 2 * np.arange(len(k))
    at[1:] += np.cumsum(rec[1:] != rec[:-1])
    x, y = np.full(at[-1] + 2, np.nan), np.full(at[-1] + 2, np.nan)
    x[at] = x[at + 1] = grid.phase + (k + 0.5) * grid.column_s
    y[at], y[at + 1] = lo, hi
    return x, y
