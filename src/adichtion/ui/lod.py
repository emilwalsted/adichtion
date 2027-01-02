"""Level-of-detail curves for the channel plots (Qt-free).

:func:`detail_for_range` makes the curve a plot shows: a stroke in every column of device pixels, over what the line
through the samples covers there (``columns.py``).  It is worked out from the samples or, where eight or more of their cells
go into a column, from the min/max summaries that decoding a block leaves behind.  Zoomed in so far that a column holds a
fraction of a sample, the curve is that line itself.  :func:`at_hand` says whether all of it is in memory.  If so the GUI
thread makes the curve, in the picture of the move itself; if not, a worker thread does, and decodes what is missing.

:func:`curve_for_range` gives points to join: a min/max pair per bucket, from the file's block index, the summaries or the
samples, or the samples themselves where they are few.  With ``coarse=True`` it takes the block index wherever the range holds
whole blocks, and the summaries of the blocks decoded before where a bucket is narrower than a block
(``Record.quick_overview``): the quick picture that fills in until the curve is there.  The worker uses it too, for
a view so wide that the block index has to do until every block has been summarised.
"""
from __future__ import annotations

from dataclasses import replace
from functools import partial
from typing import Iterator, Optional

import numpy as np

from ..blocks import BLOCK_TICKS
from ..file import SUMMARY_BUCKETS, SUMMARY_CELLS, AdichtFile, Record
from ..memory import Plan
from . import columns
from .columns import CELLS_PER_COLUMN, PixelGrid
from .timeline import Timeline


# the quick pass answers a whole record from the block index when the record spans no more buckets than this;
# at most n_buckets / COARSE_WHOLE_BUCKETS such records fit a view, so the ones left to the per-record path are few
COARSE_WHOLE_BUCKETS = 8
# ...and it leaves at most this many records per curve to the block summaries: a record drawn with storage blocks
# COARSE_SUMMARY_PX buckets (pixels) wide or more, where the index shows as steps and the summaries are 32 to 512 times
# finer.  More records than that, or narrower blocks, stay with the table (0.1 ms per curve; the summaries cost up
# to 0.5 ms for a view of 450 blocks)
COARSE_SUMMARY_RECORDS = 12
COARSE_SUMMARY_PX = 4
# a column of pixels that holds fewer samples than this shows the line between them, drawn through the samples themselves
LINE_SAMPLES_PER_COLUMN = 0.25
# more records than this in the view are narrower than a dozen pixels each and take the one pass over the block table
STROKE_RECORDS = 200
# the samples read for the strokes at a time (4 MB, and about ten milliseconds of decoding)
PIECE_SAMPLES = 1 << 20


