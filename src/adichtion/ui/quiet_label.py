"""A label for a text that changes with every move of the view or the cursor."""
from __future__ import annotations

from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QLabel


class QuietLabel(QLabel):
    """``QLabel`` asks for a new layout with every new text, and the whole window is laid out for it.  This one asks only
    when its text needs more lines than it has room for now (wrapped), or more width than any text before it
    (on one line, where it lies against the right edge with ``right``)."""

    STEP = 16

    def __init__(self, text: str = "", right: bool = False, parent=None):
        super().__init__(parent)
        self._text = ""
        self._side = Qt.AlignRight if right else Qt.AlignLeft
        self._needs = 0                         # the height (wrapped) or the width its layout knows of
        self.setText(text)

    def text(self) -> str:
        return self._text

    def setText(self, text: str) -> None:
        if text == self._text:
            return
        self._text = text
        self.setAccessibleName(text)            # (a screen reader asks QLabel, which has not been told)
        self._ask_for_room()
        self.update()

    def setWordWrap(self, on: bool) -> None:
        super().setWordWrap(on)
        self._needs = 0
        self._ask_for_room()

    def _flags(self) -> int:
        return int(self._side | Qt.AlignVCenter) | (int(Qt.TextWordWrap) if self.wordWrap() else 0)

    def _ask_for_room(self) -> None:
        metrics, m = self.fontMetrics(), self.contentsMargins()
        if self.wordWrap():
            room = QRect(0, 0, max(40, self.width() - m.left() - m.right()), 10_000)
            needs = metrics.boundingRect(room, self._flags(), self._text).height()
        else:
            wide = metrics.horizontalAdvance(self._text) + 2         # in steps, as one digit is wider than another
            needs = max(self._needs, self.STEP * ((wide + self.STEP - 1) // self.STEP) if self._text else 0)
        if needs != self._needs:
            self._needs = needs
            self.updateGeometry()

    def resizeEvent(self, ev) -> None:
        super().resizeEvent(ev)
        if self.wordWrap():
            self._ask_for_room()

    def sizeHint(self) -> QSize:
        m, line = self.contentsMargins(), self.fontMetrics().height()
        across, down = m.left() + m.right(), m.top() + m.bottom()
        return QSize(200 + across, max(line, self._needs) + down) if self.wordWrap() else QSize(self._needs + across, line + down)

    def minimumSizeHint(self) -> QSize:
        hint = self.sizeHint()
        return QSize(40, hint.height()) if self.wordWrap() else hint

    def hasHeightForWidth(self) -> bool:
        return False

    def paintEvent(self, ev) -> None:
        painter = QPainter(self)
        self.style().drawItemText(painter, self.contentsRect(), self._flags(), self.palette(), self.isEnabled(), self._text, self.foregroundRole())
        painter.end()
