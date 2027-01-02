"""How much of a recording is kept in memory, and how much memory there is for it (Qt-free).

A viewer scrolls without a break, at full resolution, over samples that are in memory.  Most recordings fit: half an
hour of nine channels at 4 kHz takes 130 MB.  A night of many channels on a small computer does not.  So what is kept is a
plan (:class:`Plan`), made from the size of the recording and the memory that is free when it is opened (:func:`choose`),
and given up again, a step at a time, when memory runs short while it is open (:func:`short_of_memory`).  What is kept lies
in memory that goes back to the computer the moment it is let go of (:func:`pages`).
"""
from __future__ import annotations

import enum
import mmap
import os
import sys
import threading
from functools import lru_cache
from typing import Optional

import numpy as np

__all__ = ["Plan", "SampleStore", "choose", "memory_status", "pages", "short_of_memory"]

SHARE = 0.5                     # a recording takes at most this much of the memory that is free when it is opened ...
RESERVE_SHARE = 1 / 16          # ... and always leaves this much of the installed memory free, for everything else
RESERVE_MIN_BYTES = 512 * 1024 * 1024


class Plan(enum.Enum):
    """What is kept of the blocks that have been decoded, as long as the file is open.  Blocks that are not kept stay
    in the file's block cache, which has a limit of its own, until newer ones push them out."""

    EVERYTHING = "everything"       # their samples, and both of their min/max summaries
    OVERVIEWS = "overviews"         # both summaries
    ON_DEMAND = "on demand"         # the small summary alone


def choose(samples: int, overviews: int, free: Optional[int], installed: Optional[int]) -> Plan:
    """The plan for a recording whose samples take ``samples`` bytes and whose summaries take ``overviews``, with
    ``free`` of the ``installed`` bytes of memory free.  Nothing is taken for granted when the system does not say."""
    if free is None:
        return Plan.ON_DEMAND
    room = min(SHARE * free, free - _reserve(installed))
    if samples + overviews <= room:
        return Plan.EVERYTHING
    return Plan.OVERVIEWS if overviews <= room else Plan.ON_DEMAND


def short_of_memory(free: Optional[int], installed: Optional[int]) -> bool:
    """Whether so little is free that a recording should give some of its memory back."""
    return free is not None and free < _reserve(installed)


def _reserve(installed: Optional[int]) -> float:
    return max(RESERVE_MIN_BYTES, RESERVE_SHARE * (installed or 0))


# -- what the system says ------------------------------------------------------------------------------------------

def memory_status() -> tuple[Optional[int], Optional[int]]:
    """``(free, installed)`` bytes of memory.  Free is what can be had without pushing another program's data out: unused
    memory and what the system only keeps because nobody needs the room (copies of files).  None where the system does not say."""
    try:
        if sys.platform == "darwin":
            return _mac_status()
        if os.name == "nt":
            return _windows_status()
        return _linux_status()
    except (OSError, ValueError, AttributeError, ImportError, KeyError, IndexError):
        return None, None


def _linux_status() -> tuple[Optional[int], Optional[int]]:
    with open("/proc/meminfo", encoding="ascii") as fh:
        kib = {name: int(rest.split()[0]) for name, _, rest in (line.partition(":") for line in fh)}
    return kib["MemAvailable"] * 1024, kib["MemTotal"] * 1024


def _windows_status() -> tuple[Optional[int], Optional[int]]:
    import ctypes

    class _MemStatus(ctypes.Structure):
        _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + \
            [(name, ctypes.c_ulonglong) for name in ("total_phys", "avail_phys", "total_page", "avail_page", "total_virtual",
                                                     "avail_virtual", "avail_ext")]
    st = _MemStatus()
    st.length = ctypes.sizeof(st)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):       # type: ignore[attr-defined]
        return None, None
    # what may still be committed can be less than what is free, on a computer without a page file
    return min(int(st.avail_phys), int(st.avail_page)), int(st.total_phys)


@lru_cache(maxsize=1)
def _mach():
    """The C library, the port of the host (asked for once: every call hands out another reference to it) and the layout
    of ``vm_statistics64`` in <mach/vm_statistics.h>."""
    import ctypes

    word, long_word = ctypes.c_uint32, ctypes.c_uint64

    class _VmStatistics(ctypes.Structure):
        _fields_ = [(name, word) for name in ("free", "active", "inactive", "wired")] + \
            [(name, long_word) for name in ("zero_filled", "reactivations", "pageins", "pageouts", "faults", "copies", "lookups",
                                            "hits", "purges")] + \
            [(name, word) for name in ("purgeable", "speculative")] + \
            [(name, long_word) for name in ("decompressions", "compressions", "swapins", "swapouts")] + \
            [(name, word) for name in ("compressor", "throttled", "file_backed", "anonymous")] + [("uncompressed", long_word)]
    lib = ctypes.CDLL(None)
    lib.mach_host_self.restype = word
    lib.host_statistics64.argtypes = [word, ctypes.c_int, ctypes.c_void_p, ctypes.POINTER(word)]
    return lib, lib.mach_host_self(), _VmStatistics


