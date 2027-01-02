"""A value axis whose major ticks thin out when the plot row gets short (from RespMech's
``MinPitchAxis``): pyqtgraph draws its top tick level unconditionally, so a 50 px row
prints its labels through one another.  ``tickSpacing`` walks the chosen spacing up the
1/2/5 ladder until the labels have room."""
from __future__ import annotations

import math

import pyqtgraph as pg
from PySide6.QtGui import QFontMetrics

from .. import perf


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
    """``ADICHTION_PERF``: the tick computation and the layout of the labels, apart from the painting
    (``axis.ticks`` is part of ``axis.draw_specs``, which is part of the repaint ``frame.paint``)."""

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
        if now == before and now == getattr(self, "_prefix_shown", None):
            self.picture = None
            self.update()
            return
        super().updateAutoSIPrefix()
        self._prefix_shown = (self.autoSIPrefixScale, self.labelUnitPrefix)

    def _si_prefix(self) -> tuple[float, str]:
        """The scale and prefix ``AxisItem.updateAutoSIPrefix`` would set (None, ... when that cannot be said)."""
        if not self.label.isVisible():
            return 1.0, ""
        if self.logMode:
            return 0.0, ""                      # (not used here; anything but the present value)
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
    """The plain axis (the bottom time axis) with the timing hooks."""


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
