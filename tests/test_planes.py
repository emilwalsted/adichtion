import numpy as np
import pytest

from adichtion import blocks
from adichtion.blocks import (BlocksFormatError, FLAG_32BIT, FLAG_PACKED, SubBlock, decode_float32, decode_float32_deltas,
                              decode_int16_planes, decode_subblock, iter_subblocks, packbits_decode, plane_bytes,
                              unpack_planes, MAGIC)
from adichtion.synth import encode_float32, encode_int16, pack_planes, subblock


# -- the reference: the format as docs/FORMAT.md describes it, one bit plane at a time ------------------------------
# The decoders in adichtion.blocks do the same arithmetic on 64-bit words.  These are the ones that were verified
# against LabChart's own exports, and the faster ones have to agree with them to the bit, on damaged blocks too.

def reference_int16_planes(buf, n_samples):
    bits = unpack_planes(buf, 17, n_samples).astype(np.int64)
    m = np.zeros(n_samples, dtype=np.int64)
    for p in range(17):
        m |= bits[p] << p
    d = np.where(m & 1, -(m >> 1), m >> 1)
    x = (np.cumsum(d) + 32768) % 65536 - 32768          # int16 arithmetic wraps
    return x.astype(np.int32)


def reference_float32_deltas(buf, n_samples):
    bits = unpack_planes(buf, 32, n_samples, word_reversed=True).astype(np.uint32)[::-1]      # plane 0 = bit 31
    v = np.zeros(n_samples, dtype=np.uint32)
    for p in range(32):
        v |= bits[p] << np.uint32(p)
    return v.view(np.float32)


def reference_packbits(src):
    src, out, i = bytes(src), bytearray(), 0
    while i < len(src):
        k = src[i]
        i += 1
        if k < 128:
            out += src[i:i + k + 1]
            i += k + 1
        else:
            out += src[i:i + 1] * (257 - k)
            i += 1
    return bytes(out)


def _packed(x, is_float):
    stream = MAGIC + subblock(x, is_float)
    sb = next(iter_subblocks(stream))
    return stream[sb.body_offset: sb.body_offset + sb.body_size], sb


def _outcome(body, sb):
    """The bytes a block decodes to, or the error it gives: the type and the message."""
    try:
        x = decode_subblock(body, sb)
        return x.dtype.str, x.tobytes()
    except BlocksFormatError as e:
        return type(e).__name__, str(e)


def _both(monkeypatch, body, sb):
    got = _outcome(body, sb)
    with monkeypatch.context() as m:
        m.setattr(blocks, "decode_int16_planes", reference_int16_planes)
        m.setattr(blocks, "decode_float32_deltas", reference_float32_deltas)
        m.setattr(blocks, "packbits_decode", reference_packbits)
        want = _outcome(body, sb)
    return got, want


