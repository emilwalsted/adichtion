"""A value axis whose major ticks thin out when the plot row gets short (from RespMech's
``MinPitchAxis``): pyqtgraph draws its top tick level unconditionally, so a 50 px row
prints its labels through one another.  ``tickSpacing`` walks the chosen spacing up the
1/2/5 ladder until the labels have room."""
from __future__ import annotations

import math
from typing import Optional

import numpy as np
import pyqtgraph as pg
from PySide6.QtGui import QColor, QFontMetrics, QPen

from .. import perf
from .stroke_curve import draw_lines


def next_nice(v: float) -> float:
    """The next value up pyqtgraph's 1 / 2 / 5 ladder (0.2 -> 0.5 -> 1 -> 2 -> 5 -> 10)."""
    if v <= 0:
        return v
    dec = 10.0 ** math.floor(math.log10(v))
    if dec <= 0:
        return v
    m = v / dec
    if m < 1.999:
        return 2.0 * dec
    if m < 4.999:
        return 5.0 * dec
    return 10.0 * dec


class TimedAxisMixin:
    """``ADICHTION_PERF``: the tick computation and the layout of the labels, apart from the painting, all of it part of the
    repaint ``frame.paint``.  ``axis.ticks`` is part of ``axis.draw_specs``, except once per move: for the grid lines
    the plots share (:class:`TimedAxis`)."""

    def tickValues(self, minVal, maxVal, size):
        with perf.quiet_span("axis.ticks"):
            return super().tickValues(minVal, maxVal, size)

    def generateDrawSpecs(self, p):
        with perf.quiet_span("axis.draw_specs"):
            return super().generateDrawSpecs(p)

    def updateAutoSIPrefix(self):
        """pyqtgraph sets the label of an axis again, as rich text, with every change of its range (twice per plot and
        move).  That is only worth doing when the scale or the prefix it finds is another one."""
        before = (self.autoSIPrefixScale, self.labelUnitPrefix)
        now = self._si_prefix()
        if now is not None and now == before and now == getattr(self, "_prefix_shown", None):
            self.picture = None
            self.update()
            return
        super().updateAutoSIPrefix()
        self._prefix_shown = (self.autoSIPrefixScale, self.labelUnitPrefix)

    def _si_prefix(self) -> Optional[tuple[float, str]]:
        """The scale and prefix ``AxisItem.updateAutoSIPrefix`` would set, or None when that cannot be said: on a logarithmic
        axis (there is none here), or with a pyqtgraph older than 0.14, which has other rules."""
        if self.logMode or not hasattr(self, "getSIPrefixEnableRanges"):
            return None
        if not self.label.isVisible():
            return 1.0, ""
        top = max(abs(self.range[0]), abs(self.range[1])) * self.scale
        if any(lo <= top <= hi for lo, hi in self.getSIPrefixEnableRanges()):
            return pg.functions.siScale(top, power=self.unitPower)
        return 1.0, ""

    def setLabel(self, *args, **kwargs):
        self._prefix_shown = None               # another text or unit: shown by the next update
        super().setLabel(*args, **kwargs)

    def drawPicture(self, p, axisSpec, tickSpecs, textSpecs):
        """The grid lines with a clip of their own.  Without one Qt draws a thin translucent line through its general
        path, pixel by pixel; with a clip that lies inside the widget it takes the direct one, which is about ten times
        as fast for exactly the same pixels.  (pyqtgraph sets a clip itself, but after the lines, for the text.)"""
        p.setClipRect(self.boundingRect().toAlignedRect().adjusted(-2, -2, 2, 2))     # the axis line lies on the edge
        super().drawPicture(p, axisSpec, tickSpecs, textSpecs)


