"""The older formats (v10 and v15): synthetic files built to the layout of docs/FORMAT.md §1.6 and §3.8
(``synth.build_old_container``, ``synth.build_old_map_stream``), read back through the container, the Map
parser and the sample decoder; and what the reader does with a file that does not follow that layout."""
import re
import struct

import numpy as np
import pytest

from adichtion import AdichtContainer, AdichtFile, AdichtFormatError, AdichtionError
from adichtion.blocks import BlocksFormatError
from adichtion.chartdata import _V10_ENTRY_UNITS, ChartDataError, parse_chart_data
from adichtion.cli import main
from adichtion.synth import (NEW_OBJECT, SynthChannel, SynthRecord, build_blocks_stream, build_old_container,
                             build_old_map_stream, tagged, write_synthetic)

CLUSTER = 1 << 9          # small clusters: the cluster map needs several pages
EPP = CLUSTER // 8
LSB = 10.0 * 1.024 / 32768
START = 1_700_000_000.25
COMMENTS = {0: [(16263, -1, "first comment"), (39008, 1, "second comment"), (39100, -1, "")], 1: [(10, -1, "third")]}


def _channels(n=3):
    return [SynthChannel(f"Input {c + 1}", "int16", ("g", 2.0, 0.5) if c == 0 else None, 10.0) for c in range(n)]


def _records(lengths=(40_000, 1_500), n=3, seed=7):
    rng = np.random.default_rng(seed)
    return [SynthRecord(t, start_utc=START + 100.0 * i, utc_offset_s=7200.0,
                        comments=[c for c in COMMENTS.get(i, []) if c[0] < t],
                        data={c: np.clip(np.cumsum(rng.integers(-50, 51, t)), -32768, 32767).astype(np.int16) for c in range(n)})
            for i, t in enumerate(lengths)]


def _write(path, version, channels, records, change=None, tick_rate=1000):
    """A file whose Map stream ``change`` has had its hands on (a function of the stream's bytes)."""
    blocks, index = build_blocks_stream(channels, records, tick_rate)
    mp = build_old_map_stream(channels, records, tick_rate, index, version)
    if change is not None:
        mp = change(mp)
    path.write_bytes(build_old_container({"Map": mp, "Blocks_0": blocks}, CLUSTER, version, fragment=True))
    return str(path)


def _headers(mp):
    """Where the block headers are: int32 1 and the tick period 0.001 s."""
    return [m.start() for m in re.finditer(re.escape(struct.pack("<id", 1, 0.001)), mp)]


def _entries(mp):
    """Where the channel entries' data-type tags are."""
    return [m.start() for m in re.finditer(re.escape(struct.pack("<Idd", 0x80020001, 1.0, 0.0)), mp)]


def _put(mp, at, fmt, *values):
    out = bytearray(mp)
    struct.pack_into(fmt, out, at, *values)
    return bytes(out)


def _check(capsys, path):
    """``adichtion check``: its exit code and what it printed."""
    with pytest.raises(SystemExit) as e:
        main(["check", str(path)])
    return e.value.code, capsys.readouterr().out.rstrip()


@pytest.fixture(scope="module", params=[10, 15], ids=["v10", "v15"])
def v10(request, tmp_path_factory):
    path = tmp_path_factory.mktemp("old") / "old.adicht"
    records = _records()
    write_synthetic(path, _channels(), records, cluster_size=CLUSTER, version=request.param, fragment=True)
    return {"path": str(path), "version": request.param, "data": [r.data for r in records]}


# -- the layout ---------------------------------------------------------------------
def test_v10_container(v10):
    with AdichtContainer(v10["path"]) as c:
        assert c.legacy and c.version == v10["version"] and c.cluster_size == CLUSTER and c.capacity > 2 * EPP
        assert sorted(e.path for e in c.walk()) == ["Blocks_0", "Map", "Settings", "Settings/PowerLab",
                                                    "Settings/PowerLab/PLSettings", "Version"]
        assert c.read_stream(c.find_stream("PLSettings")) == b"synthetic"
        assert c.read_stream(c.find_stream("Map"))[:4] == bytes.fromhex("aaaa0855" if v10["version"] == 10 else "aaaa0d55")


