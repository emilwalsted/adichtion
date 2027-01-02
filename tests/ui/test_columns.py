"""The strokes of ``columns.py`` and ``lod.detail_for_range`` against the truth worked out one column at a time."""
import numpy as np
import pytest

from adichtion import AdichtFile
from adichtion.blocks import BLOCK_TICKS
from adichtion.file import SUMMARY_CELLS, ChannelSummaries
from adichtion.memory import Plan
from adichtion.synth import (SynthChannel, SynthMacChannel, SynthMacRecord, SynthRecord, write_mac_document,
                             write_synthetic)
from adichtion.ui import columns, lod
from adichtion.ui.columns import PixelGrid
from adichtion.ui.timeline import Timeline

RATE = 1000
TICKS = (5 * BLOCK_TICKS + 4321, 900, 2 * BLOCK_TICKS)          # a long record, one under a second, one of whole blocks


@pytest.fixture(scope="module")
def path(tmp_path_factory):
    rng = np.random.default_rng(8)
    channels = [SynthChannel("Walk", "int16", ("cmH2O", 13.34, -0.635), 10.0),
                SynthChannel("Noise", "int16", ("mV", -2.0, 5.0), 10.0),                # a negative slope swaps the ends
                SynthChannel("Calc", "float32", None, 10.0, lsb=0.2 * 1.024 / 32768)]
    records = []
    for i, n in enumerate(TICKS):
        r = SynthRecord(n, start_utc=1_700_000_000.0 + 1000.0 * i)
        r.data = {0: np.clip(np.cumsum(rng.integers(-40, 41, n)), -32768, 32767).astype(np.int32),
                  1: rng.integers(-9000, 9001, n).astype(np.int32),
                  2: np.where(rng.random(n) < 0.01, 4000.0, rng.normal(0, 30, n)).astype(np.float32)}
        records.append(r)
    p = tmp_path_factory.mktemp("columns") / "columns.adicht"
    write_synthetic(p, channels, records, tick_rate=RATE)
    return str(p)


def strokes(x, y, grid):
    """``{column: [(low, high), ...]}`` of a curve in the form the plots get it, one pair per record in the column."""
    ok = np.isfinite(y)
    assert np.array_equal(ok, np.isfinite(x))
    xs, lo, hi = x[ok][0::2], y[ok][0::2], y[ok][1::2]
    assert np.array_equal(xs, x[ok][1::2]) and (lo <= hi).all()
    k = (xs - grid.phase) / grid.column_s - 0.5
    assert np.allclose(k, np.rint(k), atol=1e-3)
    out = {}
    for i, a, b in zip(np.rint(k).astype(int), lo, hi):
        out.setdefault(int(i), []).append((a, b))
    return out


def truth(f, tl, channel, grid):
    """The same from the definition: the line through a record's samples, cut at the borders of each column."""
    out = {}
    for r, rec in enumerate(f.records):
        y = rec.read(channel)
        rate = rec.sample_rate_hz(channel)
        t = tl.starts[r] - grid.phase + np.arange(len(y)) / rate
        for k in range(grid.first, grid.stop):
            a, b = k * grid.column_s, (k + 1) * grid.column_s
            if b <= t[0] + 1e-9 or a > t[-1] + 1e-9:
                continue
            ends = np.interp([max(a, t[0]), min(b, t[-1])], t, y)
            own = y[(t >= a - 1e-9) & (t < b - 1e-9)]
            vals = np.concatenate([ends, own])
            out.setdefault(k, []).append((vals.min(), vals.max()))
    return out


def same(got, want, tolerance):
    assert sorted(got) == sorted(want)
    for k in want:
        assert len(got[k]) == len(want[k]), k
        assert np.allclose(np.array(got[k]), np.array(want[k]), rtol=0, atol=tolerance), (k, got[k], want[k])


@pytest.mark.parametrize("channel", [0, 1, 2])
@pytest.mark.parametrize("a,span,n", [(3.0, 0.9, 700), (30.0, 5.0, 900), (79.9, 8.0, 700), (0.0, 40.0, 900), (83.9, 1.7, 50)],
                         ids=["1.3 samples", "5.6 samples", "over two borders", "44 samples", "in a short record"])
