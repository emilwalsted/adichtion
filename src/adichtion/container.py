"""Container layer of ADInstruments LabChart ``.adicht`` files.

An ``.adicht`` file is an "ADInstruments Compound File": a structured-storage
container (in the spirit of Microsoft OLE/CFBF, but ADI's own format) with
fixed-size clusters, a doubly linked cluster map and a tree of storages that
hold named streams.  See ``docs/FORMAT.md`` for the byte-level description.

Everything in this module is pure Python (``struct`` + ``mmap``); it does not
depend on numpy and never decodes sample data.
"""
from __future__ import annotations

from .errors import AdichtionError

import mmap
import os
import struct
import sys
from array import array
from dataclasses import dataclass, field
from typing import Iterator, Optional

MAGIC = "ADInstruments Compound File".encode("utf-16le")
HEADER_SIZE = 512
ENTRY_SIZE = 160
# Legacy container (format v10, LabChart/Chart 5 era, docs/FORMAT.md §1.6): a shorter header,
# 128-byte directory entries with int32 fields, tables without a count, and cluster 1 (the
# first cluster after the header) holding the cluster map.
LEGACY_MAX_VERSION = 19
LEGACY_ENTRY_SIZE = 128
LEGACY_NAME_BYTES = 64
NAME_BYTES = 72

TYPE_STORAGE = 1
TYPE_STREAM = 2


class AdichtFormatError(AdichtionError):
    """Raised when a file does not look like an ADInstruments compound file."""


@dataclass
class Entry:
    """One directory entry (a stream or a sub-storage)."""

    name: str
    first: int          # first cluster (see AdichtContainer.offset for the mapping)
    size: int           # size in bytes
    last: int           # last cluster
    flags: int
    type: int           # TYPE_STORAGE or TYPE_STREAM (0 has been seen for empty streams)
    path: str = ""      # "/"-joined path from the root, filled in by tree()
    children: Optional[list["Entry"]] = None

    @property
    def is_storage(self) -> bool:
        return self.children is not None

    @classmethod
    def from_bytes(cls, raw: bytes) -> "Entry":
        name = raw[:NAME_BYTES].decode("utf-16le", "replace").split("\x00", 1)[0]
        first, size, last = struct.unpack_from("<qqq", raw, 0x48)
        flags, typ = struct.unpack_from("<ii", raw, 0x88)
        return cls(name=name, first=first, size=size, last=last, flags=flags, type=typ)

    @classmethod
    def from_legacy_bytes(cls, raw: bytes) -> "Entry":
        """A 128-byte entry of a legacy (v10) container: name (64 bytes, the bytes after its NUL
        are left-over memory), then int32 first cluster at 0x44, type at 0x48, size at 0x4C and
        last cluster at 0x50."""
        name = raw[:LEGACY_NAME_BYTES].decode("utf-16le", "replace").split("\x00", 1)[0]
        first, typ, size, last = struct.unpack_from("<iiii", raw, 0x44)
        return cls(name=name, first=first, size=size, last=last, flags=0, type=typ)


