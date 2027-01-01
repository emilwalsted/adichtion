"""Writer for *synthetic* ``.adicht`` files.

This exists for the test-suite: it produces files that exercise every code
path of the reader (container with nested storages, Map stream grammar with
units objects and references, per-channel block index, packed/unpacked int16
and float32 sub-blocks, comments, v29 ``ChannelDataSource`` XML, the video
stream) without any real recording.  It writes only what :mod:`adichtion`
reads back; LabChart itself may or may not open the result, that is not the
goal.  ``layout="legacy"`` writes the loose, scan-only layout the first
version of the reader understood, to keep the fallback parser tested.
``version=10`` and ``version=15`` write the formats of older LabChart
releases, which have a container and a Map stream of their own.
"""
from __future__ import annotations

import math
import struct
from dataclasses import dataclass, field
from typing import Optional, Sequence

import numpy as np

from .blocks import (BLOCK_TICKS, FLAG_32BIT, FLAG_BASE, FLAG_PACKED, FLAG_UNPACKED, FLOAT32_PLANES,
                     INT16_PLANES, MAGIC as BLOCKS_MAGIC, WORD_SAMPLES, packbits_encode, plane_bytes)
from .chartdata import DTYPE_TAG_BASE, ENTRY_TAG, NEW_OBJECT
from .container import (ENTRY_SIZE, HEADER_SIZE, LEGACY_ENTRY_SIZE, LEGACY_MAX_VERSION, MAGIC as CONTAINER_MAGIC,
                        TYPE_STORAGE, TYPE_STREAM)
from .serialization import TAG
from .video import VIDEO_GUID


# -- primitives ---------------------------------------------------------------
def prefixed(text: str) -> bytes:
    data = (text + "\x00").encode("utf-16le")
    n = len(data) // 2
    return struct.pack("<ii", n, -n) + data


def tagged(text: str) -> bytes:
    return TAG + prefixed(text)


def counted(n: int) -> bytes:
    return struct.pack("<ii", n, -n)


def pack_planes(symbols: np.ndarray, n_planes: int, msb_first: bool, word_reversed: bool = False) -> bytes:
    """Inverse of :func:`adichtion.blocks.unpack_planes`."""
    n = len(symbols)
    pb = plane_bytes(n)
    out = bytearray()
    order = range(n_planes - 1, -1, -1) if msb_first else range(n_planes)
    sym = np.zeros(pb * 8, dtype=np.uint64)
    sym[:n] = symbols.astype(np.uint64)
    if word_reversed:
        sym = sym.reshape(-1, WORD_SAMPLES)[:, ::-1].reshape(-1)
    for p in order:
        bits = ((sym >> np.uint64(p)) & np.uint64(1)).astype(np.uint8)
        out += np.packbits(bits, bitorder="little").tobytes()
    return bytes(out)


def encode_int16(x: np.ndarray) -> bytes:
    """17-plane sign-magnitude delta buffer of an int16 sequence."""
    x = np.asarray(x, dtype=np.int64)
    d = np.diff(np.concatenate([[0], x]))
    d = (d + 32768) % 65536 - 32768          # int16 wrap-around
    m = 2 * np.abs(d) + (d < 0)
    return pack_planes(m, INT16_PLANES, msb_first=False)


def encode_float32(x: np.ndarray, prev_last: float = 0.0) -> bytes:
    """32-plane buffer of float32 differences (first sample as-is), samples
    reversed within each 32-bit word.  Differences are formed so that a
    float32 running sum reproduces ``x`` exactly."""
    x = np.asarray(x, dtype=np.float32)
    d = np.empty(len(x), dtype=np.float32)
    acc = np.float32(0)
    for i, v in enumerate(x):
        d[i] = np.float32(v - acc)
        acc = np.float32(acc + d[i])
    return pack_planes(d.view(np.uint32), FLOAT32_PLANES, msb_first=True, word_reversed=True)


def subblock(samples: np.ndarray, is_float: bool, packed: bool = True, prev_last: float = 0.0) -> bytes:
    """One complete sub-block (header + body)."""
    if packed:
        buf = encode_float32(samples, prev_last) if is_float else encode_int16(samples)
        raw = len(samples) * (4 if is_float else 2)
        body = struct.pack("<i", raw) + packbits_encode(buf)
        flags = FLAG_BASE | FLAG_PACKED | (FLAG_32BIT if is_float else 0)
    else:
        body = np.asarray(samples, dtype="<f4" if is_float else "<i2").tobytes()
        flags = FLAG_UNPACKED | FLAG_BASE | (FLAG_32BIT if is_float else 0)
    n = len(body) + 12
    return struct.pack("<iiiI", n, 0, -n, flags & 0xFFFFFFFF) + body


# -- synthetic document -------------------------------------------------------
@dataclass
class SynthChannel:
    title: str
    dtype: str = "int16"                    # "int16" or "float32"
    units: Optional[tuple[str, float, float]] = None   # (name, slope, offset): an enabled units conversion
    range_volts: float = 10.0               # int16 channels: LSB = range * 1.024 / 32768
    unpacked_blocks: Sequence[tuple[int, int]] = ()     # (record, block) pairs written unpacked (float only)
    lsb: Optional[float] = None             # float32 channels: scale of the stored values (default 2**-15)
    rate_hz: Optional[int] = None           # sampled below the tick rate: its own rate (None: the tick rate)

    @property
    def is_float(self) -> bool:
        return self.dtype == "float32"

    def is_slow(self, tick_rate: int) -> bool:
        """Sampled below the tick rate: the channel fills blocks of its own (docs/FORMAT.md §4.4)."""
        return self.rate_hz is not None and self.rate_hz != tick_rate

    @property
    def stored_lsb(self) -> float:
        if self.is_float:
            return self.lsb if self.lsb is not None else 2.0 ** -15
        return self.range_volts * 1.024 / 32768.0


@dataclass
class SynthRecord:
    ticks: int
    start_utc: float = 1_700_000_000.0
    utc_offset_s: float = 3600.0
    comments: list[tuple[int, int, str]] = field(default_factory=list)   # (tick, channel or -1, text)
    # channel -> samples: ``ticks`` long, or for a channel sampled below the tick rate its own samples
    # (sample k at tick k * tick_rate / rate_hz; at most ceil(ticks * rate_hz / tick_rate) of them).  A channel
    # that is not in it is one the record does not store (docs/FORMAT.md §3.4): its slot is written as inactive
    data: dict[int, np.ndarray] = field(default_factory=dict)
    slots: Optional[int] = None             # the channel slots the record lists (None: one per channel of the file)
    videos: Optional[tuple[str, float, float, float, float]] = None      # (file name, start, stop, video start, offset)
    # v10 and v15 only: channel -> the units conversion it has from this record on (as SynthChannel.units), a new
    # units object in the file
    new_units: dict[int, Optional[tuple[str, float, float]]] = field(default_factory=dict)


def _blocks_of(r: SynthRecord) -> list[int]:
    return [min(BLOCK_TICKS, r.ticks - t) for t in range(0, r.ticks, BLOCK_TICKS)]