def test_every_column_shows_what_the_line_covers_there(path, channel, a, span, n):
    with AdichtFile(path) as f:
        tl = Timeline(f)
        grid = PixelGrid(span / n, a - 0.3 * span / n).over(a, a + span)        # a view that begins inside a column
        x, y, level, column = lod.detail_for_range(f, tl, channel, grid)
        assert column == grid.column_s and level == ("samples" if span / n * RATE <= 2 else "envelope")
        same(strokes(x, y, grid), truth(f, tl, channel, grid), 1e-9 * np.nanmax(np.abs(y)))


@pytest.mark.parametrize("channel", [0, 1, 2])
def test_strokes_from_the_summaries_differ_by_one_cell_at_most(path, channel):
    with AdichtFile(path) as f:
        f.keep(Plan.OVERVIEWS)
        tl = Timeline(f)
        w = 8.0 * BLOCK_TICKS / SUMMARY_CELLS / RATE                            # the narrowest column made from cells
        grid = PixelGrid(w, 0.01).over(0.0, tl.duration_s)
        x, y, level, column = lod.detail_for_range(f, tl, channel, grid)
        assert level == "envelope" and column == w
        blocks = sum(len(r.block_ticks) for r in f.records)
        assert f.cache_stats()[1] == blocks                                     # every block once, for its summary
        again = lod.detail_for_range(f, tl, channel, grid)
        assert f.cache_stats()[1] == blocks and np.array_equal(again[1], y, equal_nan=True)
        got, want = strokes(x, y, grid), truth(f, tl, channel, grid)
        assert sorted(got) == sorted(want)
        cell = BLOCK_TICKS / SUMMARY_CELLS / RATE
        wide = truth(f, tl, channel, PixelGrid(w, 0.01).over(0.0, tl.duration_s))
        whole = {r: rec.read(channel) for r, rec in enumerate(f.records)}
        for k, pairs in got.items():
            lo, hi = min(p[0] for p in pairs), max(p[1] for p in pairs)
            # nothing the samples of the column reach is left out, except in the cell that lies over its right border ...
            a, b = grid.phase + k * w, grid.phase + (k + 1) * w
            inner, outer = [], []
            for r, data in whole.items():
                t = tl.starts[r] + np.arange(len(data)) / RATE
                inner.append(data[(t >= a + cell) & (t < b - cell)])
                outer.append(data[(t >= a - cell) & (t < b + cell)])
            inner, outer = np.concatenate(inner), np.concatenate(outer)
            if len(inner):
                assert lo <= inner.min() + 1e-9 and hi >= inner.max() - 1e-9, k
            # ... and nothing is added that is further than a cell outside it
            reach = [v for q in (k - 1, k, k + 1) for p in wide.get(q, []) for v in p]
            assert lo >= min(min(reach), outer.min()) - 1e-9 and hi <= max(max(reach), outer.max()) + 1e-9, k


@pytest.mark.parametrize("channel", [0, 1, 2])
def test_without_the_finer_summaries_the_strokes_come_from_the_samples_a_piece_at_a_time(path, channel, monkeypatch):
    monkeypatch.setattr(lod, "PIECE_SAMPLES", 10_000)                           # 34 columns
    with AdichtFile(path) as f:
        tl = Timeline(f)
        grid = PixelGrid(0.29, 0.01).over(0.0, tl.duration_s)
        x, y, level, column = lod.detail_for_range(f, tl, channel, grid)
        assert (level, column) == ("envelope", 0.29) and f.summary_store(0, channel).cells is None
        same(strokes(x, y, grid), truth(f, tl, channel, grid), 1e-9 * np.nanmax(np.abs(y)))


@pytest.mark.parametrize("plan", [Plan.EVERYTHING, Plan.ON_DEMAND], ids=lambda p: p.value)
def test_two_passes_agree_to_the_last_bit_where_they_overlap(path, plan):
    """Nothing shimmers under a pan: the columns belong to the zoom, not to the view."""
    with AdichtFile(path) as f:
        f.keep(plan)
        tl = Timeline(f)
        for w in (0.0031, 0.11, 0.29):
            grid = PixelGrid(w, 1.2345)
            one = strokes(*lod.detail_for_range(f, tl, 1, grid.over(5.0, 60.0))[:2], grid)
            two = strokes(*lod.detail_for_range(f, tl, 1, grid.over(20.0, 75.0))[:2], grid)
            both = (set(one) & set(two)) - {min(two), max(one)}
            assert len(both) > 100 and all(one[k] == two[k] for k in both)