def _mac_status() -> tuple[Optional[int], Optional[int]]:
    import ctypes

    page = os.sysconf("SC_PAGE_SIZE")
    installed = os.sysconf("SC_PHYS_PAGES") * page
    lib, host, layout = _mach()
    st, count = layout(), ctypes.c_uint32(ctypes.sizeof(layout) // 4)
    if lib.host_statistics64(host, 4, ctypes.byref(st), ctypes.byref(count)) != 0:          # 4: HOST_VM_INFO64
        return None, installed
    # the speculative pages (read ahead from files) are counted among the free and the file-backed ones alike
    return (st.free - st.speculative + st.file_backed + st.purgeable) * page, installed


# -- memory that is given back when it is let go of ----------------------------------------------------------------

def pages(shape: int | tuple[int, ...], dtype) -> np.ndarray:
    """An array of zeros in memory of its own, which the computer has back the moment nobody uses the array.

    What the C library's allocator gives out does not do that everywhere.  macOS keeps freed arrays of many megabytes for
    the program, so a recording that gave its samples up would leave the computer as short of memory as before, and
    Linux may.  Windows hands blocks of that size straight back."""
    dtype = np.dtype(dtype)
    size = int(np.prod(shape, dtype=np.int64)) * dtype.itemsize
    if size == 0 or os.name != "posix":
        return np.zeros(shape, dtype)
    try:
        room = mmap.mmap(-1, size, flags=mmap.MAP_PRIVATE | mmap.MAP_ANON)
    except OSError as exc:
        raise MemoryError(f"no room for {size:,} bytes") from exc       # as numpy would say it
    return np.frombuffer(room, dtype).reshape(shape)


class _Room:
    """Arrays in :func:`pages`, the small ones together in pieces of ``PIECE_BYTES``: a recording can have thousands of short
    records, and a system allows a program only so many pieces of memory (65,530 on Linux).  A piece goes back when the last array
    in it does."""

    PIECE_BYTES = 8 * 1024 * 1024

    def __init__(self) -> None:
        self._piece = np.zeros(0, np.uint8)
        self._used = 0

    def array(self, n: int, dtype) -> np.ndarray:
        size = n * np.dtype(dtype).itemsize
        if size > self.PIECE_BYTES // 8:
            return pages(n, dtype)
        if self._used + size > len(self._piece):
            self._piece, self._used = pages(self.PIECE_BYTES, np.uint8), 0
        out = self._piece[self._used:self._used + size].view(dtype)
        self._used += -(-size // 64) * 64               # (the next one begins on a cache line)
        return out


# -- the samples ---------------------------------------------------------------------------------------------------

class SampleStore:
    """The samples of every block that has been decoded, one array per record and channel, so that a stretch of them is a
    view of it, not a copy.  ``bounds(record, channel)`` gives the first sample of each of the channel's blocks and the
    end of the last.  Blocks are put in by any thread and read by any other: a block counts as held once it is all there.

    A block that is not what the channel's bounds or its first block say (a damaged file) is turned away, and is read as it always
    was: :meth:`put` then returns False."""

    def __init__(self, bounds):
        self._bounds = bounds
        self._parts: dict[tuple[int, int], tuple[np.ndarray, np.ndarray]] = {}      # (samples, which blocks are held)
        self._seen: dict[tuple[int, int], np.ndarray] = {}                          # the blocks that were put in or turned away
        self._held: dict[int, int] = {}
        self._room = _Room()
        self._lock = threading.Lock()
        self.seen_blocks = 0
        self.nbytes = 0                     # of the blocks that are held

    def put(self, record: int, block: int, channel: int, data: np.ndarray) -> bool:
        key = (record, channel)
        bounds = self._bounds(record, channel)
        if not 0 <= block < len(bounds) - 1:
            return False
        with self._lock:
            seen = self._seen.get(key)
            if seen is None:
                seen = self._seen[key] = np.zeros(len(bounds) - 1, dtype=bool)
            if not seen[block]:
                seen[block] = True
                self.seen_blocks += 1
            a, b = int(bounds[block]), int(bounds[block + 1])
            part = self._parts.get(key)
            if part is None and len(data) == b - a > 0:
                samples = self._room.array(int(bounds[-1]), np.float32 if data.dtype.kind == "f" else np.int16)
                part = self._parts[key] = samples, np.zeros(len(bounds) - 1, dtype=bool)
            if part is None or len(data) != b - a or part[0].dtype.kind != data.dtype.kind:
                return False
            samples, have = part
            if have[block]:
                return True
            if samples.dtype == np.int16 and b > a and (int(data.min()) < -32768 or int(data.max()) > 32767):
                old, samples, have = samples, self._room.array(len(samples), np.int32), have.copy()
                samples[:] = old
                self._parts[key] = samples, have                            # (a reader may still be using the old pair)
            samples[a:b] = data
            have[block] = True              # last: a reader that sees it also sees the samples
            self._held[channel] = self._held.get(channel, 0) + 1
            self.nbytes += (b - a) * samples.itemsize
            return True

    def view(self, record: int, channel: int, first: int, last: int) -> Optional[np.ndarray]:
        """The stored samples ``[first, last)`` of a channel in a record, read-only, or None unless all their blocks are held."""
        part = self._parts.get((record, channel))
        if part is None or not 0 <= first < last <= len(part[0]):
            return None
        samples, have = part
        bounds = self._bounds(record, channel)
        if not have[max(0, int(bounds.searchsorted(first, side="right")) - 1):int(bounds.searchsorted(last))].all():
            return None
        out = samples[first:last]
        out.flags.writeable = False
        return out

    def block(self, record: int, block: int, channel: int) -> Optional[np.ndarray]:
        """The stored samples of one block (a view, not to be written to), or None when it is not held."""
        part = self._parts.get((record, channel))
        if part is None or not 0 <= block < len(part[1]) or not part[1][block]:
            return None
        bounds = self._bounds(record, channel)
        return part[0][int(bounds[block]):int(bounds[block + 1])]

    def has_seen(self, record: int, block: int, channel: int) -> bool:
        seen = self._seen.get((record, channel))
        return seen is not None and bool(seen[block])

    def held_blocks(self, channel: int) -> int:
        return self._held.get(channel, 0)