class AdichtContainer:
    """Read-only access to the streams of an ``.adicht`` file.

    The file is memory mapped; streams are materialised as ``bytes`` on demand
    with :meth:`read_stream`, or, when the stream is one contiguous run of
    clusters, served as a zero-copy ``memoryview`` of the mapping with
    :meth:`stream_view`.  Use it as a context manager or call :meth:`close`;
    closing releases every view :meth:`stream_view` handed out.
    """

    def __init__(self, path: str | os.PathLike):
        self.path = os.fspath(path)
        self._views: list[memoryview] = []      # the zero-copy views handed out by stream_view (first: close() reads it)
        self._fh = open(self.path, "rb")
        try:
            self.data: mmap.mmap | bytes = mmap.mmap(self._fh.fileno(), 0, access=mmap.ACCESS_READ)
        except (ValueError, OSError):  # empty file or platform quirk
            self.data = self._fh.read()
        d = self.data
        if len(d) < HEADER_SIZE or d[: len(MAGIC)] != MAGIC:
            self.close()
            raise AdichtFormatError(f"{self.path!r} is not an ADInstruments Compound File")
        (self.version, self.header_size, self.chunk_size) = struct.unpack_from("<3i", d, 0x80)
        self.legacy = self.version <= LEGACY_MAX_VERSION
        if self.legacy:
            log2cl, self.capacity = struct.unpack_from("<ii", d, 0x100)
        else:
            log2cl = struct.unpack_from("<i", d, 0x98)[0]
        if not (8 <= log2cl <= 20):
            self.close()
            raise AdichtFormatError(f"implausible cluster size 2**{log2cl}")
        if not (HEADER_SIZE <= self.header_size < len(d)):
            self.close()
            raise AdichtFormatError(f"implausible header size {self.header_size}")
        self.cluster_size = 1 << log2cl
        self.entries_per_page = self.cluster_size // 8
        if self.legacy:
            # the first cluster after the header is cluster 1 and holds the first page of the cluster
            # map; page k > 0 is the first cluster it describes, k * entries per page (§1.6)
            self.first_cluster = 1
            self.map_first = 1
            self.neg_capacity = -self.capacity
            self.root = Entry.from_legacy_bytes(d[0x108 : 0x108 + LEGACY_ENTRY_SIZE])
        else:
            self.first_cluster = 2
            self.capacity, self.neg_capacity, self.map_first = struct.unpack_from("<qqq", d, 0x9C)
            self.root = Entry.from_bytes(d[0xB8 : 0xB8 + ENTRY_SIZE])
        self.n_clusters = (len(d) - self.header_size) // self.cluster_size
        self._tree: Optional[Entry] = None

    # -- lifecycle -----------------------------------------------------------
    def close(self) -> None:
        """Release the views, unmap and close the file.  Safe to call twice.  A slice of a view that
        somebody still holds (a worker thread in the middle of a decode, a traceback keeping a
        frame alive) makes ``mmap.close`` raise ``BufferError``; that is swallowed and the mapping
        goes when the last slice does, so ``close`` itself never fails."""
        views, self._views = self._views, []
        for v in views:
            try:
                v.release()
            except (BufferError, ValueError):
                pass
        try:
            if isinstance(self.data, mmap.mmap):
                try:
                    self.data.close()
                except BufferError:
                    pass
        finally:
            self._fh.close()

    def __enter__(self) -> "AdichtContainer":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # -- clusters ------------------------------------------------------------
    def offset(self, cluster: int) -> int:
        """File offset of a cluster: the first cluster after the header is
        cluster 2 (clusters 0 and 1 are virtual); in a legacy (v10) container it is cluster 1."""
        return self.header_size + (cluster - self.first_cluster) * self.cluster_size

    def cluster(self, cluster: int) -> bytes:
        o = self.offset(cluster)
        if cluster < self.first_cluster or o >= len(self.data):
            raise AdichtFormatError(f"cluster {cluster} lies outside the file")
        return bytes(self.data[o : o + self.cluster_size])

    def map_entry(self, cluster: int) -> tuple[int, int]:
        """(next, prev) links of a cluster from the cluster map; 0 = none."""
        page, idx = divmod(cluster, self.entries_per_page)
        o = self.offset(self._map_page_cluster(page)) + idx * 8
        if cluster < 0 or o < self.header_size or o + 8 > len(self.data):
            raise AdichtFormatError(f"the cluster map entry of cluster {cluster} lies outside the file")
        return struct.unpack_from("<ii", self.data, o)

    def chain(self, first: int, last: int) -> Iterator[int]:
        """Yield the clusters of a stream by following the cluster map."""
        c = first
        seen = 0
        limit = self.n_clusters + 2
        while True:
            yield c
            seen += 1
            if c == last or seen > limit:
                return
            nxt, _prev = self.map_entry(c)
            if nxt <= 0:
                return
            c = nxt

    def read_stream(self, entry: Entry) -> bytes:
        """Return the content of a stream entry (``b""`` for empty entries)."""
        if entry.first <= 0 or entry.size <= 0:
            return b""
        clusters = list(self.chain(entry.first, entry.last))
        # fast path: contiguous run
        if clusters[-1] - clusters[0] == len(clusters) - 1:
            o = self.offset(clusters[0])
            return bytes(self.data[o : o + entry.size])
        buf = bytearray()
        for c in clusters:
            buf += self.cluster(c)
            if len(buf) >= entry.size:
                break
        return bytes(buf[: entry.size])

    def _map_page_cluster(self, page: int) -> int:
        """The cluster holding page ``page`` of the cluster map: the pages run contiguously from
        ``map_first``; in a legacy (v10) container page 0 is cluster 1 and page k > 0 is cluster
        k * entries_per_page, the first cluster that page describes."""
        if self.legacy:
            return 1 if page == 0 else page * self.entries_per_page
        return self.map_first + page

    def _is_contiguous(self, first: int, last: int) -> bool:
        """True when the cluster map links every cluster from ``first`` to ``last`` to its successor
        (``c`` -> ``c + 1``): one read of the map slice per map page, not a walk cluster by cluster."""
        if last < first or first < 2 or sys.byteorder != "little":
            return False
        epp = self.entries_per_page
        c = first
        while c < last:
            page, idx = divmod(c, epp)
            stop = min(last, (page + 1) * epp)          # links of clusters c .. stop-1 lie in this page
            base = self.offset(self._map_page_cluster(page))
            raw = self.data[base + idx * 8: base + (stop - page * epp) * 8]
            if base < self.header_size or len(raw) != (stop - c) * 8:
                return False
            links = array("i")
            links.frombytes(bytes(raw))
            if links[0::2] != array("i", range(c + 1, stop + 1)):
                return False
            c = stop
        return True

    def stream_view(self, entry: Entry) -> Optional[memoryview]:
        """The content of a stream as a zero-copy ``memoryview`` of the mapping, or ``None`` when that
        is not possible (no mapping, an empty entry, a chain that is not one contiguous run of
        clusters, or a stream that reaches past the end of the file): the caller then uses
        :meth:`read_stream`.  The view is released by :meth:`close`; do not keep slices of it
        beyond that."""
        if not isinstance(self.data, mmap.mmap) or entry.first <= 0 or entry.size <= 0:
            return None
        start = self.offset(entry.first)
        if start < 0 or start + entry.size > len(self.data) or not self._is_contiguous(entry.first, entry.last):
            return None
        if self.offset(entry.last) + self.cluster_size < start + entry.size:
            return None                                     # the chain is shorter than the stream says
        view = memoryview(self.data)[start: start + entry.size]
        self._views.append(view)
        return view

    # -- directory -----------------------------------------------------------
    @staticmethod
    def parse_legacy_table(blob: bytes) -> Optional[list[Entry]]:
        """Parse a legacy (v10) directory table: 128-byte entries, no count (the table's size
        gives it); all-zero slots are skipped."""
        entries = []
        for o in range(0, len(blob) - LEGACY_ENTRY_SIZE + 1, LEGACY_ENTRY_SIZE):
            raw = blob[o : o + LEGACY_ENTRY_SIZE]
            if not any(raw[:2]):
                continue
            e = Entry.from_legacy_bytes(raw)
            if not e.name or any(ord(ch) < 32 for ch in e.name) or e.type not in (0, TYPE_STORAGE, TYPE_STREAM):
                return None
            entries.append(e)
        return entries or None

    @staticmethod
    def parse_table(blob: bytes) -> Optional[list[Entry]]:
        """Parse a directory table: int32 count, int32 -count, then 160-byte entries."""
        if len(blob) < 8:
            return None
        n, neg = struct.unpack_from("<ii", blob, 0)
        if not (1 <= n <= 4096 and neg == -n and len(blob) >= 8 + n * ENTRY_SIZE):
            return None
        entries = []
        for i in range(n):
            e = Entry.from_bytes(blob[8 + i * ENTRY_SIZE : 8 + (i + 1) * ENTRY_SIZE])
            if not e.name or any(ord(ch) < 32 for ch in e.name):
                return None
            entries.append(e)
        return entries

    def _load_table(self, e: Entry) -> Optional[list[Entry]]:
        if e.first <= 0:
            return None
        try:
            blob = self.cluster(e.first)  # tables have always fitted in one cluster
        except AdichtFormatError:
            return None                   # an entry pointing outside the file is not a table (as before)
        blob = blob[: e.size] if e.size else blob
        return self.parse_legacy_table(blob) if self.legacy else self.parse_table(blob)

    def tree(self) -> Entry:
        """Return the root storage with ``children`` filled in recursively."""
        if self._tree is None:
            root = self.root
            root.path = ""
            root.children = self._load_table(root) or []
            self._descend(root.children, "")
            self._tree = root
        return self._tree

    def _descend(self, entries: list[Entry], prefix: str) -> None:
        for e in entries:
            e.path = f"{prefix}{e.name}"
            looks_like_table = (not self.legacy and e.first > 0 and e.size >= 8 + ENTRY_SIZE
                                and (e.size - 8) % ENTRY_SIZE == 0)
            if looks_like_table or e.type == TYPE_STORAGE:
                sub = self._load_table(e)
                if sub:
                    e.children = sub
                    self._descend(sub, e.path + "/")

    def walk(self) -> Iterator[Entry]:
        """Depth-first iteration over all entries (storages and streams)."""

        def rec(entries: list[Entry]) -> Iterator[Entry]:
            for e in entries:
                yield e
                if e.children:
                    yield from rec(e.children)

        yield from rec(self.tree().children or [])

    def streams(self) -> dict[str, Entry]:
        """Mapping path -> entry for all streams (non-storage entries)."""
        return {e.path: e for e in self.walk() if not e.is_storage}

    def find_stream(self, name: str) -> Optional[Entry]:
        """Find a stream by case-insensitive leaf name (e.g. ``"Blocks_0"``)."""
        name = name.lower()
        for e in self.walk():
            if not e.is_storage and e.name.lower() == name:
                return e
        return None


