"""The strokes on screen: one clean column of device pixels each, the same ones after a pan, and no line between records."""
import numpy as np
import pytest
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtGui import QImage

from adichtion.blocks import BLOCK_TICKS
from adichtion.synth import SynthChannel, SynthRecord, write_synthetic
from helpers import pump, wait_until

RATE = 1000


@pytest.fixture(scope="module")
def two_blocks(tmp_path_factory):
    rng = np.random.default_rng(12)
    records = []
    for i, level in enumerate((-9000, 9000)):                   # two blocks far apart: a line between them would be seen
        n = 4 * BLOCK_TICKS
        r = SynthRecord(n, start_utc=1_700_000_000.0 + 1000.0 * i)
        r.data = {0: (level + 2500 * np.sin(np.arange(n) / 700.0) + rng.integers(-300, 301, n)).astype(np.int32)}
        records.append(r)
    path = tmp_path_factory.mktemp("strokes") / "strokes.adicht"
    write_synthetic(path, [SynthChannel("A", "int16", ("cmH2O", 13.34, -0.635), 10.0)], records, tick_rate=RATE)
    return str(path)


def _open(qapp, window, path, t0, t1):
    window.open_file_sync(path)
    st, p = window.stack, window.stack.plots[0]
    window.act_warmup.setChecked(False)
    st.warmer.prefetch_idle_s = 1e9
    p.item.showGrid(x=False, y=False)                           # the curve alone
    for w in (p.label, p.buttons, p.calc_label):
        w.setVisible(False)
    for item in (p.zero, p.markers, p.cursor):
        item.setVisible(False)
    st.set_range(t0, t1)
    assert wait_until(qapp, lambda: p.detail_covers(t0, t1, st.column_s()) and not st._timer.isActive(), timeout=20)
    pump(qapp, 0.2)
    return st, p


def _ink(p) -> np.ndarray:
    """Which device pixels inside the plot's axes have the curve's colour, rows by columns."""
    im = p.widget.viewport().grab().toImage().convertToFormat(QImage.Format_RGB32)
    a = np.frombuffer(im.constBits(), np.uint8).reshape(im.height(), im.width(), 4)[:, :, :3].astype(int)
    r = p.vb.sceneBoundingRect()
    a = a[int(np.ceil(r.top())) + 1:int(r.bottom()) - 7, int(np.ceil(r.left())) + 7:int(r.right()) - 1]      # clear of the ticks
    c = p.curve.opts["pen"].color()
    return np.abs(a - np.array([c.blue(), c.green(), c.red()])).sum(axis=2) == 0


def test_every_column_is_one_unbroken_stroke_of_the_height_it_should_have(qapp, window, two_blocks):
    st, p = _open(qapp, window, two_blocks, 10.0, 30.0)
    assert p._column_s == pytest.approx(st.column_s())
    ink = _ink(p)
    assert ink.any(axis=0).all()                                # no column without the curve
    runs = (np.diff(ink.astype(int), axis=0, prepend=0) == 1).sum(axis=0)
    assert (runs == 1).all()
    ok = np.isfinite(p._curve_y)
    lo, hi = p._curve_y[ok][0::2], p._curve_y[ok][1::2]
    want = (hi - lo) * p.vb.height() / np.ptp(p.vb.viewRange()[1])              # ...in pixels: touches up to two rows more
    got = ink.sum(axis=0)
    first = int(round((st.view_range()[0] - p._detail_cover[0]) / st.column_s()))
    over = [got - want[first + d:first + d + len(got)] for d in range(6, 10)]  # (the crop, and a pixel of frame)
    assert any((d > -1e-6).all() and (d < 2.0 + 1e-6).all() for d in over), [(d.min(), d.max()) for d in over]


def test_a_pan_moves_the_picture_by_whole_pixels_and_changes_nothing_else(qapp, window, two_blocks):
    st, p = _open(qapp, window, two_blocks, 10.0, 30.0)
    before, x = _ink(p), p._curve_x
    a = st.view_range()[0]
    for fraction in (0.0031, 0.0007, 0.0042):                   # parts of a pixel are kept for the next move
        p.vb.pan_fraction(fraction)
    moved = (st.view_range()[0] - a) / st.column_s()
    assert moved == pytest.approx(round(moved), abs=1e-6) and abs(moved - 0.008 * 20.0 / st.column_s()) <= 0.5
    k = int(round(moved))
    assert k >= 5 and p._curve_x is x and np.array_equal(_ink(p)[:, :-k], before[:, k:])
    st.set_range(10.0, 30.0)                                    # a range set by number is that range
    assert st.view_range() == (10.0, 30.0) and np.array_equal(_ink(p), before)


