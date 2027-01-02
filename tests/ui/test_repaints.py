"""One repaint per plot per move (P4): a pan or zoom must not make a plot paint twice, once for the new range and
once more because pyqtgraph applied the view transform lazily inside the first paint, and the coarse picture of an
uncovered view is set in the same event-loop turn as the move, not by the debounced pass."""
import numpy as np
import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QObject

from adichtion.ui import channel_stack
from adichtion.ui.main_window import MainWindow
from helpers import at_rest, no_room, pump, wait_until


@pytest.fixture
def no_search(monkeypatch):
    """Nobody looks for the definitions of the calculated channels: one that arrives is a new label, and a paint of its own."""
    monkeypatch.setattr(MainWindow, "_start_inference", lambda self: None)


class _PaintCounter(QObject):
    """Counts the paint events of every plot's viewport (the widget the scene is drawn on)."""

    def __init__(self, stack):
        super().__init__()
        self.stack = stack
        self.counts = {p.index: 0 for p in stack.plots}
        self._owner = {id(p.widget.viewport()): p.index for p in stack.plots}
        for p in stack.plots:
            p.widget.viewport().installEventFilter(self)

    def eventFilter(self, obj, ev):
        if ev.type() == QEvent.Paint and id(obj) in self._owner:
            self.counts[self._owner[id(obj)]] += 1
        return False

    def reset(self):
        for k in self.counts:
            self.counts[k] = 0


def _settled(qapp, st, t0, t1):
    st.set_range(t0, t1)
    assert wait_until(qapp, lambda: all(st.plots[c].detail_covers(t0, t1, st.column_s()) for c in st.visible_channels),
                      timeout=20)
    assert at_rest(qapp, st)
    pump(qapp, 0.1)


@pytest.mark.parametrize("room", [True, False])
def test_a_pan_inside_the_decoded_margin_paints_each_plot_once(no_search, qapp, window, synthetic, room):
    if not room:
        no_room(window)
    window.open_file_sync(synthetic["path"])
    st = window.stack
    _settled(qapp, st, 10.0, 20.0)
    counter = _PaintCounter(st)
    counter.reset()
    st._master().vb.pan_fraction(0.05)
    assert hasattr(st.plots[0].vb, "_matrixNeedsUpdate")           # a renamed pyqtgraph attribute must fail here, loudly
    for c in st.visible_channels:                                  # the view transform is current before any paint
        assert not getattr(st.plots[c].vb, "_matrixNeedsUpdate", False)
    pump(qapp, 0.4)                                                # past the debounced pass (it has nothing to draw)
    assert st.view_range()[0] == pytest.approx(10.5, abs=st.column_s())
    assert all(n <= 1 for n in counter.counts.values()), counter.counts
    assert sum(counter.counts.values()) >= 1


def test_every_range_change_leaves_the_view_transform_current(qapp, window, synthetic):
    window.open_file_sync(synthetic["path"])
    st = window.stack
    for fn in (lambda: st.set_range(5.0, 7.0), lambda: st.scroll_view(0.5), lambda: st.zoom_in(), lambda: st.zoom_out(),
               lambda: st._master().vb.pan_fraction(-0.1)):
        fn()
        assert not any(getattr(p.vb, "_matrixNeedsUpdate", False) for p in st.plots if p.index in st.visible_channels)


