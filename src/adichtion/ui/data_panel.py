"""The data panel: the values under the cursor, or the statistics of the selected interval."""
from __future__ import annotations

import math

from typing import Optional

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget

from ..file import AdichtFile
from . import lod
from .quiet_label import QuietLabel
from .timeline import Timeline


def _num(v: Optional[float]) -> str:
    if v is None:
        return "–"
    return f"{v:.5g}"


WIDEST_NUMBER = "-8.8888e-08"


class DataPanel(QWidget):
    """A table with a row per channel.  The cursor and an interval being dragged change only the numbers in it: headers,
    names and units are made when what the table shows becomes something else, and a column only gets wider, when a number
    needs it (a header that follows its contents measures every cell with every number)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.file: Optional[AdichtFile] = None
        self.timeline: Optional[Timeline] = None
        self._units: list[str] = []
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        self.where = QuietLabel("Click a channel to place the cursor; drag, or Shift+click, to select an interval.")
        self.where.setWordWrap(True)
        self.where.setProperty("status", "muted")
        lay.addWidget(self.where)
        self.table = QTableWidget(0, 2)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.NoSelection)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.viewport().installEventFilter(self)
        lay.addWidget(self.table, 1)
        self._mode = "none"
        self._laid_out = ""                     # the mode the rows were made for
        self._needs: list[int] = []             # how wide each column has to be for what it has shown since then
        self._around = 0                        # what a cell has on the sides of its text
        self._set_headers(["Channel", "Value"])

    def _set_headers(self, headers: list[str]) -> None:
        self.table.setColumnCount(len(headers))
        self.table.setHorizontalHeaderLabels(headers)
        hh = self.table.horizontalHeader()
        for i in range(len(headers)):
            hh.setSectionResizeMode(i, QHeaderView.ResizeToContents)
        hh.setMinimumSectionSize(56)
        hh.setStretchLastSection(True)

    def set_file(self, f: Optional[AdichtFile], timeline: Optional[Timeline]) -> None:
        self.file, self.timeline = f, timeline
        self.table.setRowCount(0)
        self._mode = self._laid_out = "none"
        self._units = []
        # one row per channel with stored samples (a Mac document's calculated channels have none)
        self._rows = [c for c in range(f.n_channels) if f.has_data(c)] if f is not None else []
        self._row_of = {c: i for i, c in enumerate(self._rows)}
        if f is not None and f.records:
            rec0 = f.records[0]
            self._units = [rec0.value_label(c) for c in range(f.n_channels)]
        self.where.setText("Click a channel to place the cursor; drag, or Shift+click, to select an interval."
                           if f is not None else "")

    def _channel_name(self, c: int) -> str:
        return f"Ch {c + 1} · {self.file.channel_titles[c]}" if self.file else f"Ch {c + 1}"

    def show_point(self, t: Optional[float]) -> None:
        """The values of every channel at file time ``t``."""
        if self.file is None or self.timeline is None:
            return
        if t is None:
            self.table.setRowCount(0)
            self._mode = self._laid_out = "none"
            self.where.setText("Click a channel to place the cursor; drag, or Shift+click, to select an interval.")
            return
        self.where.setText(f"Cursor: {self.timeline.describe(t)}   (file time {t:.3f} s)")
        self._mode = "point"
        self._lay_out(["Channel", "Value", "Units"])
        for row, c in enumerate(self._rows):
            self._show(row, [_num(lod.value_at(self.file, self.timeline, c, t))])

    def show_interval(self, t0: float, t1: float) -> None:
        """Header for an interval; the statistics arrive per channel via :meth:`set_stats`."""
        if self.file is None or self.timeline is None:
            return
        self._mode = "interval"
        # the end is exclusive: an interval that ends exactly where block 2 starts is still only block 1
        a, b = self.timeline.locate(t0), self.timeline.locate(math.nextafter(t1, -math.inf) if t1 > t0 else t1)
        blocks = f"Block {a.block.number}" if a.block is b.block else f"Blocks {a.block.number}–{b.block.number}"
        self.where.setText(f"Selection: {t0:.3f} s → {t1:.3f} s  ({t1 - t0:.3f} s, {blocks})")
        self._lay_out(["Channel", "Min", "Max", "Mean", "Units"])
        for row in range(len(self._rows)):
            self._show(row, ["…", "…", "…"])

    def set_stats(self, channel: int, stats: dict) -> None:
        row = self._row_of.get(channel)
        if self._mode != "interval" or row is None or row >= self.table.rowCount():
            return
        mean = _num(stats.get("mean")) if stats.get("decoded", True) else "(too long)"
        self._show(row, [_num(stats.get("min")), _num(stats.get("max")), mean])

    def _lay_out(self, headers: list[str]) -> None:
        """The rows of the present mode with everything but their numbers, unless they are there already."""
        if self._laid_out == self._mode and self.table.rowCount() == len(self._rows):
            return
        self._laid_out = self._mode
        self._set_headers(headers)
        self.table.setRowCount(len(self._rows))
        for row, c in enumerate(self._rows):
            self._set(row, [self._channel_name(c)] + [""] * (len(headers) - 2) + [self._units[c]])
        hh, names = self.table.horizontalHeader(), [self._wide(self._channel_name(c)) for c in self._rows]
        self._around = max(0, self.table.sizeHintForColumn(0) - max(names, default=0))
        self._needs = [max(hh.minimumSectionSize(), hh.sectionSizeHint(i), self.table.sizeHintForColumn(i)) for i in range(len(headers))]
        for i in range(len(headers) - 1):
            hh.setSectionResizeMode(i, QHeaderView.Fixed)
        self._fit_columns()

    def _wide(self, text: str) -> int:
        return self.table.fontMetrics().horizontalAdvance(text)

    def _fit_columns(self) -> None:
        """The columns as wide as they have to be, and those of the numbers wider, for the numbers to come, where there is
        room for it beside the others."""
        numbers = range(1, len(self._needs) - 1)
        if not numbers or self._mode != self._laid_out:
            return
        spare = max(0, self.table.viewport().width() - sum(self._needs)) // len(numbers)
        widest = self._wide(WIDEST_NUMBER) + self._around
        for i, needs in enumerate(self._needs[:-1]):
            self.table.setColumnWidth(i, max(needs, min(widest, needs + spare)) if i in numbers else needs)

    def eventFilter(self, obj, ev) -> bool:
        if ev.type() == QEvent.Resize:
            self._fit_columns()
        return super().eventFilter(obj, ev)

    def _show(self, row: int, numbers: list[str]) -> None:
        before = list(self._needs)
        for col, s in enumerate(numbers, start=1):
            it = self.table.item(row, col)
            if it.text() != s:
                it.setText(s)
                self._needs[col] = max(self._needs[col], self._wide(s) + self._around)
        if self._needs != before:
            self._fit_columns()

    def _set(self, row: int, values: list[str]) -> None:
        for col, val in enumerate(values):
            it = QTableWidgetItem(val)
            it.setTextAlignment((Qt.AlignRight if 0 < col < len(values) - 1 else Qt.AlignLeft) | Qt.AlignVCenter)
            self.table.setItem(row, col, it)
