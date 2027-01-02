"""Sample data layer: the ``Blocks_0`` stream.

The stream is a 4-byte magic (``55 55 03 aa``) followed by a chain of
*sub-blocks*.  A sub-block holds the samples of one channel for one 16000-tick
block of one record; sub-blocks are stored block-major (block 0: channel 1,
channel 2, ...; block 1: ...).

Sub-block header (16 bytes)::

    int32 n        the sub-block occupies n + 4 bytes in total
    int32 check    0 for packed sub-blocks, a checksum(?) for unpacked ones
    int32 -n       redundant length (self-check)
    int32 flags    0x100 | FLAG_32BIT | FLAG_PACKED | FLAG_UNPACKED

followed by the *body* (``n - 12`` bytes).  For packed sub-blocks the body
starts with ``int32 raw_size`` (= samples * bytes per sample) and continues
with the PackBits-compressed bit planes; for unpacked sub-blocks the body is
the little-endian sample array itself.  Unpacked sub-blocks do *not* carry
FLAG_32BIT even for float32 channels: their data type is the channel's
(:class:`SubBlockIndex` fixes this up from the Map stream or from the
channel's packed sub-blocks).

Bit-plane coding (see ``docs/FORMAT.md`` for the full description):

* the buffer holds P planes of ``4 * ceil(samples / 32)`` bytes; plane p holds
  bit p of the per-sample symbol, sample i at bit ``i % 8`` of byte ``i // 8``;
* int16 channels: P = 17, symbol = ``2 * |d| + (d < 0)`` where ``d`` is the
  difference to the previous sample (the first sample is stored as-is);
* float32 channels: P = 32, symbol = IEEE-754 bit pattern of a float32
  *difference* to the previous sample (the first sample of the block is
  stored as-is), planes stored from bit 31 down to bit 0, and the samples
  of every 32-sample word in *reverse* order (sample ``32k + j`` sits at bit
  ``31 - j`` of word ``k``).  A float32 block is therefore self-contained.

All decoders are pure numpy and stateless; :class:`SubBlockIndex` maps the
sub-blocks of a file to ``(record, block, channel)`` without decoding anything.
A channel sampled below the tick rate fills blocks of its own (16000 of its own
samples, the last shorter; ``docs/FORMAT.md`` §4.4), so a block number is the
channel's own, which for a channel at the tick rate is the record's.
"""
from __future__ import annotations

from .errors import AdichtionError

import math
import struct
from dataclasses import dataclass, replace
from typing import Iterator, Mapping, Optional, Sequence

import numpy as np

MAGIC = bytes.fromhex("555503aa")
HEADER_SIZE = 16
BLOCK_TICKS = 16000

FLAG_32BIT = 0x1
FLAG_PACKED = 0x4
FLAG_BASE = 0x100
FLAG_UNPACKED = 0x80000000

INT16_PLANES = 17
FLOAT32_PLANES = 32
WORD_SAMPLES = 32  # samples per 32-bit word of a bit plane


class BlocksFormatError(AdichtionError):
    pass


@dataclass(frozen=True)
class SubBlock:
    """Location of one sub-block inside the ``Blocks_0`` stream (nothing decoded)."""

    index: int          # running index in the stream
    offset: int         # offset of the 16-byte header within the stream
    body_offset: int    # offset of the body (after the header)
    body_size: int
    flags: int
    n_samples: int

    @property
    def is_float(self) -> bool:
        return bool(self.flags & FLAG_32BIT)

    @property
    def is_packed(self) -> bool:
        return bool(self.flags & FLAG_PACKED) and not (self.flags & FLAG_UNPACKED)

    @property
    def dtype(self) -> str:
        return "float32" if self.is_float else "int16"

    @property
    def sample_size(self) -> int:
        return 4 if self.is_float else 2


