"""Channels sampled below the tick rate (docs/FORMAT.md §4.4, GitHub issue #1).

Such a channel counts ticks at its own rate and fills blocks of 16000 of its own samples, so its
block index is shorter than the record's.  The synthetic files hold a 100 Hz channel long enough
for two blocks of its own, a copy of it at twice the value, a 4 Hz channel and two channels at the
1000 Hz tick rate; the slow channels end short of the record in two records (as LabChart's own do),
and one record holds no sample of the 4 Hz channel at all.  Both places the chain may hold the
blocks of a slow channel are written (``synth.write_synthetic(slow_placement=)``)."""
from __future__ import annotations

import math
import struct

import numpy as np
import pytest

from adichtion import AdichtContainer, AdichtFile
from adichtion.blocks import BLOCK_TICKS, FLAG_PACKED, BlocksFormatError, OwnBlocks, SubBlock, SubBlockIndex
from adichtion.chartdata import ChartDataError, parse_chart_data, parse_sequential
from adichtion.export import export_selections, table_rows, upsampling_notice
from adichtion.file import Selection
from adichtion.infer import infer_channel
from adichtion.synth import SynthChannel, SynthRecord, write_synthetic
from adichtion.ui import lod
from adichtion.ui.timeline import Timeline

TICK = 1000
FAST, SLOW, TWICE, CALC, SLOWER = range(5)
RATES = {SLOW: 100, TWICE: 100, SLOWER: 4}
CHANNELS = [SynthChannel("Fast"), SynthChannel("Slow", rate_hz=100), SynthChannel("Twice", rate_hz=100),
            SynthChannel("Calc", "float32"), SynthChannel("Slower", rate_hz=4)]
# (ticks, samples short of the most the record could hold at the channel's rate); LabChart's own file
# held 10798 samples at 2 Hz in a record of 10 799 784 ticks at 2000 Hz: two short of 10800
RECORDS = ((250_000, 0), (9_999, 0), (37_123, 2), (300, 2))