def test_v10_metadata(v10):
    with AdichtFile(v10["path"]) as f:
        assert f.parse_mode == "legacy" and f.chart.has_entries
        assert f.format_label == f"LabChart format v{v10['version']}"
        assert f.n_channels == 3
        assert f.channel_titles == ["Input 1", "Input 2", "Input 3"]
        rec, rec2 = f.records
        assert rec.info.ticks == 40_000 and rec.info.tick_rate_hz == 1000.0
        assert rec.block_ticks == [16000, 16000, 8000] and rec2.block_ticks == [1500]
        assert rec.info.start_utc == START and rec.info.utc_offset_s == 7200.0
        assert rec2.info.ticks == 1_500 and rec2.info.start_utc == START + 100.0
        assert [(c.record_index, c.id, c.channel, c.tick, c.text) for c in f.chart.comments] == [
            (0, 1, -1, 16263, "first comment"), (0, 2, 1, 39008, "second comment"), (0, 3, -1, 39100, ""), (1, 4, -1, 10, "third")]
        u = f.units_for(0)
        assert u.enabled and u.units == "g" and u.slope == 2.0 and u.lsb == LSB
        assert not f.units_for(1).enabled
        assert [f.range_volts(c) for c in range(3)] == [10.0] * 3
        assert f.units_for(0, 1) is u                       # record 2 refers to the object record 1 introduced


def test_v10_samples(v10):
    with AdichtFile(v10["path"]) as f:
        for ri, rec in enumerate(f.records):
            for c in range(3):
                assert np.array_equal(rec.read_raw(c), v10["data"][ri][c])
        assert np.allclose(f.records[0].read(0, 0, 5), 2.0 * v10["data"][0][0][:5] * LSB + 0.5)


def test_the_map_stream_says_where_the_sub_blocks_are(v10):
    with AdichtFile(v10["path"]) as f:
        for rec in f.records:
            for c in range(3):
                cr = f.channel_record(rec.index, c)
                assert cr.dtype == "int16" and [b.ticks for b in cr.blocks] == rec.block_ticks and cr.ticks == rec.ticks
                assert [b.offset for b in cr.blocks] == [f.index.get(rec.index, b, c).offset for b in range(len(cr.blocks))]


@pytest.mark.parametrize("version", [10, 15])
def test_where_the_fields_of_a_channel_entry_are(version):
    """The byte offsets measured on the contributor's recordings.  Reader and writer have agreed on others before, which
    no recording had: the synthetic files read back exactly all the same."""
    channels, records = _channels(), _records()
    blocks, index = build_blocks_stream(channels, records)
    mp = build_old_map_stream(channels, records, 1000, index, version)
    x = records[0].data[0]
    first, later = _entries(mp)[0], _entries(mp)[6]             # channel 1 in the first and in the third block
    for at, ticks, part in ((first, 16000, x[:16000]), (later, 8000, x[32000:])):
        assert struct.unpack_from("<iii", mp, at + 20) == (ticks, ticks, 0)
        if version == 15:
            assert struct.unpack_from("<ff", mp, at + 32) == (part.min(), part.max())
        else:
            assert struct.unpack_from("<II", mp, at + 32) == (0x7F887000, 0x7F887000)
    assert struct.unpack_from("<Iiid", mp, first + 40) == (NEW_OBJECT | 1, 4 if version == 15 else 3, 2, LSB)
    base = first + 40 + 20 + 26                                 # the base units string, 26 bytes after the LSB
    assert mp[base:].startswith(b"\x02\x00\x00\x00V\x00" if version == 10 else tagged("V"))
    assert struct.unpack_from("<I", mp, later + 40) == (1,)      # a later block refers to the object by its id