def test_an_uncovered_view_gets_its_coarse_picture_with_the_move_and_only_once(qapp, window, synthetic, monkeypatch):
    no_room(window)
    window.open_file_sync(synthetic["path"])
    st = window.stack
    _settled(qapp, st, 10.0, 20.0)
    calls = []
    real = channel_stack.lod.curve_for_range

    def counting(f, tl, c, a, b, n, coarse=False, **kw):
        if coarse:
            calls.append(c)
        return real(f, tl, c, a, b, n, coarse=coarse, **kw)

    monkeypatch.setattr(channel_stack.lod, "curve_for_range", counting)
    st._coarse_ms, st._coarse_end = 0.0, 0.0                       # (a cold first pass on a busy machine may have been slow)
    st.set_range(10.0, 10.5)                                       # far outside the decoded span's resolution
    assert sorted(calls) == sorted(st.visible_channels)            # drawn at once, before any event is processed
    key = st.plots[st.visible_channels[0]].coarse_key
    assert key is not None and key[:2] == pytest.approx(st.view_range())
    st._render_now()                                               # what the debounced timer does
    assert sorted(calls) == sorted(st.visible_channels)            # the same view is not drawn again
    st._coarse_ms, st._coarse_end = 0.0, 0.0
    st.set_range(11.0, 11.5)                                       # a new view is
    assert len(calls) == 2 * len(st.visible_channels)
    assert wait_until(qapp, lambda: all(st.plots[c].detail_covers(11.0, 11.5, st.column_s()) for c in st.visible_channels), timeout=20)
    assert all(st.plots[c].coarse_key is None for c in st.visible_channels)    # the decoded curve replaced the coarse one


def test_refresh_draws_the_coarse_picture_again(qapp, window, synthetic):
    window.open_file_sync(synthetic["path"])
    st = window.stack
    _settled(qapp, st, 10.0, 20.0)
    st.refresh()
    assert all(st.plots[c]._detail_cover is None and st.plots[c].coarse_key is None for c in st.visible_channels)
    assert wait_until(qapp, lambda: all(st.plots[c].detail_covers(10.0, 20.0, st.column_s()) for c in st.visible_channels), timeout=20)


def test_a_slow_coarse_pass_is_left_to_the_debounced_timer(qapp, window, synthetic, monkeypatch):
    """A file whose block index is expensive to walk (thousands of records) must not stall every wheel notch: once a
    pass has taken longer than the budget, the picture waits for the debounced pass, as before."""
    no_room(window)
    window.open_file_sync(synthetic["path"])
    st = window.stack
    _settled(qapp, st, 10.0, 20.0)
    calls = []
    real = channel_stack.lod.curve_for_range

    def counting(f, tl, c, a, b, n, coarse=False, **kw):
        if coarse:
            calls.append(c)
        return real(f, tl, c, a, b, n, coarse=coarse, **kw)

    monkeypatch.setattr(channel_stack.lod, "curve_for_range", counting)
    slow = channel_stack.COARSE_SYNC_BUDGET_MS * 100.0
    st._coarse_ms = slow
    st.set_range(10.0, 10.5)
    assert calls == []                                             # nothing on the GUI thread with the move
    assert wait_until(qapp, lambda: len(calls) >= len(st.visible_channels), timeout=5)    # the debounced pass draws it
    assert st._coarse_ms < slow                                    # measured again, smoothed towards what it really costs
    assert wait_until(qapp, lambda: all(st.plots[c].detail_covers(10.0, 10.5, st.column_s()) for c in st.visible_channels), timeout=20)


def test_a_burst_of_inputs_draws_the_coarse_picture_once_not_per_input(qapp, window, synthetic, monkeypatch):
    """Queued inputs (a busy GUI thread) must not each pay for a coarse pass: at most one per frame, the debounced
    pass draws the final view."""
    no_room(window)
    window.open_file_sync(synthetic["path"])
    st = window.stack
    _settled(qapp, st, 10.0, 20.0)
    calls = []
    real = channel_stack.lod.curve_for_range

    def counting(f, tl, c, a, b, n, coarse=False, **kw):
        if coarse:
            calls.append(c)
        return real(f, tl, c, a, b, n, coarse=coarse, **kw)

    monkeypatch.setattr(channel_stack.lod, "curve_for_range", counting)
    st._coarse_ms, st._coarse_end = 0.0, 0.0
    for _ in range(10):
        st.zoom_in()
    assert 0 < len(calls) <= 2 * len(st.visible_channels)
    assert wait_until(qapp, lambda: all(st.plots[c].detail_covers(*st.view_range(), st.column_s()) for c in st.visible_channels), timeout=20)


