"""Fixtures for the viewer tests: a headless QApplication and helpers to pump its event loop."""
import os
import sys
import time
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(__file__))          # `from helpers import ...` in the tests here

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("PYQTGRAPH_QT_LIB", "PySide6")
os.environ.setdefault("ADICHTION_THEME", "light")
# never the user's real settings, on any OS.  Processes that run parts of these tests side by side need a name each
# (on macOS the settings are one file per name, whatever HOME says): ADICHTION_TEST_SETTINGS=adichtion-tests-2 pytest ...
os.environ["ADICHTION_SETTINGS_APP"] = os.environ.get("ADICHTION_TEST_SETTINGS", "adichtion-tests")

pytest.importorskip("PySide6")
pytest.importorskip("pyqtgraph")


@pytest.fixture(scope="session", autouse=True)
def _isolated_settings(tmp_path_factory):
    """The tests never read or write the user's real QSettings (recent files, export choices, ...)."""
    home = tmp_path_factory.mktemp("config")
    os.environ["XDG_CONFIG_HOME"] = str(home)
    os.environ["HOME"] = str(home)
    from PySide6.QtCore import QSettings
    for fmt in (QSettings.NativeFormat, QSettings.IniFormat):
        QSettings.setPath(fmt, QSettings.UserScope, str(home))
    yield


@pytest.fixture(autouse=True)
def _clean_settings():
    """Every test starts with empty settings (recent files, export choices, view toggles)."""
    from PySide6.QtCore import QSettings
    QSettings("adichtion", os.environ["ADICHTION_SETTINGS_APP"]).clear()
    yield


@pytest.fixture(scope="session")
def qapp(request):
    from PySide6.QtGui import QFont, QFontDatabase
    from PySide6.QtWidgets import QApplication
    from adichtion.ui import theme
    app = QApplication.instance() or QApplication([])
    theme.apply_theme(app)
    if request.config.getoption("--elsewhere"):
        font = app.font()
        font.setLetterSpacing(QFont.AbsoluteSpacing, -2.0)      # (they are 8 wide on average)
        app.setFont(font)
    if request.config.getoption("--squares"):
        # without a screen Qt finds no font there and draws every letter as a square; squares.ttf has nothing else (one glyph
        # of 1000 units for U+0020 to U+2FFF, and a line gap of 143: the heights and widths of Qt's own squares)
        squares = QFontDatabase.addApplicationFont(os.path.join(os.path.dirname(__file__), "squares.ttf"))
        font = app.font()
        font.setFamily(QFontDatabase.applicationFontFamilies(squares)[0])
        app.setFont(font)
    yield app


@pytest.fixture(autouse=True)
def _wheel_of_another_system(request, monkeypatch):
    """With ``--elsewhere``: a swipe is read as on a system that is not this one."""
    if request.config.getoption("--elsewhere"):
        from adichtion.ui import channel_stack
        monkeypatch.setattr(channel_stack, "sys", SimpleNamespace(platform="linux" if sys.platform == "darwin" else "darwin"))


@pytest.fixture
def window(qapp):
    """A main window that is closed (threads joined) after the test."""
    from adichtion.ui.main_window import MainWindow
    w = MainWindow()
    w.resize(1400, 900)
    w.show()
    qapp.processEvents()
    yield w
    w.close()
    w.deleteLater()
    qapp.processEvents()