def interleave(t: np.ndarray, lo: np.ndarray, hi: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Min/max buckets as a zig-zag line: each bucket time twice, min then max."""
    x = np.repeat(t, 2)
    y = np.column_stack([lo, hi]).ravel()
    return x, y


def _record_curve(f: AdichtFile, timeline: Timeline, index: int, channel: int, lo_t: float, hi_t: float,
                  start: int, stop: int, n_part: int, coarse: bool,
                  decode: bool = True) -> tuple[np.ndarray, np.ndarray, str]:
    """The curve of one record over ticks ``[start, stop)`` in ``n_part`` buckets, taking the
    block index, the samples or the block summaries, whichever the range calls for."""
    b = timeline.blocks[index]
    rec = f.records[index]
    spt = rec.samples_per_tick(channel)
    n_samples = int(round((stop - start) * spt))
    bucket_ticks = (stop - start) / n_part
    width = rec.block_width_ticks(channel)      # BLOCK_TICKS, more for a channel with blocks of its own
    reach = min(width, max(rec.ticks, BLOCK_TICKS))     # _reach, on numbers
    if coarse and ((stop - start) >= reach or (not decode and n_samples > 2 * n_part)):
        # the quick picture: the summaries of the blocks decoded before, the block index for the
        # rest, nothing decoded (blocks without a stored min/max stay empty until the worker's pass)
        t, mn, mx = rec.quick_overview(channel, n_part, start, stop)
        x, y = interleave(t + b.start_s, mn, mx)
        level = "coarse"
    elif (stop - start) >= width and bucket_ticks >= width / 4:
        # a bucket a quarter block wide or more: the block index is the envelope, to the pixel
        # (the worker's pass decodes the blocks whose min/max the index lacks)
        t, mn, mx = rec.overview(channel, n_part, start, stop, coarse=True, fill=True)
        x, y = interleave(t + b.start_s, mn, mx)
        level = "envelope"
    elif n_samples <= 2 * n_part:
        if spt < 1:
            # a channel sampled below the tick rate: a sample beyond each end as well, so that a range between two
            # of its samples (half a second of a 2 Hz channel) still has the line that joins them
            pad = int(np.ceil(1 / spt)) if spt > 0 else 0
            start, stop = max(0, start - pad), min(rec.ticks, stop + pad)
        y = rec.read(channel, start, stop)
        x = rec.time(start, stop, channel) + b.start_s
        level = "samples"
    else:
        # blocks decoded before answer from their min/max summaries when a bucket is at least
        # as wide as a summary bucket (no decoding); otherwise the samples are decoded
        t, mn, mx = rec.overview(channel, n_part, start, stop, from_summaries=True)
        x, y = interleave(t + b.start_s, mn, mx)
        level = "envelope"
    return np.asarray(x, dtype=np.float64), np.asarray(y, dtype=np.float64), level


def _reach(width, ticks):
    """The share of a record (ticks) the quick pass answers from the block index: a storage block (``width``).  A
    channel sampled below the tick rate can have blocks wider than its record; the whole record, which then holds
    all of that channel's blocks there, is enough (a 2 Hz channel at a 2 kHz tick fills one 16000-sample block in
    2 h 13 min).  Short records keep the rule of the channels at the tick rate.  On arrays (per record)."""
    return np.minimum(width, np.maximum(ticks, BLOCK_TICKS))


def _index_curves(f: AdichtFile, timeline: Timeline, channel: int, rec: np.ndarray,
                  start: np.ndarray, stop: np.ndarray, n_part: np.ndarray):
    """Min/max buckets of whole records straight from the channel's block table, with no loop over
    the records: record ``rec[i]`` over ticks ``[start[i], stop[i])`` in ``n_part[i]`` buckets, the
    same buckets :meth:`Record.overview` builds from the block index (``Record._spread``) but for
    every record at once.  Returns the bucket values ``(x, lo, hi)`` (file time, flat) and the
    record number of each bucket."""
    tab = f.block_table(channel)
    rate = timeline.rates[rec]
    a = start / rate
    b = stop / rate
    w = (b - a) / n_part
    off = np.cumsum(n_part) - n_part
    n_buckets = int(n_part.sum())
    # the blocks of the records in between, as one slice of the table, each assigned to its record
    p0, p1 = int(tab.first[rec[0]]), int(tab.first[rec[-1] + 1])
    owner = np.full(int(rec[-1] - rec[0]) + 1, -1, dtype=np.int64)
    owner[rec - rec[0]] = np.arange(len(rec))
    pe = owner[tab.record[p0:p1] - rec[0]]
    prate = timeline.rates[tab.record[p0:p1]]
    b0, b1 = tab.tick0[p0:p1] / prate, tab.tick1[p0:p1] / prate
    mn, mx = tab.mn[p0:p1], tab.mx[p0:p1]
    keep = (pe >= 0)
    pe = np.where(keep, pe, 0)
    keep &= (b1 > a[pe]) & (b0 < b[pe])
    pe, b0, b1, mn, mx = pe[keep], b0[keep], b1[keep], mn[keep], mx[keep]
    last = n_part[pe] - 1
    k0 = np.clip(np.floor((b0 - a[pe]) / w[pe]), 0, last).astype(np.int64)
    k1 = np.clip(np.floor((b1 - a[pe] - 1e-9) / w[pe]), 0, last).astype(np.int64)
    counts = np.maximum(k1 - k0 + 1, 0)
    base = off[pe] + k0
    if (counts == 1).all():
        ids = base
    else:       # a block wider than a bucket feeds a run of them
        ids = np.repeat(base, counts) + (np.arange(int(counts.sum())) - np.repeat(np.cumsum(counts) - counts, counts))
        mn, mx = np.repeat(mn, counts), np.repeat(mx, counts)
    lo = np.full(n_buckets, np.inf)
    hi = np.full(n_buckets, -np.inf)
    # fmin/fmax skip the NaN of blocks whose min/max is not stored (and not yet filled)
    np.fmin.at(lo, ids, mn)
    np.fmax.at(hi, ids, mx)
    lo[~np.isfinite(lo)] = np.nan
    hi[~np.isfinite(hi)] = np.nan
    owner_of = np.repeat(np.arange(len(rec)), n_part)
    k = np.arange(n_buckets) - off[owner_of]
    x = timeline.starts[rec][owner_of] + a[owner_of] + (k + 0.5) * w[owner_of]
    return x, lo, hi, owner_of


def curve_for_range(f: AdichtFile, timeline: Timeline, channel: int, t0: float, t1: float,
                    n_buckets: int, coarse: bool = False,
                    stale=None, decode: bool = True) -> tuple[np.ndarray, np.ndarray, str]:
    """``(x, y, level)`` for ``channel`` over file times ``[t0, t1]``; ``level`` is
    ``"samples"``, ``"envelope"`` or ``"coarse"``.  Blocks are separated by a NaN so
    the plot leaves a gap between them.  ``stale()`` may abort a long job early.
    ``decode=False`` (with ``coarse``) keeps the quick pass from decoding for an envelope at all,
    also where the range is shorter than a storage block: the strip of a view that a decoded
    curve does not reach is drawn that way with every move.

    A record whose share of the range is answered by the block index (a whole record in a few buckets,
    or a stretch of at least one storage block, see :func:`_from_index`) is handled for all such
    records at once from the channel's block table; the few others (the records at the
    ends of the range, or a range inside one record) take :func:`_record_curve` one by one."""
    n_buckets = max(16 if decode else 1, int(n_buckets))
    span = max(t1 - t0, 1e-9)
    tl = timeline
    r0 = int(np.searchsorted(tl.stops, t0, side="right"))       # the first block that ends after t0
    r1 = int(np.searchsorted(tl.starts, t1, side="left"))       # one past the last that starts before t1
    if r1 <= r0:
        return np.zeros(0), np.zeros(0), "samples"
    rec = np.arange(r0, r1, dtype=np.int64)
    s0, rate = tl.starts[r0:r1], tl.rates[r0:r1]
    lo_t, hi_t = np.maximum(t0, s0), np.minimum(t1, tl.stops[r0:r1])
    start = np.maximum(0, np.floor((lo_t - s0) * rate)).astype(np.int64)
    stop = np.minimum(tl.block_ticks[r0:r1], np.ceil((hi_t - s0) * rate) + 1).astype(np.int64)
    inc = (hi_t > lo_t) & (stop > start)
    if not inc.any():
        return np.zeros(0), np.zeros(0), "samples"
    rec, lo_t, hi_t, start, stop = rec[inc], lo_t[inc], hi_t[inc], start[inc], stop[inc]
    # a share of the buckets in proportion to the time this record covers; a record narrower than
    # a pixel still gets one, so the curve has at most n_buckets plus one per such record
    n_part = np.maximum(1, np.rint(n_buckets * (hi_t - lo_t) / span)).astype(np.int64)
    ok = _from_index(f, tl, channel, rec, start, stop, n_part, coarse)
    if ok.any() and not coarse:
        _fill_missing(f, channel, rec[ok], stale)
    n = len(rec)
    xs: list[Optional[np.ndarray]] = [None] * n
    ys: list[Optional[np.ndarray]] = [None] * n
    levels: set[str] = {"coarse" if coarse else "envelope"} if ok.any() else set()
    size = np.where(ok, 2 * n_part, 0)
    for i in np.flatnonzero(~ok):
        if stale is not None and stale():
            break
        x, y, level = _record_curve(f, tl, int(rec[i]), channel, lo_t[i], hi_t[i], int(start[i]), int(stop[i]),
                                    int(n_part[i]), coarse, decode)
        xs[i], ys[i] = x, y
        size[i] = len(x)
        levels.add(level)
    done = ok | np.array([x is not None for x in xs])      # a stale job leaves the rest out
    if not done.all():
        rec, start, stop, n_part, ok, size = (v[done] for v in (rec, start, stop, n_part, ok, size))
        xs = [x for x, d in zip(xs, done) if d]
        ys = [y for y, d in zip(ys, done) if d]
        n = len(rec)
        if n == 0:
            return np.zeros(0), np.zeros(0), "samples"
    out = np.cumsum(size + 1) - (size + 1)              # where each record's points start; a NaN between records
    total = int(out[-1] + size[-1])
    X = np.full(total, np.nan)
    Y = np.full(total, np.nan)
    if ok.any():
        e = np.flatnonzero(ok)
        bx, blo, bhi, owner = _index_curves(f, tl, channel, rec[e], start[e], stop[e], n_part[e])
        first = np.cumsum(n_part[e]) - n_part[e]
        pos = out[e][owner] + 2 * (np.arange(len(bx)) - first[owner])
        X[pos] = X[pos + 1] = bx
        Y[pos], Y[pos + 1] = blo, bhi
    for i in np.flatnonzero(~ok):
        X[out[i]:out[i] + size[i]] = xs[i]
        Y[out[i]:out[i] + size[i]] = ys[i]
    level = "coarse" if "coarse" in levels else "envelope" if "envelope" in levels else "samples"
    return X, Y, level


def _fill_missing(f: AdichtFile, channel: int, rec: np.ndarray, stale=None) -> None:
    """Decode the blocks of ``rec`` whose min/max the index lacks (a Mac document's), and only those, so the
    table answers for them; ``stale()`` is checked between records.  The quick pass never calls this."""
    tab = f.block_table(channel)
    if tab.complete:
        return
    for r in rec:
        a, b = int(tab.first[r]), int(tab.first[r + 1])
        if np.isnan(tab.mn[a:b]).any() or np.isnan(tab.mx[a:b]).any():
            if stale is not None and stale():
                return
            f.block_minmax(int(r), channel, True)


def _from_index(f: AdichtFile, timeline: Timeline, channel: int, rec: np.ndarray, start: np.ndarray,
                stop: np.ndarray, n_part: np.ndarray, coarse: bool) -> np.ndarray:
    """Which of the records the block index answers.  The rule the curve always had: a share of at
    least one storage block (``BLOCK_TICKS``), and for the decoded pass a bucket a quarter block wide
    or more.  Added with the block table: a WHOLE record in one bucket (the record's own min/max, which
    is exactly what decoding it would give) in both passes, and for the quick pass in up to
    ``COARSE_WHOLE_BUCKETS`` buckets (each then shows the record's min/max, a first picture the decoded curve
    replaces); that keeps a file of thousands of short records off the decoder in the GUI thread.
    A storage block is ``BLOCK_TICKS`` wide, wider for a channel sampled below the tick rate, whose
    blocks are its own (:meth:`AdichtFile.block_widths`); for the quick pass a whole record narrower
    than such a block counts as one (:func:`_reach`)."""
    covered = stop - start
    width = f.block_widths(channel)[rec]
    # a record of a couple of ticks keeps its samples (the old rule), the index only answers real envelopes
    whole = (start == 0) & (stop == timeline.block_ticks[rec]) & (covered > 2 * n_part)
    if coarse:
        width = _reach(width, timeline.block_ticks[rec])
        ok = (covered >= width) | (whole & (n_part <= COARSE_WHOLE_BUCKETS))
    else:
        ok = ((covered >= width) & (covered / n_part >= width / 4)) | (whole & (n_part == 1))
    if ok.any():
        first = f.block_table(channel).first
        ok &= first[rec + 1] > first[rec]               # the channel has data in the record
    if coarse and ok.any():
        # storage blocks several pixels wide: the index would draw each block as one step, the summaries of the
        # blocks decoded before (the view's neighbours, or the whole file once it is indexed) are far finer
        fine = np.flatnonzero(ok & (covered * COARSE_SUMMARY_PX <= n_part * width))
        if 0 < len(fine) <= COARSE_SUMMARY_RECORDS:
            for i in fine:
                if f.summary_store(int(rec[i]), channel) is not None:
                    ok[i] = False
    return ok


def value_at(f: AdichtFile, timeline: Timeline, channel: int, t: float) -> Optional[float]:
    """The sample of ``channel`` at file time ``t`` (in its units), or None outside the data."""
    pos = timeline.locate(t)
    if pos is None:
        return None
    rec = f.records[pos.block.index]
    # the sample at or before the tick: a channel sampled below the tick rate (a Mac
    # document's 100 Hz pressures on a 4 kHz tick) has a value between its samples too
    return rec.sample_at(channel, pos.tick)


def global_range(f: AdichtFile, channel: int) -> Optional[tuple[float, float]]:
    """Min/max of ``channel`` over the whole file, from the block index (nothing decoded)."""
    tab = f.block_table(channel, fill=False)
    if not np.isfinite(tab.mn).any() or not np.isfinite(tab.mx).any():
        return None
    lo, hi = float(np.nanmin(tab.mn)), float(np.nanmax(tab.mx))
    if not np.isfinite(lo) or not np.isfinite(hi):
        return None
    return lo, hi


def interval_stats(f: AdichtFile, timeline: Timeline, channel: int, t0: float, t1: float,
                   max_decoded_blocks: int = 400, stale=None) -> dict:
    """Min, max and mean of ``channel`` over file times ``[t0, t1]``.

    Whole blocks inside the range take their min/max from the block index; the mean
    needs the samples, so it is only computed when the range holds at most
    ``max_decoded_blocks`` blocks (else ``mean`` is None and ``decoded`` False)."""
    sels = timeline.selections(t0, t1)
    n_blocks = sum(int(np.ceil(s.ticks / f.records[s.record].block_width_ticks(channel))) for s in sels)
    lo, hi = np.inf, -np.inf
    total = 0.0
    count = 0
    decoded = n_blocks <= max_decoded_blocks
    for s in sels:
        if stale is not None and stale():
            return {"min": None, "max": None, "mean": None, "n": 0, "decoded": False}
        rec = f.records[s.record]
        if decoded:
            x = rec.read(channel, s.start, s.stop)
            if len(x):
                lo, hi = min(lo, float(x.min())), max(hi, float(x.max()))
                total += float(x.sum())
                count += len(x)
        else:
            b0, b1, mn, mx = rec.block_envelope(channel)
            r = rec.tick_rate_hz
            keep = (b1 > s.start / r) & (b0 < s.stop / r)
            if keep.any():
                lo, hi = min(lo, float(np.nanmin(mn[keep]))), max(hi, float(np.nanmax(mx[keep])))
            count += rec.tick_to_sample(s.stop, channel) - rec.tick_to_sample(s.start, channel)
    if count == 0 or not np.isfinite(lo):
        return {"min": None, "max": None, "mean": None, "n": 0, "decoded": decoded}
    return {"min": lo, "max": hi, "mean": (total / count) if decoded else None, "n": count, "decoded": decoded}


# -- the decoded curve: one stroke per column of pixels ------------------------------------------------------------

def detail_for_range(f: AdichtFile, timeline: Timeline, channel: int, grid: PixelGrid,
                     stale=None) -> tuple[np.ndarray, np.ndarray, str, float]:
    """``(x, y, level, column_s)``: the curve the plots show of ``channel`` over the columns of ``grid``.

    With ``column_s`` (the grid's) the points are strokes, two per column of pixels, which show in each column exactly
    what the line through the samples covers there (``columns.py``): worked out from the samples, or from the cells of the
    blocks' summaries where eight or more of them go into a column.  ``level`` is ``"samples"`` when that is no more than
    two samples per column and ``"envelope"`` otherwise.  With ``column_s`` 0 they are points to join:
    the samples, where there are few enough for the line between them to be what one sees, or the
    envelope of :func:`curve_for_range`, for a view so wide, or of so many records, that the block index has to do until
    every block has been summarised, and for a close one of hundreds of records."""
    w, (r0, r1) = grid.column_s, _records_within(timeline, grid)
    rate, block_s, widest = _rate_and_widths(f, timeline, channel)
    many = r1 - r0 > STROKE_RECORDS
    if w * rate <= LINE_SAMPLES_PER_COLUMN:
        return *_joined(f, timeline, channel, grid, stale), 0.0
    per_block = _pieces_per_block(f, w, widest)
    if per_block:
        missing = _not_summarised(f, timeline, channel, grid)
        if len(missing) and (many or w >= block_s / 4):
            return *_joined(f, timeline, channel, grid, stale), 0.0      # the block index, as long as it has to do
        for r, block in missing:                                # decoding a block leaves its summary
            if stale is not None and stale():
                break
            f.decode_block(int(r), int(block), channel)
        strokes = _from_summaries(f, timeline, channel, grid, per_block)
        if strokes is not None:                                 # (or the memory for them was given back meanwhile)
            return *columns.curve(strokes, grid), "envelope", w
    if many:
        return *_joined(f, timeline, channel, grid, stale), 0.0
    return *columns.curve(_from_samples(f, timeline, channel, grid, stale), grid), "samples" if w * rate <= 2.0 else "envelope", w


def at_hand(f: AdichtFile, timeline: Timeline, channel: int, grid: PixelGrid) -> bool:
    """Whether everything :func:`detail_for_range` needs for the strokes of these columns is in memory: they then take a
    fraction of a millisecond, and the plots need not wait for the worker.  Nothing is decoded to find out."""
    if not f.has_data(channel):
        return False
    rate, _block_s, widest = _rate_and_widths(f, timeline, channel)
    line = grid.column_s * rate <= LINE_SAMPLES_PER_COLUMN
    if not line and _pieces_per_block(f, grid.column_s, widest):
        return f.summarised_blocks(channel) > 0 and not len(_not_summarised(f, timeline, channel, grid))
    r0, r1 = _records_within(timeline, grid)
    if r1 - r0 > STROKE_RECORDS or not f.held_blocks(channel):
        return False
    if f.held_blocks(channel) == len(f.summaries(channel).have):        # all of the channel, as soon as it has been loaded
        return True
    a, b = grid.span
    pad = 1 if line else 0                                      # the line goes on to the next sample on each side
    for r, start, rate, n in _samples_within(f, timeline, channel, grid):
        first, last = max(0, int((a - start) * rate) - 1 - pad), min(n, int((b - start) * rate) + 2 + pad)
        if last > first and f.held(r, channel, first, last) is None:
            return False
    return True


def _records_within(timeline: Timeline, grid: PixelGrid) -> tuple[int, int]:
    """The records the grid's span reaches into: the first one, and one past the last."""
    a, b = grid.span
    r0 = int(np.searchsorted(timeline.stops, a, side="right"))
    return r0, max(r0, int(np.searchsorted(timeline.starts, b, side="left")))


def _rates(f: AdichtFile, timeline: Timeline, channel: int) -> np.ndarray:
    """The channel's sample rate in each record (Hz; 0 in one that does not store it)."""
    return timeline.per_channel("rates", channel, lambda: np.array([rec.sample_rate_hz(channel) if rec.has_data(channel) else 0.0
                                                                    for rec in f.records]))


def _rate_and_widths(f: AdichtFile, timeline: Timeline, channel: int) -> tuple[float, float, dict[int, float]]:
    """The channel's highest sample rate (Hz), how long the longest of its storage blocks is (s), and how long the longest
    piece of each of the two min/max summaries is (s), by the number of pieces a block is divided into.  A block of fewer
    samples than that, as a slowly sampled channel has, is divided into its samples and no further."""
    def work_out():
        rates, store = _rates(f, timeline, channel), f.summaries(channel)
        if store is None or not rates.any():
            return 1.0, 1.0, {SUMMARY_BUCKETS: 1.0, SUMMARY_CELLS: 1.0}
        samples, rate = np.diff(store.bounds), rates[np.repeat(np.arange(len(rates)), np.diff(store.first))]       # of each block
        return float(rates.max()), float((samples / rate).max()), {n: float((np.maximum(samples / n, 1.0) / rate).max())
                                                                   for n in (SUMMARY_BUCKETS, SUMMARY_CELLS)}
    return timeline.per_channel("rate and widths", channel, work_out)


def _pieces_per_block(f: AdichtFile, column_s: float, widest: dict[int, float]) -> int:
    """Which of a block's two min/max summaries the strokes of columns ``column_s`` wide are made from: the one with the
    widest pieces that are narrow enough, by the number of its pieces.  0: neither, it takes the samples."""
    for per_block in (SUMMARY_BUCKETS, SUMMARY_CELLS):
        if column_s >= CELLS_PER_COLUMN * widest[per_block]:
            return per_block if per_block == SUMMARY_BUCKETS or f.plan is not Plan.ON_DEMAND else 0
    return 0


def _joined(f: AdichtFile, timeline: Timeline, channel: int, grid: PixelGrid, stale) -> tuple[np.ndarray, np.ndarray, str]:
    a, b = grid.span
    return curve_for_range(f, timeline, channel, max(0.0, a), min(timeline.duration_s, b), grid.count, stale=stale)


def _blocks_within(f: AdichtFile, timeline: Timeline, channel: int, grid: PixelGrid) -> slice:
    """The blocks of the channel that hold samples in the grid's span, numbered through the file (:class:`ChannelSummaries`)."""
    store, rates, (r0, r1) = f.summaries(channel), _rates(f, timeline, channel), _records_within(timeline, grid)
    while r0 < r1 and not rates[r0]:
        r0 += 1
    while r0 < r1 and not rates[r1 - 1]:
        r1 -= 1
    if r0 == r1:
        return slice(0, 0)
    a, b = grid.span
    first, last = store.samples[r0] + (a - timeline.starts[r0]) * rates[r0], store.samples[r1 - 1] + (b - timeline.starts[r1 - 1]) * rates[r1 - 1]
    first = min(first, store.samples[r0 + 1])                   # (a slow channel's samples can end before the record does)
    i = max(int(store.first[r0]), int(store.bounds.searchsorted(first, side="right")) - 1)
    return slice(i, max(i, min(int(store.first[r1]), int(store.bounds.searchsorted(last)))))


def _not_summarised(f: AdichtFile, timeline: Timeline, channel: int, grid: PixelGrid) -> np.ndarray:
    """The blocks of ``channel`` in the grid's span that have never been decoded: rows of ``(record, block)``."""
    store = f.summaries(channel)
    if store is None or store.done == len(store.have):
        return np.zeros((0, 2), dtype=np.int64)
    blocks = _blocks_within(f, timeline, channel, grid)
    i = blocks.start + np.flatnonzero(~store.have[blocks])
    r = np.searchsorted(store.first, i, side="right") - 1
    return np.stack([r, i - store.first[r]], axis=1)


def _from_summaries(f: AdichtFile, timeline: Timeline, channel: int, grid: PixelGrid, per_block: int) -> Optional[columns.Strokes]:
    """The strokes from the summaries with ``per_block`` pieces, or None when they are not all there."""
    store = f.summaries(channel)
    if store is None:
        return columns.NOTHING
    fine = per_block == SUMMARY_CELLS
    if not store.have[_blocks_within(f, timeline, channel, grid)].all():
        return None
    pieces = store.cells if fine else (store.mins, store.maxs)  # (in this order: another thread may put wider cells in their place)
    if pieces is None:
        return None
    r0, r1 = _records_within(timeline, grid)
    strokes = columns.from_cells(store, r0, r1, timeline.starts[r0:r1] - grid.phase, _rates(f, timeline, channel)[r0:r1], pieces,
                                 store.cell_count if fine else store.count, grid)
    return columns.converted(strokes, partial(_convert, f, timeline, channel, strokes[3]))


def _convert(f: AdichtFile, timeline: Timeline, channel: int, record: np.ndarray, stored: np.ndarray) -> np.ndarray:
    """Stored values in the units of the record each of them belongs to."""
    def first_alike():                                          # the first record with the same conversion as each
        seen: dict[int, int] = {}
        return np.array([seen.setdefault(id(f.units_for(channel, r)), r) for r in range(len(f.records))], dtype=np.int64)
    like = timeline.per_channel("units", channel, first_alike)[record]
    if not len(like) or (like == like[0]).all():
        return f.records[int(like[0]) if len(like) else 0].convert(channel, stored)
    out = np.empty(len(stored))
    for r in np.unique(like):
        m = like == r
        out[m] = f.records[int(r)].convert(channel, stored[m])
    return out


def _samples_within(f: AdichtFile, timeline: Timeline, channel: int, grid: PixelGrid) -> Iterator[tuple[int, float, float, int]]:
    """``(record, file time of its start, sample rate, samples)`` of the records in the grid's span that store ``channel``."""
    rates, samples = _rates(f, timeline, channel), f.summaries(channel).samples if f.has_data(channel) else None
    for r in range(*_records_within(timeline, grid)):
        if rates[r] and samples is not None and samples[r + 1] > samples[r]:
            yield r, float(timeline.starts[r]), float(rates[r]), int(samples[r + 1] - samples[r])


def _from_samples(f: AdichtFile, timeline: Timeline, channel: int, grid: PixelGrid, stale=None) -> columns.Strokes:
    """The strokes from the samples, read a piece at a time (every column is worked out on its own, so it makes no
    difference to them)."""
    parts = []
    for r, start, rate, n in _samples_within(f, timeline, channel, grid):
        rec = f.records[r]
        wide = max(1, int(PIECE_SAMPLES / (grid.column_s * rate)))
        for first in range(grid.first, grid.stop, wide):
            if stale is not None and stale():
                break
            piece = replace(grid, first=first, count=min(wide, grid.stop - first))
            parts.append(columns.converted(columns.from_samples(partial(_stored, rec, channel), r, start - grid.phase, rate, n, piece),
                                           partial(rec.convert, channel)))
    return parts[0] if len(parts) == 1 else tuple(np.concatenate(v) for v in zip(*parts)) if parts else columns.NOTHING


def _stored(rec: Record, channel: int, first: int, last: int) -> np.ndarray:
    """The stored samples ``[first, last)``, with NaN for those of a block the file does not hold (a Mac document may
    leave a block of a channel out), so that the ones after it keep their place."""
    held = rec.file.held(rec.index, channel, first, last)
    if held is not None:
        return held
    raw = rec._read_samples(channel, first, last)
    if len(raw) == last - first:
        return raw
    out = np.full(last - first, np.nan)
    bounds = rec.file.index.sample_bounds(rec.index, channel)
    for block in range(max(0, int(np.searchsorted(bounds, first, side="right")) - 1), len(bounds) - 1):
        b0 = int(bounds[block])
        if b0 >= last:
            break
        data = rec.file.decode_block(rec.index, block, channel)
        i, j = max(first, b0), min(last, b0 + len(data))
        if j > i:
            out[i - first:j - first] = data[i - b0:j - b0]
    return out