def test_neighbouring_strokes_meet_and_records_are_not_joined(path):
    with AdichtFile(path) as f:
        f.keep(Plan.OVERVIEWS)
        tl = Timeline(f)
        grid = PixelGrid(0.25, 0.0).over(0.0, tl.duration_s)                    # from the cells
        for channel in range(3):
            x, y, _level, _w = lod.detail_for_range(f, tl, channel, grid)
            assert np.isnan(y).sum() == len(f.records) - 1                      # one break between each two records
            for part in np.split(np.arange(len(y)), np.flatnonzero(np.isnan(y))):
                v = y[part][np.isfinite(y[part])]
                lo, hi = v[0::2], v[1::2]
                assert (lo[1:] <= hi[:-1]).all() and (hi[1:] >= lo[:-1]).all()


def test_few_samples_are_a_line_and_a_very_wide_view_is_the_block_index(path):
    with AdichtFile(path) as f:
        tl = Timeline(f)
        x, y, level, column = lod.detail_for_range(f, tl, 0, PixelGrid(0.0002, 10.0).over(10.0, 10.2))
        assert (level, column) == ("samples", 0.0) and np.allclose(np.diff(x), 1 / RATE)
        f.clear_cache()
        wide = PixelGrid(4.5, 0.0).over(0.0, tl.duration_s)                     # a column of more than a quarter block
        x, y, level, column = lod.detail_for_range(f, tl, 0, wide)
        assert (level, column) == ("envelope", 0.0) and f.cache_stats() == (0, 0)      # nothing decoded for it
        for r, rec in enumerate(f.records):
            for b in range(rec.n_blocks(0)):
                f.decode_block(r, b, 0)
        x, y, level, column = lod.detail_for_range(f, tl, 0, wide)
        assert (level, column) == ("envelope", 4.5)                             # every block summarised: strokes


def test_a_job_that_is_stale_stops_between_blocks(path, monkeypatch):
    with AdichtFile(path) as f:
        tl = Timeline(f)
        asked = []

        def stale():
            asked.append(1)
            return len(asked) > 2

        f.keep(Plan.OVERVIEWS)
        lod.detail_for_range(f, tl, 0, PixelGrid(0.3, 0.0).over(0.0, tl.duration_s), stale=stale)
        assert f.cache_stats()[1] == 2
        f.keep(Plan.ON_DEMAND)
        f.clear_cache()
        asked.clear()
        monkeypatch.setattr(lod, "PIECE_SAMPLES", 16_000)
        lod.detail_for_range(f, tl, 0, PixelGrid(0.3, 0.0).over(0.0, tl.duration_s), stale=stale)
        assert f.cache_stats()[1] <= 4                                          # two pieces, and the block each of them ends in


def test_nan_and_infinities_are_left_out():
    data = np.array([1, 2, np.nan, 4, np.inf, 6, 7, -np.inf, 9, 10], dtype=np.float32)
    grid = PixelGrid(2.0, 0.0, 0, 5)

    def of(x):
        return columns.converted(columns.from_samples(lambda i, j: x[i:j], 0, 0.0, 1.0, len(x), grid), lambda v: 2 * v)

    k, lo, hi, record = of(data)
    assert np.isfinite(lo).all() and np.isfinite(hi).all() and 0 in k and 4 in k and not record.any()
    nothing = np.full(10, np.nan, dtype=np.float32)
    assert of(nothing)[0].size == 0 and of(nothing[:0])[0].size == 0
    store = ChannelSummaries([np.array([0, 10])])
    store.put(0, nothing)
    strokes = columns.from_cells(store, 0, 1, np.zeros(1), np.ones(1), store.cells, store.cell_count, grid)
    assert columns.converted(strokes, lambda v: v)[0].size == 0
    assert columns.curve(columns.NOTHING, grid)[0].size == 0