def test_the_min_max_of_the_blocks(v10):
    """v15 stores them; v10 does not, and they are found by decoding the blocks (docs/FORMAT.md §3.8)."""
    with AdichtFile(v10["path"]) as f:
        x = v10["data"][0][1].astype(float)
        parts = x[:16000], x[16000:32000], x[32000:]
        lo, hi = f.block_minmax(0, 1, fill=False)
        if v10["version"] == 10:
            assert np.isnan(lo).all() and np.isnan(hi).all()
            lo, hi = f.block_minmax(0, 1)
        assert list(lo) == [p.min() for p in parts] and list(hi) == [p.max() for p in parts]
        t = f.block_table(0, fill=True)
        assert t.mn[0] == pytest.approx(2.0 * v10["data"][0][0][:16000].min() * LSB + 0.5)


# -- the units conversion ---------------------------------------------------------------
def test_each_record_has_the_units_conversion_its_entries_name(tmp_path, v10):
    """A conversion changed between two records: LabChart writes a new units object, and later blocks refer to it."""
    records = _records((40_000, 20_000, 1_500))
    records[1].new_units = {0: ("mmHg", 60.0, -1.0), 2: ("kPa", 8.0, 0.0)}
    records[2].new_units = {0: None}                        # switched off again
    path = tmp_path / "units.adicht"
    write_synthetic(path, _channels(), records, version=v10["version"])
    with AdichtFile(path) as f:
        assert [[r.value_label(c) for c in range(3)] for r in f.records] == [["g", "V", "V"], ["mmHg", "V", "kPa"], ["V", "V", "kPa"]]
        x = records[1].data[0]
        assert np.allclose(f.records[1].read(0), 60.0 * x * LSB - 1.0)       # both blocks of the record
        assert np.allclose(f.records[0].read(0), 2.0 * records[0].data[0] * LSB + 0.5)
        assert np.allclose(f.records[2].read(0), records[2].data[0] * LSB)
        t = f.block_table(0, fill=True)
        assert t.mx[3] == pytest.approx(60.0 * x[:16000].max() * LSB - 1.0)


def test_hundreds_of_units_objects(tmp_path, v10):
    """Object ids run past 255."""
    records = _records((10,) * 120)
    for i, r in enumerate(records):
        r.new_units = {c: (f"u{i}", 1.0 + i, float(c)) for c in range(3)}
    path = tmp_path / "many.adicht"
    write_synthetic(path, _channels(), records, version=v10["version"])
    with AdichtFile(path) as f:
        assert len(f.chart.units) == 360
        for i in (0, 85, 86, 119):
            assert np.allclose(f.records[i].read(2), (1.0 + i) * records[i].data[2] * LSB + 2.0)


def test_a_conversion_cannot_change_within_a_record(tmp_path, v10):
    records = _records((40_000, 1_500))
    records[1].new_units = {1: ("mmHg", 60.0, 0.0)}

    def change(mp):         # block 2 of the first record refers to channel 1's units object for channel 2
        at = _entries(mp)[4] + _V10_ENTRY_UNITS
        assert struct.unpack_from("<I", mp, at) == (2,)
        return _put(mp, at, "<I", 1)

    path = _write(tmp_path / "within.adicht", v10["version"], _channels(), records, change)
    with pytest.raises(ChartDataError, match="units conversion of channel 2 changes within record 1"):
        AdichtFile(path)


# -- channel entries that do not follow the description ------------------------------------
def _other_entries(mp):
    """Every entry with another constant after its tag: the entries are no longer found."""
    out = bytearray(mp)
    for at in _entries(mp):
        struct.pack_into("<d", out, at + 4, 0.5)
    return bytes(out)


def test_without_channel_entries_the_units_are_matched_by_their_order(tmp_path, capsys, v10):
    records = _records()
    path = _write(tmp_path / "order.adicht", v10["version"], _channels(), records, _other_entries)
    with AdichtFile(path) as f:
        assert f.parse_mode == "legacy" and not f.chart.has_entries and f.channel_record(0, 0) is None
        assert [f.records[1].value_label(c) for c in range(3)] == ["g", "V", "V"]
        assert np.allclose(f.records[0].read(0), 2.0 * records[0].data[0] * LSB + 0.5)
        assert np.array_equal(f.records[1].read_raw(2), records[1].data[2])
    with pytest.raises(SystemExit) as e:
        main(["check", path])
    assert "nothing to check against" in str(e.value)


