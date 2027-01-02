"""The viewer with records that leave channel slots out (docs/FORMAT.md §3.4): a channel added after the first block is
named and measured by the block that stores it, and the blocks without a channel leave its plot empty there."""
import numpy as np
import pytest

from adichtion.synth import SynthChannel, SynthRecord, write_synthetic
from helpers import pump, wait_until

A, B, LATE, UNUSED = range(4)


@pytest.fixture(scope="module")
def slots_doc(tmp_path_factory):
    """Three blocks of 60 s at 1 kHz: channel B is inactive in the second, channel Late (100 Hz) is not listed in the
    first two, and no block stores the last channel."""
    rng = np.random.default_rng(4)
    records = []
    for stored, slots in (((A, B), 2), ((A,), 2), ((A, B, LATE), 4)):
        r = SynthRecord(60_000, comments=[(30_000, -1, "mid")], slots=slots)
        r.data = {c: np.cumsum(rng.integers(-9, 10, 6_000 if c == LATE else 60_000)) for c in stored}
        records.append(r)
    path = tmp_path_factory.mktemp("slotsui") / "slots.adicht"
    write_synthetic(path, [SynthChannel("A", units=("ua", 2.0, 0.0)), SynthChannel("B", units=("ub", 3.0, 0.0)),
                           SynthChannel("Late", units=("ul", 5.0, 0.0), rate_hz=100, range_volts=2.0),
                           SynthChannel("Unused")], records)
    return str(path)


def _drawn_in(p, block) -> bool:
    x, pixel = p._curve_x[np.isfinite(p._curve_y)], p.vb.column_s()         # (two blocks share the column their border is in)
    return bool(((x > block.start_s + pixel) & (x < block.start_s + block.duration_s - pixel)).any())


def test_the_plots_and_the_panels(qapp, window, slots_doc):
    assert window.open_file_sync(slots_doc)
    stack, f = window.stack, window.file
    assert f.parse_mode == "sequential"
    assert stack.visible_channels == [A, B, LATE]
    assert wait_until(qapp, lambda: all(p.level for p in stack.plots[:3]), timeout=30)
    pump(qapp, 0.3)
    blocks = stack.timeline.blocks
    assert [[_drawn_in(stack.plots[c], b) for b in blocks] for c in range(3)] == \
        [[True, True, True], [True, False, True], [False, False, True]]
    # each channel under its own units and rate, also the one the first block does not store
    assert [(p.units, p.rate_hz) for p in stack.plots[:3]] == [("ua", 1000), ("ub", 1000), ("ul", 100)]
    table = window.info.channels
    assert [table.item(LATE, col).text() for col in range(1, 6)] == ["Late", "raw", "100", "ul", "±2 V"]
    assert table.item(UNUSED, 2).text() == "no data" and table.item(UNUSED, 3).text() == ""
    assert "1 channel not stored" in window.info.summary.text()

    # the cursor inside the second block: a value for A only
    data = window.data
    data.show_point(blocks[1].start_s + 10.0)
    assert [data.table.item(row, 2).text() for row in range(3)] == ["ua", "ub", "ul"]
    values = [data.table.item(row, 1).text() for row in range(3)]
    assert values[0] == values[0].strip() != "" and values[1] == values[2] != values[0]

    # a view inside the second block, down to the samples: nothing is drawn there for B and Late, and fitting the
    # view leaves their plots as they are
    before = [stack.plots[c].vb.viewRange()[1] for c in (B, LATE)]
    t = blocks[1].start_s + 20.0
    stack.set_range(t, t + 0.3)
    assert wait_until(qapp, lambda: stack.plots[A].level == "samples", timeout=30)
    pump(qapp, 0.5)
    assert [stack.plots[c].visible_y_range() is None for c in range(3)] == [False, True, True]
    stack.zoom_to_fit()
    assert [stack.plots[c].vb.viewRange()[1] for c in (B, LATE)] == before
