"""Records that leave channel slots out (docs/FORMAT.md §3.4).

A record can hold an inactive slot (a zero byte instead of a channel entry) and can end its list
before the file's last channel (channels added after it was recorded).  Such a channel has no
samples there, and the entries after it are no longer at the place of their number.  Every channel
of the synthetic files has its own units, so a value scaled as another channel's shows."""
from __future__ import annotations

import struct
import warnings

import numpy as np
import pytest

from adichtion import AdichtContainer, AdichtFile
from adichtion.blocks import FLAG_PACKED, BlocksFormatError, OwnBlocks, SubBlock, SubBlockIndex
from adichtion.chartdata import ChartDataError, parse_chart_data
from adichtion.cli import main as cli_main
from adichtion.export import export_selections, table_plan, upsampling_notice, whole_file
from adichtion.infer import infer_record
from adichtion.synth import (SynthChannel, SynthMacChannel, SynthMacRecord, SynthRecord, write_mac_document,
                             write_synthetic)
from adichtion.ui import lod
from adichtion.ui.timeline import Timeline

TICK = 1000
A, B, SLOW, CALC, UNUSED = range(5)
CHANNELS = [SynthChannel("A", units=("ua", 2.0, 1.0)), SynthChannel("B", units=("ub", 3.0, 0.0), range_volts=2.0),
            SynthChannel("Slow", units=("us", 5.0, 0.0), rate_hz=100),
            SynthChannel("Calc", "float32", units=("uc", 7.0, 0.0)), SynthChannel("Unused")]
# (ticks, channels stored, slots listed)
RECORDS = ((40_000, (A, SLOW), 3),              # slot 1 inactive, slots 3 and 4 not listed
           (17_000, (B, CALC), 5),              # slots 0, 2 and 4 inactive
           (5_000, (B,), 2),                    # slot 0 inactive, the rest not listed
           (20_500, (A, B, SLOW, CALC), 5))