# -- stream walking ------------------------------------------------------------
def iter_subblocks(stream: bytes | memoryview) -> Iterator[SubBlock]:
    """Walk the sub-block chain of a ``Blocks_0`` stream (headers only)."""
    view = memoryview(stream)
    try:                # release the view even when the walk fails: it may be a window on a mapping
        if bytes(view[:4]) != MAGIC:
            raise BlocksFormatError("Blocks stream does not start with 55 55 03 aa")
        pos = 4
        idx = 0
        total = len(view)
        while pos + HEADER_SIZE <= total:
            n, _check, negn, flags = struct.unpack_from("<iiii", view, pos)
            if negn != -n or n < 12:
                raise BlocksFormatError(f"bad sub-block header at stream offset {pos}")
            body_offset = pos + HEADER_SIZE
            body_size = n - 12
            ssize = 4 if flags & FLAG_32BIT else 2
            if flags & FLAG_PACKED and not flags & FLAG_UNPACKED:
                if body_offset + 4 > total:
                    raise BlocksFormatError(f"the sub-block at stream offset {pos} is cut short")
                raw, = struct.unpack_from("<i", view, body_offset)
                if raw < 0:
                    raise BlocksFormatError(f"the sub-block at stream offset {pos} has a negative size ({raw})")
                n_samples = raw // ssize
            else:
                n_samples = body_size // ssize
            yield SubBlock(index=idx, offset=pos, body_offset=body_offset, body_size=body_size,
                           flags=flags, n_samples=n_samples)
            idx += 1
            pos += n + 4
    finally:
        view.release()


# -- PackBits ------------------------------------------------------------------
def packbits_decode(src: bytes | memoryview) -> bytes:
    """PackBits as LabChart writes it: header ``k``: 0..127 copy ``k+1`` literal
    bytes, 128..255 repeat the next byte ``257-k`` times.  Unlike Apple's
    TN1023, ``k = 128`` is *not* a no-op but a run of 129 (a signed count of
    -128 -> ``1 - n`` repeats); LabChart emits it, and treating it as a no-op
    loses 129 bytes and corrupts the upper bit planes of the block."""
    src = bytes(src)
    out: list[bytes] = []
    add = out.append
    i, n = 0, len(src)
    while i < n:
        k = src[i]
        if k < 128:
            j = i + k + 2
            add(src[i + 1:j])
            i = j
        else:
            add(src[i + 1:i + 2] * (257 - k))
            i += 2
    return b"".join(out)


def packbits_encode(data: bytes) -> bytes:
    """Straightforward PackBits encoder (used by the test-suite writer)."""
    out = bytearray()
    i, n = 0, len(data)
    while i < n:
        # run?
        run = 1
        while i + run < n and run < 128 and data[i + run] == data[i]:
            run += 1
        if run >= 3:
            out.append(257 - run)
            out.append(data[i])
            i += run
            continue
        # literal until the next run of >= 3 or 128 bytes
        j = i
        while j < n and j - i < 128:
            if j + 2 < n and data[j] == data[j + 1] == data[j + 2]:
                break
            j += 1
        out.append(j - i - 1)
        out += data[i:j]
        i = j
    return bytes(out)