class TimedAxis(TimedAxisMixin, pg.AxisItem):
    """The time axis under a plot.  Only the lowest one shows numbers; the others are there for their vertical grid lines,
    which are the same in every plot.  Those are worked out once per move, by the first plot that is painted, and drawn
    straight on the painter by all of them, where pyqtgraph would do it all over again for each."""

    _shared: dict = {}                          # the lines of the latest moves: what they follow from -> [(pen, x positions)]

    def paint(self, p, opt, widget):
        if self.orientation != "bottom" or self.grid is False or self.style["showValues"] or self.logMode or self._tickLevels is not None:
            super().paint(p, opt, widget)
            return
        own = self.mapRectFromParent(self.geometry())
        plot = self.linkedView().mapRectToItem(self, self.linkedView().boundingRect())
        p.save()
        p.setRenderHint(p.RenderHint.Antialiasing, False)
        p.setClipRect(own.united(plot).adjusted(-2, -2, 2, 2))      # (see drawPicture)
        p.setPen(self.pen())
        p.drawLine(own.topLeft() + pg.Point(-1.0, 1.0), own.topRight() + pg.Point(1.0, 1.0))
        for pen, x in self._grid_lines(own.width()):
            if len(x):
                lines = np.empty((len(x), 4))
                lines[:, 0] = lines[:, 2] = x
                lines[:, 1], lines[:, 3] = plot.top(), own.top()
                p.setPen(pen)
                draw_lines(p, lines)
        p.restore()

    def _grid_lines(self, width: float) -> list:
        """``[(pen, x positions)]`` per tick level, just as ``AxisItem.generateDrawSpecs`` places and colours them."""
        r0, r1 = self.range
        pen = self.tickPen()
        unit = abs(r1 - r0) * 1e-9 or 1.0       # the ranges of linked plots differ in their last bit
        key = (round(r0 / unit), f"{r1 - r0:.9g}", width, self.grid, pen.color().rgba())
        lines = self._shared.get(key)
        if lines is None:
            scale = width / (r1 - r0) if r1 != r0 else 1.0
            length = width + 2.0                # pyqtgraph measures from one pixel beyond each end
            end = r1 * scale - r0 * scale       # the width but for the rounding, in which a line at the very end must not get lost
            lines = []
            for i, (_spacing, values) in enumerate(self.tickValues(r0, r1, length)):
                x = np.asarray(values, dtype=float) * scale - r0 * scale        # (in its order: the same rounding)
                level = QPen(pen)
                color = QColor(pen.color())
                color.setAlpha(int(255 / (i + 1) * self.grid / 255.0 * min(max(0.05 * length / (len(values) + 1), 0.0), 1.0)))
                level.setColor(color)
                lines.append((level, x[(x >= 0.0) & (x <= end)]))
            if len(self._shared) > 8:
                self._shared.clear()
            self._shared[key] = lines
        return lines


class MinPitchAxis(TimedAxisMixin, pg.AxisItem):
    AIR = 3     # pixels between two labels on top of the text height
    TEXT_GAP = 6   # pixels of air between the tick labels and the axis edge / the rotated unit

    def tickSpacing(self, minVal, maxVal, size):
        levels = super().tickSpacing(minVal, maxVal, size)
        span = abs(maxVal - minVal)
        if not levels or self.orientation not in ("left", "right") or span <= 0 or size <= 0:
            return levels
        pitch = self._min_pitch()
        if pitch <= 0:
            return levels
        need = pitch * span / size
        major = levels[0][0]
        for _ in range(64):
            if major >= need or major >= span:
                break
            nxt = next_nice(major)
            if not nxt > major:
                break
            major = nxt
        if major == levels[0][0]:
            return levels
        return [(major, levels[0][1])] + [lv for lv in levels[1:] if lv[0] < major]

    def _min_pitch(self) -> float:
        font = self.style.get("tickFont") or self.font()
        try:
            return QFontMetrics(font).height() * 0.8 + self.AIR
        except Exception:                        # pragma: no cover
            return 0.0

    def resizeEvent(self, ev=None):
        super().resizeEvent(ev)
        # a wider shared axis leaves the tick labels right against the plot; bring the rotated unit
        # up to them instead of leaving it at the far left edge
        if self.orientation == "left" and self.label.isVisible() and self.labelText:
            spare = self.width() - self.needed_width()
            if spare > 0:
                self.label.setPos(self.label.pos().x() + spare, self.label.pos().y())

    def needed_width(self) -> int:
        """Pixels this (left) axis needs to show its tick labels and, when visible, its
        rotated label, without the loose gap a fixed width leaves; 0 when nothing is known yet."""
        vb = self.linkedView()
        size = self.height()
        if vb is None or size <= 0:
            return 0
        lo, hi = vb.viewRange()[1]
        if not (hi > lo):
            return 0
        strings: list[str] = []
        try:
            for spacing, values in self.tickValues(lo, hi, size)[:2]:
                strings += list(self.tickStrings(values, 1.0, spacing))
        except Exception:                        # pragma: no cover - a pyqtgraph internals change
            return 0
        tick_font = self.style.get("tickFont") or self.font()
        text = max((QFontMetrics(tick_font).horizontalAdvance(s) for s in strings), default=0)
        label = 0
        if self.label.isVisible() and self.labelText:
            label = QFontMetrics(self.label.font()).height() + 4
        tick = abs(self.style.get("tickLength", 5))
        return int(text + label + tick + self.TEXT_GAP)
