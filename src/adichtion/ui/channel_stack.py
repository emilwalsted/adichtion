"""The channel stack: one pyqtgraph plot per channel, x-linked, on the file's time axis.

* one ``ChannelPlot`` per channel in a vertical ``QSplitter`` (drag the handles to
  give a channel more height), a ``MarkerStrip`` above them with the block labels
  and comment flags;
* the trace shows in every column of device pixels what the line through the samples covers
  there (``columns.py``, ``StrokeCurve``), or is that line when zoomed in far enough;
* a recording there is memory for is loaded when it is opened (``warmup.py``), and the curves of a move are made from it
  in the same picture.  What is not in memory is decoded on a worker thread: until the curve is there, the one on
  screen stays for as long as it reaches into the view, and the strip it does not reach is drawn from the file's block
  index (or from the summaries decoding left behind);
* click = cursor on every channel (the overlay of each channel shows its value),
  Shift+click or a drag = interval; scroll = x zoom, Alt+drag (or the middle button, or
  a sideways swipe) = pan; the wheel over a y-axis (or the small buttons in a channel's
  corner) zooms that channel's y alone.  A right click opens the context menu.
"""
from __future__ import annotations

import math
import sys
from collections import deque
from functools import partial
from typing import Callable, NamedTuple, Optional

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import QCoreApplication, QEvent, QObject, QPoint, QPointF, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QFontMetrics, QPen, QWheelEvent
from PySide6.QtWidgets import (QGraphicsItem, QGraphicsScene, QGraphicsView, QHBoxLayout, QLabel, QScrollArea, QScrollBar, QSizePolicy, QSplitter, QToolButton, QVBoxLayout,
                               QWidget)

import time

from .. import perf
from ..file import AdichtFile
from ..memory import Plan, memory_status
from . import lod, theme
from .columns import PixelGrid
from .plot_axis import MinPitchAxis, TimedAxis
from .stroke_curve import StrokeCurve
from .timeline import Timeline
from .warmup import PREFETCH_SPAN, Activity, Warmer
from .workers import JobRunner

RENDER_DEBOUNCE_MS = 60
RENDER_MAX_WAIT_MS = 150        # a hand that keeps moving still gets a pass this often (the debounce alone would wait for it to stop)
CURVES_ZOOM_MS = 6.0            # what the curves made from memory may take of a picture; those that can wait for the next one then do
CURVES_PAN_MS = 1.0             # ... while panning, where they are made ahead of the view and there is time for it
CURVES_AHEAD = 0.35             # how close ahead of the view (a fraction of it) a curve may end before it is made anew ...
CURVES_LEAD = 1.25              # ... and how far ahead it then reaches
COARSE_SYNC_BUDGET_MS = 8.0     # the coarse picture is drawn with the move itself only while a pass takes less than this
COARSE_SYNC_MIN_GAP_S = 0.016   # ...and at most once per frame: a burst of queued inputs leaves the rest to the debounced pass
BARE_AXIS_HEIGHT = 6            # height (px) of the bottom axis of every plot but the lowest: its ticks alone
AXIS_MIN_WIDTH = 44             # floor (px) of the shared left-axis width
AXIS_STEP = 4                   # the shared width moves in steps, and only shrinks past AXIS_HYSTERESIS,
AXIS_HYSTERESIS = 12            # so it does not shift the plots on every y-zoom
CLICK_SLOP_PX = 4               # a drag shorter than this is a click, not an interval
RENDER_MARGIN = 0.25            # fraction of the visible span decoded on each side, for small pans
RENDER_LEAD = 0.5               # ...and on the side a pan is heading for, at least
RENDER_AHEAD = 0.15             # while panning, the next curve is asked for when the decoded one ends this close ahead of the view, at least
RENDER_LEAD_MAX = 6.0           # a faster pan looks further ahead (ChannelStack._look_ahead), up to these
RENDER_AHEAD_MAX = 3.0
MOVE_RUN_GAP_MS = 300           # moves further apart than this are separate moves, not one run with a pace and a speed
PAN_WINDOW_S = 0.25             # the speed of a pan is the distance covered over this long
PAN_STEP_S = 0.004              # moves handled within this long of each other are one step: inputs that had queued up
SETTLE_GAPS = 1.5               # the view has come to rest when no move came for this many of the run's gaps (at least the debounce)
SETTLE_MAX_MS = 200
DETAIL_KEEP_DENSITY = 0.125     # a decoded curve stays on screen through a zoom-in until it is this coarse against the pixels
MIN_X_RANGE_S = 0.002
MIN_COLUMNS = 50.0              # width (px) a plot is taken to have before it has been laid out


class Detail(NamedTuple):
    """A decoded curve on its way from the worker to the plot of ``channel``."""
    channel: int
    a: float                    # the file times it spans
    b: float
    x: np.ndarray
    y: np.ndarray
    level: str
    density: float              # pixel columns (or buckets) per second it was made for
    column_s: float             # > 0: strokes for columns this wide, 0: points to join (lod.detail_for_range)
    used: bool                  # it needed decoded blocks, so those next to them are worth having ready


def _pen(colour, width: float = 1.0, style=Qt.SolidLine) -> QPen:
    pen = pg.mkPen(colour, width=width, style=style)
    pen.setCosmetic(True)
    return pen


class _input_span:
    """``ADICHTION_PERF``: one user input that moves the view (wheel zoom, drag, sideways swipe).  Times the whole
    synchronous handling, which includes every range signal it fires, and counts the inputs and the range signals
    they cause (``input.<kind>``, ``input.<kind>.x_range`` in the summary's counts), so the cascade per input shows
    as a ratio.  The repaints come later (the event loop), see ``paint.plot`` against ``input.*``."""
    __slots__ = ("kind", "_span", "_before")

    def __init__(self, kind: str):
        self.kind = kind

    def __enter__(self):
        if perf.enabled():
            self._before = perf.count("signal.x_range.all", 0)
            self._span = perf.quiet_span(f"input.{self.kind}", slow_ms=30.0)
            self._span.__enter__()
        else:
            self._span = None
        return self

    def __exit__(self, *exc) -> None:
        if self._span is not None:
            self._span.__exit__(*exc)
            perf.count(f"input.{self.kind}")
            perf.count(f"input.{self.kind}.x_range", perf.count("signal.x_range.all", 0) - self._before)


class ChannelViewBox(pg.ViewBox):
    """A ViewBox whose body works on the time axis only (y belongs to the axis and the corner
    buttons): a plain left click reports the cursor; a left drag selects an interval and
    Alt+drag pans (``drag_selects`` False swaps the two); the middle button always pans and
    the wheel zooms.  A right click asks for the context menu."""

    sigClicked = Signal(float, object)          # x in view coordinates, keyboard modifiers
    sigSelectDrag = Signal(float, float, bool)  # x where the drag began, x now, whether it is the last event
    sigContextMenu = Signal(object)             # global QPoint

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("enableMenu", False)
        kwargs.setdefault("defaultPadding", 0.0)
        super().__init__(*args, **kwargs)
        self.setMouseMode(self.PanMode)
        self.drag_selects = True
        self._pan_rest = 0.0                    # the part of a pixel a pan has asked for and not been given yet
        self.behind = False                     # the time range has been left for later (:meth:`linkedViewChanged`)

    def column_s(self) -> float:
        """Seconds per column of device pixels."""
        x0, x1 = self.viewRange()[0]
        widget = self.getViewWidget()
        ratio = float(widget.devicePixelRatioF()) if widget is not None else 1.0
        return (x1 - x0) / (max(MIN_COLUMNS, float(self.width())) * ratio)

    def translateBy(self, t=None, x=None, y=None):
        """A pan in time (the wheel, a drag) moves by whole device pixels and keeps the rest for the next event: what is
        on screen moves as it is, curves and grid lines together, with nothing worked out again or rounded
        another way.  Ranges set by number (:meth:`ChannelStack.set_range`) are never touched."""
        if x is not None and t is None and y is None:
            column = self.column_s()
            want = self._pan_rest + float(x) / column
            whole = int(round(want))
            self._pan_rest = want - whole
            if not whole:
                return
            x = whole * column
        super().translateBy(t, x, y)

    def linkedViewChanged(self, view, axis):
        """Another plot has moved.  The plots lie one below the other and are equally wide, so its time range is this
        one's as it is; only while a layout is settling does pyqtgraph have to line the two up on screen.  A plot that is
        scrolled out of sight stays behind until the view is at rest or the plot comes into sight (:meth:`catch_up`):
        it would take as much of every picture as one that is seen.  The one the others are linked to always follows."""
        if axis != self.XAxis or view is None or self.linksBlocked or view.width() != self.width():
            super().linkedViewChanged(view, axis)
        elif self.linkedView(axis) is not None and not self.in_sight():
            self.behind = True
        else:
            self._follow(view)

    def _follow(self, view) -> None:
        self.behind = False
        with perf.quiet_span("vb.linked"):
            view.blockLink(True)                # it is where this range comes from
            try:
                self.setXRange(*view.viewRange()[0], padding=0)
            finally:
                view.blockLink(False)

    def catch_up(self) -> None:
        """Take on the time range of the others, if that was put off."""
        if self.behind:
            view = self.linkedView(self.XAxis)
            if view is not None:
                self._follow(view)
            self.behind = False

    def in_sight(self) -> bool:
        """Whether any of the plot is on screen (many channels scroll)."""
        widget = self.getViewWidget()           # (its own region is empty: the viewport covers it)
        return widget is not None and not widget.viewport().visibleRegion().isEmpty()

    def updateViewRange(self, *args, **kwargs):
        with perf.quiet_span("vb.update_range"):
            super().updateViewRange(*args, **kwargs)
            if self.width() > 0 and self.height() > 0:
                self.updateMatrix()

    def wheelEvent(self, ev, axis=None):
        with _input_span("wheel"):
            super().wheelEvent(ev, axis=0 if axis is None else axis)

    def mouseDragEvent(self, ev, axis=None):
        if ev.isStart():                        # the role is fixed for the whole drag (Alt pressed midway changes nothing)
            self._drag_selecting = self.drag_selects != bool(ev.modifiers() & Qt.AltModifier)
        if ev.button() == Qt.LeftButton and getattr(self, "_drag_selecting", True):
            ev.accept()
            x0 = self.mapSceneToView(ev.buttonDownScenePos(Qt.LeftButton)).x()
            x1 = self.mapSceneToView(ev.scenePos()).x()
            self.sigSelectDrag.emit(float(x0), float(x1), bool(ev.isFinish()))
            return
        with _input_span("drag"):
            super().mouseDragEvent(ev, axis=0 if axis is None else axis)

    def mouseClickEvent(self, ev):
        if ev.button() == Qt.LeftButton:
            ev.accept()
            pos = self.mapSceneToView(ev.scenePos())
            self.sigClicked.emit(float(pos.x()), ev.modifiers())
        elif ev.button() == Qt.RightButton:
            ev.accept()
            self.sigContextMenu.emit(ev.screenPos().toPoint())
        else:
            super().mouseClickEvent(ev)

    def pan_fraction(self, fraction: float) -> None:
        """Move the view by ``fraction`` of its width (positive = later in time)."""
        x0, x1 = self.viewRange()[0]
        with _input_span("swipe"):
            self.translateBy(x=fraction * (x1 - x0))

    def pixels_per_second(self) -> float:
        x0, x1 = self.viewRange()[0]
        return float(self.width()) / max(x1 - x0, 1e-9)