def test_a_detail_result_for_an_older_view_is_dropped(qapp, window, synthetic):
    import numpy as np
    no_room(window)
    window.open_file_sync(synthetic["path"])
    st = window.stack
    _settled(qapp, st, 10.0, 20.0)
    st._coarse_ms, st._coarse_end = 0.0, 0.0
    st.set_range(30.0, 30.5)
    c = st.visible_channels[0]
    key = st.plots[c].coarse_key
    assert key is not None
    st._on_progress(st._render_job, "render",
                    channel_stack.Detail(c, 0.0, 20.0, np.zeros(3), np.zeros(3), "envelope", 0.15, 0.0, False))
    assert st.plots[c].coarse_key == key                           # the coarse picture of the current view stays


# -- one paint of the window per move, and only the strips the cursor touched --------------------------------------

class _Paints:
    """Counts the paint events of the plots' viewports, and their regions."""

    def __init__(self, st, monkeypatch):
        self.seen = []
        real = channel_stack.ChannelPlotWidget.paintEvent

        def paintEvent(widget, ev):
            self.seen.append((widget.parent().index, ev.region().boundingRect()))
            real(widget, ev)

        monkeypatch.setattr(channel_stack.ChannelPlotWidget, "paintEvent", paintEvent)


@pytest.fixture
def counted(no_search, monkeypatch):
    return _Paints(None, monkeypatch)               # (before the window is made: Qt looks a method up once per object)