@pytest.mark.parametrize("off", [0.2, 0.5, 0.8])
def test_a_view_part_of_a_pixel_off_is_drawn_on_whole_ones(qapp, window, two_blocks, off):
    st, p = _open(qapp, window, two_blocks, 10.0, 30.0)
    before, x, w = _ink(p), p._curve_x, st.column_s()
    st.set_range(10.0 + off * w, 30.0 + off * w)
    assert p._curve_x is x and st.column_s() == pytest.approx(w, rel=1e-9)
    ink = _ink(p)
    assert ink.any(axis=0).all()
    assert np.array_equal(ink, before) or np.array_equal(ink[:, :-1], before[:, 1:])        # at most half a pixel aside


def test_a_zoom_of_y_makes_the_strokes_anew(qapp, window, two_blocks):
    st, p = _open(qapp, window, two_blocks, 10.0, 30.0)
    p.auto_y()
    before = _ink(p)
    for factor in (1.3, 0.4):
        p.zoom_y(factor)
        ink = _ink(p)
        p.curve.set_curve(p._curve_x, p._curve_y, p._column_s)
        assert ink.any(axis=0).mean() > 0.3 and np.array_equal(ink, _ink(p)) and not np.array_equal(ink, before)


def test_no_line_is_drawn_from_one_block_to_the_next(qapp, window, two_blocks):
    st, p = _open(qapp, window, two_blocks, 60.0, 68.0)         # the border is at 64 s
    assert np.isnan(p._curve_y).sum() == 1
    ink = _ink(p)
    lo, hi = p.vb.viewRange()[1]
    middle = slice(int(ink.shape[0] * 0.45), int(ink.shape[0] * 0.55))
    assert ink.any(axis=0).all() and not ink[middle].any()
    # nor while the zoom changes and the same points are joined
    st.runner.submit = lambda *a, **k: 0
    st.set_range(61.0, 67.0)
    assert p._detail_cover is not None and not p.detail_covers(61.0, 67.0, st.column_s())
    ink = _ink(p)
    assert ink.any(axis=0).mean() > 0.95 and not ink[middle].any()


def test_the_curves_follow_the_width_of_the_window(qapp, window, two_blocks):
    st, p = _open(qapp, window, two_blocks, 10.0, 30.0)
    w = st.column_s()
    window.resize(window.width() - 160, window.height())
    assert wait_until(qapp, lambda: abs(st.column_s() - w) > 1e-6 and p.detail_covers(10.0, 30.0, st.column_s()), timeout=20)
    pump(qapp, 0.2)
    assert p._column_s == pytest.approx(st.column_s()) and _ink(p).any(axis=0).all()


def test_a_view_of_the_whole_recording_becomes_strokes_once_every_block_has_been_read(qapp, window, tmp_path):
    """At first the block index has to do for a pixel wider than a quarter of a block; it stays until the strokes come."""
    n = 360 * BLOCK_TICKS
    r = SynthRecord(n, start_utc=1_700_000_000.0)
    r.data = {0: (4000 * np.sin(np.arange(n) / 5000.0)).astype(np.int32)}
    write_synthetic(tmp_path / "long.adicht", [SynthChannel("A", "int16", ("cmH2O", 13.34, -0.635), 10.0)], [r], tick_rate=RATE)
    window.act_warmup.setChecked(False)
    window.open_file_sync(str(tmp_path / "long.adicht"))
    st, p = window.stack, window.stack.plots[0]
    st.set_range(0.0, st.timeline.duration_s)
    assert wait_until(qapp, lambda: p.detail_covers(*st.view_range(), st.column_s()), timeout=20)
    assert p.level == "envelope" and p._column_s == 0.0         # joined points of the index
    shown = []
    real = p.set_curve
    p.set_curve = lambda *a, **k: shown.append(a[2]) or real(*a, **k)
    st.warmer.idle_s, st.warmer.duty = 0.0, 1.0
    window.act_warmup.setChecked(True)
    assert wait_until(qapp, lambda: p._column_s > 0.0, timeout=60)
    assert shown == ["envelope"] and p.detail_covers(*st.view_range(), st.column_s())       # once, and nothing else meanwhile
    pump(qapp, 0.3)
    assert shown == ["envelope"]


def test_the_curves_follow_the_pixels_of_the_screen(qapp, window, two_blocks):
    """A window that is dragged to a screen with finer pixels keeps its size, and its curves are made for the new ones."""
    st, p = _open(qapp, window, two_blocks, 10.0, 30.0)
    w, n = st.column_s(), len(p._curve_x)
    for plot in st.plots:
        plot.widget.devicePixelRatioF = lambda: 2.0
    assert st.column_s() == pytest.approx(w / 2) and not p.detail_covers(10.0, 30.0, st.column_s())
    QCoreApplication.sendEvent(st, QEvent(QEvent.DevicePixelRatioChange))
    assert wait_until(qapp, lambda: p.detail_covers(10.0, 30.0, st.column_s()) and not st._timer.isActive(), timeout=20)
    assert p._column_s == pytest.approx(w / 2) and len(p._curve_x) == pytest.approx(2 * n, rel=0.01)
