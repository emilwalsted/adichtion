#!/usr/bin/env python3
"""The tests as GitHub runs them, for the last look before a push.

Usage: tests_as_on_github.py [pytest options]

There the whole suite runs in one process, on computers that are slower than the one it was written on, with other fonts
and the wheel of other systems.  A test that leans on any of this passes here and fails there.  So the suite is run three
times, side by side and each time in one process (the options are in tests/ui/conftest.py): as it is; as on another computer
(``--elsewhere``), on a Mac with its slow cores alone; and with the letters of GitHub's Windows computers (``--squares``).
The packages are those of the Python this is started with.  Exit status 1 if a test failed in any of them.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SLOW = ["taskpolicy", "-c", "background"] if shutil.which("taskpolicy") else []
RUNS = {"here": ([], []), "windows": ([], ["--squares"]), "elsewhere": (SLOW, ["--elsewhere"])}


def main(options: list[str]) -> int:
    failed, settings = False, f"adichtion-tests-{zlib.crc32(str(ROOT).encode()):08x}"       # of this checkout alone
    with tempfile.TemporaryDirectory(prefix="adichtion-tests-") as folder:
        jobs = []
        try:
            for name, (before, extra) in RUNS.items():
                env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "PYQTGRAPH_QT_LIB": "PySide6", "PYTHONIOENCODING": "utf-8",
                       "ADICHTION_TEST_SETTINGS": f"{settings}-{name}"}      # a settings file each
                cmd = [*before, sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--basetemp={Path(folder, name)}", *extra, *options]
                out = Path(folder, f"{name}.txt")
                with open(out, "wb") as f:
                    jobs.append((name, out, subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=f, stderr=subprocess.STDOUT)))
            for name, out, job in jobs:
                status = job.wait()
                text = out.read_text(encoding="utf-8", errors="replace").strip()
                print(f"{name}: {text.rpartition(chr(10))[2]}", flush=True)
                if status:
                    failed = True
                    print(text[max(0, text.find("= FAILURES =")):], flush=True)
        finally:
            for _, _, job in jobs:
                if job.poll() is None:
                    job.kill()
    return int(failed)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