def _wheel(view, dx):
    """A point of a swipe, ``dx`` in the units of a wheel (two per point of the screen)."""
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QWheelEvent
    at = QPointF(view.width() / 2, view.height() / 2)
    QCoreApplication.postEvent(view.viewport(), QWheelEvent(at, QPointF(view.viewport().mapToGlobal(at.toPoint())), QPoint(dx // 2, 0), QPoint(dx, 0),
                                                            Qt.NoButton, Qt.NoModifier, Qt.ScrollUpdate, False))


def test_a_burst_of_queued_moves_is_drawn_and_never_leaves_the_plots_held(counted, qapp, window, synthetic):
    window.open_file_sync(synthetic["path"])
    st = window.stack
    _settled(qapp, st, 10.0, 12.0)
    assert window.readout in st.one_paint.widgets
    counted.seen.clear()
    x0 = st.view_range()[0]
    for _ in range(25):                             # as they queue up behind a slow frame
        _wheel(st._master().widget, -12)
    pump(qapp, 0.05)
    assert st.view_range()[0] > x0
    assert {k for k, _ in counted.seen} == set(st.visible_channels)
    assert at_rest(qapp, st) and st.updatesEnabled() and window.readout.updatesEnabled()
    # a hand faster than the drawing: every move finds the next one waiting already, and the plots are drawn all the same
    counted.seen.clear()
    left = [40]

    def next_one(*_range):
        left[0] -= 1
        if left[0] > 0:
            _wheel(st._master().widget, -12)

    st.rangeChanged.connect(next_one)
    _wheel(st._master().widget, -12)
    assert wait_until(qapp, lambda: left[0] == 0, timeout=20)
    pump(qapp, 0.1)
    st.rangeChanged.disconnect(next_one)
    painted = [k for k, _ in counted.seen]
    assert all(painted.count(c) >= 10 for c in st.visible_channels)
    # every plot shows the last of them
    counted.seen.clear()
    _wheel(st._master().widget, -12)
    pump(qapp, 0.1)
    assert sorted({k for k, _ in counted.seen}) == sorted(st.visible_channels)


def test_an_error_while_the_picture_is_made_does_not_freeze_the_plots(qapp, window, synthetic, monkeypatch):
    window.open_file_sync(synthetic["path"])
    st = window.stack
    _settled(qapp, st, 10.0, 12.0)
    before, tried = st.one_paint._before, []

    def fails():
        if not tried:
            tried.append(st.updatesEnabled())
            raise RuntimeError("once")
        before()

    monkeypatch.setattr(st.one_paint, "_before", fails)
    monkeypatch.setattr("sys.excepthook", lambda *exc: None)        # (the app's own hook shows it)
    st.set_range(11.0, 13.0)
    assert not st.updatesEnabled()
    while not tried:
        try:
            pump(qapp, 0.01)
        except RuntimeError:                        # (some versions of PySide hand it on from processEvents)
            pass
    assert tried == [False]
    assert wait_until(qapp, lambda: st.updatesEnabled() and window.readout.updatesEnabled() and not st.one_paint._held, timeout=5)
    _settled(qapp, st, 12.0, 14.0)
    assert wait_until(qapp, lambda: st.updatesEnabled() and not st.one_paint._held, timeout=5)


def test_updates_are_released_when_the_window_is_hidden_or_the_file_goes_mid_move(qapp, window, synthetic):
    window.open_file_sync(synthetic["path"])
    st = window.stack
    st.set_range(10.0, 12.0)
    assert not st.updatesEnabled()                  # held while the move is handled
    window.hide()
    assert wait_until(qapp, st.updatesEnabled, timeout=5)
    window.show()
    st.set_range(11.0, 13.0)
    window.open_file_sync(synthetic["path"])
    assert wait_until(qapp, lambda: st.updatesEnabled() and window.readout.updatesEnabled(), timeout=5)
    assert at_rest(qapp, st)                        # (the pass that follows a move may hold them once more)
    st.set_range(11.0, 13.0)
    st.one_paint.release()                          # at once, and the events still to come do no harm
    assert st.updatesEnabled()
    assert at_rest(qapp, st) and st.updatesEnabled()


@pytest.mark.parametrize("room", [True, False])
def test_several_moves_are_one_picture(counted, qapp, window, synthetic, room):
    """Each plot is painted once for them all, and nothing of them is left for a second time."""
    if not room:
        no_room(window)
    window.open_file_sync(synthetic["path"])
    st = window.stack
    _settled(qapp, st, 10.0, 20.0)
    st.runner.submit = lambda *a, **k: 0            # (no curve from the worker, which is a picture of its own)
    counted.seen.clear()
    for t0, t1 in ((11.0, 18.0), (11.5, 17.0), (11.6, 17.1)):
        st._coarse_ms, st._coarse_end = 0.0, 0.0
        st.set_range(t0, t1)
    assert st.one_paint._held and not counted.seen
    for _ in range(4):
        QCoreApplication.sendPostedEvents()
        assert sorted(k for k, _ in counted.seen) == st.visible_channels and not st.one_paint._held
    assert all(st.plots[c].detail_covers(11.6, 17.1, st.column_s()) for c in st.visible_channels) is room


def test_the_cursor_repaints_strips_not_plots(counted, qapp, window, synthetic):
    window.open_file_sync(synthetic["path"])
    st = window.stack
    _settled(qapp, st, 10.0, 20.0)
    st.set_cursor(12.0)
    pump(qapp, 0.1)
    c = st.visible_channels[0]
    vb, view = st.plots[c].vb, st.plots[c].widget
    for p in st.plots:                              # the value in the label is a repaint of its own, over the left end of the plot
        p.label.hide()
        p.buttons.hide()
    pump(qapp, 0.1)
    counted.seen.clear()
    st.set_cursor(16.0)
    pump(qapp, 0.1)
    at = [vb.mapViewToScene(channel_stack.QPointF(t, 0.0)).x() for t in (12.0, 16.0)]
    mine = [r for k, r in counted.seen if k == c]
    assert mine and max(r.width() for r in mine) < (at[1] - at[0]) + 20     # never the whole width of the plot
    assert min(r.left() for r in mine) <= at[0] <= max(r.right() for r in mine) and max(r.right() for r in mine) >= at[1]
    counted.seen.clear()
    st.set_cursor(16.0)                             # the same place: nothing to draw
    pump(qapp, 0.1)
    assert not counted.seen
    st.set_selection(14.0, 15.0)
    st.set_selection(14.0, 15.5)
    assert st.plots[c].cursor.isVisible()
    st.set_cursor(None)
    assert not st.plots[c].cursor.isVisible()
    st.set_selection(14.0, 15.0)                    # an interval without a cursor shows
    assert st.plots[c].cursor.isVisible()


def test_where_two_intervals_differ():
    d = channel_stack._changed
    assert d(None, None) == [] and d((1, 2), (1, 2)) == [] and d(None, (1, 2)) == [(1, 2)] and d((1, 2), None) == [(1, 2)]
    assert d((1, 2), (1, 3)) == [(2, 3)] and d((1, 2), (0, 3)) == [(0, 1), (2, 3)] and d((1, 2), (5, 6)) == [(1, 2), (5, 6)]


def test_the_label_of_an_axis_is_set_when_it_changes_only(qapp, window, synthetic, monkeypatch):
    window.open_file_sync(synthetic["path"])
    st = window.stack
    _settled(qapp, st, 10.0, 20.0)
    axis = st.plots[st.visible_channels[-1]].item.getAxis("bottom")
    assert "Time (s)" in axis.label.toPlainText()
    done = []
    real = type(axis)._updateLabel
    monkeypatch.setattr(type(axis), "_updateLabel", lambda self: done.append(1) or real(self))
    st._master().vb.pan_fraction(0.2)
    assert axis.range == pytest.approx(list(st.view_range()))
    if hasattr(type(axis), "getSIPrefixEnableRanges"):      # (pyqtgraph 0.14: an older one does not say when the label would change)
        assert not done                                     # the range is new, the label is not
    axis.setLabel("Seconds")
    assert done and "Seconds" in axis.label.toPlainText()


def test_the_grid_lines_are_worked_out_once_and_are_pyqtgraphs_own(qapp, window, synthetic, monkeypatch):
    from PySide6.QtGui import QPainter, QPicture
    from adichtion.ui.plot_axis import TimedAxis
    window.open_file_sync(synthetic["path"])
    st = window.stack
    _settled(qapp, st, 10.0, 20.0)
    p = st.plots[st.visible_channels[0]]
    axis = p.item.getAxis("bottom")
    assert not axis.style["showValues"]
    asked = []
    real = TimedAxis.tickValues
    monkeypatch.setattr(TimedAxis, "tickValues", lambda self, *a: asked.append(self) or real(self, *a))
    st._master().vb.pan_fraction(0.123)
    pump(qapp, 0.1)
    assert len(asked) == 2                              # for all the plots without numbers, and for the one with them
    # the same lines, colours and pixels as pyqtgraph's own painting; the whole file, and from its start to 20 s and 10 s: one
    # after the other, as they only differ in where they end
    for t0, t1 in ((10.0, 20.0), (3.21, 3.27), (0.0, st.timeline.duration_s), (0.0, 20.0), (0.0, 10.0), (20.0, 40.0), (10.0, 20.0)):
        _settled(qapp, st, t0, t1)
        picture = QPicture()
        painter = QPainter(picture)
        _axis, ticks, _text = axis.generateDrawSpecs(painter)
        painter.end()
        want = sorted((pen.color().rgba(), round(a.x(), 6)) for pen, a, _b in ticks)
        mine = sorted((pen.color().rgba(), round(float(x), 6)) for pen, xs in axis._grid_lines(axis.geometry().width()) for x in xs)
        assert want and mine == want
        new = p.widget.viewport().grab().toImage()
        with monkeypatch.context() as m:
            m.setattr(TimedAxis, "_grid_lines", lambda self, width: [])
            assert p.widget.viewport().grab().toImage() != new          # (the lines are what this is about)
            axis.style["showValues"], axis.picture = True, None         # pyqtgraph's own way, without its numbers
            m.setattr(TimedAxis, "tickStrings", lambda self, values, scale, spacing: [None] * len(values))
            old = p.widget.viewport().grab().toImage()
            axis.style["showValues"], axis.picture = False, None
        a, b = (np.frombuffer(im.constBits(), np.uint8).reshape(im.height(), im.width(), 4).astype(int) for im in (old, new))
        off = np.abs(a - b).max(axis=2)
        assert not off.any(), (t0, t1, int((off > 0).sum()), int(off.max()), np.unique(np.nonzero(off)[1])[:20])


def test_the_grid_line_at_the_very_end_is_drawn_at_every_width(qapp, window, synthetic):
    """Rounding can place it a hair's breadth outside the plot, and pyqtgraph draws it all the same."""
    from PySide6.QtCore import QRectF
    window.open_file_sync(synthetic["path"])
    st = window.stack
    st.set_range(0.0, 45.0)
    p = st.plots[st.visible_channels[0]]
    axis, r = p.item.getAxis("bottom"), p.item.getAxis("bottom").geometry()
    lost = []
    for width in range(300, 1500):
        axis.setGeometry(QRectF(r.x(), r.y(), width, r.height()))
        at = np.concatenate([xs for _pen, xs in axis._grid_lines(width)])
        if not np.isclose(at, width, atol=1e-6).any():
            lost.append(width)
    axis.setGeometry(r)
    assert not lost


def _pixels(image):
    image = image.convertToFormat(image.Format.Format_RGB32)
    return np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.width(), 4)[:, :, :3].astype(int).copy()