def test_units_that_cannot_be_matched_are_not_guessed(tmp_path, v10):
    """Four units objects for three channels and no entries to say which is whose: the samples come as counts,
    not in the units of the first record."""
    records = _records()
    records[1].new_units = {1: ("mmHg", 60.0, 0.0)}
    path = _write(tmp_path / "counts.adicht", v10["version"], _channels(), records, _other_entries)
    with AdichtFile(path) as f:
        assert len(f.chart.units) == 4
        assert [[r.value_label(c) for c in range(3)] for r in f.records] == [["counts"] * 3] * 2
        assert np.array_equal(f.records[1].read(1), records[1].data[1])


# -- block headers -----------------------------------------------------------------------
@pytest.mark.parametrize("lengths", [(48_000,), (40_000, 1_500), (16_000, 16_000)])
def test_a_block_header_that_is_not_recognised_is_noticed(tmp_path, lengths, v10):
    """With two channels and three whole blocks the six sub-blocks also divide over two blocks."""
    def change(mp):                                         # a time zone that is no whole number of seconds
        return _put(mp, _headers(mp)[1] + 20, "<d", 0.5)

    path = _write(tmp_path / "missed.adicht", v10["version"], _channels(2), _records(lengths, 2), change)
    with pytest.raises(AdichtionError):
        AdichtFile(path)
    if lengths == (48_000,):
        with pytest.raises(AdichtFormatError, match="3 channels of sample data for 2 channel entries"):
            AdichtFile(path)


@pytest.mark.parametrize("ticks, message", [((16000, 16000, 16000), "40000 samples in the first 48000 ticks"),
                                            ((16000, 8000, 16000), "32000 samples in the first 24000 ticks")])
def test_block_headers_with_other_tick_counts_are_noticed(tmp_path, ticks, message, v10):
    """The blocks have 16000, 16000 and 8000 ticks.  Twice or half of that "fits" too, as for a channel at another
    rate, and in the second case the record's total is right."""
    def change(mp):
        for at, t in zip(_headers(mp), ticks):
            mp = _put(mp, at + 40, "<i", t)
        return mp

    path = _write(tmp_path / "ticks.adicht", v10["version"], _channels(), _records(), change)
    with pytest.raises(BlocksFormatError, match=f"record 1 channel 1: {message}"):
        AdichtFile(path)


def test_the_tick_rate_cannot_change_within_a_record(tmp_path, v10):
    path = _write(tmp_path / "rates.adicht", v10["version"], _channels(), _records(),
                  lambda mp: _put(mp, _headers(mp)[1] + 4, "<d", 0.0005))
    with pytest.raises(ChartDataError, match="the tick rate changes within record 1"):
        AdichtFile(path)


@pytest.mark.parametrize("start", [0.0, 315_532_800.0])
def test_a_clock_that_was_never_set(tmp_path, start, v10):
    """An old PC with a flat battery starts at 1970 or 1980."""
    records = _records((32_000, 32_000), 2)
    records[0].start_utc = start
    path = tmp_path / "clock.adicht"
    write_synthetic(path, _channels(2), records, version=v10["version"])
    with AdichtFile(path) as f:
        assert [r.info.start_utc for r in f.records] == [start, START + 100.0]
        assert np.array_equal(f.records[1].read_raw(1), records[1].data[1])


@pytest.mark.parametrize("rate", [40_000, 400, 3, 1, 0.5, 1 / 60])
def test_tick_rates(tmp_path, rate, v10):
    records = _records((50,))
    path = tmp_path / "rate.adicht"
    write_synthetic(path, _channels(), records, tick_rate=rate, version=v10["version"])
    with AdichtFile(path) as f:
        got = f.records[0].tick_rate_hz
        assert got == rate if rate >= 1 else got == pytest.approx(rate, rel=1e-12)


