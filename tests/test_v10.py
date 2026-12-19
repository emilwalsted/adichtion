"""Legacy (format v10) containers: a synthetic file built to the layout of docs/FORMAT.md §1.6 and
§3.8, read back through the container, the Map parser and the sample decoder."""
import struct

import numpy as np
import pytest

from adichtion import AdichtContainer, AdichtFile
from adichtion.container import MAGIC
from adichtion.synth import SynthChannel, SynthRecord, build_blocks_stream, tagged

CLUSTER = 1 << 9          # small clusters: the cluster map needs several pages
EPP = CLUSTER // 8
LSB = 10.0 * 1.024 / 32768
START = 1_700_000_000.25


V15 = False                # the flavour being written: v10 (Latin-1 strings) or v15 (tagged UTF-16)


def _s(text: str) -> bytes:
    if V15:
        return tagged(text)
    raw = text.encode("latin-1") + b"\x00"
    return struct.pack("<i", len(raw)) + raw


def _units(oid: int, units: str, slope: float, offset: float, enabled: bool) -> bytes:
    ints = struct.pack("<iii", 3 if enabled else 2, 1, -65536 if enabled else 0) + (bytes(4) if V15 else b"")
    return (struct.pack("<Iiid", 0x80000000 | oid, 4 if V15 else 3, 2, LSB) + bytes(8)
            + bytes.fromhex("feff4600feffc603") + bytes.fromhex("00000001000000ffff") + _s("V")
            + struct.pack("<dd", slope, offset) + ints
            + _s(units) + _s("0.1V") + _s("0.2V") + _s("1 " + units) + _s("2 " + units) + b"\x00")


def _comment(cid: int, tick: int, text: str) -> bytes:
    if V15:                                                # as in v29: int32 2, int32 0, int32 id, ...
        return struct.pack("<iiihH", 2, 0, cid, -1, tick) + _s(text)
    return struct.pack("<hhH", cid, -1, tick) + _s(text)


def _map_v10(n_ch: int, records: list[list[int]], index, comments: dict) -> bytes:
    out = bytearray(bytes.fromhex("aaaa0d55" if V15 else "aaaa0855") + struct.pack("<i", 2) + bytes(8))
    name = b"ADInstruments Chart Data\x00"
    out += struct.pack("<H", len(name)) + name + struct.pack("<3h", 3, 3, n_ch) + b"\x00"
    n_blocks = sum(len(r) for r in records)
    out += struct.pack("<ii", n_blocks, -n_blocks)
    for ri, block_ticks in enumerate(records):
        for b, ticks in enumerate(block_ticks):
            out += struct.pack("<iddddiiiihBi", 1, 0.001, START + 100.0 * ri, -7200.0, -2.0 if b == 0 else 0.0, 0, ticks,
                               ri, b, n_ch, 1, index[(ri, b, 0)][0])
            for c in range(n_ch):
                out += struct.pack("<iIddii", 11 + c, 0x80020001, 1.0, 0.0, ticks, ticks) + bytes(14)
                if ri == 0 and b == 0:
                    out += _units(c + 1, "g" if c == 0 else "", 2.0 if c == 0 else 1.0, 0.5 if c == 0 else 0.0, c == 0)
                else:
                    out += struct.pack("<I", c + 1)
                if c + 1 < n_ch:
                    out += b"\x01" + struct.pack("<i", index[(ri, b, c + 1)][0])
            items = comments.get((ri, b), [])
            out += struct.pack("<h", len(items))
            for cid, tick, text in items:
                out += _comment(cid, tick, text)
    out += struct.pack("<ii", 16, -16) + b"".join(_s(f"Channel {i + 1}") for i in range(16))
    return bytes(out + bytes(16))


def _entry(name: str, first: int, typ: int, size: int, last: int) -> bytes:
    e = bytearray(128)
    raw = name.encode("utf-16le")
    e[: len(raw)] = raw
    e[len(raw) + 2 : len(raw) + 10] = b"leftover"          # LabChart leaves old memory after the NUL
    struct.pack_into("<iiii", e, 0x44, first, typ, size, last)
    return bytes(e)


