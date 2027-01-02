"""The cursor and a dragged interval change the numbers under the plots and nothing else: no new rows, no new layout of the window."""
import pytest
from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QLabel, QWidget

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


def test_every_number_fits_its_column(qapp, window, synthetic):
    window.open_file_sync(synthetic["path"])
    panel = window.data
    window.stack.set_cursor(12.0)
    pump(qapp, 0.1)
    fm = panel.table.fontMetrics()
    for c in (0, 1):
        widest = max(fm.horizontalAdvance(r[c]) for r in _cells(panel))
        assert panel.table.columnWidth(c) >= widest + 6
    assert panel.table.columnWidth(1) >= fm.horizontalAdvance("-8.8888e-08") + 6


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
    wrapped.setText("a text of so many words that it takes three lines or more in a label as narrow as this one is here")
    one.setText("Selection 1234.567 → 2345.678 s (1111.111 s)")
    pump(qapp, 0.05)
    assert watch.n >= 1 and wrapped.height() >= 2.5 * h
    assert one.sizeHint().width() >= one.fontMetrics().horizontalAdvance(one.text())
    tall = wrapped.height()
    w.resize(600, 200)                                          # wider: fewer lines
    pump(qapp, 0.1)
    assert wrapped.height() < tall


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