@pytest.mark.parametrize("period", [5e-324, float("nan"), float("inf"), -0.001, 0.0])
def test_an_impossible_tick_period_is_refused(tmp_path, period, v10):
    path = _write(tmp_path / "period.adicht", v10["version"], _channels(), _records((1_500,)),
                  lambda mp: _put(mp, _headers(mp)[0] + 4, "<d", period))
    with pytest.raises(ChartDataError, match="no block header"):
        AdichtFile(path)


@pytest.mark.parametrize("what", ["count", "channel", "empty text"])
def test_comments_that_cannot_be_read_are_not_dropped(tmp_path, what, v10):
    v15 = v10["version"] == 15
    records = _records()
    if what == "empty text":
        records[0].comments = [(16263, -1, "")]             # ends with zero bytes, as a list without comments does

    def change(mp):                                         # the only comment of the first record's second block
        end = _headers(mp)[2]
        n = 14 if what != "empty text" else 1               # its text is "first comment", or none
        at = end - (12 + 2 * n if v15 else 4 + n) - 2 - 2   # the channel: before the tick, which is before the text
        assert struct.unpack_from("<hH", mp, at) == (-1, 263)
        count = at - (12 if v15 else 2) - 2
        assert struct.unpack_from("<h", mp, count) == (1,)
        return _put(mp, at, "<h", -7) if what != "count" else _put(mp, count, "<h", 2)

    path = _write(tmp_path / "comments.adicht", v10["version"], _channels(), records, change)
    with pytest.raises(ChartDataError, match="the comments of record 1 block 2 cannot be read"):
        AdichtFile(path)


@pytest.mark.parametrize("version", [10, 15, 26, 29])
def test_a_map_stream_cut_short_in_its_header(version):
    """An error of the reader's own at every length."""
    channels, records = _channels(), _records((100,))
    if version < 20:
        mp = build_old_map_stream(channels, records, 1000, build_blocks_stream(channels, records)[1], version)
    else:
        from adichtion.synth import build_map_stream
        blocks, index = build_blocks_stream(channels, records)
        mp = build_map_stream(channels, records, 1000, index, len(blocks), version)
    for n in range(4, 49):
        with pytest.raises(ChartDataError, match="cut short in its header"):
            parse_chart_data(mp[:n])


# -- the command line -----------------------------------------------------------------------
def test_check_and_info(capsys, v10):
    code, out = _check(capsys, v10["path"])
    if v10["version"] == 15:
        assert code == 0 and out == "12 blocks checked, 0 mismatches\nVERDICT: match"
    else:
        assert code == 0 and "12 blocks decoded, each where the Map stream says it is" in out
        assert "the samples are compared with nothing" in out and out.endswith("VERDICT: readable, not compared")
    main(["info", v10["path"]])
    out = capsys.readouterr().out
    assert f"format v{v10['version']}, 2 records, 3 channels" in out and "2 * V + 0.5 -> g" in out


def test_check_compares_the_samples_with_the_min_max_of_a_v15_file(tmp_path, capsys, v10):
    """One stored max that is one count off.  In a v10 file the same bytes say nothing."""
    records = _records()
    x = records[0].data[1][16000:32000]                         # channel 2 in the second block
    path = _write(tmp_path / "max.adicht", v10["version"], _channels(), records,
                  lambda mp: _put(mp, _entries(mp)[4] + 36, "<f", float(x.max()) + 1))
    code, out = _check(capsys, path)
    if v10["version"] == 15:
        assert code == 1 and out.endswith("12 blocks checked, 1 mismatches\nVERDICT: MISMATCH")
        assert out.startswith("record 1 channel 2 block 2: decoded ")
    else:
        assert code == 0 and out.endswith("VERDICT: readable, not compared")