def header_summary(path: str | os.PathLike) -> list[str]:
    """What the first bytes of a file say, read without any validation, for a file that cannot be
    opened: the signature, the container format version and the fields of both known header layouts
    (docs/FORMAT.md §1.1 and §1.6), and the Map stream's own header when the container opens.
    Never raises :class:`AdichtionError`; an unreadable file gives the lines it could make."""
    out: list[str] = []
    try:
        with open(path, "rb") as fh:
            head = fh.read(HEADER_SIZE)
            size = os.fstat(fh.fileno()).st_size
    except OSError as exc:
        return [f"cannot read the file: {exc}"]
    out.append(f"file size: {size:,} bytes")
    if head[: len(MAGIC)] != MAGIC:
        out.append(f"signature: not \"ADInstruments Compound File\" (first bytes {head[:16].hex(' ')})")
        return out
    out.append('signature: "ADInstruments Compound File"')
    if len(head) < 0x110:
        out.append("header: cut short")
        return out
    version, header_size, chunk = struct.unpack_from("<3i", head, 0x80)
    legacy = version <= LEGACY_MAX_VERSION
    out.append(f"container format: v{version} ({'legacy layout, §1.6' if legacy else 'current layout, §1.1'})")
    out.append(f"header size: {header_size}, allocation chunk: {chunk}")
    layouts = [("legacy layout", 0x100, 0x108, LEGACY_NAME_BYTES), ("current layout", 0x98, 0xB8, NAME_BYTES)]
    if not legacy:
        layouts.reverse()
    for i, (label, at_cl, at_root, nb) in enumerate(layouts):
        log2cl, = struct.unpack_from("<i", head, at_cl)
        plausible = 8 <= log2cl <= 20
        if i and not plausible:
            continue                                     # the other layout only when it makes sense too
        cl = f"2**{log2cl} = {1 << log2cl} B" if plausible else f"2**{log2cl} (implausible)"
        name = head[at_root : at_root + nb].decode("utf-16le", "replace").split("\x00", 1)[0]
        out.append(f"{label}: cluster size {cl}, root entry {name!r}")
    try:
        with AdichtContainer(path) as c:
            e = c.find_stream("Map")
            mp = c.read_stream(e) if e is not None else b""
    except AdichtionError as exc:
        out.append(f"container: cannot be read ({exc})")
        return out
    if len(mp) >= 0x18:
        n, = struct.unpack_from("<H", mp, 0x10)
        name = mp[0x12 : 0x12 + n].rstrip(b"\x00").decode("latin-1", "replace")
        ver = struct.unpack_from("<3h", mp, 0x12 + n) if 0x18 + n <= len(mp) else ()
        out.append(f"Map stream: magic {mp[:4].hex(' ')}, {name!r} " + ".".join(map(str, ver)))
    else:
        out.append("Map stream: missing or empty")
    return out