def make_records() -> list[SynthRecord]:
    rng = np.random.default_rng(21)
    records = []
    for ticks, stored, slots in RECORDS:
        r = SynthRecord(ticks, comments=[(ticks // 2, -1, "mid")], slots=slots)
        for c in stored:
            x = np.cumsum(rng.integers(-9, 10, ticks // 10 if c == SLOW else ticks))
            r.data[c] = (x * 0.25).astype(np.float32) if c == CALC else x
        records.append(r)
    return records


@pytest.fixture(scope="module", params=[26, 29])
def doc(request, tmp_path_factory):
    records = make_records()
    path = tmp_path_factory.mktemp("slots") / f"slots_v{request.param}.adicht"
    write_synthetic(path, CHANNELS, records, tick_rate=TICK, version=request.param)
    return str(path), records


def _values(c: int, x) -> np.ndarray:
    """What the stored samples ``x`` of channel ``c`` read as, in its own units."""
    _name, slope, offset = CHANNELS[c].units
    return slope * (np.asarray(x, dtype=np.float64) * CHANNELS[c].stored_lsb) + offset


# -- reading ------------------------------------------------------------------------------------------
def test_every_channel_reads_in_its_own_units(doc):
    path, records = doc
    with AdichtFile(path) as f:
        assert f.parse_mode == "sequential" and f.n_channels == 5
        for rec, src, (_t, stored, _s) in zip(f.records, records, RECORDS):
            assert [e.channel for e in rec.info.channels] == list(stored)
            for c in range(5):
                assert rec.has_data(c) == (c in stored), (rec.index, c)
                if c not in stored:
                    continue
                assert f.channel_record(rec.index, c).channel == c
                assert np.array_equal(rec.read_raw(c), src.data[c])
                np.testing.assert_allclose(rec.read(c), _values(c, src.data[c]), rtol=1e-12)
                assert rec.value_label(c) == CHANNELS[c].units[0]
                assert rec.sample_rate_hz(c) == (100 if c == SLOW else TICK)
                mins, maxs = f.block_minmax(rec.index, c)
                assert mins.min() == src.data[c].min() and maxs.max() == src.data[c].max()


def test_a_channel_left_out_of_a_record_has_nothing_there(doc):
    path, _ = doc
    with AdichtFile(path) as f, warnings.catch_warnings():
        warnings.simplefilter("error")
        for rec, (ticks, stored, _s) in zip(f.records, RECORDS):
            for c in set(range(4)) - set(stored):
                assert f.channel_record(rec.index, c) is None
                assert rec.n_blocks(c) == 0 and rec.n_samples(c) == 0 and rec.samples_per_tick(c) == 0
                assert f.index.get(rec.index, 0, c) is None and len(f.decode_block(rec.index, 0, c)) == 0
                assert f.index.sample_bounds(rec.index, c).tolist() == [0]
                assert len(rec.read(c)) == len(rec.read_raw(c)) == len(rec.time(channel=c)) == 0
                assert rec.sample_at(c, 10) is None
                assert all(len(v) == 0 for v in rec.block_envelope(c) + rec.block_spans(c) + f.block_minmax(rec.index, c))
                assert all(len(v) == 0 for v in rec.overview(c, 50))
                assert np.isnan(rec.quick_overview(c, 50)[1]).all()
                up = rec.read_ticks(c, 5, 105)                      # one value per tick: there is none
                assert len(up) == 100 and np.isnan(up).all()
                # what the values would be called: as in the record that stores the channel
                assert rec.value_label(c) == CHANNELS[c].units[0]
                assert f.units_for(c, rec.index).units == CHANNELS[c].units[0]


def test_what_a_channel_is_comes_from_the_first_record_that_stores_it(doc):
    path, _ = doc
    with AdichtFile(path) as f:
        assert [f.first_record(c) for c in range(5)] == [0, 1, 0, 1, 0]
        infos = f.channels
        assert [i.dtype for i in infos] == ["int16", "int16", "int16", "float32", "none"]
        assert [i.samples_per_tick for i in infos] == [1.0, 1.0, 0.1, 1.0, 0.0]
        assert [i.units.units for i in infos[:4]] == ["ua", "ub", "us", "uc"]
        assert infos[B].range_volts == pytest.approx(2.0)


def test_a_channel_no_record_stores_has_no_data(doc):
    path, _ = doc
    with AdichtFile(path) as f:
        assert [f.has_data(c) for c in range(5)] == [True] * 4 + [False]
        assert f.units_for(UNUSED) is None and len(f.records[0].read_ticks(UNUSED)) == 0
        with pytest.raises(ValueError, match=r"^channel\(s\) 5 are not stored in this file$"):
            table_plan(f.records[0], [A, UNUSED])


def test_the_block_table_and_the_curves_skip_the_records_without_the_channel(doc):
    path, records = doc
    with AdichtFile(path) as f:
        tl = Timeline(f)
        for c in range(4):
            stored = [c in s for _t, s, _n in RECORDS]
            tab = f.block_table(c)
            assert [bool(n) for n in np.diff(tab.first)] == stored
            lo, hi = lod.global_range(f, c)
            ys = np.concatenate([_values(c, r.data[c]) for r in records if c in r.data])
            assert lo == pytest.approx(ys.min(), rel=1e-6) and hi == pytest.approx(ys.max(), rel=1e-6)
            for coarse in (True, False):
                x, y, _level = lod.curve_for_range(f, tl, c, 0.0, tl.duration_s, 400, coarse=coarse)
                drawn = x[np.isfinite(y)]
                for b, has in zip(tl.blocks, stored):
                    inside = (drawn > b.start_s) & (drawn < b.start_s + b.duration_s)
                    assert inside.any() == has, (c, b.index, coarse)
            stats = lod.interval_stats(f, tl, c, 0.0, tl.duration_s)
            assert stats["min"] == pytest.approx(ys.min()) and stats["n"] == len(ys)


# -- export -------------------------------------------------------------------------------------------
@pytest.mark.parametrize("fmt", ["csv", "tsv", "txt", "xlsx", "mat"])
def test_an_export_of_every_block_leaves_the_missing_channels_empty(doc, tmp_path, fmt):
    path, _ = doc
    out = tmp_path / f"all.{fmt}"
    channels = [A, B, SLOW, CALC]
    with AdichtFile(path) as f:
        n = export_selections(f, whole_file(f), channels, out, fmt=fmt)
        want = [np.column_stack([r.read_ticks(c) if SLOW in s else r.read(c) if c in s else np.full(t, np.nan)
                                 for c in channels]) for r, (t, s, _n) in zip(f.records, RECORDS)]
        assert n == sum(len(w) for w in want) == sum(t for t, _s, _n in RECORDS)
        assert [np.isnan(w).all(axis=0).tolist() for w in want] == \
            [[c not in s for c in channels] for _t, s, _n in RECORDS]
    if fmt in ("csv", "tsv"):
        sep = "," if fmt == "csv" else "\t"
        lines = out.read_text(encoding="utf-8").splitlines()
        # one header for all blocks: a channel the first block leaves out is still named by its units
        assert lines[0].split(sep)[2:6] == ["A [ua]", "B [ub]", "Slow [us]", "Calc [uc]"]
        got = np.array([[float(v) for v in ln.split(sep)[:6]] for ln in lines[1:]])
        for i, w in enumerate(want):
            np.testing.assert_allclose(got[got[:, 0] == i + 1][:, 2:], w, rtol=1e-6)
    elif fmt == "txt":
        lines = out.read_text(encoding="utf-8").splitlines()
        assert [ln for ln in lines if ln.startswith("UnitName=")] == ["UnitName=\tua\tub\tus\tuc"] * 4
        got = np.array([[float(v) for v in ln.split("\t")[:5]] for ln in lines if "=" not in ln])
        np.testing.assert_allclose(got[:, 1:], np.concatenate(want), rtol=1e-6)
    elif fmt == "xlsx":
        openpyxl = pytest.importorskip("openpyxl")
        wb = openpyxl.load_workbook(out, read_only=True)
        for ws, w in zip(wb.worksheets, want):
            got = np.array([[np.nan if v is None else v for v in row] for row in
                            ws.iter_rows(min_row=2, min_col=2, max_col=5, values_only=True)], dtype=np.float64)
            np.testing.assert_allclose(got, w, rtol=1e-12)
        wb.close()
    else:
        sio = pytest.importorskip("scipy.io")
        m = sio.loadmat(out)
        for i, w in enumerate(want):
            np.testing.assert_allclose(m[f"data_block{i + 1}"].T, w, rtol=1e-12)


@pytest.mark.parametrize("fmt", ["csv", "txt", "xlsx", "mat"])
def test_a_block_that_stores_none_of_the_channels_gives_no_rows(doc, tmp_path, fmt):
    path, records = doc
    with AdichtFile(path) as f:
        assert table_plan(f.records[0], [CALC]) == (TICK, {})
        out = tmp_path / f"one.{fmt}"
        assert export_selections(f, whole_file(f), [CALC], out, fmt=fmt) == 17_000 + 20_500
        if fmt == "csv":
            table = np.genfromtxt(out, delimiter=",", skip_header=1, usecols=range(3))
            assert sorted(set(table[:, 0])) == [2, 4]
            np.testing.assert_allclose(table[:, 2], np.concatenate([_values(CALC, records[i].data[CALC]) for i in (1, 3)]),
                                       rtol=1e-6)


def test_the_notice_names_only_channels_that_are_up_sampled(doc):
    path, _ = doc
    with AdichtFile(path) as f:
        sels = whole_file(f)
        assert "channel 3 from 100 Hz (" in upsampling_notice(f, sels, [A, B, SLOW, CALC])
        assert upsampling_notice(f, sels[1:3], [A, B, SLOW, CALC]) is None      # neither block stores the slow one
        assert upsampling_notice(f, sels, [A, B, CALC]) is None


# -- the command line -------------------------------------------------------------------------------
def _run(capsys, *argv) -> tuple[int, str]:
    code = 0
    try:
        cli_main([str(a) for a in argv])
    except SystemExit as exc:
        code = exc.code
    return code, capsys.readouterr().out


def test_check_reads_what_each_record_stores(doc, capsys):
    path, _ = doc
    code, out = _run(capsys, "check", path)
    assert code == 0 and "VERDICT: match" in out and "0 mismatches" in out


def test_info_describes_a_channel_added_later_by_its_first_record(doc, capsys):
    path, _ = doc
    code, out = _run(capsys, "info", path)
    line = {ln.split()[1]: ln for ln in out.splitlines() if " Hz  range" in ln}
    assert code == 0 and set(line) == {"A", "B", "Slow", "Calc"}
    assert "1000 Hz" in line["Calc"] and "values in uc" in line["Calc"]
    assert "(not in record 1: as in record 2)" in line["Calc"] and "not in record" not in line["A"]
    assert "Unused               not stored  (no data)" in out


@pytest.mark.parametrize("record", [1, 2, 3, 4])
def test_verify_accepts_an_export_with_empty_columns(doc, tmp_path, capsys, record):
    path, _ = doc
    out = tmp_path / "v.txt"
    assert _run(capsys, "export", path, "-o", out, "--record", record, "--channels", "1-4")[0] == 0
    code, text = _run(capsys, "verify", path, out, "--record", record, "--channels", "1-4")
    assert code == 0 and "VERDICT: match" in text


def test_infer_and_bench_run(doc, capsys):
    path, _ = doc
    with AdichtFile(path) as f:
        assert infer_record(f.records[0], only_float=False)[B] == []
    code, out = _run(capsys, "infer", path, "--record", 1)
    assert code == 0 and "no samples in record 1" in out
    from adichtion.bench import run_bench
    report = run_bench(path, export_seconds=5)
    assert report["file"]["sample_rates_hz"] == [100.0, 1000.0] and report["file"]["channels_with_data"] == 4


# -- a channel switched off throughout ------------------------------------------------------------------
@pytest.fixture(params=[26, 29])
def volume_off(request, tmp_path):
    """Four channels, the second switched off in both records.  Every record then stores three, so the sub-blocks
    divide evenly: adichtion 1.2.0 and earlier read the file by the scan as three channels with the first three
    titles, and showed and exported the pressure as the volume."""
    channels = [SynthChannel("Flow", units=("L/s", 2.0, 0.0)), SynthChannel("Volume", units=("L", 3.0, 0.0)),
                SynthChannel("Pressure", units=("cmH2O", 50.0, 0.0)), SynthChannel("CO2", units=("kPa", 5.0, 0.0))]
    records = [SynthRecord(n, data={c: np.arange(n) % 500 + 1000 * c for c in (0, 2, 3)}) for n in (40_000, 20_000)]
    path = tmp_path / f"volume_off_v{request.param}.adicht"
    write_synthetic(path, channels, records, tick_rate=TICK, version=request.param)
    return str(path), channels, records


def test_a_channel_switched_off_throughout_leaves_the_others_their_names(volume_off, tmp_path):
    path, channels, records = volume_off
    with AdichtFile(path) as f:
        assert f.parse_mode == "sequential"
        assert [c.title for c in f.channels] == ["Flow", "Volume", "Pressure", "CO2"]
        assert [f.has_data(c) for c in range(4)] == [True, False, True, True]
        for rec, src in zip(f.records, records):
            for c in (0, 2, 3):
                assert np.array_equal(rec.read_raw(c), src.data[c])
                name, slope, _offset = channels[c].units
                np.testing.assert_allclose(rec.read(c), slope * src.data[c] * channels[c].stored_lsb, rtol=1e-12)
                assert rec.value_label(c) == name
        out = tmp_path / "out.csv"
        export_selections(f, whole_file(f), [0, 2, 3], out, fmt="csv")
    assert out.read_text(encoding="utf-8").startswith("block,time_s,Flow [L/s],Pressure [cmH2O],CO2 [kPa]")


def test_the_scan_refuses_a_file_whose_channels_it_cannot_tell_apart(volume_off, tmp_path, monkeypatch, capsys):
    """The fallback for a Map stream the grammar cannot read counts the channels by dividing the sub-blocks; when the
    file lists another number, it cannot know which are missing, and the names would be shifted."""
    def unreadable(mp):
        raise ChartDataError("not by the grammar")
    monkeypatch.setattr("adichtion.chartdata.parse_sequential", unreadable)
    path, channels, _records = volume_off
    with pytest.raises(ChartDataError, match="lists 4 channels but holds sample data for 3"):
        AdichtFile(path)
    with pytest.raises(SystemExit):
        cli_main(["check", path])
    assert "where: the Map stream" in capsys.readouterr().out
    # with every channel stored, the scan still reads the file
    everything = tmp_path / "all.adicht"
    write_synthetic(everything, channels, [SynthRecord(5_000, data={c: np.arange(5_000) + c for c in range(4)})],
                    tick_rate=TICK)
    with AdichtFile(str(everything)) as f:
        assert f.parse_mode == "scan" and [c.title for c in f.channels] == [c.title for c in channels]


# -- the layers below ---------------------------------------------------------------------------------
def test_a_record_that_lists_more_slots_than_the_header_is_refused(doc):
    path, _ = doc
    with AdichtContainer(path) as c:
        mp = bytearray(c.read_stream(c.find_stream("Map")))
    at = mp.index(b"ADInstruments Chart Data\x00") + 25 + 4         # the header's channel count
    assert struct.unpack_from("<h", mp, at)[0] == 5
    struct.pack_into("<h", mp, at, 4)
    with pytest.raises(ChartDataError, match="record 1 lists 5 channels, the header 4"):
        parse_chart_data(bytes(mp), strict=True)


def _sb(i: int, n: int) -> SubBlock:
    return SubBlock(index=i, offset=100 * i, body_offset=100 * i + 16, body_size=2 * n, flags=FLAG_PACKED, n_samples=n)


def test_the_sub_block_index_with_channels_left_out():
    # two records of one block: channels 0 and 2, then 1 (and 2 in blocks of its own); channel 3 never
    own = OwnBlocks((_sb(3, 50),), ticks=(50,), rate=(100, 1000))
    idx = SubBlockIndex([_sb(0, 700), _sb(1, 700), _sb(2, 500)], [[700], [500]], None, own={(1, 2): own}, n_channels=4,
                        present=[[0, 2], [1, 2]])
    assert [[idx.is_stored(r, c) for c in range(4)] for r in range(2)] == [[True, False, True, False],
                                                                          [False, True, True, False]]
    assert idx.get(0, 0, 2).index == 1 and idx.get(1, 0, 1).index == 2 and idx.get(1, 0, 2).index == 3
    assert idx.get(0, 0, 1) is None and idx.n_blocks(0, 1) == 0 and not idx.has_own_blocks(0, 1)
    assert [idx.first_record(c) for c in range(5)] == [0, 1, 0, None, None]
    assert [idx.channel_dtype(c) for c in range(4)] == ["int16", "int16", "int16", "none"]
    with pytest.raises(BlocksFormatError, match="3 sub-blocks for 2 blocks"):
        SubBlockIndex([_sb(0, 700), _sb(1, 700), _sb(2, 500)], [[700], [500]], None, n_channels=2, present=[[0], [1]])


def test_the_writer_refuses_slots_that_do_not_hold_its_channels(tmp_path):
    r = SynthRecord(100, slots=1)
    r.data = {1: np.arange(100)}
    with pytest.raises(ValueError, match="lists 1 of 2 channel slots, and stores channel 2"):
        write_synthetic(tmp_path / "x.adicht", [SynthChannel("A"), SynthChannel("B")], [r])
    r.slots = None
    with pytest.raises(ValueError, match="legacy layout"):
        write_synthetic(tmp_path / "x.adicht", [SynthChannel("A"), SynthChannel("B")], [r], layout="legacy")


def test_a_mac_document_with_an_input_switched_off_in_one_block(tmp_path):
    """The same in a LabChart for Mac document, whose block index gives such an input no data in that block."""
    rng = np.random.default_rng(2)
    emg, poes = (np.cumsum(rng.integers(-30, 31, 20_000)) for _ in range(2))
    channels = [SynthMacChannel("EMG", 1, "V", 2.048),
                SynthMacChannel("Poes", 1, "V", 10.24, units=("cmH2O", 33.9, 1.4, True))]
    path = tmp_path / "mac document"
    write_mac_document(path, channels, [SynthMacRecord(20_000, [emg, None], 1_700_000_000.0),
                                        SynthMacRecord(20_000, [emg, poes], 1_700_000_100.0)], tick_rate=TICK)
    with AdichtFile(str(path)) as f:
        assert [r.has_data(1) for r in f.records] == [False, True] and f.first_record(1) == 1
        assert f.channel_info(1).units.units == f.records[0].value_label(1) == "cmH2O"
        out = tmp_path / "mac.csv"
        assert export_selections(f, whole_file(f), [0, 1], out, fmt="csv") == 40_000
        assert out.read_text(encoding="utf-8").splitlines()[0].startswith("block,time_s,EMG [V],Poes [cmH2O]")
        table = np.genfromtxt(out, delimiter=",", skip_header=1, usecols=range(4))
        assert np.isnan(table[:20_000, 3]).all()
        np.testing.assert_allclose(table[20_000:, 3], f.records[1].read(1), rtol=1e-6)