@pytest.mark.parametrize("without, checked", [(range(12), 0), ([4], 11)], ids=["all", "one"])
def test_check_of_a_v15_file_that_lacks_min_max(tmp_path, capsys, without, checked):
    """Not seen, but v10 has a NaN for each: what is compared is what the verdict says."""
    def change(mp):
        for i in without:
            mp = _put(mp, _entries(mp)[i] + 32, "<II", 0x7F887000, 0x7F887000)
        return mp

    records = _records()
    path = _write(tmp_path / "none.adicht", 15, _channels(), records, change)
    code, out = _check(capsys, path)
    if checked:
        assert out == "11 blocks checked, 0 mismatches, 1 blocks without a stored min/max\nVERDICT: match"
    else:
        assert "12 blocks decoded" in out and out.endswith("VERDICT: readable, not compared")
    assert code == 0
    with AdichtFile(path) as f:                                 # and the block is decoded for its min/max
        lo, hi = f.block_minmax(0, 1)
        x = records[0].data[1][16000:32000]
        assert (lo[1], hi[1]) == (x.min(), x.max())


def test_check_finds_a_map_stream_that_disagrees_with_the_samples(tmp_path, v10):
    path = _write(tmp_path / "offset.adicht", v10["version"], _channels(), _records(),
                  lambda mp: _put(mp, _entries(mp)[5] - 8, "<i", 4))
    with pytest.raises(SystemExit) as e:
        main(["check", path])
    assert "MISMATCH" in str(e.value)


def test_check_says_how_much_of_a_cut_off_file_can_be_read(tmp_path, capsys, v10):
    channels, records = _channels(), _records()
    blocks, index = build_blocks_stream(channels, records)
    mp = build_old_map_stream(channels, records, 1000, index, v10["version"])
    raw = build_old_container({"Map": mp, "Blocks_0": blocks}, 4096, v10["version"])
    path = tmp_path / "cut.adicht"
    path.write_bytes(raw[:raw.index(blocks[index[(0, 2, 1)][0]:][:64]) + 100])      # in the third block's second channel
    with pytest.raises(SystemExit) as e:
        main(["check", str(path)])
    out = capsys.readouterr().out
    assert e.value.code == 1 and out.rstrip().endswith("VERDICT: DAMAGED")
    assert "record 1: 2 of 3 blocks readable in every channel; the first unreadable block is block 3 at 32.000 s" in out


def test_header_summary_of_an_unreadable_file(v10, tmp_path, capsys):
    """A file adichtion cannot open still gets its header shown: format version and both layouts."""
    from adichtion.container import header_summary
    raw = bytearray(open(v10["path"], "rb").read())
    struct.pack_into("<i", raw, 0x100, 0)                  # an implausible cluster size
    bad = tmp_path / "bad.adicht"
    bad.write_bytes(bytes(raw))
    lines = header_summary(bad)
    assert 'signature: "ADInstruments Compound File"' in lines
    assert any(l.startswith("container format: v1") and l.endswith("(legacy layout, §1.6)") for l in lines)
    assert any(l.startswith("container: cannot be read (implausible cluster size 2**0)") for l in lines)
    with pytest.raises(SystemExit):
        main(["info", str(bad)])
    assert "container format: v1" in capsys.readouterr().err
    good = header_summary(v10["path"])
    assert any(l.startswith("Map stream: magic aa aa 0") for l in good)


# -- the writer -------------------------------------------------------------------------------
def test_the_writer_refuses_what_is_not_known_of_these_formats(tmp_path):
    r = _records((100,))
    for channels, kw in ((_channels(), dict(version=12)), (_channels(), dict(version=10, video=True)),
                         ([SynthChannel("A", "float32")] * 3, dict(version=10)),
                         ([SynthChannel("A", rate_hz=100)] * 3, dict(version=15)), (_channels(), dict(version=10, layout="legacy"))):
        with pytest.raises(ValueError, match="only v10 and v15"):
            write_synthetic(tmp_path / "x.adicht", channels, r, **kw)
    r[0].new_units = {0: None}
    with pytest.raises(ValueError, match="new_units"):
        write_synthetic(tmp_path / "x.adicht", _channels(), r)