def _write_v10(path, streams: dict) -> None:
    clusters: dict[int, bytes] = {}
    links: dict[int, tuple[int, int]] = {}
    total = sum(max(1, -(-len(d) // CLUSTER)) for d in streams.values()) + 3
    pages = [1] + [k * EPP for k in range(1, (total + total // EPP + 2) // EPP + 1)]   # page k > 0: cluster k * EPP
    nxt = 3                                                # 1 = first map page, 2 = root table
    entries = []

    def take(n: int, start: int) -> list[int]:
        out, c = [], start
        while len(out) < n:
            if c not in pages:
                out.append(c)
            c += 1
        return out

    for name, data in streams.items():
        n = max(1, -(-len(data) // CLUSTER))
        chain = take(n, nxt)
        if name == "Map" and n > 1:                        # a fragmented stream, as in LabChart's files
            chain = [chain[0]] + take(n - 1, chain[0] + 2)
        for i, c in enumerate(chain):
            clusters[c] = data[i * CLUSTER : (i + 1) * CLUSTER]
            links[c] = (chain[i + 1] if i + 1 < len(chain) else 0, chain[i - 1] if i else 0)
        entries.append(_entry(name, chain[0], 2, len(data), chain[-1]))
        nxt = chain[-1] + 1
    clusters[2] = b"".join(entries).ljust(CLUSTER, b"\x00")
    last = max(max(clusters), max(pages))
    cmap = bytearray(CLUSTER * len(pages))
    struct.pack_into("<ii", cmap, 0, last + 1, -(2 ** 31))
    for c, (n, p) in links.items():
        struct.pack_into("<ii", cmap, c * 8, n, p)
    for k, c in enumerate(pages):
        clusters[c] = bytes(cmap[k * CLUSTER : (k + 1) * CLUSTER])
    hdr = bytearray(512)
    hdr[: len(MAGIC)] = MAGIC
    struct.pack_into("<iii", hdr, 0x80, 15 if V15 else 10, 512, 65536)
    struct.pack_into("<ii", hdr, 0x100, 9, EPP * len(pages))
    hdr[0x108 : 0x108 + 128] = _entry("ADIRootStorage", 2, 1, len(streams) * 128, 2)
    body = b"".join(clusters.get(c, b"").ljust(CLUSTER, b"\x00") for c in range(1, last + 1))
    with open(path, "wb") as fh:
        fh.write(bytes(hdr) + body)


@pytest.fixture(scope="module", params=["v10", "v15"])
def v10(request, tmp_path_factory):
    global V15
    V15 = request.param == "v15"
    rng = np.random.default_rng(7)
    lengths = (40_000, 1_500)
    data = [{c: np.clip(np.cumsum(rng.integers(-50, 51, t)), -32768, 32767).astype(np.int16) for c in range(3)}
            for t in lengths]
    chans = [SynthChannel(f"Ch{c + 1}", "int16", None, 10.0) for c in range(3)]
    blocks, index = build_blocks_stream(chans, [SynthRecord(ticks=t, data=d) for t, d in zip(lengths, data)])
    comments = {(0, 1): [(1, 263, "first comment")], (0, 2): [(2, 7008, "second comment"), (3, 7100, "")],
                (1, 0): [(4, 10, "third")]}
    mp = _map_v10(3, [[16000, 16000, 8000], [1500]], index, comments)
    path = tmp_path_factory.mktemp(request.param) / "old.adicht"
    _write_v10(path, {"Map": mp, "Blocks_0": blocks, "Version": b"\x00" * 74})
    return {"path": str(path), "data": data}


def test_v10_container(v10):
    with AdichtContainer(v10["path"]) as c:
        assert c.legacy and c.version in (10, 15) and c.cluster_size == CLUSTER and c.capacity > EPP
        assert sorted(e.path for e in c.walk()) == ["Blocks_0", "Map", "Version"]
        assert c.read_stream(c.find_stream("Map"))[:4] in (bytes.fromhex("aaaa0855"), bytes.fromhex("aaaa0d55"))


def test_v10_metadata(v10):
    with AdichtFile(v10["path"]) as f:
        assert f.parse_mode == "legacy"
        assert f.n_channels == 3
        assert f.channel_titles == ["Channel 1", "Channel 2", "Channel 3"]
        rec, rec2 = f.records
        assert rec.info.ticks == 40_000 and rec.info.tick_rate_hz == 1000.0
        assert rec.info.start_utc == START and rec.info.utc_offset_s == 7200.0
        assert rec2.info.ticks == 1_500 and rec2.info.start_utc == START + 100.0
        assert [(c.record_index, c.id, c.tick, c.text) for c in f.chart.comments] == [
            (0, 1, 16263, "first comment"), (0, 2, 39008, "second comment"), (0, 3, 39100, ""), (1, 4, 10, "third")]
        u = f.units_for(0)
        assert u.enabled and u.units == "g" and u.slope == 2.0 and u.lsb == LSB
        assert not f.units_for(1).enabled


def test_v10_samples(v10):
    with AdichtFile(v10["path"]) as f:
        for ri, rec in enumerate(f.records):
            for c in range(3):
                assert np.array_equal(rec.read_raw(c), v10["data"][ri][c])
        assert np.allclose(f.records[0].read(0, 0, 5), 2.0 * v10["data"][0][0][:5] * LSB + 0.5)


def test_header_summary_of_an_unreadable_file(v10, tmp_path, capsys):
    """A file adichtion cannot open still gets its header shown: format version and both layouts."""
    from adichtion.cli import main
    from adichtion.container import header_summary
    raw = bytearray(open(v10["path"], "rb").read())
    struct.pack_into("<i", raw, 0x100, 0)                  # an implausible cluster size
    bad = tmp_path / "bad.adicht"
    bad.write_bytes(bytes(raw))
    lines = header_summary(bad)
    assert 'signature: "ADInstruments Compound File"' in lines
    assert any(l.startswith("container format: v1") and l.endswith("(legacy layout, §1.6)") for l in lines)
    assert any(l.startswith("container: cannot be read (implausible cluster size 2**0)") for l in lines)
    with pytest.raises(SystemExit):
        main(["info", str(bad)])
    assert "container format: v1" in capsys.readouterr().err
    good = header_summary(v10["path"])
    assert any(l.startswith("Map stream: magic aa aa 0") for l in good)