def _line_heights(x: np.ndarray, y: np.ndarray, at: tuple[float, ...]) -> list[float]:
    """The height of the line drawn through ``(x, y)`` at each position of ``at`` that lies strictly between two
    neighbouring points of it.  The points are in order of x, and the line breaks at a NaN (between records), as
    ``connect="finite"`` draws it."""
    out: list[float] = []
    idx = np.flatnonzero(np.isfinite(x) & np.isfinite(y))
    if len(idx) < 2:
        return out
    xf = x[idx]
    if np.any(np.diff(xf) < 0):
        return out
    for xv in at:
        j = int(np.searchsorted(xf, xv, side="right"))
        if 0 < j < len(idx) and idx[j] == idx[j - 1] + 1 and xf[j - 1] < xv:
            a, b = idx[j - 1], idx[j]
            out.append(float(y[a] + (y[b] - y[a]) * (xv - x[a]) / (x[b] - x[a])))
    return out


class OnePaint(QObject):
    """One paint and one flush of the window per move.

    Every plot is a scene of its own, and a scene with something to repaint has the whole window painted and flushed at
    once: a move of nine channels reached the screen in ten rounds, one plot after the other.  So the stack holds its
    updates back while a move is handled (:meth:`hold`).  An event that comes after it takes in the updates the scenes have
    queued meanwhile, lets go of them all and paints the window there and then; left to
    the event loop, the next input in the queue would hold them back again, and nothing would be drawn.

    ``before`` makes what the picture still needs, once for however many moves it is of."""

    _RELEASE = QEvent.Type(QEvent.registerEventType())

    def __init__(self, widget: QWidget, before: Callable[[], object] = lambda: None):
        super().__init__(widget)
        self._before = before
        self.widgets = [widget]                 # what moves with the view: the stack, and the window's read-out of it
        self._held: list[QWidget] = []

    def hold(self) -> None:
        if self._held:
            return                              # several moves in one turn of the event loop: one release
        self._held = [w for w in self.widgets if w.updatesEnabled()]
        for w in self._held:
            w.setUpdatesEnabled(False)
        if self._held:
            QCoreApplication.postEvent(self, QEvent(self._RELEASE))

    def release(self) -> None:
        """Let go at once (also when nothing is held back)."""
        held, self._held = self._held, []
        for w in held:
            w.setUpdatesEnabled(True)

    def event(self, ev) -> bool:
        if ev.type() != self._RELEASE:
            return super().event(ev)
        if self._held:
            window = self._held[0].window()
            with perf.quiet_span("stack.one_paint", slow_ms=30.0):
                try:
                    self._before()
                finally:                        # (whatever happens, the plots never stay held)
                    for view in self.parent().findChildren(QGraphicsView):
                        QCoreApplication.sendPostedEvents(view.scene(), QEvent.MetaCall.value)
                    self.release()
                    QCoreApplication.sendPostedEvents(window, QEvent.UpdateRequest.value)
        return True


