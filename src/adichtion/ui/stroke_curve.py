"""The plot item that draws a channel's curve: strokes on whole columns of device pixels, or points joined by a line."""
from __future__ import annotations

from typing import Optional

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import QLineF
from PySide6.QtWidgets import QGraphicsItem
from shiboken6 import wrapInstance


def draw_lines(p, lines: np.ndarray) -> None:
    """Draw a line per row of ``lines`` (n rows of x0, y0, x1, y1, float64, one after the other in memory), handed to Qt as the
    array of ``QLineF`` they are: a list of them would take longer to make than to draw."""
    if len(lines):
        p.drawLines(wrapInstance(lines.ctypes.data, QLineF), len(lines))


_FAR = 30000.0                  # rows further off than this are cut: nothing is seen of them, and the rasteriser's numbers stay small


class StrokeCurve(pg.PlotCurveItem):
    """A ``PlotCurveItem`` that can also draw the strokes of ``columns.py``: a vertical line in each column of device
    pixels, from the row its highest point lies in to the row of its lowest, never thinner than a pixel and never
    antialiased.  The columns are made for one zoom.  While another one is on its way the same points are
    joined by a line, as any envelope is, until the curve made for it arrives."""

    _column = 0.0
    _joined = None
    _strokes: Optional[np.ndarray] = None           # a row per stroke, for draw_lines
    _rows: Optional[tuple[float, float]] = None     # the y scale and offset they were made for

    def __init__(self, *args, **kw):
        super().__init__(*args, **kw)
        self.setFlag(QGraphicsItem.ItemUsesExtendedStyleOption)     # paint is told which part is to be drawn

    def set_curve(self, x: np.ndarray, y: np.ndarray, column_s: float = 0.0) -> None:
        """``column_s``: the width of the columns ``x`` and ``y`` are strokes for (:func:`lod.detail_for_range`), 0 for
        points to join."""
        self._column = float(column_s) if len(x) else 0.0
        self._strokes = self._joined = self._rows = None
        self.setData(x, y, connect="finite", skipFiniteCheck=False)

    def paint(self, p, opt, widget):
        if not self._column:
            super().paint(p, opt, widget)
            return
        t = p.deviceTransform()
        p.setRenderHint(p.RenderHint.Antialiasing, False)
        p.setPen(self.opts["pen"])
        if abs(t.m11() * self._column - 1.0) >= 1e-6:       # not a column of pixels each: the zoom is changing
            if self._joined is None:
                self._joined = self._joined_path()
            p.drawPath(self._joined)
            return
        if self._rows != (t.m22(), t.dy()):                 # a new curve, another y-range or place: not with a scroll
            self._strokes, self._rows = self._make_strokes(t.m22(), t.dy()), (t.m22(), t.dy())
        # the columns begin where the view did when the zoom was set; drawn on whole pixels whatever fraction of one the
        # view is off that by (at most half a pixel aside), every stroke is one clean column
        at = t.m11() * self.xData[0] + t.dx()
        aside = (at - np.floor(at + 1e-3) - 0.5) / t.m11()
        part, strokes = opt.exposedRect, self._strokes
        first, last = strokes[:, 0].searchsorted((part.left() - 2.0 * self._column, part.right() + 2.0 * self._column))
        p.translate(-aside, 0.0)
        draw_lines(p, strokes[first:last])
        p.translate(aside, 0.0)

    def _make_strokes(self, scale: float, offset: float) -> np.ndarray:
        ok = np.isfinite(self.yData)
        ends = np.floor(np.clip(self.yData[ok] * scale + offset, -_FAR, _FAR))
        strokes = np.empty((len(ends) // 2, 4))
        strokes[:, 0] = strokes[:, 2] = self.xData[ok][0::2]
        strokes[:, 1] = (ends[0::2] + 0.75 - offset) / scale        # the low end lies further down, in the row with the larger number
        strokes[:, 3] = (ends[1::2] + 0.25 - offset) / scale
        return strokes

    def _joined_path(self):
        x, y = self.xData, self.yData
        # not across a NaN (between records), nor across columns that hold nothing
        connect = np.append(np.diff(x) < 1.5 * self._column, False)
        return pg.functions.arrayToQPath(x, y, connect=connect, finiteCheck=True)