def test_a_mac_document_with_a_slow_channel(tmp_path):
    rng = np.random.default_rng(6)
    ticks = 3 * BLOCK_TICKS + 700
    chans = [SynthMacChannel("Fast", 1, "V", 2.048), SynthMacChannel("Slow", 40, "V", 10.24, units=("cmH2O", 33.9, 1.4, True))]
    data = [np.cumsum(rng.integers(-300, 301, ticks)).astype(np.int64), np.cumsum(rng.integers(-30, 31, -(-ticks // 40))).astype(np.int64)]
    p = tmp_path / "Mac document"
    write_mac_document(p, chans, [SynthMacRecord(ticks, data, 1_700_000_000.0, comments=[], marks=[])], tick_rate=4000)
    with AdichtFile(p) as f:
        tl = Timeline(f)
        for channel, w in ((0, 0.003), (1, 0.03), (1, 0.005)):                  # the slow one: 100 samples a second
            grid = PixelGrid(w, 0.0).over(1.0, 1.0 + 300 * w)
            x, y, _level, column = lod.detail_for_range(f, tl, channel, grid)
            assert column == w
            same(strokes(x, y, grid), truth(f, tl, channel, grid), 1e-9 * np.nanmax(np.abs(y)))


def test_a_piece_of_a_summary_is_an_eighth_of_a_column_or_less(path):
    """Each goes to the column it begins in: the wider they are, the more a stroke has of the next one (docs/beslutninger.md)."""
    with AdichtFile(path) as f:
        f.keep(Plan.EVERYTHING)
        _rate, _block, widest = lod._rate_and_widths(f, Timeline(f), 0)
        assert widest == {32: BLOCK_TICKS / 32 / RATE, 512: BLOCK_TICKS / 512 / RATE}
        for pieces, seconds in widest.items():
            assert lod._pieces_per_block(f, 8.0 * seconds, widest) == pieces != lod._pieces_per_block(f, 7.99 * seconds, widest)


def _decoded(f, plan):
    f.keep(plan)
    for rec in f.records:
        for c in range(f.n_channels):
            for b in range(rec.n_blocks(c)):
                f.decode_block(rec.index, b, c)
    return Timeline(f)


@pytest.mark.parametrize("plan", list(Plan), ids=lambda p: p.value)
def test_a_channel_with_few_samples_in_a_block_has_no_holes(tmp_path, plan):
    """A temperature at 10 Hz beside signals at 4 kHz has 40 samples in a block: its summaries have 32 and 40 pieces, not 512."""
    y = (8000 * np.sin(np.arange(2400) / 30.0)).astype(np.int64)
    p = tmp_path / "Mac document"
    write_mac_document(p, [SynthMacChannel("CO2", 400, "V", 10.24)], [SynthMacRecord(2400 * 400, [y], 1.7e9)], tick_rate=4000)
    with AdichtFile(p) as f:
        tl = _decoded(f, plan)
        for columns_, span in ((1550, 100.0), (1000, 240.0), (900, 60.0), (700, 240.0), (300, 240.0), (290, 240.0), (37, 240.0), (20, 240.0)):
            grid = PixelGrid(span / columns_, 0.0, 0, columns_)
            x, v, _level, column = lod.detail_for_range(f, tl, 0, grid)
            assert column == grid.column_s
            got, want = strokes(x, v, grid), truth(f, tl, 0, grid)
            assert sorted(got) == sorted(want), (columns_, span)
            step = np.abs(np.diff(f.records[0].read(0))).max()                  # no further from the truth than a piece of two samples
            same(got, want, 2 * step)


def test_a_channel_whose_samples_end_before_its_record_is_waited_for(tmp_path):
    """The view begins after the last sample of a slow channel: the blocks of the records after it are still to be decoded."""
    channels = [SynthChannel("Fast"), SynthChannel("Slow", "int16", ("u", 1.0, 0.0), 10.0, rate_hz=10)]
    records = []
    for i, (ticks, slow) in enumerate([(60000, 100), (5000, 50), (20000, 200), (5000, 50)]):
        r = SynthRecord(ticks, start_utc=1_700_000_000.0 + 1e4 * i)
        r.data = {0: np.zeros(ticks, np.int32), 1: np.full(slow, 20000, np.int32)}
        records.append(r)
    p = tmp_path / "short.adicht"
    write_synthetic(p, channels, records, tick_rate=RATE)
    for plan in Plan:
        with AdichtFile(p) as f:
            f.keep(plan)
            tl, grid = Timeline(f), PixelGrid(1.0, 55.0).over(55.0, 90.0)
            f.decode_block(1, 0, 1)
            f.decode_block(3, 0, 1)
            assert not lod.at_hand(f, tl, 1, grid)                              # (the block of the third record is missing)
            x, y, _level, _column = lod.detail_for_range(f, tl, 1, grid)
            got = strokes(x, y, grid)
            assert min(got) == 5 and max(got) == 34 and sum(map(len, got.values())) >= 30
            assert np.allclose(y[np.isfinite(y)], f.records[0].read(1)[0]) and y[0] != 0


@pytest.mark.parametrize("plan", list(Plan), ids=lambda p: p.value)
def test_a_line_that_is_broken_is_not_drawn_across_the_break(tmp_path, plan):
    """A calculated channel at 0, without a value for a tenth of a second, and on at 1, and so on."""
    n = 20 * BLOCK_TICKS
    y = np.zeros(n, np.float32)
    gaps = list(range(5000, n - 5000, 7919))
    for at in gaps:
        y[at:at + 100] = np.nan
        y[at + 100:] = 1.0 - y[at - 1]
    r = SynthRecord(n)
    r.data = {0: y}
    p = tmp_path / "gaps.adicht"
    write_synthetic(p, [SynthChannel("Calc", "float32", None, 10.0, lsb=1.0, unpacked_blocks=[(0, b) for b in range(20)])], [r], tick_rate=RATE)
    with AdichtFile(p) as f:
        tl = _decoded(f, plan)
        for w in (0.011, 0.26, 0.3, 0.4, 0.6, 1.0):
            grid = PixelGrid(w, 0.0, 0, int(n / RATE / w))
            got = strokes(*lod.detail_for_range(f, tl, 0, grid)[:2], grid)
            k = np.arange(n) // (w * RATE)                                      # the column of each sample
            clean = [g for g in gaps if k[g - 1] != k[g + 100 - 32]]            # no column holds both levels (a cell is 31 samples wide)
            assert len(clean) >= 2
            for g in clean:
                for at in (g - 1, g + 100):
                    for lo, hi in got[int(k[at])]:
                        assert lo == hi == pytest.approx(y[at]), (w, g)


def test_wider_cells_are_seen_by_those_who_took_the_summaries_before(tmp_path):
    """Counts beyond 24 bits ask for cells of 64 bits, which take the place of the others while the file is being read."""
    y = np.full(3 * BLOCK_TICKS, 50_000_000, np.int64)
    y[:BLOCK_TICKS] = 1000
    p = tmp_path / "Mac document"
    write_mac_document(p, [SynthMacChannel("Wide", 1, "V", 10.24)], [SynthMacRecord(len(y), [y], 1.7e9)], tick_rate=4000)
    with AdichtFile(p) as f:
        f.keep(Plan.OVERVIEWS)
        f.decode_block(0, 0, 0)
        store = f.summary_store(0, 0)
        assert store.cells[0].dtype == np.float32
        f.decode_block(0, 1, 0)
        assert store.have[1] and store.cells[0].dtype == np.float64
        assert (store.cells[0][1] == 50_000_000).all() and (store.cells[0][0] == 1000).all()


def test_a_block_the_file_does_not_hold_leaves_the_others_in_place(path, monkeypatch):
    with AdichtFile(path) as f:
        rec = f.records[0]
        want = rec.read_raw(0, 15000, 49000).astype(float)
        real = type(f).decode_block
        monkeypatch.setattr(type(f), "decode_block",
                            lambda self, r, b, c, cache=True: np.zeros(0, np.int32) if b == 1 else real(self, r, b, c, cache))
        got = lod._stored(rec, 0, 15000, 49000)
        gone = np.arange(15000, 49000) // BLOCK_TICKS == 1
        assert np.isnan(got[gone]).all() and np.array_equal(got[~gone], want[~gone])


# -- what is in memory -----------------------------------------------------------------------------------------------

def _load(f, leave=()):
    for rec in f.records:
        for c in range(3):
            for b in range(rec.n_blocks(c)):
                if (rec.index, b) not in leave:
                    f.decode_block(rec.index, b, c, cache=False)


WIDTHS = [0.0002, 0.00026, 0.0009, 0.004, 0.03, 0.2501, 0.3, 1.0, 4.5]       # a line, samples, both summaries


@pytest.mark.parametrize("plan", [Plan.EVERYTHING, Plan.OVERVIEWS], ids=lambda p: p.value)
def test_what_is_at_hand_is_drawn_without_decoding_and_just_as_the_file_gives_it(path, plan):
    rng = np.random.default_rng(12)
    with AdichtFile(path) as f, AdichtFile(path) as g:
        tl = Timeline(f)
        for doc in (f, g):
            doc.keep(plan)
        assert not any(lod.at_hand(g, tl, 0, PixelGrid(w, 0.0).over(10.0, 20.0)) for w in WIDTHS)
        _load(f)
        asked = f.thread_block_requests()
        for w in WIDTHS:
            for _ in range(12):
                a = float(rng.uniform(-5, tl.duration_s))
                grid = PixelGrid(w, 0.123).over(a, a + w * int(rng.integers(1, 900)))
                for c in range(3):
                    there = lod.at_hand(f, tl, c, grid)
                    assert there == (plan is Plan.EVERYTHING or w >= 0.25)
                    got = lod.detail_for_range(f, tl, c, grid)
                    assert there == (f.thread_block_requests() == asked) or not len(got[0])
                    asked = f.thread_block_requests()
                    if w < 4:                                       # (a very wide view waits for every block: the block index until then)
                        want = lod.detail_for_range(g, tl, c, grid)
                        assert got[2:] == want[2:] and all(np.array_equal(a, b, equal_nan=True) for a, b in zip(got[:2], want[:2]))


def test_a_stretch_is_at_hand_before_all_of_the_file_is(path):
    with AdichtFile(path) as f:
        tl = Timeline(f)
        f.keep(Plan.EVERYTHING)
        _load(f, leave=[(0, 2), (2, 1)])                            # 32 to 48 s are missing, and the last 16 s
        end = tl.duration_s - 16.0
        for w in WIDTHS[:-1]:
            for a, b, there in ((0.0, 31.9, True), (0.0, 32.1, False), (47.9, 60.0, False), (48.1, end - 0.1, True), (48.1, end + 0.1, False),
                                (40.0, 41.0, False)):
                grid = PixelGrid(w, 0.0).over(a, b)
                x0, x1 = grid.span                                  # the columns reach a little further than the stretch
                if (x1 > 32.0 > b) or (x0 < 48.0 < a) or (x1 > end > b):
                    continue
                assert lod.at_hand(f, tl, 0, grid) == there, (w, a, b)
                if there:
                    asked = f.thread_block_requests()
                    lod.detail_for_range(f, tl, 0, grid)
                    assert f.thread_block_requests() == asked


def test_memory_given_back_in_the_middle_of_a_curve_does_not_show(path, monkeypatch):
    with AdichtFile(path) as f:
        tl = Timeline(f)
        grid = PixelGrid(0.3, 0.0).over(0.0, tl.duration_s)
        f.keep(Plan.ON_DEMAND)
        want = lod.detail_for_range(f, tl, 0, grid)
        real = lod._not_summarised

        def and_then(*a):
            out = real(*a)
            assert not len(out)
            f.keep(Plan.ON_DEMAND)
            return out

        for plan in (Plan.EVERYTHING, Plan.OVERVIEWS):
            f.keep(plan)
            _load(f)
            monkeypatch.setattr(lod, "_not_summarised", and_then)
            got = lod.detail_for_range(f, tl, 0, grid)              # the cells are gone when it comes to use them: the samples instead
            monkeypatch.setattr(lod, "_not_summarised", real)
            assert got[2:] == want[2:] and all(np.array_equal(a, b, equal_nan=True) for a, b in zip(got[:2], want[:2]))
