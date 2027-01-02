"""Two fingers on a trackpad: the picture follows them point for point, a swipe is a pan or a zoom to its end, a zoom
stops with the fingers, and a pinch zooms around them.  A wheel mouse and the y-axis work as they always did."""
import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QNativeGestureEvent, QPointingDevice, QWheelEvent
from PySide6.QtWidgets import QApplication

from adichtion.ui import channel_stack

B, U, E, M = Qt.ScrollBegin, Qt.ScrollUpdate, Qt.ScrollEnd, Qt.ScrollMomentum


class Fingers:
    """Swipes in points (to the right and down are positive) with the time they take, over the middle of the first plot, or
    somewhere else in it."""

    def __init__(self, st, where="middle"):
        self.plot = st.plots[st.visible_channels[-1 if where == "time axis" else 0]]
        self.view, self.t = self.plot.widget, 1_000_000
        r = self.plot.vb.sceneBoundingRect()
        self.at = {"middle": r.center(), "a quarter in": QPointF(r.left() + r.width() / 4, r.center().y()),
                   "y-axis": QPointF(r.left() / 2, r.center().y()), "time axis": QPointF(r.center().x(), r.bottom() + 12)}[where]

    def wheel(self, dx, dy, phase, ms=16):
        self.t += ms
        pixels = QPoint(round(dx), round(dy)) if phase != Qt.NoScrollPhase else QPoint()
        ev = QWheelEvent(self.at, QPointF(self.view.viewport().mapToGlobal(self.at.toPoint())), pixels, QPoint(round(2 * dx), round(2 * dy)),
                         Qt.NoButton, Qt.NoModifier, phase, False)
        ev.setTimestamp(self.t)
        self.view.wheelEvent(ev)
        return ev

    def pinch(self, value):
        dev = QPointingDevice.primaryPointingDevice()
        g = QPointF(self.view.viewport().mapToGlobal(self.at.toPoint()))
        ev = QNativeGestureEvent(Qt.ZoomNativeGesture, dev, 2, self.at, self.at, g, value, QPointF(), 0)
        return self.view.viewportEvent(ev)


@pytest.fixture
def st(qapp, window, synthetic):
    window.open_file_sync(synthetic["path"])
    window.stack.set_range(10.0, 20.0)
    return window.stack


def _points(st, x0):
    """How many points the picture has moved since the view began at ``x0``."""
    a, b = st.view_range()
    return (a - x0) / (b - a) * st._master().vb.width()


def test_the_picture_moves_as_far_as_the_fingers(st):
    f = Fingers(st)
    f.wheel(0, 0, B)
    for _ in range(20):
        f.wheel(-7, 0.4, U)
    assert _points(st, 10.0) == pytest.approx(140.0, abs=0.51)
    f.wheel(0, 0, E)
    f.wheel(-5, 0, B, ms=8)                         # runs on when they let go
    for _ in range(5):
        f.wheel(-5, 0, M)
    assert _points(st, 10.0) == pytest.approx(170.0, abs=0.51)


def test_a_swipe_is_a_pan_or_a_zoom_to_its_end(st):
    f = Fingers(st)
    f.wheel(0, 0, B)
    f.wheel(-1, 1.5, U)                             # not settled yet
    assert st.view_range() == (10.0, 20.0)
    f.wheel(-6, 1, U)
    f.wheel(-3, 9, U)                               # crooked further on: still a pan
    a, b = st.view_range()
    assert b - a == pytest.approx(10.0) and _points(st, 10.0) == pytest.approx(10.0, abs=0.51)
    f.wheel(0, 0, E)
    f.wheel(0, 0, B, ms=500)                        # a new one, up and down
    f.wheel(1, -8, U)
    f.wheel(-9, -4, U)
    a2, b2 = st.view_range()
    assert b2 - a2 > 10.0 and (a + b) / 2 == pytest.approx((a2 + b2) / 2, abs=0.1)          # only zoomed, around the fingers


def test_a_zoom_stops_with_the_fingers(st):
    f = Fingers(st)
    f.wheel(0, 0, B)
    for _ in range(4):
        f.wheel(0, 8, U)
    was = st.view_range()
    assert was[1] - was[0] < 10.0
    f.wheel(0, 0, E)
    f.wheel(0, 8, B, ms=8)
    f.wheel(0, 8, U)
    f.wheel(0, 8, M)
    assert st.view_range() == was
    f.wheel(0, 0, E)
    f.wheel(0, 0, B, ms=400)                        # the next swipe is one of its own
    f.wheel(0, 8, U)
    assert st.view_range()[1] - st.view_range()[0] < was[1] - was[0]


def test_a_pinch_zooms_around_the_fingers(st):
    f = Fingers(st)
    at = 15.0                                       # the middle of the plot
    assert f.pinch(0.25) is True
    a, b = st.view_range()
    assert b - a == pytest.approx(10.0 / 1.25) and (a + b) / 2 == pytest.approx(at, abs=2 * st.column_s())
    f.pinch(-0.2)
    a, b = st.view_range()
    assert b - a == pytest.approx(10.0)
    f.pinch(-5.0)                                   # (nothing sensible: no turning inside out)
    a, b = st.view_range()
    assert 0.0 <= a < b <= st.timeline.duration_s


