"""The viewer with a file of an older format (v10, v15; docs/FORMAT.md §3.8): every block has the units it was recorded
with.  A v15 file is drawn from its stored min/max first; a v10 file stores none and is drawn from decoded blocks."""
import numpy as np
import pytest

from adichtion.synth import SynthChannel, SynthRecord, write_synthetic
from helpers import pump, wait_until

LSB = 10.0 * 1.024 / 32768


@pytest.fixture(scope="module", params=[10, 15], ids=["v10", "v15"])
def old_doc(request, tmp_path_factory):
    """Two blocks of 100 s at 1 kHz; the first channel's units conversion is changed before the second."""
    rng = np.random.default_rng(4)
    records = [SynthRecord(100_000, comments=[(50_000, -1, "mid")],
                           data={c: 3000 + np.cumsum(rng.integers(-9, 10, 100_000)) for c in range(2)}) for _ in range(2)]
    records[1].new_units = {0: ("mmHg", 60.0, 0.0)}
    path = tmp_path_factory.mktemp("oldui") / "old.adicht"
    write_synthetic(path, [SynthChannel("Flow", units=("L/s", 2.0, 0.0)), SynthChannel("Pmo")], records, version=request.param)
    return str(path), records, request.param


def test_an_old_file_opens_like_any_other(qapp, window, old_doc):
    path, records, version = old_doc
    assert window.open_file_sync(path)
    stack, f = window.stack, window.file
    assert f.parse_mode == "legacy" and stack.visible_channels == [0, 1]
    assert wait_until(qapp, lambda: all(p.level for p in stack.plots[:2]), timeout=30)
    pump(qapp, 0.5)
    summary = window.info.summary.text()
    assert f"LabChart format v{version}" in summary and "2 blocks" in summary and "fallback" not in summary
    table = window.info.channels
    assert [table.item(0, col).text() for col in range(1, 6)] == ["Flow", "raw", "1000", "L/s", "±10 V"]

    # the whole file: both blocks are drawn, each in its own units
    flow = stack.plots[0]
    for i, (b, slope) in enumerate(zip(stack.timeline.blocks, (2.0, 60.0))):
        inside = (flow._curve_x >= b.start_s) & (flow._curve_x <= b.start_s + b.duration_s) & np.isfinite(flow._curve_y)
        y, x = flow._curve_y[inside], records[i].data[0] * LSB * slope
        assert len(y) > 10 and x.min() - 1e-9 <= y.min() and y.max() <= x.max() + 1e-9
        assert y.max() - y.min() > 0.9 * (x.max() - x.min())

    # and down to the samples in the second block
    t = stack.timeline.blocks[1].start_s + 20.0
    stack.set_range(t, t + 0.3)
    assert wait_until(qapp, lambda: flow.level == "samples", timeout=30)


def test_an_old_file_without_readable_channel_entries_says_so(qapp, window, old_doc, monkeypatch):
    from adichtion import chartdata
    monkeypatch.setattr(chartdata, "_v10_entries", lambda *a: None)
    path, _records, _version = old_doc
    assert window.open_file_sync(path)
    assert "units matched to the channels by their order" in window.info.summary.text()
    assert window.file.units_for(0) is None             # three units objects for two channels: not guessed
