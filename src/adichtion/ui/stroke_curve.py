"""The plot item that draws a channel's curve: strokes on whole columns of device pixels, or points joined by a line."""
from __future__ import annotations

from typing import Optional

import numpy as np
import pyqtgraph as pg

_FAR = 30000.0                  # rows further off than this are cut: nothing is seen of them, and the rasteriser's numbers stay small


class StrokeCurve(pg.PlotCurveItem):
    """A ``PlotCurveItem`` that can also draw the strokes of ``columns.py``: a vertical line in each column of device
    pixels, from the row its highest point lies in to the row of its lowest, never thinner than a pixel and never
    antialiased.  The columns are made for one zoom.  While another one is on its way the same points are
    joined by a line, as any envelope is, until the curve made for it arrives."""

    _column = 0.0
    _strokes = _joined = None
    _rows: Optional[tuple[float, float]] = None     # the y scale and offset the strokes on hand were made for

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
            self._strokes, self._rows = self._stroke_path(t.m22(), t.dy()), (t.m22(), t.dy())
        # the columns begin where the view did when the zoom was set; drawn on whole pixels whatever fraction of one the
        # view is off that by (at most half a pixel aside), every stroke is one clean column
        at = t.m11() * self.xData[0] + t.dx()
        aside = (at - np.floor(at + 1e-3) - 0.5) / t.m11()
        p.translate(-aside, 0.0)
        p.drawPath(self._strokes)
        p.translate(aside, 0.0)

    def _stroke_path(self, scale: float, offset: float):
        ok = np.isfinite(self.yData)
        x, ends = self.xData[ok], np.floor(np.clip(self.yData[ok] * scale + offset, -_FAR, _FAR))
        ends[0::2] += 0.75                                  # the low end lies further down, in the row with the larger number
        ends[1::2] += 0.25
        return pg.functions.arrayToQPath(x, (ends - offset) / scale, connect="pairs", finiteCheck=False)

    def _joined_path(self):
        x, y = self.xData, self.yData
        # not across a NaN (between records), nor across columns that hold nothing
        connect = np.append(np.diff(x) < 1.5 * self._column, False)
        return pg.functions.arrayToQPath(x, y, connect=connect, finiteCheck=True)
