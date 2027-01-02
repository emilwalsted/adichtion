"""The cursor and a dragged interval change the numbers under the plots and nothing else: no new rows, no new layout of the window."""
import pytest
from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QLabel, QWidget

from adichtion.ui import data_panel
from adichtion.ui.quiet_label import QuietLabel
from helpers import pump, wait_until


class _Layouts(QObject):
    def __init__(self, *widgets):
        super().__init__()
        self.n = 0
        for w in widgets:
            w.installEventFilter(self)

    def eventFilter(self, obj, ev):
        self.n += ev.type() == QEvent.LayoutRequest
        return False


def _cells(panel):
    t = panel.table
    return [[t.item(r, c).text() for c in range(t.columnCount())] for r in range(t.rowCount())]


def test_the_cursor_changes_the_numbers_in_the_rows_that_are_there(qapp, window, synthetic):
    window.open_file_sync(synthetic["path"])
    st, panel = window.stack, window.data
    st.set_range(10.0, 20.0)
    st.set_cursor(12.0)
    pump(qapp, 0.2)
    first, item = _cells(panel), panel.table.item(0, 1)
    assert [panel.table.horizontalHeaderItem(i).text() for i in range(3)] == ["Channel", "Value", "Units"]
    window.act_warmup.setChecked(False)                         # (the percentage in the status bar has layouts of its own)
    watch = _Layouts(panel, window.toolbar)

    def still():
        watch.n = 0
        pump(qapp, 0.25)
        return watch.n == 0

    assert wait_until(qapp, still, timeout=20)
    for k in range(1, 6):
        st.set_cursor(12.0 + 0.3 * k)
        pump(qapp, 0.02)
    assert watch.n == 0
    now = _cells(panel)
    assert now != first and [r[0::2] for r in now] == [r[0::2] for r in first] and panel.table.item(0, 1) is item
    assert "13.500" in panel.where.text()
    st.set_selection(12.0, 14.0)                                # something else to show: new headers and rows
    assert wait_until(qapp, lambda: all(r[1] != "…" for r in _cells(panel)), timeout=20)
    assert [panel.table.horizontalHeaderItem(i).text() for i in range(5)] == ["Channel", "Min", "Max", "Mean", "Units"]
    low = [r[1] for r in _cells(panel)]
    st.set_selection(12.0, 12.5)
    assert wait_until(qapp, lambda: all(r[1] != "…" for r in _cells(panel)), timeout=20)
    assert [r[1] for r in _cells(panel)] != low
    window.open_file_sync(synthetic["path"])                    # a file again: nothing of the old rows
    assert panel.table.rowCount() == 0 and panel.where.text().startswith("Click a channel")


def _widths(panel):
    return [panel.table.columnWidth(c) for c in range(panel.table.columnCount())]


def _fits(panel, columns=None):
    fm = panel.table.fontMetrics()
    return all(w >= max(fm.horizontalAdvance(r[c]) for r in _cells(panel)) + 6 for c, w in enumerate(_widths(panel)[:columns]))


def test_every_number_fits_its_column(qapp, window, synthetic, monkeypatch):
    """With room for the longest number there is, and no more than the numbers shown need where there is little room."""
    monkeypatch.setattr(data_panel, "WIDEST_NUMBER", 2 * data_panel.WIDEST_NUMBER)       # longer than those here in any font
    window.open_file_sync(synthetic["path"])
    panel, st, table = window.data, window.stack, window.data.table
    longest = table.fontMetrics().horizontalAdvance(data_panel.WIDEST_NUMBER)

    def interval():
        st.set_selection(12.0, 14.0)
        assert wait_until(qapp, lambda: all(r[1] != "…" for r in _cells(panel)), timeout=20)
        pump(qapp, 0.05)
        assert _fits(panel)
        return _widths(panel)

    table.setFixedWidth(6 * longest)
    st.set_cursor(12.0)
    pump(qapp, 0.1)
    assert _fits(panel) and table.columnWidth(1) >= longest
    roomy = interval()
    assert min(roomy[1:4]) >= longest
    units = table.sizeHintForColumn(4)
    table.setFixedWidth(sum(panel._needs) + 2 * table.frameWidth() + 9)         # beside a video, in a window that is not large
    pump(qapp, 0.1)
    small = _widths(panel)
    assert _fits(panel) and max(small[1:4]) < longest and small[0] == roomy[0]
    assert sum(small[:4]) + units <= table.viewport().width()                   # the units are in sight
    panel.set_stats(panel._rows[1], {"min": -1.2345e-100, "max": 1.0, "mean": 0.5})
    wide = _widths(panel)
    assert small[1] < wide[1] < longest and _fits(panel, 4)                     # a longer number gets the room it needs, if
                                                                                # need be from the units
    panel.set_stats(panel._rows[1], {"min": 1.0, "max": 1.0, "mean": 0.5})
    assert _widths(panel) == wide                                               # and a shorter one does not take it away
    st.set_cursor(12.0)
    assert interval() == small                                                  # anew: as wide as the numbers are now


@pytest.fixture
def host(qapp):
    from PySide6.QtWidgets import QVBoxLayout
    w = QWidget()
    w.resize(240, 200)
    lay = QVBoxLayout(w)
    yield w, lay
    w.close()


def test_a_quiet_label_asks_for_room_when_it_needs_more_and_only_then(qapp, host):
    w, lay = host
    one, wrapped = QuietLabel("12.5 s", right=True), QuietLabel()
    wrapped.setWordWrap(True)
    lay.addWidget(one)
    lay.addWidget(wrapped)
    lay.addStretch(1)
    w.show()
    pump(qapp, 0.1)
    watch = _Layouts(w)
    wrapped.setText("short")
    pump(qapp, 0.05)
    watch.n = 0
    one.setText("12.6 s")
    wrapped.setText("other")
    pump(qapp, 0.05)
    assert watch.n == 0 and (one.text(), wrapped.text()) == ("12.6 s", "other")
    h = wrapped.height()
    one.setText("Selection 1234.567 → 2345.678 s (1111.111 s)")
    pump(qapp, 0.05)
    assert watch.n >= 1 and one.width() >= one.fontMetrics().horizontalAdvance(one.text())
    watch.n = 0
    wrapped.setText("words " * (3 * wrapped.width() // wrapped.fontMetrics().horizontalAdvance("words ")))      # for three lines
    pump(qapp, 0.05)
    tall = wrapped.height()
    assert watch.n >= 1 and tall >= 2.5 * h
    w.resize(2 * w.width(), 200)                                # wider: fewer lines
    pump(qapp, 0.1)
    assert wrapped.height() < tall


def test_a_quiet_label_tells_a_screen_reader_its_text(qapp, host):
    from PySide6.QtGui import QAccessible
    w, lay = host
    a = QuietLabel("Cursor: Block 1")
    lay.addWidget(a)
    w.show()
    for text in ("Cursor: Block 2", ""):
        a.setText(text)
        said = QAccessible.queryAccessibleInterface(a)
        assert a.accessibleName() == text and (said is None or said.text(QAccessible.Name) == text)


def test_a_quiet_label_looks_like_any_other(qapp, host):
    """The same letters in the same colour as QLabel's own, in both themes' muted tone."""
    w, lay = host
    a, b = QLabel("Cursor: Block 1, 12.345 s"), QuietLabel("Cursor: Block 1, 12.345 s")
    for x in (a, b):
        x.setProperty("status", "muted")
        x.setContentsMargins(8, 0, 8, 0)
        lay.addWidget(x)
    w.show()
    pump(qapp, 0.1)
    b.resize(a.size())
    assert a.grab().toImage() == b.grab().toImage()