class _SparingPlotWidget(pg.PlotWidget):
    """Less for Qt to go through in every repaint of a plot, with the same pixels: no index of the items' places (there
    is a handful of them, and they all move), no painting of items that never draw, and nothing of the window drawn
    underneath a viewport that fills its background itself.

    The last only where a point is a whole number of pixels.  At a scale of 125 % the lower edge of a plot can lie inside a
    row of pixels, which the plot then does not fill and nobody else would paint."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.scene().setItemIndexMethod(QGraphicsScene.NoIndex)
        item = self.getPlotItem()
        for it in (item, item.vb, item.vb.childGroup):
            it.setFlag(QGraphicsItem.ItemHasNoContents, True)

    def event(self, ev) -> bool:
        if ev.type() in (QEvent.Show, QEvent.DevicePixelRatioChange):
            whole, viewport = float(self.devicePixelRatioF()).is_integer(), self.viewport()
            viewport.setAttribute(Qt.WA_OpaquePaintEvent, whole)
            viewport.setAutoFillBackground(not whole)
        return super().event(ev)


class ChannelPlotWidget(_SparingPlotWidget):
    """A PlotWidget whose sideways wheel (a trackpad swipe, a tilt wheel) pans the time axis.

    Two fingers on a trackpad take hold of the picture: it moves as far as they do, and runs on when they let go.  What
    a swipe is, a pan or a zoom, is settled by its first few points and kept to its end, so a swipe that is not quite
    level does not zoom on the way; a zoom stops with the fingers, for one that runs on ends
    nobody knows where.  A pinch zooms around the fingers.  Over the y-axis a zoom, by swipe or pinch, is of that axis.

    This is for systems that say where a swipe begins and ends: macOS, and Linux under Wayland.  A wheel mouse has no such
    phases, nor has a touchpad on Windows or X11: they step, a tenth of the view per notch sideways."""

    PAN_PER_NOTCH = 0.1                         # fraction of the view per 120 units of angle delta
    LOCK_PT = 4.0                               # points a swipe covers before it is taken for a pan or a zoom
    MOMENTUM_GAP_MS = 60.0                      # Qt ends the swipe when the fingers lift; movement that begins again this soon is its momentum
    FRAME_BURST_S = 0.5                         # repaints further apart than this are separate bursts, not frames
    SLOW_FRAME_MS = 40.0                        # frames (gaps) at least this long are printed, all are aggregated

    _INPUTS = frozenset((QEvent.MouseButtonPress, QEvent.MouseButtonRelease, QEvent.MouseButtonDblClick, QEvent.MouseMove, QEvent.Wheel,
                         QEvent.NativeGesture))

    def paintEvent(self, ev):
        self.getPlotItem().getViewBox().catch_up()      # whatever it was that brought the plot into sight
        if not perf.enabled():
            super().paintEvent(ev)
            return
        t = time.perf_counter()
        super().paintEvent(ev)
        done = time.perf_counter()
        perf.count("paint.plot")
        last = getattr(self, "_perf_last_paint", None)
        self._perf_last_paint = t
        perf.event("frame.paint", (done - t) * 1000.0, quiet=(done - t) * 1000.0 < self.SLOW_FRAME_MS)
        if last is not None and t - last < self.FRAME_BURST_S:       # time between two repaints within one pan/zoom
            gap = (t - last) * 1000.0
            perf.event("frame.gap", gap, quiet=gap < self.SLOW_FRAME_MS)

    _gesture: Optional[str] = None              # what the swipe under way is: "pan" or "zoom", None until it is settled
    _swept = (0.0, 0.0)                         # what it has covered until then
    _ended = False
    _running_on = False                         # the fingers have lifted
    _last_ms = -1e9

    def wheelEvent(self, ev):
        if ev.phase() == Qt.NoScrollPhase:
            self._wheel_step(ev)
        else:
            self._swipe(ev)

    def _wheel_step(self, ev) -> None:
        d = ev.angleDelta()
        if abs(d.x()) > abs(d.y()):
            self.getPlotItem().getViewBox().pan_fraction(-d.x() / 120.0 * self.PAN_PER_NOTCH)
            ev.accept()
            return
        super().wheelEvent(ev)

    def _swipe(self, ev) -> None:
        phase, (dx, dy) = ev.phase(), self._points(ev)
        now = float(ev.timestamp()) or time.perf_counter() * 1000.0
        soon = self._ended and now - self._last_ms < self.MOMENTUM_GAP_MS
        if phase == Qt.ScrollBegin or (phase == Qt.ScrollUpdate and self._ended and not soon):     # (a begin can get lost)
            self._running_on = soon and bool(dx or dy)
            if not self._running_on:
                self._gesture, self._swept = None, (0.0, 0.0)
        elif phase == Qt.ScrollMomentum:
            self._running_on = True
        self._ended, self._last_ms = phase == Qt.ScrollEnd, now
        ev.accept()
        if self._gesture is None:
            dx, dy = self._swept = self._swept[0] + dx, self._swept[1] + dy     # (nothing of the first points is lost)
            if max(abs(dx), abs(dy)) < self.LOCK_PT:
                return
            self._gesture = "pan" if abs(dx) > abs(dy) else "zoom"
        if self._gesture == "pan":
            vb = self.getPlotItem().getViewBox()
            if dx:
                vb.pan_fraction(-dx / max(1.0, float(vb.width())))
        elif dy and not self._running_on:
            super().wheelEvent(QWheelEvent(ev.position(), ev.globalPosition(), QPoint(), QPoint(0, int(round(2.0 * dy))), ev.buttons(),
                                           ev.modifiers(), phase, ev.inverted()))

    @staticmethod
    def _points(ev) -> tuple[float, float]:
        """How far the fingers moved, in points.  On macOS the angle delta is twice that, and finer than the pixel delta,
        which has been rounded.  Under Wayland it is the pixel delta, and what that was rounded by comes with the next event: it
        can be 0 while the angle delta, in units of its own, is not."""
        d, per_point = (ev.angleDelta(), 2.0) if sys.platform == "darwin" else (ev.pixelDelta(), 1.0)
        return d.x() / per_point, d.y() / per_point

    def viewportEvent(self, ev) -> bool:
        kind = ev.type()
        if kind in self._INPUTS:
            self.getPlotItem().getViewBox().catch_up()          # (it can come before the first paint of a plot scrolled into sight)
        if kind == QEvent.NativeGesture and ev.gestureType() == Qt.ZoomNativeGesture:
            self._pinch(self.mapToScene(ev.position().toPoint()), 1.0 / max(0.1, 1.0 + ev.value()))
            ev.accept()
            return True
        return super().viewportEvent(ev)

    def _pinch(self, scene_pos: QPointF, factor: float) -> None:
        vb = self.getPlotItem().getViewBox()
        at, (x0, x1), (y0, y1) = vb.mapSceneToView(scene_pos), *vb.viewRange()
        centre = min(max(at.x(), x0), x1), min(max(at.y(), y0), y1)
        with _input_span("pinch"):
            if scene_pos.x() < vb.sceneBoundingRect().left():           # over the y-axis
                vb.scaleBy(y=factor, center=centre)
            else:
                vb.scaleBy(x=factor, center=centre)


class MarkersItem(pg.GraphicsObject):
    """Vertical lines at the block boundaries (solid) and comments (dotted), painted in one go."""

    def __init__(self, pal: dict):
        super().__init__()
        self._blocks = np.zeros(0)
        self._comments = np.zeros(0)
        self._pen_block = _pen(pal["block_line"], 1.2)
        self._pen_comment = _pen(pal["comment_line"], 1.0, Qt.DotLine)
        self.setZValue(-5)

    def set_positions(self, blocks, comments) -> None:
        self._blocks = np.asarray(blocks, dtype=np.float64)
        self._comments = np.asarray(comments, dtype=np.float64)
        self.update()

    def dataBounds(self, ax, frac=1.0, orthoRange=None):
        return None

    def boundingRect(self) -> QRectF:
        return self.viewRect()

    def paint(self, p, *args):
        with perf.quiet_span("markers.paint"):
            self._paint(p)

    def _paint(self, p) -> None:
        r = self.viewRect()
        x0, x1 = r.left(), r.right()
        top, bottom = r.top(), r.bottom()
        for xs, pen in ((self._comments, self._pen_comment), (self._blocks, self._pen_block)):
            if not len(xs):
                continue
            vis = xs[(xs >= x0) & (xs <= x1)]
            if len(vis) > 2000:                    # denser than pixels: thin out
                vis = vis[:: int(np.ceil(len(vis) / 2000))]
            p.setPen(pen)
            for x in vis:
                p.drawLine(QPointF(x, top), QPointF(x, bottom))


def _changed(a: Optional[tuple[float, float]], b: Optional[tuple[float, float]]) -> list[tuple[float, float]]:
    """The stretches where two intervals (or None) differ, their ends included."""
    if a == b:
        return []
    if a is None or b is None:
        return [a or b]
    if a[1] < b[0] or b[1] < a[0]:
        return [a, b]
    return [(min(p, q), max(p, q)) for p, q in zip(a, b) if p != q]


class CursorItem(pg.GraphicsObject):
    """The cursor line and the selected interval, full height whatever the y-zoom."""

    AIR = 3.0                                   # px repainted on each side of a line (the pen is 1.4 wide)

    def __init__(self, pal: dict):
        super().__init__()
        self._cursor: Optional[float] = None
        self._sel: Optional[tuple[float, float]] = None
        self._pen = _pen(pal["cursor"], 1.4)
        self._edge = _pen(pal["selection_edge"], 1.0)
        self._brush = QBrush(QColor(*pal["selection"]))
        self.setZValue(20)
        self.setVisible(False)                  # nothing to show yet

    def set(self, cursor: Optional[float], selection: Optional[tuple[float, float]]) -> None:
        """Repaints only the strips of the plot that the cursor and the ends of the interval left and reached."""
        was = self._cursor, self._sel
        if (cursor, selection) == was:
            return
        self._cursor, self._sel = cursor, selection
        shown = cursor is not None or selection is not None
        if shown != self.isVisible():
            self.setVisible(shown)              # (nothing to show: no part in the repaints)
        vb, view = self.getViewBox(), self.getViewWidget()
        if vb is None or view is None or not view.isVisible():
            return                              # painted in full when it is shown
        strips = _changed(was[1], selection)
        if cursor != was[0]:
            strips += [(t, t) for t in (was[0], cursor) if t is not None]
        r, (x0, x1) = vb.sceneBoundingRect(), vb.viewRange()[0]
        scale = r.width() / max(x1 - x0, 1e-12)
        top, height = math.floor(r.top()) - 1, math.ceil(r.height()) + 3
        for a, b in strips:
            a = max(r.left() - self.AIR, r.left() + (a - x0) * scale - self.AIR)
            b = min(r.right() + self.AIR, r.left() + (b - x0) * scale + self.AIR)
            if b > a:
                view.viewport().update(QRect(math.floor(a), top, math.ceil(b) - math.floor(a), height))

    def dataBounds(self, ax, frac=1.0, orthoRange=None):
        return None

    def boundingRect(self) -> QRectF:
        return self.viewRect()

    def paint(self, p, *args):
        with perf.quiet_span("cursor.paint"):
            self._paint(p)

    def _paint(self, p) -> None:
        r = self.viewRect()
        top, bottom = r.top(), r.bottom()
        if self._sel is not None:
            a, b = self._sel
            p.setPen(Qt.NoPen)
            p.setBrush(self._brush)
            p.drawRect(QRectF(a, top, b - a, bottom - top))
            p.setPen(self._edge)
            p.drawLine(QPointF(a, top), QPointF(a, bottom))
            p.drawLine(QPointF(b, top), QPointF(b, bottom))
        if self._cursor is not None:
            p.setPen(self._pen)
            p.drawLine(QPointF(self._cursor, top), QPointF(self._cursor, bottom))


class ChannelPlot(QWidget):
    """One channel: its plot, the overlay labels and the y-zoom buttons."""

    fitClicked = Signal(int)                    # the button A: fit this channel's y-axis

    def __init__(self, index: int, title: str, rate_hz: float, units: str, dtype: str,
                 colour, pal: dict, parent=None):
        super().__init__(parent)
        self.index = index
        self.title = title
        self.rate_hz = rate_hz
        self.units = units
        self.dtype = dtype
        self.is_calculated = dtype == "float32"
        self.definition: Optional[str] = None
        self._detail_cover: Optional[tuple[float, float]] = None
        self._detail_density = 0.0
        self._column_s = 0.0
        self._outdated = False                  # a better curve can be had (mark_outdated); this one stays until it is there
        self.coarse_key: Optional[tuple[float, float, float]] = None   # (x0, x1, s per pixel) of the coarse picture on screen
        self._label_text = ""
        self._calc_text = ""
        self._curve_x = np.zeros(0)
        self._curve_y = np.zeros(0)
        self._edge_x = np.zeros(0)
        self._edge_y = np.zeros(0)
        self.level = ""
        self.axis_width = theme.PLOT_AXIS_WIDTH
        self.setMinimumHeight(theme.PLOT_ROW_MIN_HEIGHT)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        self.vb = ChannelViewBox()
        self.widget = ChannelPlotWidget(viewBox=self.vb, axisItems={"left": MinPitchAxis(orientation="left"),
                                                                                 "bottom": TimedAxis(orientation="bottom")})
        self.widget.setFocusPolicy(Qt.NoFocus)
        self.item = self.widget.getPlotItem()
        self.item.hideButtons()
        self.vb.disableAutoRange()               # the stack owns both ranges
        self.item.showGrid(x=True, y=True, alpha=pal["grid_alpha"])
        left = self.item.getAxis("left")
        left.setWidth(self.axis_width)
        left.enableAutoSIPrefix(False)            # the tick values stay in the channel's own units
        if self.units:
            # the unit as the axis label, rotated, left of the tick values (text, not
            # pyqtgraph's ``units=``, which would rescale the ticks with an SI prefix)
            left.setLabel(text=self.units, **{"font-size": "9pt"})
        self.item.setContentsMargins(0, 2, 8, 0)
        if self.is_calculated:
            self.widget.setBackground(pal["bg_calc"])
        self.curve = StrokeCurve(pen=_pen(colour, 1.0))
        self.item.addItem(self.curve)
        # the quick picture of the strip of the view that the decoded curve does not reach (see ChannelStack._draw_quick)
        self.edge = pg.PlotCurveItem(pen=_pen(colour, 1.0))
        self.edge.setVisible(False)             # (an item with nothing to show is hidden, which spares its share of every repaint)
        self.item.addItem(self.edge)
        self.zero = pg.InfiniteLine(pos=0, angle=0, pen=_pen(pal["zero_line"], 1.0, Qt.DashLine), movable=False)
        self.zero.setZValue(-10)
        self.item.addItem(self.zero, ignoreBounds=True)
        self.markers = MarkersItem(pal)
        self.item.addItem(self.markers, ignoreBounds=True)
        self.cursor = CursorItem(pal)
        self.item.addItem(self.cursor, ignoreBounds=True)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.widget)

        # overlays: children of the plot widget, positioned by hand in resizeEvent
        self.label = QLabel(self.widget)
        self.label.setObjectName("plotOverlay")
        self.label.setTextInteractionFlags(Qt.NoTextInteraction)
        self.label.setAttribute(Qt.WA_TransparentForMouseEvents)
        bg = pal["overlay_bg"]
        self.label.setStyleSheet(f"QLabel#plotOverlay {{ background: rgba({bg[0]},{bg[1]},{bg[2]},{bg[3] / 255:.2f}); "
                                 f"border-radius: 4px; padding: 1px 6px; font-weight: 600; }}")
        self.calc_label = QLabel(self.widget)
        self.calc_label.setObjectName("plotOverlayCalc")
        self.calc_label.setAttribute(Qt.WA_TransparentForMouseEvents)
        t = theme.active_theme()
        self.calc_label.setStyleSheet(f"QLabel#plotOverlayCalc {{ background: {t['calc_bg']}; color: {t['calc_fg']}; "
                                      f"border-radius: 4px; padding: 1px 6px; }}")
        self.calc_label.setVisible(self.is_calculated)
        self.buttons = QWidget(self.widget)
        hb = QHBoxLayout(self.buttons)
        hb.setContentsMargins(0, 0, 0, 0)
        hb.setSpacing(2)
        self.btn_y_in = self._small_button("+", "Zoom this channel's y-axis in")
        self.btn_y_out = self._small_button("−", "Zoom this channel's y-axis out")
        self.btn_y_auto = self._small_button("A", "Fit this channel's y-axis to the visible data")
        for b in (self.btn_y_in, self.btn_y_out, self.btn_y_auto):
            hb.addWidget(b)
        self.btn_y_in.clicked.connect(lambda: self.zoom_y(0.8))
        self.btn_y_out.clicked.connect(lambda: self.zoom_y(1.25))
        self.btn_y_auto.clicked.connect(lambda: self.fitClicked.emit(self.index))
        self.vb.sigXRangeChanged.connect(self._count_x_range)
        self.set_value(None)
        self.set_definition(None)                   # (places the overlays)

    @staticmethod
    def _count_x_range(*args) -> None:
        perf.count("signal.x_range.all")           # every visible plot's own range signal (the master's and the linked ones)

    def _small_button(self, text: str, tip: str) -> QToolButton:
        b = QToolButton(self.buttons)
        b.setObjectName("plotBtn")
        b.setText(text)
        b.setToolTip(tip)
        b.setAutoRaise(True)
        b.setFixedSize(24, 22)
        b.setFocusPolicy(Qt.NoFocus)
        return b

    # -- layout of the overlays -----------------------------------------------------
    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self._place_overlays()

    def showEvent(self, ev):
        super().showEvent(ev)
        self._place_overlays()

    def set_axis_width(self, width: int) -> None:
        """The stack gives every channel the same left-axis width, so the plots' x-axes line up."""
        if width == self.axis_width:
            return
        self.axis_width = width
        self.item.getAxis("left").setWidth(width)
        self._place_overlays()

    def needed_axis_width(self) -> int:
        """Width the left axis needs for its current tick labels (and the unit label if shown)."""
        axis = self.item.getAxis("left")
        return axis.needed_width() if isinstance(axis, MinPitchAxis) else self.axis_width

    def _place_overlays(self) -> None:
        x = self.axis_width + 8
        if self.units:                                # a rotated unit needs the row's height; hide it when squeezed
            left = self.item.getAxis("left")
            shown = self.widget.height() >= QFontMetrics(left.font()).horizontalAdvance(self.units) + 20
            if left.label.isVisible() != shown:
                left.showLabel(shown)                 # (makes the axis work its ticks out again, so only when it changes)
        self._fit(self.label, self._label_text)
        self._fit(self.calc_label, self._calc_text)
        self.label.move(x, 4)
        self.calc_label.move(x, 4 + self.label.height() + 2)
        self.buttons.adjustSize()
        self.buttons.move(max(x, self.widget.width() - self.buttons.width() - 12), 4)
        # (children made after the plot's viewport lie above it: raising them repainted all three every time)

    def _fit(self, label: QLabel, full: str) -> None:
        """The text with its end cut off where the plot is too narrow for it."""
        text = label.fontMetrics().elidedText(full, Qt.ElideRight, max(120, int(self.widget.width() * 0.62)))
        if text != label.text():
            label.setText(text)
            label.adjustSize()

    # -- text ---------------------------------------------------------------------
    def set_value(self, value: Optional[float]) -> None:
        base = f"Ch {self.index + 1} · {self.title}   {self.rate_hz:g} Hz"
        if self.units:
            base += f"   {self.units}"
        if value is not None and np.isfinite(value):
            base += f"      {value:.5g}" + (f" {self.units}" if self.units else "")
        if base != self._label_text:
            self._label_text = base
            self._fit(self.label, base)

    def set_definition(self, text: Optional[str]) -> None:
        self.definition = text
        if self.is_calculated:
            self._calc_text = "Calculated channel · " + (text or "inferring the definition…")
            self.calc_label.setToolTip(self._calc_text)
        self._place_overlays()

    # -- data ----------------------------------------------------------------------
    def set_curve(self, x: np.ndarray, y: np.ndarray, level: str, cover: Optional[tuple[float, float]],
                  density: float = 0.0, column_s: float = 0.0) -> None:
        """``cover`` is the file-time span a decoded curve spans (None for a coarse
        picture), ``density`` its resolution in columns per second and ``column_s`` the width of the pixel columns it is
        strokes for (0: points to join)."""
        self._curve_x, self._curve_y, self.level = x, y, level
        self._detail_cover = cover
        self._detail_density = density
        self._column_s = column_s
        self._outdated = False
        if cover is not None:
            self.coarse_key = None
        with perf.quiet_span("curve.set_data"):
            self.curve.set_curve(x, y, column_s)
        self.set_edges(np.zeros(0), np.zeros(0))

    def set_edges(self, x: np.ndarray, y: np.ndarray) -> None:
        """The quick picture beside the decoded curve (empty: none)."""
        if not len(x) and not len(self._edge_x):
            return
        self._edge_x, self._edge_y = x, y
        with perf.quiet_span("curve.set_data"):
            self.edge.setData(x, y, connect="finite", skipFiniteCheck=False)
        self.edge.setVisible(len(x) > 0)

    def _is_line(self) -> bool:
        """Whether the curve is the samples with a line between them, which is right at any zoom."""
        return self.level == "samples" and not self._column_s

    def detail_usable(self, t0: float, t1: float, column_s: float) -> Optional[tuple[float, float]]:
        """The span of the decoded curve when it is worth keeping on screen for the view ``[t0, t1]`` with pixels
        ``column_s`` wide: it reaches into the view and is not hopelessly coarse for it (a zoom-in of more than
        ``1 / DETAIL_KEEP_DENSITY``)."""
        c = self._detail_cover
        if c is None or c[1] <= t0 or c[0] >= t1:
            return None
        if not self._is_line() and self._detail_density * column_s < DETAIL_KEEP_DENSITY:
            return None
        return c

    def detail_covers(self, t0: float, t1: float, column_s: float) -> bool:
        """Whether the decoded curve shows ``[t0, t1]`` as it should be at pixels ``column_s`` wide: it is the
        line through the samples, or was made for columns of just that width."""
        c = self._detail_cover
        if c is None or self._outdated or c[0] > t0 + 1e-9 or c[1] < t1 - 1e-9:
            return False
        return self._is_line() or abs(self._detail_density * column_s - 1.0) < 1e-6

    @property
    def from_block_index(self) -> bool:
        """Whether the curve is an envelope that had to be made from the block index (points to join, not strokes) and
        nothing better is on its way."""
        return self._detail_cover is not None and self.level == "envelope" and not self._column_s and not self._outdated

    def mark_outdated(self) -> None:
        """A better curve can be had, and is made with the next pass; this one stays on screen until then."""
        self._outdated = True

    def invalidate(self) -> None:
        self._detail_cover = None
        self.coarse_key = None

    def visible_y_range(self) -> Optional[tuple[float, float]]:
        """Min/max of what is drawn (the curve and the quick strip beside it) inside the current x range.  With
        fewer than two points of a curve inside it (a view between two samples of a channel sampled below the
        tick rate, whose curve then joins the samples beyond the view's ends), the line's height at each end of
        the view counts as well."""
        x0, x1 = self.vb.viewRange()[0]
        lo, hi = np.inf, -np.inf
        for x, y in ((self._curve_x, self._curve_y), (self._edge_x, self._edge_y)):
            if not len(x):
                continue
            m = (x >= x0) & (x <= x1) & np.isfinite(y)
            vals = [float(v) for v in y[m]] if m.sum() < 2 else [float(y[m].min()), float(y[m].max())]
            if len(vals) < 2:
                vals += _line_heights(x, y, (x0, x1))
            if vals:
                lo, hi = min(lo, min(vals)), max(hi, max(vals))
        return (lo, hi) if np.isfinite(lo) else None

    # -- y zoom -----------------------------------------------------------------------
    def set_y_range(self, lo: float, hi: float) -> None:
        if not (np.isfinite(lo) and np.isfinite(hi)):
            return
        if hi <= lo:
            pad = abs(lo) * 0.05 or 1.0
            lo, hi = lo - pad, hi + pad
        else:
            pad = (hi - lo) * 0.06
            lo, hi = lo - pad, hi + pad
        self.vb.setYRange(lo, hi, padding=0)

    def zoom_y(self, factor: float) -> None:
        lo, hi = self.vb.viewRange()[1]
        c = (lo + hi) / 2
        half = (hi - lo) / 2 * factor
        self.vb.setYRange(c - half, c + half, padding=0)

    def auto_y(self) -> None:
        with perf.quiet_span("plot.auto_y"):
            r = self.visible_y_range()
            if r is not None:
                self.set_y_range(*r)


