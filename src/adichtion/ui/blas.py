"""One thread for OpenBLAS while the viewer runs.

numpy's own wheels bring OpenBLAS (on macOS too, except the wheels built on Apple's Accelerate), which spreads every
matrix product over all cores.  Recovering the definitions of the calculated channels (:mod:`adichtion.infer`), which
starts when a file is opened, is a long row of small products: with ten threads it took longer than with one, and used
forty seconds of processor time in four, which left the GUI thread without a core.  The answers are the same.

``OPENBLAS_NUM_THREADS`` is read when numpy is loaded, and importing :mod:`adichtion` loads it, so the app sets the
number in the library itself.  Only the app does: for a program that uses adichtion as a library its threads are its own
business.
"""
from __future__ import annotations

import ctypes
import glob
import os


def _libraries() -> list[str]:
    """The OpenBLAS numpy's wheel carries: beside the package (Linux, Windows) or inside it (macOS, older wheels for Windows)."""
    import numpy
    here = os.path.dirname(os.path.abspath(numpy.__file__))
    places = os.path.join(here, ".dylibs"), here + ".libs", os.path.join(here, ".libs")
    return sorted(p for d in places for p in glob.glob(os.path.join(d, "*openblas*")))


def use_one_thread() -> bool:
    """Tell numpy's OpenBLAS to use one thread.  True when it was found and told; without one (Accelerate, a system
    BLAS) nothing is changed.  Never raises: it is about speed only."""
    told = False
    try:
        for path in _libraries():
            lib = ctypes.CDLL(path)                         # already loaded by numpy: this is the same library
            for name in ("scipy_openblas_set_num_threads64_", "openblas_set_num_threads64_",
                         "scipy_openblas_set_num_threads", "openblas_set_num_threads"):
                fn = getattr(lib, name, None)
                if fn is not None:
                    fn.argtypes, fn.restype = [ctypes.c_int], None
                    fn(1)
                    told = True
                    break
    except Exception:                                       # noqa: BLE001 - a speed setting never stops the app
        return told
    return told