def _most(ticks: int, rate: int) -> int:
    """Samples at ticks ``k * TICK / rate`` that fall inside a record of ``ticks`` ticks."""
    return -(-ticks * rate // TICK)


def make_records() -> list[SynthRecord]:
    rng = np.random.default_rng(5)
    records = []
    for ticks, short in RECORDS:
        r = SynthRecord(ticks, comments=[(ticks // 2, -1, "mid")])
        fast = np.cumsum(rng.integers(-9, 10, ticks))
        slow = np.cumsum(rng.integers(-9, 10, max(0, _most(ticks, 100) - short)))
        r.data = {FAST: fast, SLOW: slow, TWICE: 2 * slow, CALC: (fast * 0.5).astype(np.float32),
                  SLOWER: np.cumsum(rng.integers(-50, 51, max(0, _most(ticks, 4) - short)))}
        records.append(r)
    return records


@pytest.fixture(scope="module")
def files(tmp_path_factory):
    records = make_records()
    folder = tmp_path_factory.mktemp("slow")
    paths = {}
    for placement in ("complete", "record_start"):
        path = folder / f"slow_{placement}.adicht"
        write_synthetic(path, CHANNELS, records, tick_rate=TICK, slow_placement=placement)
        paths[placement] = str(path)
    return paths, records


@pytest.fixture(params=["complete", "record_start"])
def doc(request, files):
    """Each placement of the slow channels' blocks in the chain."""
    paths, records = files
    return paths[request.param], records


@pytest.fixture
def slow_file(files):
    paths, records = files
    return paths["complete"], records


def _check(path, capsys):
    from adichtion.cli import main as cli_main
    with pytest.raises(SystemExit) as exit_info:
        cli_main(["check", str(path)])
    return exit_info.value.code, capsys.readouterr().out


# -- the file opens, and every sample reads ---------------------------------------------------
def test_every_sample_reads(doc):
    path, records = doc
    with AdichtFile(path) as f:
        assert f.parse_mode == "sequential"
        for rec, src in zip(f.records, records):
            for c in range(len(CHANNELS)):
                n = len(src.data[c])
                rate = RATES.get(c, TICK)
                assert np.array_equal(rec.read_raw(c), src.data[c]), (rec.index, c)
                assert rec.n_samples(c) == n and rec.sample_rate_hz(c) == rate
                assert rec.n_blocks(c) == (-(-n // BLOCK_TICKS) if c in RATES else len(rec.block_ticks))
                assert np.allclose(rec.time(channel=c), np.arange(n) / rate)


def test_the_chain_and_the_block_index_agree(doc):
    path, _ = doc
    with AdichtFile(path) as f:
        walk = f.walk_subblocks()
        assert [(s.offset, s.body_size) for s in walk] == [(s.offset, s.body_size) for s in f.index.subblocks]
        assert [s.index for s in f.index.subblocks] == list(range(len(f.index.subblocks)))
        assert f.index.has_own_blocks(0, SLOW) and not f.index.has_own_blocks(0, FAST)


def test_the_layout_of_the_report(tmp_path):
    """2 Hz channels on a 2000 Hz tick, as LabChart 8 for Windows wrote them with a PowerLab 8/35: one
    entry in the block index where the record has many blocks, the block length the channel's tick
    count, 16000 samples to a full block.  adichtion 1.1.0 refused the file."""
    rng = np.random.default_rng(1)
    r = SynthRecord(200_000)
    r.data = {0: np.cumsum(rng.integers(-9, 10, 200_000)), 1: np.cumsum(rng.integers(-9, 10, 199))}
    path = tmp_path / "report.adicht"
    write_synthetic(path, [SynthChannel("EMG"), SynthChannel("Temp", rate_hz=2)], [r], tick_rate=2000)
    with AdichtContainer(str(path)) as c:
        chart = parse_chart_data(c.read_stream(c.find_stream("Map")), strict=True)
    rec = chart.records[0]
    e = rec.channels[1]
    assert len(rec.blocks) == 13
    assert (e.tick_rate_hz, e.ticks, e.block_ticks, e.samples_per_block, len(e.blocks)) == (2.0, 199, 199, 16000, 1)
    with AdichtFile(str(path)) as f:
        assert np.array_equal(f.records[0].read_raw(1), r.data[1])
        assert np.array_equal(f.records[0].read_raw(0), r.data[0])
        assert len(f.records[0].read_ticks(1)) == 200_000


# -- where the samples are ----------------------------------------------------------------------
def test_block_geometry_is_in_record_ticks(slow_file):
    path, records = slow_file
    x = records[0].data[SLOW]
    with AdichtFile(path) as f:
        rec = f.records[0]
        start, stop = rec.block_spans(SLOW)
        assert start.tolist() == [0, 160_000] and stop.tolist() == [160_000, 250_000]
        assert rec.block_width_ticks(SLOW) == 160_000 and rec.block_width_ticks(FAST) == BLOCK_TICKS
        assert f.block_widths(SLOW)[0] == 160_000 and f.block_widths(FAST)[0] == BLOCK_TICKS
        # two samples short: the block ends with the interval of the last sample, before the record
        assert f.records[2].block_spans(SLOW)[1].tolist() == [10 * len(records[2].data[SLOW])]
        # a full count: the last sample's interval would end a tick after the record (1000 samples, 9999 ticks)
        assert f.records[1].block_spans(SLOW)[1].tolist() == [9_999]
        tab = f.block_table(SLOW)
        mine = tab.record == 0
        assert tab.tick0[mine].tolist() == [0, 160_000] and tab.tick1[mine].tolist() == [160_000, 250_000]
        assert tab.tick1[tab.record == 1].tolist() == [9_999]
        t0, t1, mn, mx = rec.block_envelope(SLOW, units=False)
        assert t0.tolist() == [0, 160] and t1.tolist() == [160, 250]
        assert mn.tolist() == [x[:16_000].min(), x[16_000:].min()] and mx.tolist() == [x[:16_000].max(), x[16_000:].max()]
        assert len(rec.block_spans(SLOWER)[0]) == 1 and len(f.records[3].block_spans(SLOWER)[0]) == 0


def test_reads_across_the_end_of_a_block_of_its_own(slow_file):
    path, records = slow_file
    x = records[0].data[SLOW]
    with AdichtFile(path) as f:
        rec = f.records[0]
        # sample k at tick 10 k: ticks [159 985, 160 025) hold samples 15 999 to 16 002; the first block ends at 16 000
        assert np.array_equal(rec.read_raw(SLOW, 159_985, 160_025), x[15_999:16_003])
        assert rec.tick_to_sample(159_985, SLOW) == 15_999 and rec.tick_to_sample(160_000, SLOW) == 16_000
        assert rec.sample_at(SLOW, 160_009, units=False) == x[16_000]
        assert rec.sample_at(SLOW, 159_999, units=False) == x[15_999]
        r3, n = f.records[2], len(records[2].data[SLOW])
        assert r3.tick_to_sample(r3.ticks, SLOW) == n == r3.n_samples(SLOW)          # never past the stored samples
        assert r3.sample_at(SLOW, r3.ticks - 1, units=False) == records[2].data[SLOW][-1]
        assert f.records[3].n_samples(SLOWER) == 0 and f.records[3].sample_at(SLOWER, 10) is None


def _labchart_upsample(x: np.ndarray, d: int, start: int, stop: int) -> np.ndarray:
    """The rule LabChart's export follows for a LabChart for Mac document (docs/MAC_FORMAT.md §4), stated on its
    own: linear between two samples, rounded to whole counts half away from zero; after the last sample its value
    is held (past that sample's interval, for a .adicht channel that ends short of its record, by adichtion's
    choice)."""
    out = []
    for t in range(start, stop):
        k, j = divmod(t, d)
        if k >= len(x) - 1:
            out.append(float(x[-1]))
            continue
        v = (int(x[k]) * (d - j) + int(x[k + 1]) * j) / d
        out.append(math.copysign(math.floor(abs(v) + 0.5), v))
    return np.array(out)


def test_read_ticks_up_samples_like_labchart_and_holds_the_last_sample(slow_file):
    path, records = slow_file
    with AdichtFile(path) as f:
        # the last range starts after the channel's last sample (at tick 37 100)
        for ri, start, stop in ((0, 0, 300), (0, 159_950, 160_060), (2, 36_900, 37_123), (2, 37_115, 37_123)):
            got = f.records[ri].read_ticks(SLOW, start, stop, units=False)
            assert np.array_equal(got, _labchart_upsample(records[ri].data[SLOW], 10, start, stop)), (ri, start)
        x = records[2].data[SLOW]
        whole = f.records[2].read_ticks(SLOW, units=False)
        assert len(whole) == f.records[2].ticks and (whole[10 * (len(x) - 1):] == x[-1]).all()
        # a record in which the channel stores no sample: a NaN for every tick
        empty = f.records[3].read_ticks(SLOWER)
        assert len(empty) == 300 and np.isnan(empty).all()


# -- adichtion check ----------------------------------------------------------------------------
def test_check_matches(doc, capsys):
    path, _ = doc
    code, out = _check(path, capsys)
    # record 1: 16 blocks of each tick-rate channel, 2 + 2 + 1 of the slow ones; record 2: one block each;
    # record 3: 3 + 3 + 1 + 1 + 1; record 4: one block each but the 4 Hz channel, which has none
    assert code == 0 and "55 blocks checked, 0 mismatches" in out and "VERDICT: match" in out


def test_check_says_what_still_reads_when_a_block_of_its_own_is_damaged(slow_file, tmp_path, capsys):
    path, _ = slow_file
    with AdichtFile(path) as f:
        base = f._container.offset(f._blocks_entry.first)
        sb = f.index.get(0, 1, SLOW)                        # the 100 Hz channel's second block: 160-250 s of record 1
    data = bytearray(open(path, "rb").read())
    data[base + sb.offset + 8: base + sb.offset + 12] = bytes(4)          # its -n check field
    p = tmp_path / "x.adicht"
    p.write_bytes(bytes(data))
    code, out = _check(p, capsys)
    assert code == 1 and "VERDICT: DAMAGED" in out and "where: the sample data" in out
    assert "record 1: 10 of 16 blocks readable in every channel; the first unreadable block is block 11 at 160.000 s" in out
    assert "record 2: 1 of 1 blocks readable in every channel" in out
    assert "record 3: 3 of 3 blocks readable in every channel" in out


def test_check_names_the_seconds_of_an_unreadable_block_of_its_own(slow_file, capsys, monkeypatch):
    path, _ = slow_file
    real = AdichtFile.decode_block

    def failing(self, record, block, channel, cache=True):
        if (record, block, channel) == (0, 1, SLOW):
            raise BlocksFormatError("synthetic damage")
        return real(self, record, block, channel, cache)

    monkeypatch.setattr(AdichtFile, "decode_block", failing)
    code, out = _check(path, capsys)
    assert code == 1 and "DAMAGED: record 1 channel 2 block 2 (160.000-250.000 s of the record): synthetic damage" in out


def test_bench_decodes_a_slow_first_channel_in_its_own_blocks(tmp_path, capsys):
    import json

    from adichtion.cli import main as cli_main
    rng = np.random.default_rng(6)
    r = SynthRecord(60_000)
    r.data = {0: np.cumsum(rng.integers(-9, 10, 6_000)), 1: np.cumsum(rng.integers(-9, 10, 60_000))}
    path = tmp_path / "slowfirst.adicht"
    write_synthetic(path, [SynthChannel("Slow", rate_hz=100), SynthChannel("Fast")], [r], tick_rate=1000)
    cli_main(["bench", str(path), "--json"])
    report = json.loads(capsys.readouterr().out)
    assert report["decode"]["channel_rate_hz"] == 100 and report["decode"]["blocks"] == 1
    assert report["decode"]["samples_per_block"] == 6_000


def test_a_float_channel_below_the_tick_rate_with_unpacked_blocks(tmp_path):
    """Unpacked float32 sub-blocks as LabChart writes them, without the 32-bit flag (blocks.py), in blocks of a
    channel's own: the index finds their type from the block index's count, and the up-sampling of a float channel
    interpolates without rounding."""
    from adichtion.blocks import FLAG_32BIT, FLAG_UNPACKED
    rng = np.random.default_rng(3)
    records = []
    for ticks in (70_000, 9_000):
        r = SynthRecord(ticks)
        r.data = {0: np.cumsum(rng.integers(-9, 10, ticks)),
                  1: (np.cumsum(rng.integers(-30, 31, -(-ticks // 2) - 1)) / 64.0).astype(np.float32)}
        records.append(r)
    path = tmp_path / "flagged.adicht"
    write_synthetic(path, [SynthChannel("A"), SynthChannel("SlowCalc", "float32", rate_hz=500,
                                                           unpacked_blocks=[(0, 1), (1, 0)])], records, tick_rate=1000)
    data = bytearray(path.read_bytes())
    cleared = 0
    with AdichtFile(str(path)) as f:
        base = f._container.offset(f._blocks_entry.first)
        for sb in f.index.subblocks:
            if sb.flags & FLAG_UNPACKED and sb.flags & FLAG_32BIT:
                struct.pack_into("<I", data, base + sb.offset + 12, (sb.flags & ~FLAG_32BIT) & 0xFFFFFFFF)
                cleared += 1
    assert cleared == 2
    path = tmp_path / "as_labchart.adicht"
    path.write_bytes(bytes(data))
    with AdichtFile(str(path)) as f:
        assert f.parse_mode == "sequential" and f.index.channel_dtype(1) == "float32"
        for rec, src in zip(f.records, records):
            x = src.data[1].astype(np.float64)
            assert np.array_equal(rec.read_raw(1), src.data[1]) and rec.n_blocks(1) == -(-len(x) // BLOCK_TICKS)
            k = np.minimum(np.arange(rec.ticks) // 2, len(x) - 1)
            nxt = np.minimum(k + 1, len(x) - 1)
            want = np.where(k + 1 >= len(x), x[k], x[k] + (x[nxt] - x[k]) * (np.arange(rec.ticks) - 2 * k) / 2)
            assert np.array_equal(rec.read_ticks(1, units=False), want)
        note = upsampling_notice(f, [Selection(0, 0, 1000)], [0, 1])      # floating point: nothing is rounded
        assert note.endswith("so that all channels share one table: channel 2 from 500 Hz (linear interpolation "
                             "between the stored samples).")


def test_the_notice_says_which_values_are_rounded(tmp_path, monkeypatch):
    """ADC counts are rounded to whole counts and floating-point values are not; the data type is each record's own
    (docs/FORMAT.md §3.4), so the notice asks the records exported."""
    import dataclasses
    rng = np.random.default_rng(7)
    records = []
    for _ in range(2):
        r = SynthRecord(20_000)
        r.data = {0: np.cumsum(rng.integers(-9, 10, 20_000)), 1: np.cumsum(rng.integers(-9, 10, 2000)),
                  2: (np.cumsum(rng.integers(-30, 31, 2000)) / 64.0).astype(np.float32)}
        records.append(r)
    path = tmp_path / "counts_and_floats.adicht"
    write_synthetic(path, [SynthChannel("Fast"), SynthChannel("Slow", rate_hz=100),
                           SynthChannel("SlowCalc", "float32", rate_hz=100)], records, tick_rate=1000)
    with AdichtFile(str(path)) as f:
        both = upsampling_notice(f, [Selection(0, 0, 1000)], [0, 1, 2])
        assert both.endswith("channels 2, 3 from 100 Hz (linear interpolation between the stored samples; ADC counts "
                             "are rounded to whole counts, floating-point values are not).")
        counts, floats = (f.records[0].read_ticks(c, 0, 1000, units=False) for c in (1, 2))
        assert np.array_equal(counts, np.round(counts)) and not np.array_equal(floats, np.round(floats))
        # channel 2 stored as floating-point values in the second record only: an export of the first rounds it all
        real = f.channel_record
        monkeypatch.setattr(f, "channel_record", lambda r, c: (dataclasses.replace(real(r, c), dtype="float32")
                                                                if (r, c) == (1, 1) else real(r, c)))
        assert upsampling_notice(f, [Selection(0, 0, 1000)], [0, 1]).endswith(", rounded to whole ADC counts).")
        assert upsampling_notice(f, [Selection(1, 0, 1000)], [0, 1]).endswith("between the stored samples).")
        assert upsampling_notice(f, [Selection(0, 0, 1000), Selection(1, 0, 1000)], [0, 1]).endswith(
            "floating-point values are not).")


# -- the Map stream: what the parser refuses ------------------------------------------------------
def _map(path: str) -> bytearray:
    with AdichtContainer(path) as c:
        return bytearray(c.read_stream(c.find_stream("Map")))


def _entry(mp: bytearray, record: int, channel: int) -> tuple[int, int]:
    """``(start of the channel entry, offset of its tick count)`` in the Map stream."""
    e = parse_sequential(bytes(mp)).records[record].channels[channel]
    ticks = mp.find(struct.pack("<qiii", e.ticks, record, e.block_ticks, e.samples_per_block), e.stream_offset)
    assert ticks > e.stream_offset
    return e.stream_offset, ticks


@pytest.mark.parametrize("field, value, message", [
    ("rate", 2000, "25000 ticks at 2000 Hz do not fit"),               # faster than the tick rate
    ("rate", 0, "at 0 Hz do not fit"),
    ("rate", 1000, "block index has 2 entries, the record 16 blocks"),  # at the tick rate: the record's blocks
    ("ticks", 25_001, "25001 ticks at 100 Hz do not fit"),              # more samples than the record holds
    ("block", 15_999, "its blocks cover 24999 of its 25000 ticks"),
    ("block", -1, "is malformed"),
])
def test_the_parser_refuses_an_inconsistent_slow_channel(slow_file, field, value, message):
    path, _ = slow_file
    mp = _map(path)
    start, ticks = _entry(mp, 0, SLOW)
    if field == "rate":
        struct.pack_into("<q", mp, start + 53, value)
    elif field == "ticks":
        struct.pack_into("<q", mp, ticks, value)
    else:                                       # the first block's tick count: after the count of entries
        struct.pack_into("<i", mp, ticks + 20 + 8 + 12, value)
    with pytest.raises(ChartDataError, match=message):
        parse_chart_data(bytes(mp), strict=True)


def test_an_empty_block_of_its_own_is_left_out(slow_file, tmp_path):
    """An entry of no ticks in a channel's own block index holds no sample, as an empty block of the record does: it
    is left out, and the place it points at is never read (here one outside the Blocks stream)."""
    path, records = slow_file
    mp = _map(path)
    _start, ticks = _entry(mp, 0, SLOW)
    second = ticks + 20 + 8 + 36                    # the second of its two entries (16000 and 9000 samples)
    struct.pack_into("<q", mp, ticks, 16_000)       # the channel's samples: the first block's
    struct.pack_into("<i", mp, second + 12, 0)      # no ticks in the second block
    struct.pack_into("<q", mp, second + 28, 1 << 40)
    data = bytearray(open(path, "rb").read())
    at = data.find(bytes(_map(path)))               # the synthetic file keeps its Map stream in one piece
    assert at > 0
    data[at:at + len(mp)] = mp
    patched = tmp_path / "empty.adicht"
    patched.write_bytes(bytes(data))
    with AdichtFile(str(patched)) as f:
        rec = f.records[0]
        assert rec.n_blocks(SLOW) == 1 and rec.n_samples(SLOW) == 16_000
        assert np.array_equal(rec.read_raw(SLOW), records[0].data[SLOW][:16_000])
        assert np.array_equal(rec.read_raw(FAST), records[0].data[FAST])


def _sb(i: int, n: int) -> SubBlock:
    return SubBlock(index=i, offset=100 * i, body_offset=100 * i + 16, body_size=2 * n, flags=FLAG_PACKED, n_samples=n)


def test_the_sub_block_index_holds_each_channel_to_its_own_blocks():
    grid = [_sb(0, 16_000), _sb(1, 500)]                       # channel 0 on the record's two blocks
    own = OwnBlocks((_sb(2, 1650),), ticks=(1650,), rate=(100, 1000))
    idx = SubBlockIndex(grid, [[16_000, 500]], None, own={(0, 1): own}, n_channels=2)
    assert idx.n_blocks(0, 0) == 2 and idx.n_blocks(0, 1) == 1 and idx.has_own_blocks(0, 1)
    assert not idx.has_own_blocks(0, 0) and idx.get(0, 1, 0).n_samples == 500
    assert idx.samples_per_tick(0, 1) == 0.1 and idx.tick_to_sample(0, 1, 16_500) == 1650
    assert idx.sample_bounds(0, 1).tolist() == [0, 1650] and idx.block_width_ticks(0, 1) == 160_000
    assert [sb.index for sb in idx.subblocks] == [0, 1, 2]     # stream order, by offset
    with pytest.raises(BlocksFormatError, match="1 sub-blocks for 2 blocks"):
        SubBlockIndex(grid[:1], [[16_000, 500]], None, own={(0, 1): own}, n_channels=2)
    with pytest.raises(BlocksFormatError, match="at 1000 Hz"):
        SubBlockIndex(grid, [[16_000, 500]], None, own={(0, 1): OwnBlocks((_sb(2, 1650),), (1650,), (1000, 1000))},
                      n_channels=2)
    with pytest.raises(BlocksFormatError, match="1649 samples where the block index counts 1650"):
        SubBlockIndex(grid, [[16_000, 500]], None, own={(0, 1): OwnBlocks((_sb(2, 1649),), (1650,), (100, 1000))},
                      n_channels=2)


def test_the_sub_block_index_numbers_the_sub_blocks_in_stream_order():
    # the own block sits between the record's two blocks in the chain: it is numbered there, and every
    # lookup gives the renumbered sub-block (its number is the cache key)
    grid = [_sb(0, 16_000), _sb(1, 500)]
    own = OwnBlocks((SubBlock(index=2, offset=150, body_offset=166, body_size=3300, flags=FLAG_PACKED, n_samples=1650),),
                    ticks=(1650,), rate=(100, 1000))
    idx = SubBlockIndex(grid, [[16_000, 500]], None, own={(0, 1): own}, n_channels=2)
    assert [(sb.index, sb.offset) for sb in idx.subblocks] == [(0, 0), (1, 100), (2, 150)]
    own = OwnBlocks((SubBlock(index=2, offset=50, body_offset=66, body_size=3300, flags=FLAG_PACKED, n_samples=1650),),
                    ticks=(1650,), rate=(100, 1000))
    idx = SubBlockIndex(grid, [[16_000, 500]], None, own={(0, 1): own}, n_channels=2)
    assert [(sb.index, sb.offset) for sb in idx.subblocks] == [(0, 0), (1, 50), (2, 100)]
    assert idx.get(0, 0, 1).index == 1 and idx.get(0, 1, 0).index == 2
    assert all(idx.subblocks[sb.index] is sb for sb in idx.subblocks)


# -- export ---------------------------------------------------------------------------------------
def test_an_export_with_the_tick_rate_up_samples_the_slow_channels(slow_file, tmp_path):
    path, _ = slow_file
    with AdichtFile(path) as f:
        sel = [Selection(0, 159_990, 160_030)]
        note = upsampling_notice(f, sel, list(range(5)))
        assert note is not None and "channels 2, 3 from 100 Hz; channel 5 from 4 Hz" in note
        # LabChart's rule is verified on LabChart for Mac documents only: for a .adicht file the notice says so right
        # after "Up-sampled to 1000 Hz", before what the status bar cuts off
        assert note == ("Up-sampled to 1000 Hz by a rule not yet checked for .adicht files (LabChart's export follows "
                        "it for LabChart for Mac documents), so that all channels share one table: channels 2, 3 from "
                        "100 Hz; channel 5 from 4 Hz (linear interpolation between the stored samples, rounded to "
                        "whole ADC counts).")
        out = tmp_path / "all.csv"
        assert export_selections(f, sel, list(range(5)), out, fmt="csv") == 40
        table = np.genfromtxt(out, delimiter=",", skip_header=1, usecols=range(6))
        rec = f.records[0]
        assert np.allclose(table[:, 0], np.arange(159_990, 160_030) / 1000)
        for c in range(5):
            assert np.allclose(table[:, 1 + c], rec.read_ticks(c, 159_990, 160_030), rtol=1e-6, atol=0), c


def test_a_table_of_slow_channels_keeps_their_rate(slow_file, tmp_path):
    path, records = slow_file
    x = records[0].data[SLOW][15_950:16_060]
    with AdichtFile(path) as f:
        rec = f.records[0]
        sel = [Selection(0, 159_500, 160_600)]
        assert upsampling_notice(f, sel, [SLOW, TWICE]) is None
        out = tmp_path / "slow.csv"
        assert export_selections(f, sel, [SLOW, TWICE], out, fmt="csv") == 110 == table_rows(rec, sel[0], [SLOW, TWICE])
        table = np.genfromtxt(out, delimiter=",", skip_header=1, usecols=range(3))
        assert np.allclose(table[:, 0], np.arange(15_950, 16_060) / 100)
        assert np.allclose(table[:, 1], rec.convert(SLOW, x), rtol=1e-6, atol=0)
        assert np.allclose(table[:, 2], rec.convert(TWICE, 2 * x), rtol=1e-6, atol=0)


def test_a_channel_with_fewer_samples_at_the_same_rate_ends_in_nan(tmp_path):
    """Two channels at one rate below the tick rate each store their own count: the table runs to the
    longer one, whichever comes first, and the shorter one's missing samples are NaN."""
    r = SynthRecord(5_000)
    r.data = {0: np.zeros(5_000, dtype=np.int64), 1: np.arange(500), 2: np.arange(498)}
    path = tmp_path / "short.adicht"
    write_synthetic(path, [SynthChannel("Fast"), SynthChannel("A", rate_hz=100), SynthChannel("B", rate_hz=100)],
                    [r], tick_rate=1000)
    with AdichtFile(str(path)) as f:
        sel = Selection(0, 0, 5_000)
        assert table_rows(f.records[0], sel, [2, 1]) == 500
        out = tmp_path / "short.csv"
        assert export_selections(f, [sel], [2, 1], out, fmt="csv") == 500
        rows = [line.split(",") for line in out.read_text().splitlines()[1:]]
        assert len(rows) == 500 and rows[-1][0] == "4.99"
        assert [row[1] for row in rows[-3:]] != ["nan"] * 3 and [row[1] for row in rows[-2:]] == ["nan", "nan"]
        assert float(rows[-1][2]) == pytest.approx(float(f.records[0].convert(1, np.array([499]))[0]))


def test_a_comment_after_the_last_row_of_a_slow_table_goes_on_the_last_row(tmp_path):
    """A table of channels below the tick rate has a row per sample: a comment in the last sample interval of the
    selection, or after the channel's last sample, has no row at or after it and goes on the last row (it was
    dropped)."""
    r = SynthRecord(5_000, comments=[(2_002, -1, "between"), (4_995, -1, "end")])
    r.data = {0: np.zeros(5_000, dtype=np.int64), 1: np.arange(498)}     # 100 Hz, ends at 4.97 s
    path = tmp_path / "comments.adicht"
    write_synthetic(path, [SynthChannel("Fast"), SynthChannel("Slow", rate_hz=100)], [r], tick_rate=1000)
    with AdichtFile(str(path)) as f:
        for sel, rows, expected in ((Selection(0, 1_000, 2_005), 101, {"between": "2"}),
                                    (Selection(0, 0, 5_000), 498, {"between": "2.01", "end": "4.97"})):
            out = tmp_path / "slow.csv"
            assert export_selections(f, [sel], [1], out, fmt="csv") == rows
            lines = [line.split(",") for line in out.read_text().splitlines()[1:]]
            assert len(lines) == rows
            assert {cells[2]: cells[0] for cells in lines if len(cells) > 2} == expected


def test_a_rate_that_does_not_divide_the_tick_rate_is_exported_on_its_own(tmp_path):
    """Only whole-number ratios are up-sampled (the rule LabChart's export follows for a LabChart for Mac document
    is defined for those); the notice says so instead of promising a table the export then refuses."""
    rng = np.random.default_rng(4)
    r = SynthRecord(30_000)
    r.data = {0: np.cumsum(rng.integers(-9, 10, 30_000)), 1: np.cumsum(rng.integers(-9, 10, 90)),     # 3 Hz
              2: np.cumsum(rng.integers(-9, 10, 210))}                                               # 7 Hz
    path = tmp_path / "three.adicht"
    write_synthetic(path, [SynthChannel("Fast"), SynthChannel("Three", rate_hz=3), SynthChannel("Seven", rate_hz=7)],
                    [r], tick_rate=1000)
    with AdichtFile(str(path)) as f:
        sel = [Selection(0, 0, 30_000)]
        assert np.array_equal(f.records[0].read_raw(1), r.data[1])
        note = upsampling_notice(f, sel, [0, 1])
        assert note is not None and note.startswith("Channel 2 cannot share a table") and "on its own" in note
        assert "not a whole multiple of its rate" in note
        # two of them at different rates cannot share a table either: each on its own
        assert upsampling_notice(f, sel, [1, 2]) == (
            "Channels 2, 3 cannot share a table with channels at another rate: the tick rate is not a whole multiple "
            "of their rates, so they cannot be up-sampled. Export each of them on its own, or only with channels at "
            "the same rate.")
        with pytest.raises(ValueError, match="export it on its own"):
            export_selections(f, sel, [0, 1], tmp_path / "both.csv", fmt="csv")
        assert not (tmp_path / "both.csv").exists()
        assert export_selections(f, sel, [1], tmp_path / "three.csv", fmt="csv") == 90


def test_verify_compares_an_export_of_channels_at_two_rates(slow_file, tmp_path, capsys):
    """An export of channels at two rates (adichtion's own: a LabChart text export of such a file has not been
    seen) has a row per tick, the slower ones up-sampled; `verify` compares it with the same table (it crashed, or
    reported a mismatch for data that match)."""
    from adichtion.cli import main as cli_main
    path, _ = slow_file
    with AdichtFile(path) as f:
        for chans, sel in (([FAST, SLOW], Selection(0, 159_990, 160_200)), ([SLOWER, FAST], Selection(0, 10_000, 20_000)),
                           ([SLOW, TWICE], Selection(0, 159_500, 160_600))):
            out = tmp_path / "export.txt"
            export_selections(f, [sel], chans, out, fmt="txt")
            with pytest.raises(SystemExit) as exit_info:
                cli_main(["verify", path, str(out), "--record", "1", "--channels", ",".join(str(c + 1) for c in chans)])
            text = capsys.readouterr().out
            assert exit_info.value.code == 0 and "VERDICT: match" in text, (chans, text)


def _verify(args, capsys):
    from adichtion.cli import main as cli_main
    with pytest.raises(SystemExit) as exit_info:
        cli_main(["verify", *map(str, args)])
    return exit_info.value.code, capsys.readouterr().out


def test_verify_takes_an_empty_cell_for_no_sample(slow_file, tmp_path, capsys):
    """An export writes NaN where a channel has no sample: here a record that holds none of the 4 Hz channel.
    `verify` takes such a cell as a match where the record has no sample either, also with --fit (it reported a
    mismatch, and --fit crashed), and a value there as a mismatch."""
    import re
    path, _ = slow_file
    with AdichtFile(path) as f:
        out = tmp_path / "empty.txt"
        export_selections(f, [Selection(3, 0, 300)], [FAST, SLOWER], out, fmt="txt")
    assert "\tnan" in out.read_text()
    for extra in ([], ["--fit"]):
        code, text = _verify([path, out, "--record", "4", "--channels", "1,5", *extra], capsys)
        assert code == 0 and "VERDICT: match" in text and "none in the export" in text, text
    forged = tmp_path / "forged.txt"
    forged.write_text(re.sub(r"\tnan\b", "\t1", out.read_text()))
    code, text = _verify([path, forged, "--record", "4", "--channels", "1,5"], capsys)
    assert code == 1 and "on one side only" in text and "VERDICT: MISMATCH" in text, text


def test_verify_takes_the_empty_rows_of_a_channel_that_ends_first(tmp_path, capsys):
    """Two channels at one rate store their own counts; the rows after the shorter one's last sample are NaN in the
    export, and `verify` matches them whether or not the export also holds earlier rows."""
    r = SynthRecord(5_000)
    r.data = {0: np.zeros(5_000, dtype=np.int64), 1: np.arange(500), 2: np.arange(498)}
    path = tmp_path / "short.adicht"
    write_synthetic(path, [SynthChannel("Fast"), SynthChannel("A", rate_hz=100), SynthChannel("B", rate_hz=100)],
                    [r], tick_rate=1000)
    for sel in (Selection(0, 4_985, 5_000), Selection(0, 4_900, 5_000)):
        out = tmp_path / "short.txt"
        with AdichtFile(str(path)) as f:
            export_selections(f, [sel], [1, 2], out, fmt="txt")
        code, text = _verify([path, out, "--channels", "2,3"], capsys)
        assert code == 0 and "VERDICT: match" in text, (sel, text)


def test_verify_refuses_a_table_it_cannot_up_sample(tmp_path, capsys):
    """A text export of a channel at 3 Hz beside one at the 1 kHz tick rate: adichtion cannot up-sample 3 Hz, so
    `verify` says so before it compares anything (it ended in a traceback after the first channel's line)."""
    rng = np.random.default_rng(4)
    r = SynthRecord(30_000)
    r.data = {0: np.cumsum(rng.integers(-9, 10, 30_000)), 1: np.cumsum(rng.integers(-9, 10, 90))}
    path = tmp_path / "three.adicht"
    write_synthetic(path, [SynthChannel("Fast"), SynthChannel("Three", rate_hz=3)], [r], tick_rate=1000)
    out = tmp_path / "fast.txt"
    with AdichtFile(str(path)) as f:
        export_selections(f, [Selection(0, 0, 2_000)], [0], out, fmt="txt")
    lines = out.read_text().splitlines()
    out.write_text("\n".join(line if not line or "=" in line.split("\t", 1)[0] else line + "\t0" for line in lines))
    code, text = _verify([path, out, "--channels", "1,2", "--raw"], capsys)
    assert "not a whole multiple" in str(code) and "verify an export of it on its own" in str(code)
    assert text == ""


def test_bench_leaves_out_of_its_export_a_channel_it_cannot_up_sample(tmp_path, capsys):
    """`bench --export` times one table of every channel that can share it; a 3 Hz channel beside the 1 kHz tick
    rate cannot, and it is left out instead of the whole report being lost."""
    import json

    from adichtion.cli import main as cli_main
    rng = np.random.default_rng(4)
    r = SynthRecord(30_000)
    r.data = {0: np.cumsum(rng.integers(-9, 10, 30_000)), 1: np.cumsum(rng.integers(-9, 10, 90))}
    path = tmp_path / "three.adicht"
    write_synthetic(path, [SynthChannel("Fast"), SynthChannel("Three", rate_hz=3)], [r], tick_rate=1000)
    cli_main(["bench", str(path), "--json", "--export", "5"])
    report = json.loads(capsys.readouterr().out)
    assert report["export"]["channels"] == 1 and report["export"]["rows"] == 5_000
    assert report["curves"] and report["decode"]


# -- inference ------------------------------------------------------------------------------------
def test_inference_compares_a_slow_channel_with_channels_at_its_rate(slow_file):
    path, _ = slow_file
    with AdichtFile(path) as f:
        rec = f.records[0]
        hyps = infer_channel(rec, TWICE)
        assert hyps and hyps[0].exact and hyps[0].sources == (SLOW + 1,) and hyps[0].description.startswith("2*Ch2")
        for h in infer_channel(rec, CALC):                  # the tick-rate channel: tick-rate sources only
            assert set(h.sources) <= {FAST + 1}


def test_infer_says_why_it_tested_nothing(slow_file, capsys):
    """A record without a sample of the channel, too few of its samples in the ticks analysed, or no other channel
    at its rate to compare it with: `infer` says which, not that no hypothesis matched; --samples below 1 is
    refused."""
    from adichtion.cli import main as cli_main
    path, _ = slow_file
    cli_main(["infer", path, "--record", "4", "--channels", "2,5"])     # 300 ticks: 28 samples at 100 Hz, none at 4
    out = capsys.readouterr().out
    assert "only 28 samples in the ticks analysed: too few to test (it takes 100)" in out
    assert "no samples in record 4" in out and "no hypothesis matched" not in out
    cli_main(["infer", path, "--channels", "2", "--samples", "500"])
    out = capsys.readouterr().out
    assert "only 50 samples in the ticks analysed: too few to test (it takes 100; raise --samples)" in out
    cli_main(["infer", path, "--record", "2", "--channels", "5", "--samples", "5000"])  # the record holds 40 of them
    out = capsys.readouterr().out
    assert "only 20 samples in the ticks analysed: too few to test (it takes 100; the record holds 40)" in out
    cli_main(["infer", path, "--channels", "5"])                 # 800 samples, but the only channel at 4 Hz
    out = capsys.readouterr().out
    assert "nothing to compare it with: no other channel is stored at its rate (4 Hz)" in out
    assert "no hypothesis matched" not in out
    with pytest.raises(SystemExit) as e:
        cli_main(["infer", path, "--samples", "0"])
    assert "--samples must be at least 1" in str(e.value.code)


def test_infer_says_when_the_channels_to_compare_with_are_constant(tmp_path, capsys):
    """The tests in one or two channels skip a constant source: `infer` says that the channels it could compare
    with are constant in the ticks analysed, where more ticks would change that."""
    from adichtion.cli import main as cli_main
    rng = np.random.default_rng(6)
    r = SynthRecord(40_000)                                       # 400 samples at 10 Hz
    flat_first = np.concatenate([np.full(200, 7), 7 + np.cumsum(rng.integers(-9, 10, 200))])
    r.data = {0: np.cumsum(rng.integers(-9, 10, 40_000)), 1: np.cumsum(rng.integers(-9, 10, 400)), 2: flat_first}
    path = str(tmp_path / "flat_first.adicht")
    write_synthetic(path, [SynthChannel("Fast"), SynthChannel("A", rate_hz=10), SynthChannel("B", rate_hz=10)], [r],
                    tick_rate=1000)
    cli_main(["infer", path, "--channels", "2", "--samples", "20000"])   # 200 samples of each: Ch3 is constant
    out = capsys.readouterr().out
    assert ("no hypothesis matched: the other channel stored at its rate (Ch3) is constant in the ticks analysed; "
            "raise --samples") in out
    cli_main(["infer", path, "--channels", "2"])                         # the whole record: Ch3 varies, A is not it
    out = capsys.readouterr().out
    assert "no hypothesis matched (not a standard calculation" in out and "constant" not in out


# -- the viewer's curves (Qt-free) ------------------------------------------------------------------
def test_the_viewer_draws_a_slow_channel_from_its_samples(slow_file):
    path, records = slow_file
    with AdichtFile(path) as f:
        tl = Timeline(f)
        rec = f.records[0]
        x = rec.convert(SLOW, records[0].data[SLOW])
        _xs, ys, level = lod.curve_for_range(f, tl, SLOW, 0.0, 249.99, 400)
        assert level == "envelope"
        assert np.nanmin(ys) == x.min() and np.nanmax(ys) == x.max()
        assert len(np.unique(ys[np.isfinite(ys)])) > 100          # the samples, not two entries of the block index
        _xs, ys, level = lod.curve_for_range(f, tl, SLOW, 159.5, 160.5, 400)
        # the samples of the range and one beyond each end, so the line reaches past the edges of the view
        assert level == "samples" and np.array_equal(ys[np.isfinite(ys)], x[15_949:16_052])
        # a view between two samples still has the line that joins them
        xs, ys, level = lod.curve_for_range(f, tl, SLOW, 160.002, 160.008, 400)
        assert level == "samples" and np.array_equal(ys[np.isfinite(ys)], x[16_000:16_002])
        assert xs[np.isfinite(ys)][0] <= 160.002 and xs[np.isfinite(ys)][-1] >= 160.008
        assert lod.value_at(f, tl, SLOW, 160.005) == x[16_000]
        sel = tl.selections(150.0, 170.0)[0]
        s = rec.read(SLOW, sel.start, sel.stop)
        st = lod.interval_stats(f, tl, SLOW, 150.0, 170.0)
        assert st["n"] == len(s) and st["min"] == s.min() and st["max"] == s.max() and st["mean"] == pytest.approx(s.mean())
        everything = np.concatenate([f.records[i].read(SLOW) for i in range(4)])
        assert lod.global_range(f, SLOW) == (everything.min(), everything.max())


def test_the_quick_picture_of_a_slow_channel(slow_file):
    path, records = slow_file
    with AdichtFile(path) as f:
        tl = Timeline(f)
        rec = f.records[0]
        x = rec.convert(SLOW, records[0].data[SLOW])
        _xs, ys, level = lod.curve_for_range(f, tl, SLOW, 0.0, 249.99, 400, coarse=True)
        assert level == "coarse" and np.nanmin(ys) == x.min() and np.nanmax(ys) == x.max()
        assert len(np.unique(ys[np.isfinite(ys)])) <= 4           # nothing decoded yet: the two blocks' min/max
        for b in range(rec.n_blocks(SLOW)):
            f.decode_block(0, b, SLOW)
        t, mn, mx = rec.summary_overview(SLOW, 40, 0, rec.ticks)
        assert np.nanmin(mn) == x.min() and np.nanmax(mx) == x.max() and 0 <= t[0] and t[-1] <= 250
        _xs, ys, _level = lod.curve_for_range(f, tl, SLOW, 0.0, 249.99, 400, coarse=True)
        assert len(np.unique(ys[np.isfinite(ys)])) > 4            # now from the decoded blocks' summaries


def test_the_quick_picture_takes_a_whole_record_from_the_index_when_its_block_is_wider(tmp_path):
    """A 2 Hz channel at a 2 kHz tick fills a block of its own in 2 h 13 min, longer than its records: a whole
    record, which then holds all of that channel's blocks there, is answered from the block index, so the
    quick pass (the GUI thread's) decodes nothing; it decoded every record in view."""
    rng = np.random.default_rng(8)
    records = []
    for _ in range(6):
        r = SynthRecord(400_000)
        r.data = {0: np.cumsum(rng.integers(-9, 10, 400_000)), 1: np.cumsum(rng.integers(-9, 10, 400))}
        records.append(r)
    path = tmp_path / "long.adicht"
    write_synthetic(path, [SynthChannel("EMG"), SynthChannel("Temp", rate_hz=2)], records, tick_rate=2000)
    with AdichtFile(str(path)) as f:
        tl = Timeline(f)
        values = np.concatenate([f.records[i].convert(1, r.data[1]) for i, r in enumerate(records)])
        for t0, t1, most in ((0.0, tl.duration_s, 0), (0.0, 600.0, 0), (250.0, 350.0, 2)):
            f.clear_cache()
            before = f.thread_block_requests()
            _x, y, level = lod.curve_for_range(f, tl, 1, t0, t1, 1300, coarse=True)
            assert f.thread_block_requests() - before <= most, (t0, t1)       # 250-350 s: half a record, a block
            assert level == "coarse" or most
        _x, y, _level = lod.curve_for_range(f, tl, 1, 0.0, tl.duration_s, 1300, coarse=True)
        assert np.nanmin(y) == values.min() and np.nanmax(y) == values.max()


def test_the_viewer_measures_a_slow_channel_in_blocks_of_its_own(slow_file):
    """A block of the 100 Hz channel spans 160 s of its record: a 40 s view holds no whole block, so even the quick
    pass draws it from the samples (not as one flat step of the block index), and statistics over 249 s need its two
    blocks decoded (not sixteen of the record's)."""
    path, _ = slow_file
    with AdichtFile(path) as f:
        tl = Timeline(f)
        f.clear_cache()
        _x, y, level = lod.curve_for_range(f, tl, SLOW, 0.0, 40.0, 400, coarse=True)
        assert level == "envelope" and len(np.unique(y[np.isfinite(y)])) > 100
        st = lod.interval_stats(f, tl, SLOW, 0.0, 249.0, max_decoded_blocks=10)
        assert st["decoded"] and st["mean"] is not None


def test_the_decoded_envelope_of_a_channel_that_ends_early_keeps_its_times(tmp_path):
    """A channel below the tick rate that stores fewer samples than its record could hold is spread over the time of
    its samples (it was stretched over the whole range: a spike at 250 s drawn at 501 s)."""
    r = SynthRecord(1_000_000)
    slow = np.zeros(50_000, dtype=np.int64)
    slow[25_000] = 1_000                                          # 250 s
    r.data = {0: np.zeros(1_000_000, dtype=np.int64), 1: slow}
    path = tmp_path / "early.adicht"
    write_synthetic(path, [SynthChannel("Fast"), SynthChannel("Slow", rate_hz=100)], [r], tick_rate=1000)
    with AdichtFile(str(path)) as f:
        rec = f.records[0]
        assert rec.n_samples(1) == 50_000
        t, _mn, mx = rec.overview(1, 400)
        assert t[np.argmax(mx)] == pytest.approx(250.0, abs=1.0) and t[-1] < 500.0
        t, _mn, mx = rec.overview(1, 400, 200_000, 400_000)       # a range inside the samples: as before
        assert t[0] == pytest.approx(200.0, abs=0.5) and t[-1] == pytest.approx(400.0, abs=0.5)


# -- what the change does to LabChart for Mac documents -------------------------------------------------
def _mac_document(path, decimation: int, ticks: int, comments=()):
    from adichtion.synth import SynthMacChannel, SynthMacRecord, write_mac_document
    rng = np.random.default_rng(9)
    data = [np.cumsum(rng.integers(-9, 10, ticks)), np.cumsum(rng.integers(-9, 10, -(-ticks // decimation)))]
    write_mac_document(path, [SynthMacChannel("Every tick"), SynthMacChannel("Kept", decimation=decimation)],
                       [SynthMacRecord(ticks, data, 1_700_000_000.0, comments=list(comments), marks=[])], tick_rate=4000)


def test_a_mac_documents_decoded_overview_keeps_its_times(tmp_path):
    """Record.overview ends a channel's envelope at its last sample only for a channel with blocks of its own; a
    LabChart for Mac document's channel kept every 7th tick keeps the times 1.1.0 gave, to the last bit (they came
    out one unit in the last place lower)."""
    path = tmp_path / "every7"
    _mac_document(path, 7, 32_000)
    with AdichtFile(str(path)) as f:
        rec = f.records[0]
        for stop in (21, 7_007, 32_000):
            t, mn, _mx = rec.overview(1, 5, 0, stop)
            t1 = stop / rec.tick_rate_hz
            expected = np.linspace(0.0, t1, len(mn), endpoint=False) + (t1 - 0.0) / max(len(mn), 1) / 2
            assert np.array_equal(t, expected), stop


def test_a_comment_in_the_last_interval_of_a_mac_decimated_table_goes_on_the_last_row(tmp_path):
    """The comment rule of a table below the tick rate holds for a LabChart for Mac document's channel kept every
    40th tick, exported on its own: 1.1.0 dropped a comment after its last sample (docs/beslutninger.md
    2026-12-08)."""
    path = tmp_path / "every40"
    _mac_document(path, 40, 40_000, comments=[(100, -1, "early"), (39_990, -1, "last")])
    with AdichtFile(str(path)) as f:
        out = tmp_path / "kept.csv"
        assert export_selections(f, [Selection(0, 0, 40_000)], [1], out, fmt="csv") == 1_000
    lines = [line.split(",") for line in out.read_text().splitlines()[1:]]
    assert len(lines) == 1_000
    assert {cells[2]: cells[0] for cells in lines if len(cells) > 2} == {"early": "0.03", "last": "9.99"}