def test_what_is_painted_anew_fits_the_rest(no_search, qapp, window, synthetic):
    """A cursor that moves, an interval that grows, a pan and a zoom of y leave the same pixels as a window painted from scratch."""
    window.open_file_sync(synthetic["path"])
    st = window.stack
    _settled(qapp, st, 10.0, 20.0)
    window.act_warmup.setChecked(False)
    pump(qapp, 0.2)
    plots = [st.plots[c].widget.viewport() for c in st.visible_channels]
    p = st.plots[st.visible_channels[0]]
    acts = {"a cursor": lambda: st.set_cursor(12.0), "moved": lambda: st.set_cursor(16.123), "a little": lambda: st.set_cursor(16.2),
            "less than a pixel": lambda: st.set_cursor(16.2 + 0.4 * st.column_s()), "an interval": lambda: st.set_selection(14.0, 15.0),
            "a larger one": lambda: st.set_selection(14.0, 15.5), "a smaller one": lambda: st.set_selection(14.3, 15.1),
            "a pan": lambda: p.vb.pan_fraction(0.0413), "back": lambda: p.vb.pan_fraction(-0.0213), "a zoom of y": lambda: p.zoom_y(0.3),
            "the cursor again": lambda: st.set_cursor(14.0), "none": lambda: st.set_cursor(None)}

    def screen():
        return [_pixels(window.screen().grabWindow(window.winId(), *_place(v, window)).toImage()) for v in plots]

    def _place(v, w):
        at = v.mapTo(w, v.rect().topLeft())
        return at.x(), at.y(), v.width(), v.height()

    shown = []
    for name, act in acts.items():
        act()
        pump(qapp, 0.15)
        now = screen()
        for v in plots:
            v.update()
        pump(qapp, 0.05)
        anew = screen()
        assert [int((a != b).any(axis=2).sum()) for a, b in zip(now, anew)] == [0] * len(plots), name
        shown.append(now[0])
    assert len({s.tobytes() for s in shown}) >= len(shown) - 2      # (each of them could be seen)


@pytest.mark.parametrize("ratio,whole", [(1.0, True), (2.0, True), (1.25, False), (2.25, False)])
def test_a_viewport_covers_its_ground_alone_only_on_whole_pixels(qapp, window, synthetic, monkeypatch, ratio, whole):
    """At 125 % the lower edge of a plot can lie inside a row of pixels, and what is under the plot has to fill the rest of it."""
    from PySide6.QtCore import Qt
    window.open_file_sync(synthetic["path"])
    st = window.stack
    for widget in (st.plots[0].widget, st.strip):
        view = widget.viewport()
        monkeypatch.setattr(type(widget), "devicePixelRatioF", lambda self: ratio)
        QCoreApplication.sendEvent(widget, QEvent(QEvent.DevicePixelRatioChange))
        assert view.testAttribute(Qt.WA_OpaquePaintEvent) is whole and view.autoFillBackground() is not whole
