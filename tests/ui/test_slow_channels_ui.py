"""The viewer with channels sampled below the tick rate (docs/FORMAT.md §4.4, GitHub issue 1): every channel gets its
curve, and a view narrower than a sample interval of a 2 Hz channel still shows the line between its samples, which
Zoom to fit then fits."""
import numpy as np
import pytest

from adichtion.synth import SynthChannel, SynthRecord, write_synthetic
from adichtion.ui.channel_stack import _line_heights
from helpers import pump, wait_until


@pytest.fixture(scope="module")
def slow_doc(tmp_path_factory):
    """Four records of 200 s at a 2 kHz tick: a channel at the tick rate, one at 20 Hz and one at 2 Hz that ends two
    samples short of each record (as LabChart's own do)."""
    rng = np.random.default_rng(12)
    records = []
    for _ in range(4):
        r = SynthRecord(400_000, comments=[(200_000, -1, "mid")])
        r.data = {0: np.cumsum(rng.integers(-9, 10, 400_000)), 1: np.cumsum(rng.integers(-9, 10, 4_000)),
                  2: np.cumsum(rng.integers(-9, 10, 398))}
        records.append(r)
    path = tmp_path_factory.mktemp("slowui") / "slow.adicht"
    write_synthetic(path, [SynthChannel("EMG"), SynthChannel("Flow", rate_hz=20), SynthChannel("Temp", rate_hz=2)],
                    records, tick_rate=2000)
    return str(path)


def _segments_across(p, x0, x1):
    """Line segments of the plot's curve that cross ``[x0, x1]``."""
    xs, ys = p._curve_x, p._curve_y
    fin = np.isfinite(xs) & np.isfinite(ys)
    seg = fin[:-1] & fin[1:]
    a, b = xs[:-1][seg], xs[1:][seg]
    return int(((np.minimum(a, b) <= x1) & (np.maximum(a, b) >= x0)).sum())


def test_the_viewer_draws_channels_below_the_tick_rate(qapp, window, slow_doc):
    assert window.open_file_sync(slow_doc)
    stack = window.stack
    assert len(stack.plots) == 3
    assert wait_until(qapp, lambda: all(p.level for p in stack.plots), timeout=30)
    pump(qapp, 0.3)
    assert all(np.isfinite(p._curve_y).any() for p in stack.plots)
    # 0.3 s inside one sample interval of the 2 Hz channel, reached in one jump (as a comment picked in the list)
    t = stack.timeline.blocks[2].start_s + 100.1
    stack.set_range(t, t + 0.3)
    assert wait_until(qapp, lambda: all(p.level == "samples" for p in stack.plots), timeout=30)
    pump(qapp, 0.5)
    x0, x1 = stack.view_range()
    assert _segments_across(stack.plots[2], x0, x1) >= 1
    assert _segments_across(stack.plots[1], x0, x1) >= 1
    # no sample of the 2 Hz channel lies inside the view: Zoom to fit takes the height of its line at the view's
    # ends (it found nothing to fit, and the line could stay outside the plot)
    temp = stack.plots[2]
    xs, ys = temp._curve_x, temp._curve_y
    assert not ((xs >= x0) & (xs <= x1)).any()
    ends = np.interp([x0, x1], xs[np.isfinite(ys)], ys[np.isfinite(ys)])
    lo, hi = temp.visible_y_range()
    assert lo == pytest.approx(ends.min()) and hi == pytest.approx(ends.max())
    temp.vb.setYRange(hi + 10.0, hi + 20.0, padding=0)
    stack.zoom_to_fit()
    y0, y1 = temp.vb.viewRange()[1]
    assert y0 <= ends.min() and ends.max() <= y1


def test_the_height_of_the_line_between_two_points_stops_where_the_curve_breaks():
    """The line's height at a view's end is taken between two neighbouring points only, never across the NaN that
    separates two records (the curve has no line there), nor outside the points or on one of them."""
    x = np.array([0.0, 1.0, np.nan, 2.0, 3.0])
    y = np.array([0.0, 10.0, np.nan, 20.0, 40.0])
    assert _line_heights(x, y, (0.5, 2.5)) == [5.0, 30.0]
    assert _line_heights(x, y, (1.5, -1.0, 3.5, 1.0)) == []
