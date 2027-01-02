"""The app's one thread for OpenBLAS (``ui/blas.py``)."""
import subprocess
import sys

from adichtion.ui import blas


def test_it_finds_the_library_numpy_brought_and_is_silent_without_one(monkeypatch):
    found = blas._libraries()
    assert blas.use_one_thread() is bool(found)                 # numpy on Accelerate or a system BLAS carries none
    monkeypatch.setattr(blas, "_libraries", lambda: ["/nowhere/libopenblas.so"])
    assert blas.use_one_thread() is False                       # never raises


def test_importing_the_library_leaves_the_threads_alone():
    """Only the app sets them: a program that uses adichtion as a library decides for itself."""
    code = "import adichtion, adichtion.ui.lod, sys; sys.exit('adichtion.ui.blas' in sys.modules)"
    assert subprocess.run([sys.executable, "-c", code], env={**__import__("os").environ}).returncode == 0