# -- bit planes ----------------------------------------------------------------
def plane_bytes(n_samples: int) -> int:
    return 4 * ((n_samples + 31) // 32)


def unpack_planes(buf: bytes, n_planes: int, n_samples: int, word_reversed: bool = False) -> np.ndarray:
    """Return an ``(n_planes, n_samples)`` uint8 array of bits.  Plane order is
    the storage order (the caller decides what plane 0 means).  With
    ``word_reversed`` sample ``32k + j`` is read from bit ``31 - j`` of the
    k-th little-endian 32-bit word (the float32 convention), otherwise from
    bit ``j`` (the int16 convention)."""
    pb = plane_bytes(n_samples)
    if len(buf) % n_planes == 0 and len(buf) // n_planes != pb:
        pb = len(buf) // n_planes  # trust the buffer if the padding rule ever differs
    need = n_planes * pb
    if len(buf) < need:
        buf = buf + bytes(need - len(buf))
    planes = np.frombuffer(buf, dtype=np.uint8, count=need).reshape(n_planes, pb)
    bits = np.unpackbits(planes, axis=1, bitorder="little")
    if word_reversed:
        n_words = bits.shape[1] // WORD_SAMPLES
        bits = bits[:, : n_words * WORD_SAMPLES].reshape(n_planes, n_words, WORD_SAMPLES)[:, :, ::-1].reshape(n_planes, -1)
    if bits.shape[1] < n_samples:   # the buffer's own plane size is too small for the sample count
        raise BlocksFormatError(f"{n_planes} bit planes of {pb} bytes cannot hold {n_samples} samples")
    return bits[:, :n_samples]


def _plane_matrix(buf: bytes, n_planes: int, n_samples: int, word_reversed: bool = False) -> np.ndarray:
    """The ``(n_planes, bytes)`` of a buffer by the rules of :func:`unpack_planes`: its own plane size where that
    differs, zeros where it is cut short, whole words only for the float32 convention, and the same error when the
    planes are too small for the samples."""
    pb = plane_bytes(n_samples)
    if len(buf) % n_planes == 0 and len(buf) // n_planes != pb:
        pb = len(buf) // n_planes
    need = n_planes * pb
    if len(buf) < need:
        buf = buf + bytes(need - len(buf))
    planes = np.frombuffer(buf, dtype=np.uint8, count=need).reshape(n_planes, pb)
    if word_reversed:
        planes = planes[:, : pb // 4 * 4]
    if planes.shape[1] * 8 < n_samples:
        raise BlocksFormatError(f"{n_planes} bit planes of {pb} bytes cannot hold {n_samples} samples")
    return planes


def _transpose_bits(planes: np.ndarray) -> np.ndarray:
    """``(8 g, bytes)`` bit planes to ``(g, 8 * bytes)`` bytes: byte ``i`` of row ``r`` holds the bits that planes
    ``8 r`` to ``8 r + 7`` have for sample ``i``, the first plane in the lowest bit.  Eight bytes at a time, as an 8 x 8
    bit matrix in a 64-bit word that is transposed by three rounds of exchanging bits (Hacker's Delight, 7-3): a tenth
    of the time of unpacking every bit to a byte and shifting it into place."""
    g, pb = planes.shape[0] // 8, planes.shape[1]
    x = np.array(planes.reshape(g, 8, pb).transpose(0, 2, 1), order="C").view("<u8")[..., 0]
    for shift, mask in ((7, 0x00AA00AA00AA00AA), (14, 0x0000CCCC0000CCCC), (28, 0x00000000F0F0F0F0)):
        k = np.uint64(shift)
        t = x >> k
        t ^= x
        t &= np.uint64(mask)
        x ^= t
        t <<= k
        x ^= t
    return x.view(np.uint8)


def decode_int16_planes(buf: bytes, n_samples: int) -> np.ndarray:
    """Decode a 17-plane sign-magnitude delta buffer to int16 counts (as int32)."""
    planes = _plane_matrix(buf, INT16_PLANES, n_samples)
    low = _transpose_bits(planes[:16])
    sym = np.empty((low.shape[1], 2), dtype=np.uint8)
    sym[:, 0], sym[:, 1] = low[0], low[1]
    m = sym.view("<u2")[:, 0].astype(np.uint16)         # planes 0 to 15: the sign, and the magnitude less its top bit
    negative = m & np.uint16(1)
    m >>= np.uint16(1)
    if planes[16].any():                                # a step of 32768 or more: rare
        m |= np.unpackbits(planes[16], bitorder="little").astype(np.uint16) << np.uint16(15)
    m ^= np.uint16(0) - negative                        # two's complement where the sign is set
    m += negative
    return np.cumsum(m[:n_samples], dtype=np.uint16).view(np.int16).astype(np.int32)       # int16 arithmetic wraps


def decode_float32_deltas(buf: bytes, n_samples: int) -> np.ndarray:
    """Decode a 32-plane buffer to the stored float32 differences."""
    planes = _plane_matrix(buf, FLOAT32_PLANES, n_samples, word_reversed=True)
    words = planes.shape[1] // 4
    # plane 31 is stored first, and the samples of a word run from its top bit down: with the planes and the bytes of
    # every word turned round, only the order within each byte is left, which is the order of the transposed rows
    turned = planes.reshape(FLOAT32_PLANES, words, 4)[::-1, :, ::-1].reshape(FLOAT32_PLANES, words * 4)
    rows = _transpose_bits(turned).view("<u8").byteswap().view(np.uint8)
    out = np.empty((rows.shape[1], 4), dtype=np.uint8)
    for k in range(4):
        out[:, k] = rows[k]
    return out.view("<f4")[:n_samples, 0].astype(np.float32, copy=False)


def decode_float32(deltas: np.ndarray, prev_last: float = 0.0) -> np.ndarray:
    """Turn stored float32 differences into sample values: a running sum in
    float32 arithmetic, as LabChart does it (the values are bit-exact to the
    stored block minima/maxima).  ``prev_last`` is accepted for backwards
    compatibility and ignored: a block starts with its first sample stored
    as-is."""
    return np.cumsum(deltas.astype(np.float32), dtype=np.float32)


# -- sub-block decoding ----------------------------------------------------------
def decode_subblock(body: bytes | memoryview, sb: SubBlock, prev_last: float = 0.0) -> np.ndarray:
    """Decode one sub-block.  Returns int32 counts (int16 channels) or float32."""
    body = bytes(body)
    if not sb.is_packed:
        width = 4 if sb.is_float else 2
        if len(body) < sb.n_samples * width:
            raise BlocksFormatError(f"sub-block {sb.index}: {len(body)} bytes for {sb.n_samples} unpacked samples")
        arr = np.frombuffer(body, dtype="<f4" if sb.is_float else "<i2", count=sb.n_samples)
        return arr.astype(np.float32) if sb.is_float else arr.astype(np.int32)
    planes = FLOAT32_PLANES if sb.is_float else INT16_PLANES
    # PackBits expands at most 2 bytes into 129, so a sample count the body cannot hold is damage, found
    # before anything the size of that count is allocated
    if sb.n_samples < 0 or planes * plane_bytes(sb.n_samples) > 65 * len(body) + 129:
        raise BlocksFormatError(f"sub-block {sb.index}: {len(body)} packed bytes cannot hold {sb.n_samples} samples")
    buf = packbits_decode(body[4:])
    if sb.is_float:
        return decode_float32(decode_float32_deltas(buf, sb.n_samples), prev_last)
    return decode_int16_planes(buf, sb.n_samples)


# -- mapping sub-blocks to records/blocks/channels --------------------------------
@dataclass(frozen=True)
class OwnBlocks:
    """The blocks of their own of a channel sampled below the tick rate in one record (``docs/FORMAT.md``
    §4.4), as the Map stream's block index gives them: the sub-blocks in block order, the samples of each
    as the block index counts them (such a channel counts ticks at its own rate) and ``rate`` = ``(its rate,
    the record's tick rate)`` in Hz."""

    subblocks: tuple[SubBlock, ...]
    ticks: tuple[int, ...]
    rate: tuple[int, int]


class SubBlockIndex:
    """Maps ``(record, block, channel)`` to sub-blocks, ``block`` being the channel's own block number: the
    record's for a channel on the record's blocks (16000 ticks each, the last shorter; one sub-block per
    block), a count of its own for a channel sampled below the tick rate, which fills blocks of its own
    samples (``docs/FORMAT.md`` §4.4).

    ``subblocks`` are the sub-blocks of the channels on the record's blocks in the order record, block,
    channel, and ``blocks_per_record`` gives the tick count of every block of every record (from the Map
    stream).  Without ``own`` the channel count is derived: the number of sub-blocks must be
    ``n_channels * total_blocks``.  That order is the chain's own when every channel is on the record's
    blocks (FORMAT.md §4), and the scan fallback passes the walk of the chain.  ``own`` gives the blocks of
    their own by ``(record, channel)``, and ``present`` the channels each record stores where a record can leave
    some out (FORMAT.md §3.4), both with ``n_channels``; with either, :attr:`subblocks` is every sub-block in
    stream order (sorted by offset), each numbered by its place there.
    """

    def __init__(self, subblocks: Sequence[SubBlock], blocks_per_record: Sequence[Sequence[int]],
                 channel_dtypes: Optional[Sequence[str]] = None,
                 own: Optional[Mapping[tuple[int, int], OwnBlocks]] = None, n_channels: Optional[int] = None,
                 present: Optional[Sequence[Sequence[int]]] = None):
        self.subblocks = list(subblocks)
        self.blocks_per_record = [list(b) for b in blocks_per_record]
        total_blocks = sum(len(b) for b in self.blocks_per_record)
        # the channels with blocks of their own: sub-blocks, block lengths, (rate, tick rate) in lowest terms
        self._own_subs: dict[tuple[int, int], list[SubBlock]] = {}
        self._own_ticks: dict[tuple[int, int], tuple[int, ...]] = {}
        self._own_rate: dict[tuple[int, int], tuple[int, int]] = {}
        self._grid = self.subblocks                         # the channels on the record's blocks
        # with own or a channel left out: a channel's column among them (-1: blocks of its own, -2: not stored in the
        # record), how many there are per record, and the first record that stores each channel
        self._column: Optional[list[list[int]]] = None
        self._stride: Optional[list[int]] = None
        self._first: Optional[list[Optional[int]]] = None
        # ``present``: the channels each record stores; a record may leave slots inactive or unlisted
        absent = present is not None and any(set(range(n_channels or 0)) - set(chs) for chs in present)
        if own or absent:
            self._take_own_blocks(own or {}, n_channels, total_blocks, present)
        else:
            if total_blocks == 0 or len(self.subblocks) % total_blocks:
                raise BlocksFormatError(
                    f"{len(self.subblocks)} sub-blocks cannot be divided over {total_blocks} blocks")
            self.n_channels = len(self.subblocks) // total_blocks
        # first sub-block index of every record
        self._record_base: list[int] = []
        base = 0
        for r, blocks in enumerate(self.blocks_per_record):
            self._record_base.append(base)
            base += len(blocks) * (self.n_channels if self._stride is None else self._stride[r])
        if own or absent:
            if len(self._grid) != base:
                raise BlocksFormatError(f"{len(self._grid)} sub-blocks for {base} blocks of the channels "
                                        f"at the tick rate")
            self._number_in_stream_order()
        self._fix_unpacked_dtypes(channel_dtypes)
        self._check_sample_counts()

    def _take_own_blocks(self, own: Mapping[tuple[int, int], OwnBlocks], n_channels: Optional[int],
                         total_blocks: int, present: Optional[Sequence[Sequence[int]]] = None) -> None:
        n_own = sum(len(ob.subblocks) for ob in own.values())
        if total_blocks == 0:
            raise BlocksFormatError(f"{len(self.subblocks) + n_own} sub-blocks cannot be divided over 0 blocks")
        if not n_channels or n_channels < 1:
            raise BlocksFormatError("blocks of their own need the channel count")
        self.n_channels = n_channels
        n_records = len(self.blocks_per_record)
        for (r, ch), ob in own.items():
            rate, tick_rate = (int(v) for v in ob.rate)
            if not (0 <= r < n_records and 0 <= ch < n_channels) or not 0 < rate < tick_rate \
                    or len(ob.ticks) != len(ob.subblocks):
                raise BlocksFormatError(f"record {r} channel {ch}: {len(ob.subblocks)} sub-blocks at {rate} Hz "
                                        f"(tick rate {tick_rate} Hz) for {len(ob.ticks)} blocks")
            g = math.gcd(rate, tick_rate)
            self._own_rate[(r, ch)] = (rate // g, tick_rate // g)
            self._own_ticks[(r, ch)] = tuple(int(t) for t in ob.ticks)
            self._own_subs[(r, ch)] = list(ob.subblocks)
        self._column, self._stride = [], []
        for r in range(n_records):
            column, k = [], 0
            stored = set(range(n_channels)) if present is None else set(present[r])
            for ch in range(n_channels):
                if ch not in stored:
                    column.append(-2)               # not stored in this record
                elif (r, ch) in self._own_rate:
                    column.append(-1)
                else:
                    column.append(k)
                    k += 1
            self._column.append(column)
            self._stride.append(k)
        self._first = [next((r for r in range(n_records) if self._column[r][ch] != -2), None) for ch in range(n_channels)]

    def _number_in_stream_order(self) -> None:
        """:attr:`subblocks` becomes every sub-block in stream order, each numbered by its place there (the cache
        key, and how a fix finds it).  Where LabChart puts a channel's blocks of its own in the chain is not known
        (the one such file reported was read through its block index), so the order of the offsets is taken."""
        stream = sorted(self._grid + [sb for subs in self._own_subs.values() for sb in subs], key=lambda sb: sb.offset)
        if any(sb.index != k for k, sb in enumerate(stream)):
            renumbered: dict[int, SubBlock] = {}
            for k, sb in enumerate(stream):
                renumbered.setdefault(id(sb), replace(sb, index=k))
            self._grid = [renumbered[id(sb)] for sb in self._grid]
            self._own_subs = {key: [renumbered[id(sb)] for sb in subs] for key, subs in self._own_subs.items()}
            stream = [renumbered[id(sb)] for sb in stream]
        self.subblocks = stream

    def _fix_unpacked_dtypes(self, channel_dtypes: Optional[Sequence[str]]) -> None:
        """Unpacked sub-blocks carry no 32-bit flag; give them the data type of
        their channel (from the Map stream, else from the channel's packed
        sub-blocks) so that ``n_samples`` and ``is_float`` are right."""
        for ch in range(self.n_channels):
            if channel_dtypes is not None and ch < len(channel_dtypes):
                is_float = channel_dtypes[ch] == "float32"
            else:
                packed = [sb for r in range(len(self.blocks_per_record))
                          for sb in self.channel_subblocks(r, ch) if sb.is_packed]
                if not packed:
                    continue
                is_float = packed[0].is_float
            if not is_float:
                continue
            for r in range(len(self.blocks_per_record)):
                for b in range(self.n_blocks(r, ch)):
                    sb = self.get(r, b, ch)
                    if not sb.is_packed and not sb.is_float:
                        self._put(r, b, ch, replace(sb, flags=sb.flags | FLAG_32BIT, n_samples=sb.body_size // 4))

    def _put(self, record: int, block: int, channel: int, new: SubBlock) -> None:
        """Put ``new`` in the place of the sub-block :meth:`get` gives for ``(record, block, channel)``."""
        if self._column is None:
            self.subblocks[self._record_base[record] + block * self.n_channels + channel] = new
            return
        column = self._column[record][channel]
        if column < 0:
            self._own_subs[(record, channel)][block] = new
        else:
            self._grid[self._record_base[record] + block * self._stride[record] + column] = new
        self.subblocks[new.index] = new                 # numbered by its place in the stream

    def _check_sample_counts(self) -> None:
        for r, blocks in enumerate(self.blocks_per_record):
            for b, ticks in enumerate(blocks):
                for ch in range(self.n_channels):
                    if self._column is not None and self._column[r][ch] < 0:
                        continue
                    sb = self.get(r, b, ch)
                    if sb.n_samples % ticks and ticks % sb.n_samples:
                        raise BlocksFormatError(
                            f"record {r} block {b} channel {ch}: {sb.n_samples} samples for {ticks} ticks")
            if self._own_ticks:
                # a block of its own holds exactly the samples its entry in the block index counts
                for ch in range(self.n_channels):
                    key = (r, ch)
                    for b, (sb, n) in enumerate(zip(self._own_subs.get(key, ()), self._own_ticks.get(key, ()))):
                        if sb.n_samples != n:
                            raise BlocksFormatError(f"record {r} block {b} channel {ch}: {sb.n_samples} samples "
                                                    f"where the block index counts {n}")

    def get(self, record: int, block: int, channel: int) -> Optional[SubBlock]:
        """The sub-block of the channel's ``block``-th block in ``record``; None for a channel the record leaves out."""
        if self._column is None:
            return self.subblocks[self._record_base[record] + block * self.n_channels + channel]
        column = self._column[record][channel]
        if column == -2:
            return None
        if column < 0:
            return self._own_subs[(record, channel)][block]
        return self._grid[self._record_base[record] + block * self._stride[record] + column]

    def channel_subblocks(self, record: int, channel: int) -> list[SubBlock]:
        return [self.get(record, b, channel) for b in range(self.n_blocks(record, channel))]

    def n_blocks(self, record: int, channel: int) -> int:
        """The channel's blocks in ``record``: the record's, its own count for a channel below the tick rate, 0 for a
        channel the record leaves out."""
        if self._column is not None and self._column[record][channel] < 0:
            return len(self._own_subs.get((record, channel), ()))
        return len(self.blocks_per_record[record])

    def has_own_blocks(self, record: int, channel: int) -> bool:
        """True for a channel sampled below the tick rate, whose blocks are its own, not the record's."""
        return self._column is not None and self._column[record][channel] == -1

    def is_stored(self, record: int, channel: int) -> bool:
        """False for a slot the record leaves inactive or does not list: it holds no samples there."""
        return self._column is None or self._column[record][channel] != -2

    def first_record(self, channel: int) -> Optional[int]:
        """The first record that stores the channel; None when no record does (a slot that is never used)."""
        if not 0 <= channel < self.n_channels:
            return None
        return 0 if self._first is None else self._first[channel]

    def any_own_blocks(self) -> bool:
        """Whether any channel has blocks of its own in any record (the per-record questions can then be skipped)."""
        return bool(self._own_rate)

    def _own(self, record: int, channel: int) -> Optional[tuple[int, int]]:
        """``(rate, tick rate)`` in lowest terms for a channel with blocks of its own in ``record``, else None."""
        return self._own_rate.get((record, channel)) if self._own_rate else None

    def channel_dtype(self, channel: int) -> str:
        """``"float32"`` if any sub-block of the channel is 32-bit, else ``"int16"``; ``"none"`` for a channel no
        record stores (decided once per channel: the sub-blocks do not change after opening)."""
        memo = self.__dict__.setdefault("_dtype_memo", {})
        if channel not in memo:
            memo[channel] = "int16" if self.has_data(channel) else "none"
            for r in range(len(self.blocks_per_record)):
                if any(self.get(r, b, channel).is_float for b in range(self.n_blocks(r, channel))):
                    memo[channel] = "float32"
                    break
        return memo[channel]

    def samples_per_tick(self, record: int, channel: int) -> float:
        """Sampling rate of the channel relative to the record's tick rate."""
        if self._own_rate:                      # (spelt out: this and the next run for every curve and read)
            own = self._own_rate.get((record, channel))
            if own is not None:
                return own[0] / own[1]
        blocks = self.blocks_per_record[record]
        if not self.is_stored(record, channel):
            return 0.0
        if not blocks:
            return 1.0
        sb = self.get(record, 0, 0 if self.n_channels == 0 else channel)
        return sb.n_samples / blocks[0]

    def stored_samples(self, record: int, channel: int) -> int:
        """The samples the channel's sub-blocks in ``record`` hold."""
        return sum(sb.n_samples for sb in self.channel_subblocks(record, channel))

    def tick_to_sample(self, record: int, channel: int, tick: int) -> int:
        """Number of the channel's samples before ``tick``.  On the record's blocks: the tick times the
        samples per tick, rounded (as before; every such channel of the files seen has one sample per tick).
        With blocks of its own, at ``rate`` against the tick rate: sample *k* is taken at tick
        ``k * tick_rate / rate`` (as in a LabChart for Mac document, ``docs/MAC_FORMAT.md`` §4; inferred,
        FORMAT.md §4.4), so the samples before ``tick`` number ``ceil(tick * rate / tick_rate)``, never more than
        are stored (such a channel can end a few samples short of the record)."""
        own = self._own_rate.get((record, channel)) if self._own_rate else None
        if own is None:
            return int(round(tick * self.samples_per_tick(record, channel)))
        num, den = own
        return max(0, min(-(-int(tick) * num // den), int(self.sample_bounds(record, channel)[-1])))

    def sample_bounds(self, record: int, channel: int) -> np.ndarray:
        """The first sample of each of the channel's blocks in ``record`` and the end of the last (int64,
        ``n_blocks + 1`` values, so a single 0 for a channel the record leaves out; computed once and read-only,
        and shared by the channels of a record that store a sample per tick)."""
        own = self._own_rate.get((record, channel)) if self._own_rate else None
        spt = 1.0 if own is not None else self.samples_per_tick(record, channel)
        key = (record, -1) if own is None and spt == 1.0 else (record, channel)
        memo = self.__dict__.setdefault("_bounds_memo", {})
        got = memo.get(key)
        if got is None:
            if own is not None:
                subs = self._own_subs[(record, channel)]
                counts = np.fromiter((sb.n_samples for sb in subs), dtype=np.int64, count=len(subs))
                got = np.concatenate([np.zeros(1, dtype=np.int64), np.cumsum(counts)])
            elif not self.is_stored(record, channel):
                got = np.zeros(1, dtype=np.int64)
            else:
                ticks = np.cumsum([0] + self.blocks_per_record[record], dtype=np.int64)
                if spt != 1.0:
                    ticks = np.array([int(round(int(t) * spt)) for t in ticks], dtype=np.int64)
                got = ticks
            got.setflags(write=False)
            memo[key] = got
        return got

    def block_tick_scale(self, record: int, channel: int) -> float:
        """Record ticks per tick the channel's block index counts: 1 where the channel's blocks are
        the record's, ``tick_rate / rate`` for a channel with blocks of its own."""
        own = self._own_rate.get((record, channel)) if self._own_rate else None
        return 1.0 if own is None else own[1] / own[0]

    def block_width_ticks(self, record: int, channel: int) -> float:
        """The record ticks a full block of the channel spans: ``BLOCK_TICKS`` for the record's
        blocks, ``BLOCK_TICKS * tick_rate / rate`` for blocks of the channel's own."""
        return BLOCK_TICKS * self.block_tick_scale(record, channel)

    def has_data(self, channel: int) -> bool:
        """Whether any record stores the channel."""
        return self.first_record(channel) is not None