@pytest.mark.parametrize("is_float", [False, True], ids=["int16", "float32"])
def test_the_decoders_agree_with_the_reference_to_the_bit(monkeypatch, is_float):
    rng = np.random.default_rng(2027)
    for i, n in enumerate([1, 2, 7, 8, 9, 31, 32, 33, 64, 857, 6850, 7200, 15999, 16000] * 4):
        if is_float:
            x = [rng.normal(0, 1, n), np.cumsum(rng.normal(0, 1, n)), np.where(rng.random(n) < 0.1, np.nan, rng.normal(0, 1e30, n)),
                 np.where(rng.random(n) < 0.1, -np.inf, 1e-42)][i // 14].astype(np.float32)
        else:                                       # noise over the whole range, full-scale jumps (they wrap), a walk, a constant
            x = [rng.integers(-32768, 32768, n), np.where(rng.random(n) < 0.5, -32768, 32767),
                 np.clip(np.cumsum(rng.integers(-40, 41, n)), -32768, 32767), np.full(n, -32768)][i // 14].astype(np.int64)
        with np.errstate(all="ignore"):
            body, sb = _packed(x, is_float)
            got, want = _both(monkeypatch, body, sb)
        assert got == want and got[0].startswith("<"), (i, n)
        if not is_float:
            assert np.array_equal(np.frombuffer(got[1], "<i4"), x)


@pytest.mark.parametrize("is_float", [False, True], ids=["int16", "float32"])
def test_a_damaged_block_gives_what_the_reference_gives(monkeypatch, is_float):
    """The same samples where the block still decodes, and otherwise the same error: never one of numpy's own."""
    rng = np.random.default_rng(11)
    seen = {"samples": 0, "error": 0}
    flags = (FLAG_32BIT if is_float else 0) | FLAG_PACKED
    for i in range(700):
        n = int(rng.integers(1, 900))
        x = rng.normal(0, 1, n).astype(np.float32) if is_float else np.clip(np.cumsum(rng.integers(-90, 91, n)), -32768, 32767)
        body, sb = _packed(x, is_float)
        changed = bytearray(body)
        for _ in range(int(rng.integers(1, 6))):
            changed[int(rng.integers(4, len(changed)))] = int(rng.integers(0, 256))
        other = max(0, n + int(rng.integers(-60, 61)))
        noise = bytes(rng.integers(0, 256, int(rng.integers(4, 400))).astype(np.uint8))
        for b, count in ((body[: int(rng.integers(4, len(body) + 1))], n), (bytes(changed), n), (body, other), (noise, int(rng.integers(0, 400)))):
            s = SubBlock(index=0, offset=0, body_offset=16, body_size=len(b), flags=flags, n_samples=count)
            with np.errstate(all="ignore"):
                got, want = _both(monkeypatch, b, s)
            assert got == want, (i, count, len(b))
            seen["samples" if got[0].startswith("<") else "error"] += 1
    assert seen["samples"] > 500 and seen["error"] > 50, seen


def test_planes_of_an_odd_size():
    """A buffer whose own plane size is not a whole number of 32-bit words: the int16 planes are read to the last byte,
    the float32 ones to the last whole word, as the reference does."""
    for pb in (1, 2, 3, 5, 6, 7, 9):
        buf = bytes(np.random.default_rng(pb).integers(0, 256, 17 * pb).astype(np.uint8))
        for n in range(1, pb * 8 + 1):
            assert np.array_equal(decode_int16_planes(buf, n), reference_int16_planes(buf, n))
        with pytest.raises(BlocksFormatError, match=f"17 bit planes of {pb if 17 * pb % 17 == 0 else 4} bytes"):
            decode_int16_planes(buf, 200)
        buf = bytes(np.random.default_rng(pb).integers(0, 256, 32 * pb).astype(np.uint8))
        for n in range(1, pb // 4 * 32 + 1):
            assert np.array_equal(decode_float32_deltas(buf, n).view(np.uint32), reference_float32_deltas(buf, n).view(np.uint32))
        with pytest.raises(BlocksFormatError, match="32 bit planes"):
            decode_float32_deltas(buf, pb // 4 * 32 + 1)


def test_packbits_agrees_with_the_reference_on_anything():
    rng = np.random.default_rng(4)
    for n in [0, 1, 2, 3, 128, 129, 130] + [int(v) for v in rng.integers(1, 600, 300)]:
        src = bytes(rng.integers(0, 256, n).astype(np.uint8))
        assert packbits_decode(src) == reference_packbits(src)


def test_plane_bytes_padding():
    assert plane_bytes(16000) == 2000
    assert plane_bytes(6850) == 860      # 857 rounded up to a multiple of 4
    assert plane_bytes(12850) == 1608
    assert plane_bytes(1) == 4


def test_pack_unpack_planes():
    sym = np.array([0, 1, 2, 3, 255, 20, 7], dtype=np.uint64)
    buf = pack_planes(sym, 8, msb_first=False)
    bits = unpack_planes(buf, 8, len(sym)).astype(np.uint64)
    back = sum(bits[p] << np.uint64(p) for p in range(8))
    assert list(back) == list(sym)


def test_int16_roundtrip_with_wrap():
    rng = np.random.default_rng(1)
    x = np.clip(np.cumsum(rng.integers(-40, 41, 16000)), -32768, 32767)
    x[5000:5010] = [-32768, 32767, -32768, 32767, 0, 32767, -1, 1, -32768, 0]  # wrap-around deltas
    assert np.array_equal(decode_int16_planes(encode_int16(x), 16000), x)


def test_float32_roundtrip_is_exact_and_self_contained():
    rng = np.random.default_rng(2)
    a = (np.cumsum(rng.normal(0, 1, 16000)) + 1000).astype(np.float32)
    b = (a[-1] + np.cumsum(rng.normal(0, 1, 7200))).astype(np.float32)   # 7200 is not a multiple of 32
    da = decode_float32_deltas(encode_float32(a), 16000)
    assert np.array_equal(decode_float32(da), a)                          # bit-exact: float32 running sum
    db = decode_float32_deltas(encode_float32(b), 7200)
    assert np.array_equal(decode_float32(db), b)
    assert db[0] == b[0]                                                  # the first sample is stored as-is
    # samples are reversed within every 32-bit word: a shuffle of the stored order breaks the values
    bits = unpack_planes(encode_float32(a), 32, 16000, word_reversed=False)
    assert not np.array_equal(bits, unpack_planes(encode_float32(a), 32, 16000, word_reversed=True))


def test_pack_unpack_planes_word_reversed():
    sym = np.arange(70, dtype=np.uint64) * 3
    buf = pack_planes(sym, 9, msb_first=True, word_reversed=True)
    bits = unpack_planes(buf, 9, len(sym), word_reversed=True).astype(np.uint64)[::-1]
    back = sum(bits[p] << np.uint64(p) for p in range(9))
    assert list(back) == list(sym)


def test_subblock_chain_and_flags():
    x16 = np.arange(-100, 100, dtype=np.int64)
    xf = np.linspace(0, 1, 40, dtype=np.float32)
    stream = MAGIC + subblock(x16, False) + subblock(xf, True) + subblock(xf, True, packed=False)
    sbs = list(iter_subblocks(stream))
    assert [(s.n_samples, s.dtype, s.is_packed) for s in sbs] == [(200, "int16", True), (40, "float32", True), (40, "float32", False)]
    bodies = [stream[s.body_offset: s.body_offset + s.body_size] for s in sbs]
    assert np.array_equal(decode_subblock(bodies[0], sbs[0]), x16)
    assert np.allclose(decode_subblock(bodies[1], sbs[1]), xf, atol=1e-6)
    assert np.array_equal(decode_subblock(bodies[2], sbs[2]), xf)