def test_a_wheel_mouse_steps_as_before(st):
    f = Fingers(st)
    f.wheel(-60, 0, Qt.NoScrollPhase)               # one notch of a tilt wheel: a tenth of the view
    assert st.view_range()[0] == pytest.approx(11.0, abs=st.column_s())
    f.wheel(0, 60, Qt.NoScrollPhase)
    assert st.view_range()[1] - st.view_range()[0] == pytest.approx(10.0 * 1.02 ** (-120 / 8))


def _ys(st):
    return [tuple(p.vb.viewRange()[1]) for p in st.plots]


@pytest.mark.parametrize("how", ["a swipe", "a pinch", "a wheel"])
def test_over_the_y_axis_a_zoom_is_of_that_axis_alone(st, how):
    f, y = Fingers(st, "y-axis"), _ys(st)
    if how == "a pinch":
        f.pinch(0.25)
    elif how == "a wheel":
        f.wheel(0, 60, Qt.NoScrollPhase)
    else:
        f.wheel(0, 0, B)
        for _ in range(3):
            f.wheel(0.5, 8, U)
        f.wheel(0, 0, E)
    now = _ys(st)
    assert st.view_range() == (10.0, 20.0) and now[1:] == y[1:]
    assert now[0][1] - now[0][0] < 0.9 * (y[0][1] - y[0][0]) and sum(now[0]) == pytest.approx(sum(y[0]), abs=0.05 * (y[0][1] - y[0][0]))
    if how == "a swipe":
        f.wheel(0, 8, B, ms=8)                      # it stops with the fingers here too
        f.wheel(0, 8, M)
        assert _ys(st) == now
        f.at = Fingers(st).at                       # the next one begins over the curves: a zoom in time
        f.wheel(0, 0, B, ms=400)
        f.wheel(0, 8, U)
        assert _ys(st) == now and st.view_range()[1] - st.view_range()[0] < 10.0


@pytest.mark.parametrize("where", ["y-axis", "time axis", "a quarter in"])
def test_a_pan_is_the_same_wherever_it_begins(st, where):
    f, y = Fingers(st, where), _ys(st)
    f.wheel(0, 0, B)
    for _ in range(10):
        f.wheel(-7, 0.4, U)
    f.wheel(0, 0, E)
    assert _points(st, 10.0) == pytest.approx(70.0, abs=0.51) and _ys(st) == y


def test_fingers_over_the_time_axis_or_off_the_middle_zoom_around_themselves(st):
    for where, share in (("a quarter in", 0.25), ("time axis", 0.5)):
        st.set_range(10.0, 20.0)
        f, y = Fingers(st, where), _ys(st)
        at = pytest.approx(10.0 + 10.0 * share, abs=3 * st.column_s())
        f.pinch(0.25)
        a, b = st.view_range()
        assert b - a == pytest.approx(8.0) and a + share * (b - a) == at
        f.wheel(0, 0, B)
        f.wheel(0, 20, U)
        f.wheel(0, 0, E)
        c, d = st.view_range()
        assert d - c < b - a and c + share * (d - c) == at and _ys(st) == y


def test_a_swipe_whose_beginning_was_lost_is_one_of_its_own(st):
    f = Fingers(st)
    f.wheel(0, 0, B)
    f.wheel(-20, 0, U)
    f.wheel(0, 0, E)
    a, b = st.view_range()
    f.wheel(0, 8, U, ms=1000)                       # up, a second later: a zoom, and not the rest of the pan
    c, d = st.view_range()
    assert d - c < b - a and (a + b) / 2 == pytest.approx((c + d) / 2, abs=3 * st.column_s())
    f.wheel(-20, 0, U)                              # ... to its end
    assert st.view_range()[1] - st.view_range()[0] == pytest.approx(d - c)


def test_under_wayland_the_points_are_in_the_pixel_delta(st, monkeypatch):
    """There the angle delta is twelve times the points for a touchpad, and comes ahead of the whole pixels."""
    class Linux:
        platform = "linux"

    monkeypatch.setattr(channel_stack, "sys", Linux)
    f, moved, given = Fingers(st), 0.0, 0
    f.wheel(0, 0, B)
    for _ in range(70):
        moved -= 0.6                                # slow fingers: a point in an event, or none
        whole = int(moved) - given
        given += whole
        f.t += 16
        ev = QWheelEvent(f.at, QPointF(f.view.viewport().mapToGlobal(f.at.toPoint())), QPoint(whole, 0), QPoint(-17, 0),
                         Qt.NoButton, Qt.NoModifier, U, False)
        ev.setTimestamp(f.t)
        f.view.wheelEvent(ev)
    assert given < -40 and _points(st, 10.0) == pytest.approx(-given, abs=0.51)


def test_a_shake_of_the_wheel_reaches_the_plots_through_qt(st, qapp):
    """The same through the event system: the viewport passes it on."""
    f = Fingers(st)
    x0 = st.view_range()[0]
    for phase, dx in ((B, 0), (U, -20), (U, -20), (E, 0)):
        g = QPointF(f.view.viewport().mapToGlobal(f.at.toPoint()))
        ev = QWheelEvent(f.at, g, QPoint(dx, 0), QPoint(2 * dx, 0), Qt.NoButton, Qt.NoModifier, phase, False)
        QApplication.sendEvent(f.view.viewport(), ev)
    assert _points(st, x0) == pytest.approx(40.0, abs=0.51)