class MarkerStrip(_SparingPlotWidget):
    """The thin strip above the channels: block labels and comment flags on the file axis."""

    def __init__(self, pal: dict, parent=None):
        self.vb = ChannelViewBox()
        super().__init__(parent, viewBox=self.vb)
        self.setFixedHeight(38)                   # two rows: block labels above, comment flags below
        item = self.getPlotItem()
        item.hideButtons()
        item.hideAxis("left")
        item.hideAxis("bottom")
        item.setContentsMargins(theme.PLOT_AXIS_WIDTH, 0, 8, 0)
        self.vb.setMouseEnabled(x=False, y=False)
        self.vb.disableAutoRange()
        self.vb.setYRange(0, 1, padding=0)
        self.setFocusPolicy(Qt.NoFocus)
        self.markers = MarkersItem(pal)
        item.addItem(self.markers, ignoreBounds=True)
        self.cursor = CursorItem(pal)
        item.addItem(self.cursor, ignoreBounds=True)
        self.flags = pg.ScatterPlotItem(size=9, symbol="t", pen=_pen(pal["comment_flag"]),
                                        brush=pg.mkBrush(*pal["comment_flag"]), hoverable=True,
                                        tip=lambda x, y, data: str(data))
        item.addItem(self.flags, ignoreBounds=True)
        self._labels: dict[int, pg.TextItem] = {}     # block index -> label, made when it is first shown
        self._shown: set[int] = set()                 # the blocks whose label is visible
        self._label_w: dict[int, float] = {}          # digits in the number -> width of a label plus its gap
        self._comment_labels: dict[int, pg.TextItem] = {}
        self._timeline: Optional[Timeline] = None
        self._pal = pal
        self.vb.sigXRangeChanged.connect(self._relayout)

    def set_axis_width(self, width: int) -> None:
        self.getPlotItem().setContentsMargins(width, 0, 8, 0)

    def set_timeline(self, timeline: Optional[Timeline]) -> None:
        item = self.getPlotItem()
        for lbl in list(self._labels.values()) + list(self._comment_labels.values()):
            item.removeItem(lbl)
        self._labels = {}
        self._shown = set()
        self._comment_labels = {}
        self._timeline = timeline
        if timeline is None:
            self.markers.set_positions([], [])
            self.flags.setData([])
            return
        self.markers.set_positions(timeline.boundaries, [c.file_time_s for c in timeline.comments])
        self.flags.setData(x=[c.file_time_s for c in timeline.comments],
                           y=[0.22] * len(timeline.comments),
                           data=[f"#{c.comment.id}  {c.comment.text}" for c in timeline.comments])
        self._relayout()                # the block labels are made as they come into view, a few dozen at most

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self._relayout()

    def _block_label(self, i: int) -> pg.TextItem:
        lbl = self._labels.get(i)
        if lbl is None:
            b = self._timeline.blocks[i]
            lbl = pg.TextItem(f"Block {b.number}", color=self._pal["fg"], anchor=(0, 0))
            lbl.setPos(b.start_s, 1.0)
            self.getPlotItem().addItem(lbl, ignoreBounds=True)
            self._labels[i] = lbl
        return lbl

    def _label_width(self, i: int) -> float:
        """Width of block ``i``'s label plus a gap, measured once per number of digits."""
        digits = len(str(self._timeline.blocks[i].number))
        w = self._label_w.get(digits)
        if w is None:
            w = self._label_w[digits] = self._block_label(i).boundingRect().width() + 6
        return w

    def _relayout(self, *args) -> None:
        with perf.quiet_span("strip.relayout"):
            self._relayout_labels()

    def _relayout_labels(self) -> None:
        """Hide block labels that would overlap their neighbour; name the comments when few are in view."""
        tl = self.__dict__.get("_timeline")          # resizeEvent fires inside PlotWidget.__init__
        if tl is None or not tl.blocks:
            return
        x0, x1 = self.vb.viewRange()[0]
        width = max(1.0, float(self.vb.width()))
        px_per_s = width / max(x1 - x0, 1e-9)
        # the labels that fit side by side, first come first served: walk the visible blocks, and after
        # a shown label jump straight to the first block that starts clear of it
        starts = tl.starts
        i = int(np.searchsorted(starts, x0 - 1 / px_per_s, side="left"))
        end = int(np.searchsorted(starts, x1, side="right"))
        shown: set[int] = set()
        last_right = -1e9
        while i < end:
            px = (starts[i] - x0) * px_per_s
            if px >= last_right:
                shown.add(i)
                last_right = px + self._label_width(i)
                i += 1
            else:
                i = max(i + 1, int(np.searchsorted(starts, x0 + last_right / px_per_s, side="left")))
        for j in self._shown - shown:
            self._labels[j].setVisible(False)
        for j in shown:
            self._block_label(j).setVisible(True)
        self._shown = shown
        visible = [i for i, c in enumerate(tl.comments) if x0 <= c.file_time_s <= x1]
        show_text = len(visible) <= 40
        for i, lbl in self._comment_labels.items():
            lbl.setVisible(show_text and i in visible)
        if show_text:
            last_right = -1e9
            for i in visible:
                c = tl.comments[i]
                lbl = self._comment_labels.get(i)
                if lbl is None:
                    lbl = pg.TextItem(f"#{c.comment.id} {c.comment.text}", color=self._pal["comment_flag"], anchor=(0, 0.5))
                    lbl.setPos(c.file_time_s, 0.25)
                    self.getPlotItem().addItem(lbl, ignoreBounds=True)
                    self._comment_labels[i] = lbl
                px = (c.file_time_s - x0) * px_per_s + 8
                if px < last_right:
                    lbl.setVisible(False)
                    continue
                lbl.setVisible(True)
                last_right = px + lbl.boundingRect().width() + 4


