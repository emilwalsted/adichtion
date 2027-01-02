"""The app's one thread for OpenBLAS (``ui/blas.py``)."""
import subprocess
import sys

import numpy

from adichtion.ui import blas


def test_it_looks_where_numpys_wheels_have_kept_the_library(monkeypatch, tmp_path):
    """In the package on macOS and, in older wheels, on Windows; beside it elsewhere."""
    (tmp_path / "numpy").mkdir()
    monkeypatch.setattr(numpy, "__file__", str(tmp_path / "numpy" / "__init__.py"))
    assert blas._libraries() == []
    for place in ("numpy/.dylibs", "numpy.libs", "numpy/.libs"):
        (tmp_path / place).mkdir()
        (tmp_path / place / "libscipy_openblas64_-1a2b.so").touch()
        (tmp_path / place / "libgfortran-3c4d.so").touch()
    assert blas._libraries() == sorted(str(tmp_path / p / "libscipy_openblas64_-1a2b.so") for p in ("numpy/.dylibs", "numpy.libs", "numpy/.libs"))


def test_it_finds_the_library_numpy_brought_and_is_silent_without_one(monkeypatch):
    found = blas._libraries()
    assert blas.use_one_thread() is bool(found)                 # numpy on Accelerate or a system BLAS carries none
    monkeypatch.setattr(blas, "_libraries", lambda: ["/nowhere/libopenblas.so"])
    assert blas.use_one_thread() is False                       # never raises


def test_importing_the_library_leaves_the_threads_alone():
    """Only the app sets them: a program that uses adichtion as a library decides for itself."""
    code = "import adichtion, adichtion.ui.lod, sys; sys.exit('adichtion.ui.blas' in sys.modules)"
    assert subprocess.run([sys.executable, "-c", code], env={**__import__("os").environ}).returncode == 0