def _own_blocks(n: int) -> list[int]:
    """The blocks of a channel sampled below the tick rate: 16000 of its own samples each, the last shorter."""
    return [min(BLOCK_TICKS, n - s) for s in range(0, n, BLOCK_TICKS)]


def _slow_samples(c: SynthChannel, r: SynthRecord, ci: int, tick_rate: int) -> np.ndarray:
    """The samples of a channel sampled below the tick rate, checked against the record's length."""
    x = np.asarray(r.data[ci])
    most = -(-r.ticks * c.rate_hz // tick_rate)
    if not 0 < c.rate_hz < tick_rate or len(x) > most:
        raise ValueError(f"channel {ci + 1}: {len(x)} samples at {c.rate_hz} Hz do not fit a record of "
                         f"{r.ticks} ticks at {tick_rate} Hz")
    return x


def build_blocks_stream(channels: Sequence[SynthChannel], records: Sequence[SynthRecord], tick_rate: int = 1000,
                        slow_placement: str = "complete"):
    """Return ``(stream bytes, index)`` where ``index[(record, block, channel)] = (offset, min, max)``.

    A channel sampled below the tick rate has blocks of its own (``block`` counts them).  Where they go in
    the chain: ``"complete"`` writes each after the record block in which its last sample falls (a partial
    last block after the record's last block), ``"record_start"`` all of a record's before its first block."""
    if slow_placement not in ("complete", "record_start"):
        raise ValueError(f"unknown slow_placement {slow_placement!r}")
    out = bytearray(BLOCKS_MAGIC)
    index: dict[tuple[int, int, int], tuple[int, float, float]] = {}

    def put(ri: int, bi: int, ci: int, x: np.ndarray, c: SynthChannel, prev_last: float = 0.0) -> None:
        index[(ri, bi, ci)] = (len(out), float(x.min()), float(x.max()))
        out.extend(subblock(x, c.is_float, (ri, bi) not in tuple(c.unpacked_blocks), prev_last))

    for ri, r in enumerate(records):
        blocks = _blocks_of(r)
        # the blocks of the slow channels, each with the record block after which it is written
        slow: list[tuple[int, int, int, np.ndarray]] = []
        for ci, c in enumerate(channels):
            if not c.is_slow(tick_rate) or ci not in r.data:
                continue
            x = _slow_samples(c, r, ci, tick_rate)
            s = 0
            for k, n in enumerate(_own_blocks(len(x))):
                last_tick = (s + n - 1) * tick_rate // c.rate_hz
                after = -1 if slow_placement == "record_start" else \
                    (last_tick // BLOCK_TICKS if n == BLOCK_TICKS else len(blocks) - 1)
                slow.append((min(after, len(blocks) - 1), ci, k, x[s:s + n]))
                s += n
        for _after, ci, k, x in [b for b in slow if b[0] < 0]:
            put(ri, k, ci, x, channels[ci])
        t0 = 0
        prev_last = [0.0] * len(channels)
        for bi, bt in enumerate(blocks):
            for ci, c in enumerate(channels):
                if c.is_slow(tick_rate) or ci not in r.data:
                    continue
                x = np.asarray(r.data[ci])[t0:t0 + bt]
                put(ri, bi, ci, x, c, prev_last[ci])
                prev_last[ci] = float(x[-1]) if c.is_float else 0.0
            for _after, ci, k, x in [b for b in slow if b[0] == bi]:
                put(ri, k, ci, x, channels[ci])
            t0 += bt
    return bytes(out), index


def _channel_xml(i: int, c: SynthChannel, tick_rate: int) -> str:
    rng = f"{c.range_volts * 1000:g} mV" if c.range_volts < 1 else f"{c.range_volts:g} V"
    return (f'<_ChannelSetup value-code="{i}">{i}\n'
            f'<PhysicalGainIndex units-format="UnitsGain" value-code="5">{rng}</PhysicalGainIndex>\n'
            f'<SpeedIndex units-format="UnitsSamplingRate" value-code="12">{tick_rate} /s</SpeedIndex>\n'
            f'<Device>Synthetic PowerLab</Device>\n</_ChannelSetup>')


def _units_object(oid: int, c: SynthChannel) -> bytes:
    name, slope, offset = c.units if c.units else ("", 1.0, 0.0)
    enabled = c.units is not None
    out = bytearray(struct.pack("<Iii", NEW_OBJECT | oid, 5, 2))
    out += struct.pack("<d", c.stored_lsb)
    out += bytes(8) + (b"\x6b" if c.is_float else b"\x00")
    out += struct.pack("<4h", -2, 70, -2, 1000)
    out += bytes.fromhex("000000010000000000")
    out += tagged("" if c.is_float else "V")
    out += struct.pack("<dd", slope, offset)
    out += struct.pack("<iiii", 1 if enabled else 2, 1, 0x10000 if enabled else 0, 0)
    out += tagged(name)
    if enabled:
        out += tagged("1 V") + tagged("0 V") + tagged(f"{slope + offset:g}") + tagged(f"{offset:g}")
    else:
        out += tagged("") * 4
    out += b"\x00"
    return bytes(out)


def build_map_stream(channels: Sequence[SynthChannel], records: Sequence[SynthRecord], tick_rate: int,
                     block_index, blocks_size: int, version: int = 29) -> bytes:
    """The Map stream in the sequential grammar (format v26 or v29 flavour)."""
    v29 = version >= 29
    out = bytearray(bytes.fromhex("aaaa1555" if v29 else "aaaa1455") + struct.pack("<i", 2) + bytes(8))
    name = b"ADInstruments Chart Data\x00"
    out += struct.pack("<H", len(name)) + name + struct.pack("<3h", 3, 7 if v29 else 5, len(channels)) + bytes(9)
    next_id = 1
    units_ids: dict[int, int] = {}
    setup_ids: dict[int, int] = {}
    record_obj_id = 0
    cid = 1
    first_block = 0
    for ri, r in enumerate(records):
        blocks = _blocks_of(r)
        out += struct.pack("<iii", 3 if v29 else 2, 1, 0)
        out += struct.pack("<qdd", tick_rate, r.start_utc, -r.utc_offset_s) + bytes(12)
        out += struct.pack("<i", first_block) + struct.pack("<q", r.ticks)
        out += tagged("")
        if v29:
            out += struct.pack("<II", 0, 0x30000000)
        elif record_obj_id == 0:
            record_obj_id = next_id
            next_id += 1
            out += struct.pack("<Ii", NEW_OBJECT | record_obj_id, 1) + tagged("") + struct.pack("<I", 0)
        else:
            out += struct.pack("<II", record_obj_id, 0)
        out += counted(len(blocks))
        t0 = 0
        for bi, bt in enumerate(blocks):
            cms = [(tk, ch, txt) for tk, ch, txt in r.comments if t0 <= tk < t0 + bt]
            flags = (0x80000000 if ri == 0 else 0xC0000000) if bi == 0 else 0
            out += struct.pack("<iiIhh", 3, bt, flags, 0, len(cms))
            for tk, ch, txt in cms:
                out += struct.pack("<iiihh", 2, 0, cid, ch, tk - t0) + tagged(txt)
                cid += 1
            t0 += bt
        n_slots = len(channels) if r.slots is None else r.slots
        if not max(r.data, default=-1) < n_slots <= len(channels):
            raise ValueError(f"record {ri + 1} lists {n_slots} of {len(channels)} channel slots, and stores channel "
                             f"{max(r.data, default=-1) + 1}")
        out += counted(n_slots)
        for ci, c in enumerate(channels[:n_slots]):
            if ci not in r.data:
                out += b"\x00"                  # an inactive slot
                continue
            # a channel sampled below the tick rate counts ticks at its own rate and fills blocks of up to
            # 16000 samples of its own (inferred); its block length is its tick count when that is shorter (the
            # one such file reported: one block of 10798 ticks, block length 10798; docs/FORMAT.md §4.4)
            rate = c.rate_hz if c.is_slow(tick_rate) else tick_rate
            ch_blocks = _own_blocks(len(_slow_samples(c, r, ci, tick_rate))) if c.is_slow(tick_rate) else blocks
            ch_ticks = sum(ch_blocks) if c.is_slow(tick_rate) else r.ticks
            block_len = min(BLOCK_TICKS, ch_ticks) if c.is_slow(tick_rate) else BLOCK_TICKS
            dtag = DTYPE_TAG_BASE | (3 if c.is_float else 1)
            out += b"\x01" + struct.pack("<IiiII", ENTRY_TAG, 3 if v29 else 2, ci, 1 if v29 else 0x80000000, dtag)
            out += struct.pack("<iii", 1, 0, 1) + bytes(12) + struct.pack("<ii", 1, 0) + struct.pack("<q", rate)
            if ci in units_ids:
                out += struct.pack("<I", units_ids[ci])
            else:
                units_ids[ci] = next_id
                out += _units_object(next_id, c)
                next_id += 1
            out += struct.pack("<i", 1)
            if v29:
                if ci in setup_ids:
                    out += struct.pack("<I", setup_ids[ci])
                else:
                    setup_ids[ci] = next_id
                    out += struct.pack("<Ii", NEW_OBJECT | next_id, 2) + tagged("ChannelDataSource") + tagged(_channel_xml(ci, c, rate))
                    next_id += 1
            out += struct.pack("<qiii", ch_ticks, ri, block_len, BLOCK_TICKS)
            out += counted(len(ch_blocks))
            for bi, bt in enumerate(ch_blocks):
                off, mn, mx = block_index[(ri, bi, ci)]
                out += struct.pack("<IqiiffQ", dtag, 0, bt, 0, mn, mx, off)
        first_block += len(blocks)
        out += struct.pack("<ii", ri + 1, 0) if ri + 1 < len(records) else struct.pack("<i", -1)
    out += counted(len(channels))
    for c in channels:
        out += tagged(c.title)
    if v29:
        raw_total = sum((len(r.data[ci]) if c.is_slow(tick_rate) else r.ticks) * (4 if c.is_float else 2)
                        for r in records for ci, c in enumerate(channels) if ci in r.data)
        out += struct.pack("<qq", raw_total, blocks_size) + tagged("")
    else:
        out += bytes(16)
    return bytes(out)


def build_map_stream_legacy(channels: Sequence[SynthChannel], records: Sequence[SynthRecord], tick_rate: int = 1000) -> bytes:
    """The loose layout of adichtion 0.1: records with block lists, a units
    record per channel, ``<_ChannelSetup>`` XML strings and the titles table,
    without channel entries.  Only the scan parser understands it."""
    out = bytearray(bytes.fromhex("aaaa1555") + struct.pack("<i", 2) + bytes(8))
    name = b"ADInstruments Chart Data\x00"
    out += struct.pack("<H", len(name)) + name + struct.pack("<3h", 3, 7, len(channels)) + bytes(10)
    cid = 1
    for r in records:
        out += struct.pack("<qdd", tick_rate, r.start_utc, -r.utc_offset_s) + bytes(12) + struct.pack("<i", 0)
        out += struct.pack("<q", r.ticks)
        out += tagged("")
        blocks = _blocks_of(r)
        out += counted(len(blocks))
        t0 = 0
        for bt in blocks:
            cms = [(tk, ch, txt) for tk, ch, txt in r.comments if t0 <= tk < t0 + bt]
            out += struct.pack("<iiihh", 3, bt, 0, 0, len(cms))
            for tk, ch, txt in cms:
                out += struct.pack("<iiihh", 2, 0, cid, ch, tk - t0) + tagged(txt)
                cid += 1
            t0 += bt
    for c in channels:
        uname, slope, offset = c.units if c.units else ("", 1.0, 0.0)
        out += tagged("V") + struct.pack("<dd", slope, offset) + struct.pack("<iiii", 1, 1, 0x10000 if c.units else 0, 0)
        out += tagged(uname) + tagged("1 V" if c.units else "") + tagged("0 V" if c.units else "")
        out += tagged(f"{slope + offset:g}" if c.units else "") + tagged(f"{offset:g}" if c.units else "")
    for i, c in enumerate(channels):
        out += tagged(_channel_xml(i, c, tick_rate))
    out += struct.pack("<iii", -1, len(channels), -len(channels))
    for c in channels:
        out += tagged(c.title)
    return bytes(out)


def build_video_stream(records: Sequence[SynthRecord]) -> bytes:
    out = bytearray(VIDEO_GUID + bytes.fromhex("aaaa1555") + struct.pack("<ii", 3, len(records)))
    for r in records:
        name, a, b, c, d = r.videos if r.videos else ("", -1.0, -1.0, -1.0, -1.0)
        out += struct.pack("<4d", a, b, c, d) + tagged(name)
    out += struct.pack("<i", 3) + tagged("")
    return bytes(out)


# -- the older formats (v10 and v15) ------------------------------------------------
OLD_NO_MINMAX = bytes.fromhex("0070887f")       # what a v10 file has for a block's min and for its max: a float32 NaN


def _old_string(text: str, version: int) -> bytes:
    """v15: a tagged string; v10: int32 length (NUL included) + Latin-1 bytes."""
    if version >= 15:
        return tagged(text)
    raw = text.encode("latin-1") + b"\x00"
    return struct.pack("<i", len(raw)) + raw


def _old_units_object(oid: int, c: SynthChannel, units: Optional[tuple[str, float, float]], version: int) -> bytes:
    name, slope, offset = units if units else ("", 1.0, 0.0)
    out = struct.pack("<Iiid", NEW_OBJECT | oid, 4 if version >= 15 else 3, 2, c.stored_lsb) + bytes(8) + b"\x00"
    out += bytes.fromhex("feff4600feffc603") + bytes.fromhex("00000001000000ffff") + _old_string("V", version)
    out += struct.pack("<dd", slope, offset) + struct.pack("<iii", 3 if units else 2, 1, -65536 if units else 0)
    out += bytes(4) if version >= 15 else b""
    for text in (name, *(("1 V", "0 V", f"{slope + offset:g}", f"{offset:g}") if units else ("",) * 4)):
        out += _old_string(text, version)
    return out + b"\x00"


def build_old_map_stream(channels: Sequence[SynthChannel], records: Sequence[SynthRecord], tick_rate: int,
                         block_index, version: int = 10) -> bytes:
    """The Map stream of a v10 or v15 file (``docs/FORMAT.md`` §3.8), block by block."""
    n_ch = len(channels)
    out = bytearray(bytes.fromhex("aaaa0d55" if version >= 15 else "aaaa0855") + struct.pack("<i", 2) + bytes(8))
    name = b"ADInstruments Chart Data\x00"
    out += struct.pack("<H", len(name)) + name + struct.pack("<3h", 3, 3, n_ch) + b"\x00"
    out += counted(sum(len(_blocks_of(r)) for r in records))
    units_ids: dict[int, int] = {}
    next_id = cid = 1
    for ri, r in enumerate(records):
        t0 = 0
        for bi, bt in enumerate(_blocks_of(r)):
            out += struct.pack("<iddddiiiihBi", 1, 1.0 / tick_rate, r.start_utc, -r.utc_offset_s, 0.0 if bi else -2.0,
                               0, bt, ri, bi, n_ch, 1, block_index[(ri, bi, 0)][0])
            for ci, c in enumerate(channels):
                out += struct.pack("<iIddiii", 11 + ci, DTYPE_TAG_BASE | 1, 1.0, 0.0, bt, bt, 0)
                out += struct.pack("<ff", *block_index[(ri, bi, ci)][1:]) if version >= 15 else 2 * OLD_NO_MINMAX
                if ci in units_ids and (bi or ci not in r.new_units):
                    out += struct.pack("<I", units_ids[ci])
                else:
                    units_ids[ci] = next_id
                    out += _old_units_object(next_id, c, r.new_units.get(ci, c.units), version)
                    next_id += 1
                if ci + 1 < n_ch:
                    out += b"\x01" + struct.pack("<i", block_index[(ri, bi, ci + 1)][0])
            cms = [(tk, ch, txt) for tk, ch, txt in r.comments if t0 <= tk < t0 + bt]
            out += struct.pack("<h", len(cms))
            for tk, ch, txt in cms:
                head = (2, 0, cid, ch, tk - t0) if version >= 15 else (cid, ch, tk - t0)
                out += struct.pack("<iiihH" if version >= 15 else "<hhH", *head) + _old_string(txt, version)
                cid += 1
            t0 += bt
    titles = [c.title for c in channels] + [f"Channel {i + 1}" for i in range(n_ch, 16)]    # a title for every input
    return bytes(out + counted(len(titles)) + b"".join(_old_string(t, version) for t in titles) + bytes(16))


def build_old_container(streams: dict, cluster_size: int = 4096, version: int = 10, fragment: bool = False) -> bytes:
    """The container of a v10 or v15 file (``docs/FORMAT.md`` §1.6): cluster 1 comes first and holds the first
    page of the cluster map, and every later page the first cluster it describes, wherever that falls among the
    streams.  A table comes before what it lists.  ``streams`` and ``fragment`` as in :func:`build_container`."""
    entries_per_page = cluster_size // 8
    clusters: dict[int, bytes] = {}
    links: dict[int, tuple[int, int]] = {}
    free = 2

    def place(data: bytes) -> tuple[int, int]:
        nonlocal free
        chain: list[int] = []
        for i in range(max(1, math.ceil(len(data) / cluster_size))):
            if fragment and i and i % 2 == 0:
                free += 1                                       # a cluster no chain visits
            if free % entries_per_page == 0:
                free += 1                                       # a page of the map
            clusters[free] = data[i * cluster_size: (i + 1) * cluster_size]
            chain.append(free)
            free += 1
        for i, c in enumerate(chain):
            links[c] = (chain[i + 1] if i + 1 < len(chain) else 0, chain[i - 1] if i else 0)
        return chain[0], chain[-1]

    def entry(name: str, first: int, typ: int, size: int, last: int) -> bytes:
        e = bytearray(LEGACY_ENTRY_SIZE)
        nm = name.encode("utf-16le")
        e[:len(nm)] = nm
        e[len(nm) + 2: len(nm) + 10] = b"leftover"              # LabChart leaves old memory after the NUL
        struct.pack_into("<iiii", e, 0x44, first, typ, size, last)
        return bytes(e)

    def write_storage(items: dict) -> tuple[int, int]:
        at, _ = place(b"")                                      # the table comes first, its content when it is known
        rows = []
        for name, data in items.items():
            if isinstance(data, dict):
                tc, size = write_storage(data)
                rows.append(entry(name, tc, TYPE_STORAGE, size, tc))
            else:
                first, last = place(data)
                rows.append(entry(name, first, TYPE_STREAM, len(data), last))
        clusters[at] = b"".join(rows)                           # no count: the storage's size gives it
        if len(clusters[at]) > cluster_size:
            raise ValueError(f"a directory of {len(rows)} entries does not fit in a cluster of {cluster_size} bytes")
        return at, len(clusters[at])

    root, root_size = write_storage(streams)
    last = free - 1
    pages = last // entries_per_page + 1
    cmap = bytearray(pages * cluster_size)
    struct.pack_into("<ii", cmap, 0, free, -(2 ** 31))
    for c, (nxt, prev) in links.items():
        struct.pack_into("<ii", cmap, c * 8, nxt, prev)
    for k in range(pages):
        clusters[k * entries_per_page or 1] = bytes(cmap[k * cluster_size: (k + 1) * cluster_size])
    hdr = bytearray(HEADER_SIZE)
    hdr[:len(CONTAINER_MAGIC)] = CONTAINER_MAGIC
    struct.pack_into("<4i", hdr, 0x80, version, HEADER_SIZE, 65536, 0x7FFFFFFF)
    struct.pack_into("<ii", hdr, 0x100, int(math.log2(cluster_size)), entries_per_page * pages)
    hdr[0x108:0x108 + LEGACY_ENTRY_SIZE] = entry("ADIRootStorage", root, TYPE_STORAGE, root_size, root)
    return bytes(hdr) + b"".join(clusters.get(c, b"").ljust(cluster_size, b"\x00") for c in range(1, last + 1))


# -- container ------------------------------------------------------------------
def build_container(streams: dict, cluster_size: int = 4096, version: int = 29, fragment: bool = False) -> bytes:
    """Lay out streams contiguously (cluster numbers start at 2), then the
    directory tables (one per storage), then the cluster-map pages.  A value
    that is a ``dict`` becomes a nested storage.  With ``fragment`` a stream
    of three or more clusters is laid out in runs of two clusters with an
    unused cluster between them, so its chain is not contiguous (what a
    container that has been edited in place looks like)."""
    entries_per_page = cluster_size // 8
    body = bytearray()
    cluster = 2
    links: list[list[int]] = []             # the clusters of every stream, in chain order

    def place(data: bytes) -> tuple[int, int]:
        nonlocal cluster, body
        n = max(1, math.ceil(len(data) / cluster_size))
        padded = data + bytes(n * cluster_size - len(data))
        chain: list[int] = []
        step = 2 if fragment and n >= 3 else n
        for i in range(0, n, step):
            run = min(step, n - i)
            chain.extend(range(cluster, cluster + run))
            body += padded[i * cluster_size:(i + run) * cluster_size]
            cluster += run
            if run == step and i + run < n:
                body += bytes(cluster_size)          # the gap: a cluster no chain visits
                cluster += 1
        links.append(chain)
        return chain[0], chain[-1]

    def entry(name: str, first: int, size: int, last: int, typ: int) -> bytes:
        e = bytearray(ENTRY_SIZE)
        nm = name.encode("utf-16le")
        e[:len(nm)] = nm
        struct.pack_into("<qqq", e, 0x48, first, size, last)
        struct.pack_into("<ii", e, 0x88, 0, typ)
        return bytes(e)

    def write_storage(items: dict) -> tuple[int, int]:
        """Write the children (streams and sub-storages) and then this storage's
        table; returns ``(table cluster, table size)``."""
        rows = []
        for name, data in items.items():
            if isinstance(data, dict):
                tc, tsize = write_storage(data)
                rows.append(entry(name, tc, tsize, tc, TYPE_STORAGE))
            else:
                first, last = place(data)
                rows.append(entry(name, first, len(data), last, TYPE_STREAM))
        table = counted(len(rows)) + b"".join(rows)
        tc, _ = place(table)
        return tc, len(table)

    root_cluster, root_size = write_storage(streams)
    map_first = cluster
    pages = math.ceil((cluster + 1) / entries_per_page)
    capacity = pages * entries_per_page
    cmap = bytearray(pages * cluster_size)
    for chain in links:
        for i, c in enumerate(chain):
            struct.pack_into("<ii", cmap, c * 8, chain[i + 1] if i + 1 < len(chain) else 0, chain[i - 1] if i else 0)
    body += cmap
    hdr = bytearray(HEADER_SIZE)
    hdr[:len(CONTAINER_MAGIC)] = CONTAINER_MAGIC
    struct.pack_into("<7i", hdr, 0x80, version, HEADER_SIZE, 131072, 0x7FFFFFFF, 0, 0, int(math.log2(cluster_size)))
    struct.pack_into("<qqq", hdr, 0x9C, capacity, -capacity, map_first)
    hdr[0xB8:0xB8 + ENTRY_SIZE] = entry("ADIRootStorage", root_cluster, root_size, root_cluster, TYPE_STORAGE)
    return bytes(hdr) + bytes(body)


def write_synthetic(path, channels: Sequence[SynthChannel], records: Sequence[SynthRecord], tick_rate: int = 1000,
                    cluster_size: int = 4096, version: int = 29, layout: str = "sequential",
                    video: bool = False, fragment: bool = False, slow_placement: str = "complete") -> None:
    """Write a synthetic document.  ``version`` selects the v26 or v29 flavour
    of the Map stream (``layout="legacy"`` writes the scan-only layout), or with
    10 or 15 one of the older formats: int16 channels at the tick rate, no video;
    ``video=True`` adds the video module's stream; ``fragment=True`` lays the
    streams out in non-contiguous cluster chains (see :func:`build_container`).
    Channels with a ``rate_hz`` below ``tick_rate`` are written with blocks of their own, placed in
    the chain as ``slow_placement`` says (:func:`build_blocks_stream`)."""
    old = version <= LEGACY_MAX_VERSION
    if old and (version not in (10, 15) or layout != "sequential" or video
                or any(c.is_float or c.is_slow(tick_rate) for c in channels)):
        raise ValueError("of the older formats only v10 and v15 with int16 channels at the tick rate are known")
    if not old and any(r.new_units for r in records):
        raise ValueError("new_units is for the older formats (v10, v15)")
    if layout == "legacy" and any(c.is_slow(tick_rate) for c in channels):
        raise ValueError("the legacy layout has no channel entries to give a channel its own rate")
    if layout == "legacy" and any(len(r.data) < len(channels) for r in records):
        raise ValueError("the legacy layout has no channel entries to leave a channel out of a record")
    blocks, index = build_blocks_stream(channels, records, tick_rate, slow_placement)
    if old:
        streams = {"Settings": {"PowerLab": {"PLSettings": b"synthetic"}}, "Version": bytes(74),
                   "Map": build_old_map_stream(channels, records, tick_rate, index, version), "Blocks_0": blocks}
        with open(path, "wb") as fh:
            fh.write(build_old_container(streams, cluster_size, version, fragment))
        return
    if layout == "legacy":
        mp = build_map_stream_legacy(channels, records, tick_rate)
    else:
        mp = build_map_stream(channels, records, tick_rate, index, len(blocks), version)
    streams = {"Version": tagged("adichtion synthetic"), "Map": mp, "Blocks_0": blocks}
    if video:
        streams["ChildDocuments"] = {"ADIStdPart4": build_video_stream(records)}
    with open(path, "wb") as fh:
        fh.write(build_container(streams, cluster_size, version, fragment))


def write_large_synthetic(path, size_bytes: int, n_channels: int = 4, n_records: int = 2, variants: int = 8,
                          tick_rate: int = 1000, cluster_size: int = 4096, seed: int = 1) -> dict:
    """Write a v29 document of about ``size_bytes`` (gigabytes if asked) without holding it in memory.

    Packing a sub-block is slow in Python, so ``variants`` random-walk int16 blocks of 16000 ticks are
    encoded once per channel and block ``b`` of channel ``c`` repeats variant ``(b * 7 + c) % variants``.
    The streams are written straight to the file, laid out as :func:`build_container` lays them out
    (contiguous, the directory table after them, then the cluster map).  Returns ``{"blocks": [...],
    "variants": {channel: [samples, ...]}, "ticks": [...]}`` so a test can check any block against the
    samples it was made from: ``variants[c][(b * 7 + c) % variants]``, ``b`` counted over the records."""
    rng = np.random.default_rng(seed)
    channels = [SynthChannel(f"Ch{c + 1}", "int16", None, 10.0) for c in range(n_channels)]
    samples = {c: [np.clip(np.cumsum(rng.integers(-40, 41, BLOCK_TICKS)), -32768, 32767) for _ in range(variants)]
               for c in range(n_channels)}
    encoded = {c: [subblock(x, False) for x in samples[c]] for c in range(n_channels)}
    per_block = sum(len(e) for c in range(n_channels) for e in encoded[c]) / variants
    n_blocks = max(n_records, math.ceil(size_bytes / per_block))
    per_record = [n_blocks // n_records + (1 if r < n_blocks % n_records else 0) for r in range(n_records)]
    records = [SynthRecord(k * BLOCK_TICKS, start_utc=1_700_000_000.0 + 86400 * r,
                           data=dict.fromkeys(range(n_channels)))       # every channel stored; its samples are not held here
               for r, k in enumerate(per_record)]
    index: dict[tuple[int, int, int], tuple[int, float, float]] = {}
    off, g = len(BLOCKS_MAGIC), 0
    for ri, k in enumerate(per_record):
        for bi in range(k):
            for ci in range(n_channels):
                v = (g * 7 + ci) % variants
                index[(ri, bi, ci)] = (off, float(samples[ci][v].min()), float(samples[ci][v].max()))
                off += len(encoded[ci][v])
            g += 1
    blocks_size = off
    mp = build_map_stream(channels, records, tick_rate, index, blocks_size, 29)
    version = tagged("adichtion synthetic")

    def n_clusters(n: int) -> int:
        return max(1, math.ceil(n / cluster_size))

    first = {}
    cluster = 2
    for name, size in (("Version", len(version)), ("Map", len(mp)), ("Blocks_0", blocks_size)):
        first[name] = (cluster, cluster + n_clusters(size) - 1, size)
        cluster += n_clusters(size)

    def entry(name: str, f: int, size: int, last: int, typ: int) -> bytes:
        e = bytearray(ENTRY_SIZE)
        nm = name.encode("utf-16le")
        e[:len(nm)] = nm
        struct.pack_into("<qqq", e, 0x48, f, size, last)
        struct.pack_into("<ii", e, 0x88, 0, typ)
        return bytes(e)

    table = counted(3) + b"".join(entry(n, f, s, la, TYPE_STREAM) for n, (f, la, s) in first.items())
    root_cluster = cluster
    cluster += 1
    map_first = cluster
    epp = cluster_size // 8
    pages = math.ceil((cluster + 1) / epp)
    links = np.zeros((pages * epp, 2), dtype="<i4")
    for f, la, _s in list(first.values()) + [(root_cluster, root_cluster, 0)]:
        chain = np.arange(f, la + 1)
        links[chain[:-1], 0] = chain[1:]
        links[chain[1:], 1] = chain[:-1]
    hdr = bytearray(HEADER_SIZE)
    hdr[:len(CONTAINER_MAGIC)] = CONTAINER_MAGIC
    struct.pack_into("<7i", hdr, 0x80, 29, HEADER_SIZE, 131072, 0x7FFFFFFF, 0, 0, int(math.log2(cluster_size)))
    struct.pack_into("<qqq", hdr, 0x9C, pages * epp, -pages * epp, map_first)
    hdr[0xB8:0xB8 + ENTRY_SIZE] = entry("ADIRootStorage", root_cluster, len(table), root_cluster, TYPE_STORAGE)

    def pad(fh, n: int) -> None:
        fh.write(bytes(n_clusters(n) * cluster_size - n))

    with open(path, "wb") as fh:
        fh.write(hdr)
        for data in (version, mp):
            fh.write(data)
            pad(fh, len(data))
        fh.write(BLOCKS_MAGIC)
        g = 0
        for k in per_record:
            for _bi in range(k):
                fh.write(b"".join(encoded[ci][(g * 7 + ci) % variants] for ci in range(n_channels)))
                g += 1
        pad(fh, blocks_size)
        fh.write(table)
        pad(fh, len(table))
        fh.write(links.tobytes())
    return {"blocks": per_record, "variants": samples, "ticks": [r.ticks for r in records]}


# -- LabChart for Mac documents (docs/MAC_FORMAT.md) ------------------------------------------
@dataclass
class SynthMacChannel:
    """One channel of a synthetic LabChart for Mac document."""

    title: str
    decimation: int = 1                     # store every d-th tick; 0 = no data (a calculated channel)
    base_units: str = "V"                   # the range entry's units: "V" or "mV"
    full_scale: float = 10.24               # range x 1.024, in base_units
    units: Optional[tuple[str, float, float, bool]] = None   # (name <= 6 chars, slope, offset, switched on)
    calculation: str = ""                   # a calculated channel's menu label, e.g. "Arithmetic…"
    expression: str = ""                    # its Arithmetic expression
    raw_blocks: Sequence[tuple[int, int]] = ()        # (record, block) stored as raw float32
    no_minmax_blocks: Sequence[tuple[int, int]] = ()  # (record, block) whose index holds no min/max


@dataclass
class SynthMacRecord:
    """One LabChart block: ``data[c]`` holds channel ``c``'s ADC counts at its own
    rate (``ceil(ticks / d)`` values), None for a channel without data (in this block)."""

    ticks: int
    data: Sequence[Optional[np.ndarray]]
    start_unix: float                       # local wall-clock start, seconds since 1970
    comments: Sequence[tuple[int, int, str]] = ()   # (tick, 0-based channel or -1, text)
    marks: Sequence[int] = ()               # ticks of text-less kind-2 entries


def _ext80(v: float) -> bytes:
    """A float as a big-endian 80-bit IEEE extended (the inverse of ``macdoc.ext80``)."""
    if v == 0:
        return bytes(10)
    m, e = math.frexp(abs(v))                  # |v| = m * 2**e, 0.5 <= m < 1
    mant = int(m * 2.0**64)                    # explicit integer bit set
    se = (e - 1 + 16383) | (0x8000 if v < 0 else 0)
    return struct.pack(">HQ", se, mant)


def _mac_pstr(text: str, size: int, nbsp: bool = False) -> bytes:
    raw = (("\xa0" if nbsp else "") + text).encode("mac_roman")
    return (bytes([len(raw)]) + raw).ljust(size, b"\0")[:size]


def encode_mac_block(counts: np.ndarray, packed: bool = True) -> bytes:
    """One Mac sample block: 0x01 + PackBits of 32 MSB-first bit planes of
    sign-magnitude differences (big-endian bit order), or raw float32."""
    x = np.asarray(counts, dtype=np.int64)
    if not packed:
        return (x / 32768.0).astype(">f4").tobytes()
    d = np.diff(np.concatenate([[0], x]))
    sym = (2 * np.abs(d) + (d < 0)).astype(np.uint64)
    n = len(sym)
    padded = np.zeros(plane_bytes(n) * 8, dtype=np.uint64)
    padded[:n] = sym
    planes = b"".join(np.packbits(((padded >> np.uint64(31 - p)) & np.uint64(1)).astype(np.uint8),
                                  bitorder="big").tobytes() for p in range(32))
    return b"\x01" + packbits_encode(planes)


def write_mac_document(path, channels: Sequence[SynthMacChannel], records: Sequence[SynthMacRecord],
                       tick_rate: int = 4000, movies: Optional[dict[int, str]] = None) -> None:
    """Write a synthetic LabChart for Mac document with everything the reader
    uses: storage blocks (``Alc2``, ``mTim``), per-channel block indexes
    (``Map4``) and sample runs, ranges (``Gain``), units (``UntA``), comment lists,
    titles (``STR ``), settings (``Mcro``: the channel count, calculated channels),
    and the movie table (``CntD`` groups referenced from ``Cnt1``).  ``movies``
    maps a record to its movie file name; ``""`` writes the empty entry LabChart
    leaves when the capture kept no movie."""
    from .macchart import KEY_ARITH_EXPRESSION, KEY_CALCULATION, KEY_N_CHANNELS, KEY_TITLE, MAGIC as MAC_MAGIC
    from .macdoc import MAC_TO_UNIX, NO_MINMAX

    blocks = []                               # (record, start tick, ticks)
    for r, rec in enumerate(records):
        start = 0
        while start < rec.ticks:
            n = min(BLOCK_TICKS, rec.ticks - start)
            blocks.append((r, start, n))
            start += n
    body = bytearray(MAC_MAGIC + b"\xf0\x00\x01" + bytes(8))
    toc: list[tuple[str, int, int, int]] = []

    def add(typ: str, cid: int, data: bytes) -> int:
        off = len(body)
        body.extend(data)
        toc.append((typ, cid, off, len(data)))
        return off

    def cnt_item(tag: bytes, payload: bytes) -> bytes:
        return tag + struct.pack(">HII", 1, len(payload), 0) + payload

    movies = movies or {}
    cntd = bytearray()
    groups: dict[int, tuple[int, int]] = {}             # record -> (offset, size) of its CntD group
    for r in sorted(movies):
        name = movies[r]
        start = len(cntd)
        if name:
            cntd += cnt_item(b"ExQN", _mac_pstr(name, len(name.encode("mac_roman")) + 1))
        else:
            cntd += cnt_item(b"ExQN", b"\0") + cnt_item(b"ExQI", bytes(4))
        groups[r] = (start, len(cntd) - start)
    if cntd:
        add("CntD", 1, bytes(cntd))
    cnt1 = bytearray()
    for r in range(len(records)):
        ks = [k for k, b in enumerate(blocks) if b[0] == r]
        e = bytearray(44)
        struct.pack_into(">HH", e, 0, ks[0] + 1, ks[-1] + 1)
        if r in groups:
            struct.pack_into(">IIH", e, 16, groups[r][1], groups[r][0], 1)
        struct.pack_into(">H", e, 26, 1)
        cnt1 += e
    add("Cnt1", 1, bytes(cnt1))

    # comment lists, outside the table of contents (reached through Alc2)
    comment_ptr: dict[int, int] = {}
    number = 0
    for k, (r, start, n) in enumerate(blocks):
        rec = records[r]
        items = [(t - start, ch, text, 1) for t, ch, text in rec.comments if start <= t < start + n]
        items += [(t - start, -1, "", 2) for t in rec.marks if start <= t < start + n]
        if not items:
            continue
        comment_ptr[k] = len(body)
        head, texts = bytearray(struct.pack(">H", len(items))), bytearray()
        for tib, ch, text, kind in items:
            raw = text.encode("mac_roman")
            length = 3 + len(raw) if kind == 1 else 0
            if kind == 1:
                number += 1
            head += struct.pack(">IHIHiI", length, tib, 0, number if kind == 1 else 0,
                                -1 if ch < 0 else 1 << ch, kind)
            if kind == 1:
                texts += struct.pack(">IHB", length, 0, len(raw)) + raw
        body.extend(head + texts)

    t0 = records[0].start_unix if records else 0.0
    alc, mtim = bytearray(), bytearray()
    for k, (r, start, n) in enumerate(blocks):
        when = records[r].start_unix
        secs = int(math.floor(when))
        alc += struct.pack(">HHHII", n, r + 1, 14, start, secs + MAC_TO_UNIX) + struct.pack(">d", when - secs)
        alc += struct.pack(">H6xI", 1, comment_ptr.get(k, 0xFFFFFFFF))
        micros = int(round(1e9 + (when - t0) * 1e6 + start * 1e6 / tick_rate))
        mtim += struct.pack(">Qf", micros, 0.0)
    add("Alc2", 1, bytes(alc))
    add("CmtM", 1, bytes(8))

    gains: list[tuple[str, float]] = []
    units_list: list[tuple[str, float, float, bool]] = []
    gain_of, units_of = [], []
    for c in channels:
        g = (c.base_units, c.full_scale)
        if c.decimation and g not in gains:
            gains.append(g)
        gain_of.append(gains.index(g) + 1 if c.decimation else 0)
        if c.decimation and c.units is not None:
            units_list.append(c.units)
            units_of.append(len(units_list))
        else:
            units_of.append(0)
    unta = bytearray()
    for name, slope, offset, on in units_list:
        e = bytearray(130)
        struct.pack_into(">HHH", e, 0, 0x0205, 0, 0x0100 if on else 0)
        e[6:16], e[16:26] = _ext80(offset), _ext80(slope)
        e[26:34] = _mac_pstr(name, 8, nbsp=True)
        cal = ("0.0 V", f"{offset:g}", "1.0 V", f"{slope + offset:g}")
        for i, s in enumerate(cal):
            e[0x52 + 12 * i:0x52 + 12 * (i + 1)] = _mac_pstr(s, 12)
        unta += e
    add("UntA", 1, bytes(unta))
    gain = bytearray()
    for i, (base, fs) in enumerate(gains):
        gain += _mac_pstr(base, 34, nbsp=(base == "V")) + struct.pack(">dddd", fs, fs, 32767 / 32768, -32767 / 32768)
        gain += struct.pack(">HHH", 0, 3, i + 1)
    add("Gain", 1, bytes(gain))
    add("mTim", 1, bytes(mtim))
    add("vers", 1, bytes.fromhex("07008000"))
    add("vers", 2, bytes.fromhex("07208000"))
    add("vers", 100, bytes.fromhex("07208000"))

    for ci, c in enumerate(channels):
        entries = bytearray()
        for k, (r, start, n) in enumerate(blocks):
            if not c.decimation or records[r].data[ci] is None:
                entries += bytes(24)
                continue
            d = c.decimation
            data = np.asarray(records[r].data[ci], dtype=np.int64)
            x = data[-(-start // d): -(-(start + n) // d)]
            b = sum(1 for kk in range(k) if blocks[kk][0] == r)       # block number within the record
            packed = (r, b) not in c.raw_blocks
            blob = encode_mac_block(x, packed)
            off = len(body)
            body.extend(blob)
            if (r, b) in c.no_minmax_blocks:
                mx = mn = NO_MINMAX
            else:
                mx, mn = float(np.max(x)) / 32768.0, float(np.min(x)) / 32768.0
            entries += struct.pack(">IIffHHI", off, len(blob), mx, mn, gain_of[ci], 19 if packed else 16,
                                   units_of[ci] << 16 | (d if d > 1 else 0))
        add("Map4", ci + 1, bytes(entries))

    props = bytearray(b"\x00\x01" + struct.pack(">HIh", KEY_N_CHANNELS, 0, len(channels)))   # int16, document level
    for ci, c in enumerate(channels):
        def prop(key: int, text: str, trailer: bytes = b"") -> bytes:
            raw = text.encode("mac_roman") + trailer
            return b"\x00\x08" + struct.pack(">HI", key, ci + 1) + bytes([len(raw)]) + raw
        props += prop(KEY_TITLE, c.title)
        if c.calculation:
            props += prop(KEY_CALCULATION, c.calculation)
        if c.expression:
            props += prop(KEY_ARITH_EXPRESSION, c.expression, b"\x01")
    add("Mcro", 30001, bytes(props))
    for ci, c in enumerate(channels):
        add("STR ", 1100 + ci, _mac_pstr(c.title, len(c.title.encode("mac_roman")) + 1))

    table = b"".join(typ.encode("latin-1") + struct.pack(">HII", cid, off, ln) for typ, cid, off, ln in toc)
    struct.pack_into(">II", body, 24, len(body), len(table))
    with open(path, "wb") as fh:
        fh.write(bytes(body) + table)


def _atom(typ: bytes, *parts: bytes) -> bytes:
    body = b"".join(parts)
    return struct.pack(">I", 8 + len(body)) + typ + body


def write_labchart_movie(path, frame_durations: Sequence[int], stamps_us: Sequence[int], timescale: int = 600,
                         frame_bytes: int = 32, per_chunk: int = 3, co64: bool = False,
                         sync_track: bool = True) -> None:
    """Write a QuickTime movie with the layout LabChart for Mac's video capture uses
    (``adichtion.qtmovie``): ``wide``, an ``mdat`` with the frames (``frame_bytes`` of
    filler each: nothing decodes them), a second small ``mdat`` with the sync samples,
    then the ``moov`` with a video track and the "Synchronisation track" holding one
    big-endian uint64 capture stamp (µs) per frame.  ``per_chunk`` frames and stamps go
    into a chunk; ``co64`` writes 64-bit chunk offsets."""
    durations = [int(d) for d in frame_durations]
    n = len(durations)
    stamps = [int(s) for s in stamps_us]
    body = bytearray(_atom(b"wide"))
    frames_at = len(body) + 8
    body += _atom(b"mdat", bytes(frame_bytes * n))
    body += _atom(b"wide")
    sync_at = len(body) + 8
    body += _atom(b"mdat", b"".join(struct.pack(">Q", s) for s in stamps))
    total = sum(durations)

    def stts(ds: list[int]) -> bytes:
        runs: list[list[int]] = []
        for d in ds:
            if runs and runs[-1][1] == d:
                runs[-1][0] += 1
            else:
                runs.append([1, d])
        return _atom(b"stts", struct.pack(">II", 0, len(runs)), *(struct.pack(">II", c, d) for c, d in runs))

    def table(first: int, size: int, handler: bytes, name: str = "") -> bytes:
        chunks = [first + k * per_chunk * size for k in range(-(-n // per_chunk))]
        stsc = _atom(b"stsc", struct.pack(">II", 0, 2 if n % per_chunk else 1), struct.pack(">III", 1, per_chunk, 1),
                     *([struct.pack(">III", len(chunks), n % per_chunk, 1)] if n % per_chunk else []))
        if co64:
            stco = _atom(b"co64", struct.pack(">II", 0, len(chunks)), *(struct.pack(">Q", c) for c in chunks))
        else:
            stco = _atom(b"stco", struct.pack(">II", 0, len(chunks)), *(struct.pack(">I", c) for c in chunks))
        stbl = _atom(b"stbl", _atom(b"stsd", struct.pack(">II", 0, 0)), stts(durations), stsc,
                     _atom(b"stsz", struct.pack(">III", 0, size, n)), stco)
        mdia = _atom(b"mdia", _atom(b"mdhd", struct.pack(">IIIII", 0, 0, 0, timescale, total), bytes(4)),
                     _atom(b"hdlr", struct.pack(">I", 0), b"mhlr", handler, bytes(12), bytes([len(name)]) + name.encode()),
                     _atom(b"minf", stbl))
        edts = _atom(b"edts", _atom(b"elst", struct.pack(">II", 0, 1), struct.pack(">IiI", total, 0, 0x10000)))
        udta = [_atom(b"udta", _atom(b"name", name.encode("mac_roman")))] if name else []
        return _atom(b"trak", _atom(b"tkhd", bytes(84)), edts, mdia, *udta)

    tracks = [table(frames_at, frame_bytes, b"vide")]
    if sync_track:
        tracks.append(table(sync_at, 8, b"gnrc", "Synchronisation track"))
    mvhd = _atom(b"mvhd", struct.pack(">IIIII", 0, 0, 0, timescale, total), bytes(80))
    body += _atom(b"moov", mvhd, *tracks)
    with open(path, "wb") as fh:
        fh.write(bytes(body))


def add_labchart_sync_track(path, stamps_us: Sequence[int]) -> None:
    """Give a QuickTime movie whose ``moov`` is its last atom (FFmpeg's default, e.g. from
    OpenCV's writer) LabChart for Mac's "Synchronisation track": one uint64 capture stamp
    (µs) per video frame, with the video track's frame durations, in a new ``mdat``
    written where the ``moov`` was (the video's chunk offsets stay valid)."""
    data = open(path, "rb").read()
    off, moov = 0, None
    while off + 8 <= len(data):
        size, typ = struct.unpack_from(">I4s", data, off)
        hdr = 8
        if size == 1:
            size, hdr = struct.unpack_from(">Q", data, off + 8)[0], 16
        elif size == 0:
            size = len(data) - off
        if typ == b"moov":
            moov = (off, hdr, size)
        off += size
    if moov is None or moov[0] + moov[2] != len(data):
        raise ValueError("the movie's moov atom is not its last atom")
    m_off, m_hdr, m_size = moov
    body = data[m_off + m_hdr:m_off + m_size]
    from .qtmovie import _atoms, _find                       # the reader's own atom walker
    video = None
    for typ, b, e in _atoms(body, 0, len(body)):
        if typ != b"trak":
            continue
        hdlr = _find(body, b, e, [b"mdia", b"hdlr"])
        if hdlr is not None and body[hdlr[0] + 8:hdlr[0] + 12] == b"vide":
            video = (b, e)
    if video is None:
        raise ValueError("no video track")
    stbl = _find(body, *video, [b"mdia", b"minf", b"stbl"])
    stts = _find(body, *stbl, [b"stts"])
    stsz = _find(body, *stbl, [b"stsz"])
    mdhd = _find(body, *video, [b"mdia", b"mdhd"])
    n = struct.unpack_from(">I", body, stsz[0] + 8)[0]
    if len(stamps_us) != n:
        raise ValueError(f"{len(stamps_us)} stamps for {n} frames")
    timescale, duration = struct.unpack_from(">II", body, mdhd[0] + 12) if body[mdhd[0]] == 0 else \
        struct.unpack_from(">IQ", body, mdhd[0] + 20)
    stts_atom = body[stts[0] - 8:stts[1]]
    samples_at = m_off + 8
    identity = struct.pack(">9I", 0x10000, 0, 0, 0, 0x10000, 0, 0, 0, 0x40000000)
    tkhd = _atom(b"tkhd", struct.pack(">IIIIII", 1, 0, 0, 99, 0, duration), bytes(8),
                 struct.pack(">HHHH", 0, 0, 0, 0), identity, struct.pack(">II", 0, 0))
    stbl_atom = _atom(b"stbl", _atom(b"stsd", struct.pack(">II", 0, 1), struct.pack(">I4s6xH", 16, bytes(4), 1)),
                      stts_atom, _atom(b"stsc", struct.pack(">IIIII", 0, 1, 1, n, 1)),
                      _atom(b"stsz", struct.pack(">III", 0, 8, n)), _atom(b"stco", struct.pack(">III", 0, 1, samples_at)))
    trak = _atom(b"trak", tkhd, _atom(b"mdia",
                                      _atom(b"mdhd", struct.pack(">IIIII", 0, 0, 0, timescale, duration), bytes(4)),
                                      _atom(b"hdlr", struct.pack(">I", 0), b"mhlr", b"gnrc", bytes(12), b"\x00"),
                                      _atom(b"minf", _atom(b"gmhd", _atom(b"gmin", bytes(16))), stbl_atom)),
                 _atom(b"udta", _atom(b"name", b"Synchronisation track")))
    mdat = _atom(b"mdat", b"".join(struct.pack(">Q", int(s)) for s in stamps_us))
    with open(path, "wb") as fh:
        fh.write(data[:m_off] + mdat + _atom(b"moov", body + trak))