class ChannelStack(QWidget):
    cursorChanged = Signal(object)              # file time (float) or None
    selectionChanged = Signal(object)           # (t0, t1) or None
    rangeChanged = Signal(float, float)         # visible file-time range
    contextRequested = Signal(object)           # global QPoint of a right click on a plot
    autoZoomChanged = Signal(bool)              # the "fit y after every move" toggle
    warmProgress = Signal(int, int)             # (blocks indexed, blocks in all) while the background warm-up runs; (0, 0) when it is off or done

    def __init__(self, parent=None):
        super().__init__(parent)
        self.file: Optional[AdichtFile] = None
        self.timeline: Optional[Timeline] = None
        self.plots: list[ChannelPlot] = []
        self._y_unset: set[int] = set()        # channels whose y-range waits for their first decoded curve
        self._visible: list[int] = []
        self._cursor: Optional[float] = None
        self._selection: Optional[tuple[float, float]] = None
        self._render_job = 0
        self._range_source: Optional[ChannelPlot] = None
        self._auto_zoom = False
        self._drag_selects = True
        self._axis_fresh = True                 # the next measured axis width is taken as it is (no hysteresis)
        self._first_request = 0.0               # when the oldest render request not yet served was made (perf_counter)
        self._last_request = 0.0                # ...and the newest
        self._render_live: Optional[tuple[int, float, float]] = None   # the render job in flight: (job id, the span it decodes)
        self._held: dict[int, tuple] = {}       # decoded curves that arrived mid-move, per channel: shown with the next move
        self._last_range: Optional[tuple[float, float]] = None
        self._pixel_grid: Optional[PixelGrid] = None   # the columns of pixels at the present zoom (see _grid)
        self._pan_dir = 0                       # +1 / -1 while the view is being panned later / earlier, 0 otherwise (a zoom, a jump)
        self._pan_speed = 0.0                   # ...and how fast, in views per second (the distance over PAN_WINDOW_S)
        self._clock = time.perf_counter         # the clock the moves are timed by (the tests set their own)
        self._last_move = 0.0                   # when the view last moved
        self._moves: deque = deque()            # the run of moves under way: [time of the step's first move, of its last, x0, direction]
        self._move_gap = 0.0                    # the longest time between two steps of the run (0: a single move)
        self._job_s = 0.0                       # how long the last finished render job took on its thread
        self._job_cost = 0.0                    # ...per second of file time it decoded
        self._coarse_end = 0.0                  # when the last coarse pass finished (perf_counter)
        self._coarse_ms = 0.0                   # smoothed duration of a coarse pass (decides whether one runs with the move)
        self._axis_width = theme.PLOT_AXIS_WIDTH
        self.one_paint = OnePaint(self, self._curves_from_memory)
        self._turn = 0                          # whose turn it is among the curves made from memory (a place in _visible)
        self._drag_anchor: Optional[float] = None
        self._pal = theme.plot_palette()
        self.runner = JobRunner(self)
        self.runner.progress.connect(self._on_progress)
        self.runner.done.connect(self._on_done)
        self.runner.start()
        # prefetch and warm-up decode in the background on a runner of their own (a long job on `runner` would delay every
        # render behind it), and only while the user is quiet (`activity`), unless the whole recording is being loaded
        self.activity = Activity()
        self.memory = memory_status             # () -> (free, installed) bytes: how much of a recording is kept (the tests set their own)
        self.warmer: Optional[Warmer] = None
        self._warm_job = 0
        self._warm_enabled = True
        self.warm_runner = JobRunner(self)
        self.warm_runner.progress.connect(self._on_warm_progress)
        self.warm_runner.start()

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.strip = MarkerStrip(self._pal)
        self.strip.vb.sigClicked.connect(self._on_clicked)
        self.strip.vb.sigSelectDrag.connect(self._on_select_drag)
        self.strip.vb.sigContextMenu.connect(self.contextRequested)
        self.strip.flags.sigClicked.connect(self._on_flag_clicked)
        lay.addWidget(self.strip)
        self.splitter = QSplitter(Qt.Vertical)
        self.splitter.setObjectName("channelStack")
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(5)
        self._equal = True                      # the rows share the height until the user drags one of the handles
        self.splitter.splitterMoved.connect(self._on_row_dragged)
        # many channels at their minimum height scroll rather than squash
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QScrollArea.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setWidget(self.splitter)
        lay.addWidget(self.scroll, 1)
        # a horizontal scroll bar for the time axis: the same move as Alt+drag, for the mouse
        # and the trackpad users who reach for a bar (enabled only while the view is zoomed)
        self.hbar = QScrollBar(Qt.Horizontal)
        self.hbar.setObjectName("timeScroll")
        self.hbar.setEnabled(False)
        self._hbar_scale = 1.0                  # scroll-bar steps per second of file time
        self._hbar_busy = False                 # True while the bar is being set from the view
        self.hbar.valueChanged.connect(self._on_hbar)
        lay.addWidget(self.hbar)
        self.empty = QLabel("Open a LabChart file (.adicht, or a LabChart for Mac document) to see its channels.")
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setProperty("status", "muted")
        lay.addWidget(self.empty, 1)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(RENDER_DEBOUNCE_MS)
        self._timer.timeout.connect(self._render)
        self._axis_timer = QTimer(self)
        self._axis_timer.setSingleShot(True)
        self._axis_timer.setInterval(30)
        self._axis_timer.timeout.connect(self._update_axis_width)

    # -- file ------------------------------------------------------------------------
    def set_file(self, f: Optional[AdichtFile]) -> None:
        self._stop_warmer()                     # before the caller closes the old file: no block is being decoded from it
        if self.file is not None and self.file is not f:
            self.file.keep(Plan.ON_DEMAND)      # its memory goes back before the plan for the new one is made from what is free
        self._render_job = 0                    # a render result of the old file still in the queue is dropped, not drawn on this one
        self._render_live = None
        self._held = {}
        self._last_range = None
        self._pixel_grid = None
        self._pan_dir = 0
        self._pan_speed = 0.0
        self._moves.clear()
        self._move_gap = 0.0
        self._job_s = 0.0
        self._job_cost = 0.0
        self._clear_plots()
        self.file = f
        self.timeline = Timeline(f) if f is not None else None
        self._cursor = None
        self._selection = None
        self.strip.set_timeline(self.timeline)
        self.empty.setVisible(f is None)
        self.strip.setVisible(f is not None)
        self.scroll.setVisible(f is not None)
        self.hbar.setVisible(f is not None)
        if f is None:
            self._sync_hbar(0.0, 0.0)
            self.cursorChanged.emit(None)
            self.selectionChanged.emit(None)
            return
        for c in range(f.n_channels):
            rec = f.records[f.first_record(c)] if f.records else None
            rate = rec.sample_rate_hz(c) if rec else 0.0
            units = rec.value_label(c) if rec else ""
            colour = self._pal["cycle"][c % len(self._pal["cycle"])]
            p = ChannelPlot(c, f.channel_titles[c], rate, units, f.index.channel_dtype(c), colour, self._pal, self)
            p.vb.drag_selects = self._drag_selects
            p.vb.sigClicked.connect(self._on_clicked)
            p.vb.sigSelectDrag.connect(self._on_select_drag)
            p.vb.sigContextMenu.connect(self.contextRequested)
            p.vb.sigYRangeChanged.connect(self._schedule_axis_width)
            p.vb.sigResized.connect(self._on_resized)
            p.fitClicked.connect(self._on_fit_clicked)
            p.set_axis_width(self._axis_width)
            p.markers.set_positions(self.timeline.boundaries, [m.file_time_s for m in self.timeline.comments])
            with perf.span("stack.global_range", channel=c):
                r = lod.global_range(f, c)
            if r is not None:
                p.set_y_range(*r)
            elif f.has_data(c):
                self._y_unset.add(c)            # no stored min/max: the first decoded curve sets the range
            self.plots.append(p)
        self._axis_fresh = True
        self.set_visible_channels([c for c in range(f.n_channels) if f.has_data(c)], equalize=True)
        self.zoom_reset()
        self._sync_hbar(*self.view_range())     # a file whose reset fires no range change (1 s long) still resets the bar
        self._start_warmer()

    # -- background decoding -----------------------------------------------------------------
    def _start_warmer(self) -> None:
        self.warmer = Warmer(self.file, self.timeline, self.activity, warm=self._warm_enabled, memory=self.memory)
        self.activity.touch()                   # opening is activity: a sweep that waits for quiet lets the first pictures be drawn
        self._warm_job = self.warm_runner.submit("warm", self.warmer.run)

    def _stop_warmer(self) -> None:
        if self.warmer is not None:
            self.warmer.cancel()
            self.warmer = None
            self._warm_job = 0
            self.warmProgress.emit(0, 0)

    @property
    def warmup_enabled(self) -> bool:
        return self._warm_enabled

    def set_warmup(self, on: bool) -> None:
        """Switch the idle warm-up (the sweep over the whole file) on or off; the prefetch next to the view stays."""
        self._warm_enabled = bool(on)
        if self.warmer is not None:
            self.warmer.set_warm(on)
        if not on:
            self.warmProgress.emit(0, 0)

    def _on_warm_progress(self, job_id: int, kind: str, payload) -> None:
        if kind != "warm" or job_id != self._warm_job or self.warmer is None or not self._warm_enabled:
            return                              # a late report of the file before (its job id is not the current one)
        done, total = payload                   # ((0, 0) from a sweep that gave up)
        self.warmProgress.emit(*((0, 0) if done >= total else (int(done), int(total))))
        self._redo_from_summaries()

    def _redo_from_summaries(self) -> None:
        """A curve that had to be made from the block index is made again as soon as the blocks in the view have been
        summarised: asked with every report of the background, and when such a curve comes from the worker after them."""
        if self.timeline is None or not self._visible:
            return
        grid = self._grid().over(*self.view_range())
        again = [p for p in self.plots if p.from_block_index and lod.at_hand(self.file, self.timeline, p.index, grid)]
        for p in again:                         # (also those that are switched off: they come back as they were)
            p.mark_outdated()
        if again:
            self._schedule_render()

    def _request_prefetch(self, channel: int, a: float, b: float, x0: float, x1: float) -> None:
        """A detail pass just decoded ``[a, b]`` for ``channel``: the blocks half a screen width beyond each side
        are wanted next (a pan, a zoom out), and the sweep should start where the user is looking."""
        w, tl = self.warmer, self.timeline
        if w is None or tl is None:
            return
        reach = (x1 - x0) * PREFETCH_SPAN
        w.request_prefetch(channel, (max(0.0, a - reach), a), (b, min(tl.duration_s, b + reach)))

    def _clear_plots(self) -> None:
        self._timer.stop()
        self._axis_timer.stop()
        self._coarse_ms = 0.0
        if self._range_source is not None:
            self._range_source.vb.sigXRangeChanged.disconnect(self._on_x_range)
            self._range_source = None
        for p in self.plots:
            p.setParent(None)
            p.deleteLater()
        self.plots = []
        self._visible = []
        self._y_unset = set()

    def close(self) -> None:
        self._stop_warmer()
        self.warm_runner.stop()
        self.runner.stop()

    # -- channels shown --------------------------------------------------------------
    @property
    def visible_channels(self) -> list[int]:
        return list(self._visible)

    def set_visible_channels(self, channels, equalize: bool = True) -> None:
        wanted = [c for c in range(len(self.plots)) if c in set(channels)]
        view = self.view_range() if self._visible else None
        for p in self.plots:
            if p.parent() is not None and p.index not in wanted:
                p.setParent(None)
        master = None
        for c in wanted:
            p = self.plots[c]
            if p.parent() is not self.splitter:
                self.splitter.addWidget(p)
            p.show()
        self._visible = wanted
        self._axis_fresh = True
        # order in the splitter follows the channel order
        for pos, c in enumerate(wanted):
            self.splitter.insertWidget(pos, self.plots[c])
        # x-link everything to the first shown plot; the bottom axis only on the last
        for i, c in enumerate(wanted):
            p = self.plots[c]
            last = i == len(wanted) - 1
            ax = p.item.getAxis("bottom")
            ax.setStyle(showValues=last)
            if last:
                p.item.setLabel("bottom", "Time (s)")
                ax.setHeight(None)
            else:
                ax.setLabel(None)
                ax.setHeight(BARE_AXIS_HEIGHT)
            if master is None:
                master = p
                p.vb.setXLink(None)
                if self._range_source is not None and self._range_source is not p:
                    self._range_source.vb.sigXRangeChanged.disconnect(self._on_x_range)
                if self._range_source is not p:
                    p.vb.sigXRangeChanged.connect(self._on_x_range)
                    self._range_source = p
            else:
                p.vb.setXLink(master.vb)
        if master is not None:
            self.strip.vb.setXLink(master.vb)
            self._apply_limits()
            if view is not None:                # a plot that was switched off, or out of sight, is where the view was then, and may be the one
                self.set_range(*view)           # the others follow now
        if equalize:
            self.equalize()
        self._schedule_axis_width()
        self._schedule_render()

    def equalize(self) -> None:
        """Give every shown channel the same height to draw in.  The lowest row holds the time axis as well, so it is
        that much taller (also when the rows are at their minimum height and scroll)."""
        self._equal = True
        n = len(self._visible)
        if not n:
            return
        extra = self._time_axis_extra()
        for c in self._visible:
            low = theme.PLOT_ROW_MIN_HEIGHT + (extra if c == self._visible[-1] else 0)
            if self.plots[c].minimumHeight() != low:
                self.plots[c].setMinimumHeight(low)
        room = max(self.scroll.viewport().height() - (n - 1) * self.splitter.handleWidth(), n * theme.PLOT_ROW_MIN_HEIGHT + extra)
        row = (room - extra) // n
        self.splitter.setSizes([row] * (n - 1) + [row + extra])

    def _time_axis_extra(self) -> int:
        """How much taller the time axis under the lowest plot is than the bare tick strip under the others."""
        return max(0, int(round(self.plots[self._visible[-1]].item.getAxis("bottom").minimumHeight())) - BARE_AXIS_HEIGHT)

    def _keep_equal(self) -> None:
        """A splitter stretches its rows in proportion, the time axis with them, and the axis is only as tall as its
        text once that has been measured: rows the user has not dragged are made equal again when things are quiet."""
        if self._equal and self._visible:
            heights = [self.plots[c].vb.height() for c in self._visible]
            if max(heights) - min(heights) > 2.0:
                self.equalize()

    def _on_row_dragged(self, *args) -> None:
        self._equal = False                     # the user's own heights: nothing evens them out any more

    def _master(self) -> Optional[ChannelPlot]:
        return self.plots[self._visible[0]] if self._visible else None

    def _apply_limits(self) -> None:
        """The same x limits on EVERY view (the shown plots, the hidden ones a later channel choice
        brings back, and the marker strip): the file is the widest view, never a hair before its
        start or past its end, whichever plot the mouse is over.  Limits on the master alone let a
        drag on another plot leave that plot's range out of step with the rest."""
        if self.timeline is None:
            return
        d = max(self.timeline.duration_s, MIN_X_RANGE_S)
        for vb in [p.vb for p in self.plots] + [self.strip.vb]:
            vb.setLimits(xMin=0.0, xMax=d, minXRange=MIN_X_RANGE_S, maxXRange=d)

    # -- x range ---------------------------------------------------------------------
    def view_range(self) -> tuple[float, float]:
        m = self._master()
        if m is None:
            return 0.0, 0.0
        x0, x1 = m.vb.viewRange()[0]
        return float(x0), float(x1)

    def column_s(self) -> float:
        """Seconds of file time per column of device pixels."""
        m = self._master()
        return m.vb.column_s() if m is not None else 1.0

    def _grid(self) -> PixelGrid:
        """The columns of device pixels at the present zoom.  They begin where the view did when that zoom was set and
        stay there while it is panned, so the curves of two passes agree to the last bit wherever they overlap."""
        column = self.column_s()
        grid = self._pixel_grid
        if grid is None or abs(grid.column_s / column - 1.0) > 1e-7:
            grid = self._pixel_grid = PixelGrid(column, self.view_range()[0])
        return grid

    def event(self, ev) -> bool:
        if ev.type() == QEvent.DevicePixelRatioChange:      # dragged to another screen: other pixels, and other columns
            self._schedule_render()
        return super().event(ev)

    def _on_resized(self, *args) -> None:
        """Another width gives the pixels another width in time, and the curves are made for the pixels."""
        m = self._master()
        if m is not None and self.sender() is m.vb:
            self._schedule_render()

    def set_range(self, t0: float, t1: float) -> None:
        m = self._master()
        if m is None or self.timeline is None:
            return
        d = self.timeline.duration_s
        t0, t1 = max(0.0, t0), min(d, t1)
        if t1 - t0 < MIN_X_RANGE_S:
            t1 = min(d, t0 + MIN_X_RANGE_S)
        m.vb.setXRange(t0, t1, padding=0)
        self._sync_ranges()

    def _sync_ranges(self) -> None:
        """Make every view show exactly the master's x range (a safety net: the views are linked,
        but a limit hit on a linked view can leave it a pixel or a page off the others)."""
        m = self._master()
        if m is None:
            return
        want = m.vb.viewRange()[0]
        for c in self._visible:
            vb = self.plots[c].vb
            if vb is not m.vb and not vb.behind and max(abs(a - b) for a, b in zip(vb.viewRange()[0], want)) > 1e-9:
                vb.setXRange(*want, padding=0)

    def _catch_up(self) -> None:
        """Bring the plots that did not follow the view, because they are out of sight, to where it is."""
        for c in self._visible:
            self.plots[c].vb.catch_up()

    def zoom_reset(self) -> None:
        if self.timeline is not None:
            self.set_range(0.0, self.timeline.duration_s)

    def center_on(self, t: float) -> None:
        """Scroll the view (its zoom unchanged) so ``t`` is in the middle; near the start or the
        end of the file the view stops at the edge instead, ``t`` still on screen."""
        if self.timeline is None or self._master() is None:
            return
        x0, x1 = self.view_range()
        w = x1 - x0
        d = self.timeline.duration_s
        a = min(max(0.0, t - w / 2), max(0.0, d - w))
        self.set_range(a, a + w)

    def scroll_view(self, fraction: float) -> None:
        """Move the view by ``fraction`` of its width (negative = earlier), at most to the file's edges."""
        if self.timeline is None or self._master() is None:
            return
        x0, x1 = self.view_range()
        w = x1 - x0
        a = min(max(0.0, x0 + fraction * w), max(0.0, self.timeline.duration_s - w))
        self.set_range(a, a + w)

    def zoom_x(self, factor: float) -> None:
        x0, x1 = self.view_range()
        c = self._cursor if self._cursor is not None and x0 <= self._cursor <= x1 else (x0 + x1) / 2
        half_l, half_r = (c - x0) * factor, (x1 - c) * factor
        self.set_range(c - half_l, c + half_r)

    def zoom_in(self) -> None:
        self.zoom_x(0.5)

    def zoom_out(self) -> None:
        self.zoom_x(2.0)

    def zoom_to_fit(self) -> None:
        """Fit every shown channel's y-axis to the data in the visible x-range (once)."""
        self._complete()
        for c in self._visible:
            self.plots[c].auto_y()

    def _on_fit_clicked(self, channel: int) -> None:
        self._complete()                        # a move that is not on screen yet counts: fit to the curve of where the view is
        self.plots[channel].auto_y()

    @property
    def drag_selects(self) -> bool:
        """What a plain left drag does: select an interval (True) or pan (False); Alt+drag does the other."""
        return self._drag_selects

    def set_drag_selects(self, on: bool) -> None:
        self._drag_selects = bool(on)
        for vb in [p.vb for p in self.plots] + [self.strip.vb]:
            vb.drag_selects = self._drag_selects

    @property
    def auto_zoom(self) -> bool:
        """Whether every finished move (zoom, scroll, a new file range) fits the y-axes again."""
        return self._auto_zoom

    def set_auto_zoom(self, on: bool) -> None:
        on = bool(on)
        if on == self._auto_zoom:
            return
        self._auto_zoom = on
        if on:
            self.zoom_to_fit()
        self.autoZoomChanged.emit(on)

    def _on_x_range(self, *args) -> None:
        perf.count("signal.x_range")                   # the master's signal: one per move (the linked views follow it)
        self.one_paint.hold()
        with perf.quiet_span("stack.x_range"):
            x0, x1 = self.view_range()
            self._note_move(x0, x1)
            self._show_held(fit=False)          # curves decoded meanwhile go on screen with this move's repaint
            with perf.quiet_span("stack.sync_hbar"):
                self._sync_hbar(x0, x1)
            with perf.quiet_span("stack.range_changed"):         # the slots of every listener, e.g. the main window's
                self.rangeChanged.emit(x0, x1)
            if (self.file is not None and self._coarse_ms <= COARSE_SYNC_BUDGET_MS
                    and time.perf_counter() - self._coarse_end >= COARSE_SYNC_MIN_GAP_S):
                self._coarse_pass()             # in the same event-loop turn as the move: one repaint per plot, not two
            self._schedule_render()

    def _note_move(self, x0: float, x1: float) -> None:
        """Which way the view is being panned, how fast and at what pace.  A pan is a move of less than a screen that
        keeps the span.  Its speed is the distance covered over ``PAN_WINDOW_S``: the distance of one move over the time
        since the one before says little, because inputs that queued up behind a slow frame are handled back to back
        (a slow swipe then looked like a flick, and got no decoding at all).  Such moves count as one step."""
        last, self._last_range = self._last_range, (x0, x1)
        now = self._clock()
        dt, self._last_move = now - self._last_move, now
        span, d = x1 - x0, 0
        if last is not None:
            shift = x0 - last[0]
            if abs(span - (last[1] - last[0])) <= 1e-6 * max(span, 1e-9) and 0.0 < abs(shift) < span:
                d = 1 if shift > 0 else -1
        run = self._moves
        if dt * 1000.0 >= MOVE_RUN_GAP_MS:
            run.clear()                         # the hand had stopped: a new run, with no pace and no speed yet
        if run and now - run[-1][1] < PAN_STEP_S and run[-1][3] == d:
            run[-1][1:3] = now, x0
        else:
            run.append([now, now, x0, d])
        while len(run) > 2 and now - run[0][0] > PAN_WINDOW_S:
            run.popleft()
        steps = list(run)
        self._move_gap = max((b[1] - a[1] for a, b in zip(steps, steps[1:])), default=0.0)
        self._pan_dir, self._pan_speed = d, 0.0
        if d:
            first = len(steps) - 1              # where this pan began: a turn or a zoom before it has no part in its speed
            while first > 0 and steps[first - 1][3] == d:
                first -= 1
            took = steps[-1][0] - steps[first][0]
            if took > 0.0:
                self._pan_speed = abs(steps[-1][2] - steps[first][2]) / span / took

    #: Most steps the time scroll bar is given (QScrollBar is int32; the scale keeps hours-long files inside it).
    HBAR_STEPS = 1_000_000

    def _sync_hbar(self, x0: float, x1: float) -> None:
        """Make the scroll bar show the view: handle = the visible span, position = its start.
        Disabled while the whole file is in view."""
        d = self.timeline.duration_s if self.timeline is not None else 0.0
        span = x1 - x0
        bar = self.hbar
        self._hbar_busy = True
        try:
            if d <= 0 or span >= d - 1e-9:
                bar.setEnabled(False)
                bar.setRange(0, 0)
                bar.setPageStep(self.HBAR_STEPS)
                return
            self._hbar_scale = self.HBAR_STEPS / d
            k = self._hbar_scale
            page = max(1, int(round(span * k)))
            top = max(0, int(round(d * k)) - page)
            bar.setEnabled(top > 0)
            bar.setRange(0, top)
            bar.setPageStep(page)
            bar.setSingleStep(max(1, page // 10))
            bar.setValue(int(round(x0 * k)))
        finally:
            self._hbar_busy = False

    def _on_hbar(self, value: int) -> None:
        if self._hbar_busy or self.timeline is None or self._master() is None:
            return
        x0, x1 = self.view_range()
        column = self.column_s()                # by whole device pixels, as every pan (ChannelViewBox.translateBy)
        t0 = x0 + round((value / self._hbar_scale - x0) / column) * column
        self.set_range(t0, t0 + (x1 - x0))

    # -- cursor and selection --------------------------------------------------------------
    @property
    def cursor(self) -> Optional[float]:
        return self._cursor

    @property
    def selection(self) -> Optional[tuple[float, float]]:
        return self._selection

    def _on_clicked(self, x: float, modifiers) -> None:
        self.activity.touch()
        if self.timeline is None:
            return
        x = min(max(0.0, x), self.timeline.duration_s)
        if modifiers & Qt.ShiftModifier and self._cursor is not None:
            self.set_selection(self._cursor, x)
        else:
            self.set_cursor(x)

    def _on_select_drag(self, x0: float, x1: float, finished: bool) -> None:
        """A left drag over a plot: the cursor goes where it began, the interval follows the mouse.
        A drag under a few pixels is a click (the cursor alone)."""
        self.activity.touch()
        if self.timeline is None:
            return
        d = self.timeline.duration_s
        a, b = min(max(0.0, x0), d), min(max(0.0, x1), d)
        m = self._master()
        slop = CLICK_SLOP_PX / m.vb.pixels_per_second() if m is not None else 0.0
        if self._drag_anchor is None or abs(a - self._drag_anchor) > 1e-9 and abs(x0 - self._drag_anchor) > 1e-9:
            self._drag_anchor = a                # a new drag (also after one that never got its release)
            self.set_cursor(a)
        if abs(b - a) <= slop and self._selection is None:
            if finished:
                self._drag_anchor = None
            return
        if abs(b - a) <= slop and finished:
            self.clear_selection()
        else:
            self.set_selection(a, b)
        if finished:
            self._drag_anchor = None

    def _on_flag_clicked(self, scatter, points, *args) -> None:
        if len(points):
            self.set_cursor(float(points[0].pos().x()))

    def set_cursor(self, t: Optional[float], follow: bool = False, keep_selection: bool = False,
                   center: bool = False) -> None:
        """Place the cursor at file time ``t`` (clears any interval unless ``keep_selection``, which
        interval playback uses).  With ``follow`` the view pages along so the cursor stays on
        screen, as playback needs; with ``center`` the view scrolls so the cursor is in the middle
        (a comment or a block picked from a list)."""
        self.activity.touch()
        had_selection = self._selection is not None and not keep_selection
        self._cursor = t
        if not keep_selection:
            self._selection = None
        if t is not None and center:
            self.center_on(t)
        elif follow and t is not None:
            x0, x1 = self.view_range()
            if not x0 <= t <= x1:
                w = x1 - x0
                self.set_range(t - 0.1 * w, t + 0.9 * w)
        self._paint_cursor()
        self._update_values()
        self.cursorChanged.emit(t)
        if had_selection:
            self.selectionChanged.emit(None)

    def set_selection(self, t0: float, t1: float) -> None:
        if t1 < t0:
            t0, t1 = t1, t0
        self._selection = (t0, t1)
        self._paint_cursor()
        self.selectionChanged.emit(self._selection)

    def nudge_cursor(self, seconds: float = 0.0, samples: int = 0) -> None:
        """Move the cursor by a time and/or a number of ticks of the block it is in."""
        if self._cursor is None or self.timeline is None:
            return
        pos = self.timeline.locate(self._cursor)
        t = self._cursor + seconds + samples / pos.block.tick_rate_hz
        t = min(max(0.0, t), self.timeline.duration_s)
        self.set_cursor(t, follow=True)

    def clear_selection(self) -> None:
        if self._selection is not None:
            self._selection = None
            self._paint_cursor()
            self.selectionChanged.emit(None)

    def _paint_cursor(self) -> None:
        with perf.quiet_span("cursor.set"):
            for p in self.plots:
                p.cursor.set(self._cursor, self._selection)
            self.strip.cursor.set(self._cursor, self._selection)

    def _update_values(self) -> None:
        if self.file is None or self.timeline is None:
            return
        with perf.quiet_span("cursor.values"):
            for c in range(len(self.plots)):
                v = lod.value_at(self.file, self.timeline, c, self._cursor) if self._cursor is not None else None
                self.plots[c].set_value(v)

    # -- rendering -------------------------------------------------------------------------
    def _schedule_render(self) -> None:
        """Ask for a render pass: debounced (a burst of moves gives one pass), but a hand that keeps moving gets one
        every ``RENDER_MAX_WAIT_MS`` at the latest, so the decoded curves keep up with a slow, steady scroll."""
        self.activity.touch()
        if self.file is None:
            return
        now = time.perf_counter()
        self._last_request = now
        if not self._timer.isActive():
            self._first_request = now
            self._timer.start()
        elif (now - self._first_request) * 1000.0 < RENDER_MAX_WAIT_MS - RENDER_DEBOUNCE_MS:
            self._timer.start()                 # still a burst: wait for its end
        # else the timer is left to fire: the pass has waited long enough

    def _render(self) -> None:
        # a request newer than the debounce means the timer was left to fire while the view is still moving.  So does
        # one newer than the pace of the moves: when a frame takes longer than the debounce, every move of a steady
        # scroll would otherwise look like a stop (and fit the y-axes, and start a decoding the next move throws away)
        since = (time.perf_counter() - self._last_request) * 1000.0
        moving = since < max(0.9 * RENDER_DEBOUNCE_MS, min(SETTLE_MAX_MS, SETTLE_GAPS * self._move_gap * 1000.0))
        if not moving:
            self._show_held(fit=True)           # (while it moves they wait for the next move: no repaint in between)
        with perf.quiet_span("stack.render"):               # the debounced pass: the coarse curves, the auto-zoom, the job submit
            self._render_now(settled=not moving)
        if moving and self.file is not None:                # the pass that follows the last move is still to come
            self._first_request = time.perf_counter()
            self._timer.start()

    def _too_fast(self) -> bool:
        """Whether the view is panned faster than the decoding can follow: one second of panning brings more file time
        than a worker decodes in one (going by what the last pass cost), so whatever it is asked for comes too late."""
        x0, x1 = self.view_range()
        return bool(self._pan_dir) and self._pan_speed * self._job_cost * (x1 - x0) > 0.9

    def _look_ahead(self) -> tuple[float, float]:
        """For a pass made while panning, in fractions of the view: how close ahead the decoded curve may end before the
        next one is asked for, and how far ahead that one reaches.  Both follow from the time it takes until a curve
        asked for now is on screen (the wait for the pass, two frames, the decoding) at the speed of the pan."""
        wait = RENDER_MAX_WAIT_MS / 1000.0 + 2.0 * self._move_gap + 1.5 * self._job_s
        ahead = min(RENDER_AHEAD_MAX, max(RENDER_AHEAD, self._pan_speed * wait))
        return ahead, min(RENDER_LEAD_MAX, max(RENDER_LEAD, 2.0 * ahead))

    def _curves_from_memory(self, settled: bool = False) -> None:
        """Make the curves the view lacks for the channels whose samples (or, for a wide view, summaries) are in memory.
        It takes a fraction of a millisecond each, so it is done for every picture, and the view shows the samples
        themselves however it is moved.  A curve that leaves a part of the view bare is made at once.  One that was made for
        another zoom, or is soon at its end, waits for the next picture when this one's time is up; they take turns.
        While the zoom changes, a curve is good for one picture and is made for the view alone; the pass at rest gives it
        its margins, and the plots that are scrolled out of sight their curves."""
        f, tl, n = self.file, self.timeline, len(self._visible)
        if f is None or tl is None or not n:
            return
        x0, x1 = self.view_range()
        grid, span, way = self._grid(), x1 - x0, 0 if settled else self._pan_dir
        # how far beyond the view, before it and after it, a new curve reaches, and how near to its end one is made anew
        if way:
            lead, ends = {way: CURVES_LEAD, -way: RENDER_MARGIN}, {way: CURVES_AHEAD, -way: 0.0}
        else:
            lead = dict.fromkeys((-1, 1), RENDER_MARGIN if settled else 0.0)
            ends = dict.fromkeys((-1, 1), 0.5 * RENDER_MARGIN if settled else 0.0)
        reach = max(0.0, x0 - span * lead[-1]), min(tl.duration_s, x1 + span * lead[1])
        wanted = max(0.0, x0 - span * ends[-1]), min(tl.duration_s, x1 + span * ends[1])
        bare, blurred, ending = [], [], []
        for i in range(n):
            place = (self._turn + i) % n
            p = self.plots[self._visible[place]]
            if p.detail_covers(*wanted, grid.column_s) or (not settled and not p.vb.in_sight()):
                continue
            if p.detail_covers(x0, x1, grid.column_s):
                ending.append(place)
                continue
            cover = p.detail_usable(x0, x1, grid.column_s)
            (bare if cover is None or cover[0] > x0 + 1e-9 or cover[1] < x1 - 1e-9 else blurred).append(place)
        started = self._clock()
        for places, budget_ms in ((bare, math.inf), (blurred, CURVES_ZOOM_MS), (ending, CURVES_PAN_MS)):
            for place in places:
                if not settled and (self._clock() - started) * 1000.0 > budget_ms:
                    break
                # as far as the curve should reach, or the view alone where the rest has not been loaded yet
                if self._curve_from_memory(place, *reach, grid) or (places is not ending and self._curve_from_memory(place, x0, x1, grid)):
                    self._turn = place + 1

    def _complete(self) -> list[int]:
        """Every shown plot, in sight or not, at the view's range and with the picture that can be had of it at once.
        Returns the channels whose decoded curve is still to come."""
        self._catch_up()
        self._curves_from_memory(settled=True)
        return self._coarse_pass(settled=True)

    def _curve_from_memory(self, place: int, a: float, b: float, grid: PixelGrid) -> bool:
        c, part = self._visible[place], grid.over(a, b)
        if not lod.at_hand(self.file, self.timeline, c, part):
            return False
        self.one_paint.hold()                   # (in a pass that follows a move: one picture of them all)
        with perf.quiet_span("curve.from_memory"):
            x, y, level, column_s = lod.detail_for_range(self.file, self.timeline, c, part)
            self._show_result(Detail(c, a, b, x, y, level, 1.0 / grid.column_s, column_s, False), fit=False)
        return True

    def _coarse_pass(self, settled: bool = False) -> list[int]:
        """Draw the block-index envelope for every shown channel whose decoded curve does not cover the view and cannot be
        made from memory, and return those channels (their decoded curve is still to come); while the view moves only
        those in sight.  A channel already showing the coarse picture of this very view is left alone, so the picture
        is set once and the plot repaints once, not again when the debounced pass finds the same view."""
        if not self._visible:
            return []
        x0, x1 = self.view_range()
        grid = self._grid()
        key = (x0, x1, grid.column_s)
        pending = []
        drawn = 0
        started = time.perf_counter()
        with perf.span("render.coarse", buckets=grid.over(x0, x1).count) as sp:
            for c in self._visible:
                p = self.plots[c]
                if p.detail_covers(x0, x1, grid.column_s) or not (settled or p.vb.in_sight()) \
                        or lod.at_hand(self.file, self.timeline, c, grid.over(x0, x1)):
                    continue
                pending.append(c)
                if p.coarse_key == key:
                    continue
                drawn += self._draw_quick(p, x0, x1, grid)
                p.coarse_key = key
            sp.set(channels=len(pending), span_s=float(x1 - x0))
        if drawn:                               # a pass that drew nothing says nothing about the cost
            took = (time.perf_counter() - started) * 1000.0
            self._coarse_ms = took if not self._coarse_ms else 0.5 * (self._coarse_ms + took)   # one slow pass is no verdict
            self._coarse_end = time.perf_counter()
        return pending

    def _draw_quick(self, p: ChannelPlot, x0: float, x1: float, grid: PixelGrid) -> int:
        """The quick picture of what ``p``'s decoded curve does not show of the view, with nothing decoded for it.  A
        decoded curve that reaches into the view stays (a pan past its end, a zoom): only the strip beside it is drawn,
        on the plot's second curve.  Without such a curve the whole view is drawn from the block index, as the first
        picture always was.  Returns 1 when something was computed (0: the decoded curve spans the view as it is)."""
        f, tl = self.file, self.timeline
        cover = p.detail_usable(x0, x1, grid.column_s)
        if cover is None:
            x, y, level = lod.curve_for_range(f, tl, p.index, x0, x1, grid.over(x0, x1).count, coarse=True)
            p.set_curve(x, y, level, None)
            return 1
        xs, ys = [], []
        for e0, e1 in ((x0, min(cover[0], x1)), (max(cover[1], x0), x1)):
            if e1 - e0 <= 0.5 * grid.column_s:  # under half a pixel
                continue
            x, y, _ = lod.curve_for_range(f, tl, p.index, e0, e1, grid.over(e0, e1).count, coarse=True, decode=False)
            xs += [x, np.full(1, np.nan)]
            ys += [y, np.full(1, np.nan)]
        if not xs:
            p.set_edges(np.zeros(0), np.zeros(0))
            return 0
        p.set_edges(np.concatenate(xs), np.concatenate(ys))
        return 1

    def _render_now(self, settled: bool = True) -> None:
        """One render pass: the quick pictures, then the job that decodes.  ``settled`` False is a pass made while the
        view is still moving (``RENDER_MAX_WAIT_MS``): it leaves the y-axes alone and a running job that still serves
        the view to finish, and while panning it asks for the next curve before the view reaches the end of the one
        on screen."""
        if self.file is None or self.timeline is None or not self._visible:
            return
        x0, x1 = self.view_range()
        grid = self._grid()
        f, tl = self.file, self.timeline
        span = x1 - x0
        if self.warmer is not None:
            self.warmer.set_view(0.5 * (x0 + x1), list(self._visible))     # the sweep goes on where the user is looking
        if settled:
            pending = self._complete()
            if self._auto_zoom:                 # the move is over (the render is debounced): fit what is drawn now
                for c in self._visible:
                    self.plots[c].auto_y()
        else:
            self._curves_from_memory()
            pending = self._coarse_pass()
        lead_l = lead_r = RENDER_MARGIN
        if not settled and self._pan_dir:
            # panning: the curve is wanted before the view runs off the one on screen, and further on that side
            ahead, lead = self._look_ahead()
            a0, a1 = (x0, min(tl.duration_s, x1 + span * ahead)) if self._pan_dir > 0 else (max(0.0, x0 - span * ahead), x1)
            pending = [c for c in self._visible if self.plots[c].vb.in_sight()
                       and not (self.plots[c].detail_covers(a0, a1, grid.column_s) or lod.at_hand(f, tl, c, grid.over(a0, a1)))]
            if self._pan_dir > 0:
                lead_r = lead
            else:
                lead_l = lead
            if pending and self._too_fast():
                # a flick over blocks that are slow to decode: the view would have left the curve before it came, and
                # the decoding would only take time from the drawing.  The pass after the last move asks for it
                perf.count("render.skipped_fast")
                return
        if not pending:
            return
        a, b = max(0.0, x0 - span * lead_l), min(tl.duration_s, x1 + span * lead_r)
        live = self._render_live
        if not settled and live is not None and live[1] <= x0 and live[2] >= x1:
            return                              # the job in flight still serves this view: let it finish
        self._render_job = self.runner.submit("render", partial(_render_job, f, tl, list(pending), a, b, grid.over(a, b)))
        self._render_live = (self._render_job, a, b)

    def _on_progress(self, job_id: int, kind: str, payload) -> None:
        if kind != "render" or job_id != self._render_job:
            perf.count("render.result_stale")
            return
        self.activity.touch()                   # a picture is being drawn: the background waits for it to be done
        if self._timer.isActive():
            # the view is moving: a curve set now would repaint its plot between two moves.  It is kept and goes on
            # screen in the turn of the next move, or with the pass that follows the last one (at most the debounce later)
            self._held[payload.channel] = payload
            return
        self._show_result(payload, fit=True)

    def _show_held(self, fit: bool) -> None:
        if self._held:
            held, self._held = self._held, {}
            for payload in held.values():
                self._show_result(payload, fit)

    def _show_result(self, payload: Detail, fit: bool) -> None:
        """Put a decoded curve on screen, unless the view has left it behind or a better one is there.  ``fit`` lets the
        auto-zoom fit the y-axis to it (not while the view is moving: the pass after the last move fits them all)."""
        c, a, b = payload.channel, payload.a, payload.b
        x0, x1 = self.view_range()
        if not 0 <= c < len(self.plots):
            return
        p = self.plots[c]
        column_s, cur = self.column_s(), p._detail_cover
        covers = a <= x0 + 1e-9 and b >= x1 - 1e-9
        if p.detail_covers(x0, x1, column_s) and not (abs(payload.density * column_s - 1.0) < 1e-6 and covers
                                                      and (a < cur[0] - 1e-9 or b > cur[1] + 1e-9)):
            perf.count("render.result_stale")       # made from memory meanwhile: for the present zoom, and no shorter than this one
            return
        if not covers:
            # the view moved on since the job began.  Its curve is still the better picture when it shows more of the
            # view than the decoded curve on screen does (the strip it misses is then drawn the quick way); otherwise
            # it is dropped
            shown = min(cur[1], x1) - max(cur[0], x0) if cur is not None else 0.0
            if min(b, x1) - max(a, x0) <= max(shown, 0.0) + 1e-9:
                perf.count("render.result_stale")
                return
        with perf.quiet_span("stack.on_progress"):    # a decoded curve from the worker, on the GUI thread
            p.set_curve(payload.x, payload.y, payload.level, (a, b), payload.density, payload.column_s)
            if not covers and c in self._visible:
                grid = self._grid()
                self._draw_quick(p, x0, x1, grid)
                p.coarse_key = (x0, x1, grid.column_s)
            if (self._auto_zoom and fit and c in self._visible) or c in self._y_unset:
                self._y_unset.discard(c)
                p.auto_y()                          # the decoded curve replaces the coarse one: fit to that
        if p.from_block_index:                      # (the blocks may have been summarised while it was on its way)
            self._redo_from_summaries()
        if payload.used:                            # it needed decoded samples: the blocks next to them are worth having ready
            self._request_prefetch(c, a, b, x0, x1)

    def _on_done(self, job_id: int, kind: str, result, error) -> None:
        live = self._render_live
        if kind == "render" and live is not None and job_id == live[0]:
            self._render_live = None
            if result is not None:                  # what a pass costs here and now (how far ahead a pan looks, whether a flick gets one)
                self._job_s = float(result[1])
                self._job_cost = self._job_s / max(live[2] - live[1], 1e-9)
        if error and kind == "render":
            print(error)

    # -- shared left-axis width ---------------------------------------------------------
    def _schedule_axis_width(self, *args) -> None:
        if self.plots:
            self._axis_timer.start()

    def _update_axis_width(self) -> None:
        with perf.quiet_span("stack.axis_width"):
            self._update_axis_width_now()
            self._keep_equal()

    def _update_axis_width_now(self) -> None:
        """Every channel gets the width the widest tick labels among them need (no loose gap
        between the unit and the trace), so the plots keep lining up."""
        if not self._visible:
            return
        need = max(self.plots[c].needed_axis_width() for c in self._visible)
        if need <= 0:
            return
        w = max(AXIS_MIN_WIDTH, -(-need // AXIS_STEP) * AXIS_STEP)
        if w < self._axis_width and self._axis_width - w < AXIS_HYSTERESIS and not self._axis_fresh:
            return
        self._axis_fresh = False
        if w != self._axis_width:
            self.set_axis_width(w)

    @property
    def axis_width(self) -> int:
        return self._axis_width

    def set_axis_width(self, w: int) -> None:
        self._axis_width = int(w)
        for p in self.plots:
            p.set_axis_width(self._axis_width)
        self.strip.set_axis_width(self._axis_width)

    def resizeEvent(self, ev) -> None:
        super().resizeEvent(ev)
        self._schedule_axis_width()

    def set_definition(self, channel: int, text: Optional[str]) -> None:
        if 0 <= channel < len(self.plots):
            self.plots[channel].set_definition(text)

    def refresh(self) -> None:
        """Redraw everything (after the units or the file changed under the plots)."""
        for p in self.plots:
            p.invalidate()
        self._schedule_render()


def _render_job(f: AdichtFile, tl: Timeline, channels: list[int], a: float, b: float, grid: PixelGrid, stale, report):
    """The worker's pass: one decoded curve per channel, reported as it is done.  Returns the number of channels and
    the seconds the pass took (None when a newer job made it stale)."""
    started = time.perf_counter()
    for c in channels:
        if stale():
            return None
        with perf.span("render.detail", channel=c, buckets=grid.count, span_s=float(b - a)) as sp:
            # the counters are the file's, so the delta also holds anything the GUI thread decoded meanwhile
            h0, m0 = f.cache_stats()
            r0 = f.thread_block_requests()
            x, y, level, column_s = lod.detail_for_range(f, tl, c, grid, stale=stale)
            h1, m1 = f.cache_stats()
            used = f.thread_block_requests() > r0   # this pass asked for decoded blocks (not the block index or the summaries)
            if perf.enabled():
                sp.set(decoded_blocks=m1 - m0, cache_hits=h1 - h0, level=level, points=len(x))
        if stale():
            return None
        report(Detail(c, a, b, x, y, level, 1.0 / grid.column_s, column_s, used))
    return len(channels), time.perf_counter() - started
