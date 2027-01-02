"""The recording in memory: the plan made from its size and the memory that is free (``adichtion.memory``), the samples that
are kept (``AdichtFile.keep``) read exactly as the decoder gives them, and the background loading that follows the plan and
gives memory back when it runs short (``adichtion.ui.warmup``).  Qt-free."""
import ctypes
import gc
import io
import os
import sys
import threading
import time
import weakref
from types import SimpleNamespace

import numpy as np
import pytest

import test_channel_slots
import test_slow_channels
from adichtion import AdichtFile, memory
from adichtion import file as file_module
from adichtion.blocks import BLOCK_TICKS
from adichtion.memory import Plan, SampleStore, choose, memory_status, pages, short_of_memory
from adichtion.synth import (SynthChannel, SynthMacChannel, SynthMacRecord, SynthRecord, write_mac_document,
                             write_synthetic)
from adichtion.ui import warmup
from adichtion.ui.timeline import Timeline
from adichtion.ui.warmup import Activity, Warmer

MB, GB = 1 << 20, 1 << 30


# -- what the system says, and what is made of it -------------------------------------------------------------------

@pytest.mark.skipif(sys.platform not in ("darwin", "linux", "win32"), reason="no figure for this platform")
def test_the_system_says_how_much_memory_there_is():
    free, installed = memory_status()
    assert free is not None and installed is not None
    assert 64 * MB < free < installed and installed > GB / 2
    block = np.ones(200 * MB, dtype=np.uint8)               # what this program takes is no longer free (with room for the others' doings)
    after, same = memory_status()
    assert same == installed and after < free + 1 * GB
    del block


def test_a_system_that_does_not_say_is_not_an_error(monkeypatch):
    def refuses():
        raise OSError("no")

    for name in ("_mac_status", "_windows_status", "_linux_status"):
        monkeypatch.setattr(memory, name, refuses)
    assert memory_status() == (None, None)
    assert choose(1, 1, None, None) is Plan.ON_DEMAND and not short_of_memory(None, None)


def test_what_is_free_on_linux(monkeypatch):
    """What can be had, copies of files included, and not the little that nothing at all uses."""
    text = "MemTotal:       16000000 kB\nMemFree:          500000 kB\nMemAvailable:    9000000 kB\nHugePages_Total:       0\n"
    monkeypatch.setattr(memory, "open", lambda *args, **kw: io.StringIO(text), raising=False)
    assert memory._linux_status() == (9_000_000 * 1024, 16_000_000 * 1024)


def test_what_is_free_on_windows(monkeypatch):
    """Without a page file less can be committed than what is free."""
    said = {"avail_phys": 9 * GB, "avail_page": 1 * GB}

    def status(ref):
        ref._obj.total_phys, ref._obj.avail_phys, ref._obj.avail_page = 16 * GB, said["avail_phys"], said["avail_page"]
        return 1

    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(kernel32=SimpleNamespace(GlobalMemoryStatusEx=status)), raising=False)
    assert memory._windows_status() == (1 * GB, 16 * GB)
    said["avail_page"] = 20 * GB
    assert memory._windows_status() == (9 * GB, 16 * GB)


@pytest.mark.skipif(os.name != "posix", reason="asks sysconf for the size of a page")
def test_what_is_free_on_a_mac(monkeypatch):
    """Unused pages, and those with copies of files or what a program has said may go; not what programs have at hand."""
    class Pages(ctypes.Structure):
        _fields_ = [(name, ctypes.c_uint32) for name in ("free", "active", "speculative", "file_backed", "purgeable")]

    def statistics(host, flavour, ref, count):
        st = ref._obj
        st.free, st.active, st.speculative, st.file_backed, st.purgeable = 5000, 90_000, 1000, 30_000, 200
        return 0 if (host, flavour) == (7, 4) else 1

    monkeypatch.setattr(memory, "_mach", lambda: (SimpleNamespace(host_statistics64=statistics), 7, Pages))
    free, installed = memory._mac_status()
    assert free == 34_200 * os.sysconf("SC_PAGE_SIZE") and installed == os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
    monkeypatch.setattr(memory, "_mach", lambda: (SimpleNamespace(host_statistics64=lambda *args: 5), 7, Pages))
    assert memory._mac_status() == (None, installed)


@pytest.mark.parametrize("samples,overviews,free,installed,plan", [
    (130 * MB, 19 * MB, 14 * GB, 32 * GB, Plan.EVERYTHING),         # half an hour of nine channels on a large computer ...
    (130 * MB, 19 * MB, 1 * GB, 8 * GB, Plan.EVERYTHING),           # ... and on a small one that is busy
    (130 * MB, 19 * MB, 600 * MB, 8 * GB, Plan.OVERVIEWS),          # 512 MB are left alone: 88 are not enough
    (130 * MB, 19 * MB, 520 * MB, 8 * GB, Plan.ON_DEMAND),
    (130 * MB, 19 * MB, 300 * MB, 8 * GB, Plan.ON_DEMAND),          # less than that is free already
    (130 * MB, 19 * MB, 600 * MB, 4 * GB, Plan.OVERVIEWS),          # the same 512 MB on a computer with 4 GB
    (4 * GB, 300 * MB, 14 * GB, 32 * GB, Plan.EVERYTHING),          # a night of many channels
    (7 * GB, 300 * MB, 14 * GB, 32 * GB, Plan.OVERVIEWS),           # more than half of what is free
    (4 * GB, 300 * MB, 3 * GB, 8 * GB, Plan.OVERVIEWS),
    (4 * GB, 300 * MB, 800 * MB, 8 * GB, Plan.ON_DEMAND),
    (2 * GB, 300 * MB, 5 * GB, 64 * GB, Plan.OVERVIEWS),            # a sixteenth of the installed memory is left alone: 4 GB here
    (0, 0, 2 * GB, 8 * GB, Plan.EVERYTHING),
    (130 * MB, 19 * MB, 2 * GB, None, Plan.EVERYTHING),
])
def test_the_plan(samples, overviews, free, installed, plan):
    assert choose(samples, overviews, free, installed) is plan


def test_when_memory_is_short():
    assert not short_of_memory(600 * MB, 8 * GB) and short_of_memory(500 * MB, 8 * GB) and short_of_memory(500 * MB, 2 * GB)
    assert not short_of_memory(2100 * MB, 32 * GB) and short_of_memory(2000 * MB, 32 * GB)
    for free in (300 * MB, 3 * GB, 20 * GB):            # what a plan takes never makes it short at once
        room = min(free / 2, free - max(512 * MB, 32 * GB // 16))
        assert room <= 0 or not short_of_memory(int(free - room), 32 * GB)


# -- memory that goes back -------------------------------------------------------------------------------------------

def own_memory():
    """Bytes of memory this process has to itself, as the system counts them."""
    if sys.platform == "linux":
        with open("/proc/self/status", encoding="ascii") as fh:
            return next(int(line.split()[1]) * 1024 for line in fh if line.startswith("RssAnon:"))
    if sys.platform == "darwin":
        info = (ctypes.c_uint64 * 12)()                         # rusage_info_v0 in <sys/resource.h>: a uuid, then counters
        assert ctypes.CDLL(None).proc_pid_rusage(os.getpid(), 0, ctypes.byref(info)) == 0
        return info[2 + 7]                                      # ri_phys_footprint

    class Counters(ctypes.Structure):                           # PROCESS_MEMORY_COUNTERS_EX
        _fields_ = [("cb", ctypes.c_ulong), ("faults", ctypes.c_ulong)] + [(f"n{i}", ctypes.c_size_t) for i in range(8)] + \
            [("private", ctypes.c_size_t)]
    c, kernel = Counters(), ctypes.windll.kernel32
    c.cb = ctypes.sizeof(c)
    kernel.GetCurrentProcess.restype = ctypes.c_void_p
    assert kernel.K32GetProcessMemoryInfo(ctypes.c_void_p(kernel.GetCurrentProcess()), ctypes.byref(c), c.cb)
    return c.private


needs_own_memory = pytest.mark.skipif(sys.platform not in ("darwin", "linux", "win32"), reason="no figure for this platform")


def test_pages_are_zeros_of_their_own():
    a, b = pages((3, 5), np.float32), pages(100_000, np.int16)
    assert a.shape == (3, 5) and a.dtype == np.float32 and b.dtype == np.int16 and not a.any() and not b.any()
    a[1, 2], b[7] = 2.5, -3
    assert a.sum() == 2.5 and b.sum() == -3
    assert pages(0, np.int16).shape == (0,) and pages((0, 512), np.float32).shape == (0, 512)


@pytest.mark.skipif(os.name != "posix", reason="numpy's own arrays there")
def test_no_room_for_pages_is_a_memory_error(monkeypatch):
    def refuses(*_args, **_kwargs):
        raise OSError(12, "Cannot allocate memory")

    monkeypatch.setattr(memory.mmap, "mmap", refuses)
    with pytest.raises(MemoryError, match="no room for 200,000 bytes"):
        pages(100_000, np.int16)


def test_small_arrays_share_a_piece_and_large_ones_have_their_own(monkeypatch):
    sizes = []
    real = memory.pages
    monkeypatch.setattr(memory, "pages", lambda shape, dtype: sizes.append(shape) or real(shape, dtype))
    room = memory._Room()
    rng = np.random.default_rng(3)
    made = []
    for k in range(400):
        n, dtype = int(rng.integers(0, 60_000)), (np.int16, np.float32, np.int32)[k % 3]
        a = room.array(n, dtype)
        assert len(a) == n and a.dtype == dtype and not a.any() and a.ctypes.data % 64 == 0
        a[:] = k % 100 + 1
        made.append(a)
    assert all((a == k % 100 + 1).all() for k, a in enumerate(made))                 # none of them reaches into another
    assert len(sizes) <= sum(a.nbytes for a in made) // (6 * MB) + 1 and set(sizes) == {room.PIECE_BYTES}
    assert len(room.array(3 * MB, np.int16)) == 3 * MB and sizes[-1] == 3 * MB       # too large to share


@needs_own_memory
@pytest.mark.parametrize("n,size", [(8, 20 * MB), (600, 240_000)])
def test_what_is_let_go_of_is_free_at_once(n, size):
    """macOS keeps numpy's own arrays of these sizes for the program after they are freed."""
    room = memory._Room()
    before = own_memory()
    held = [room.array(size // 2, np.int16) for _ in range(n)]
    for a in held:
        a.fill(1)
    full = own_memory()
    assert full - before > 0.9 * n * size
    del a, held, room
    gc.collect()
    assert own_memory() - before < 0.1 * (full - before)


# -- the store --------------------------------------------------------------------------------------------------------

BOUNDS = np.array([0, 16000, 32000, 47123, 47124])


def _store():
    return SampleStore(lambda record, channel: BOUNDS)


@pytest.mark.parametrize("kind", ["int16", "float32", "beyond 16 bits"])
def test_a_stretch_is_there_when_all_of_its_blocks_are(kind):
    rng = np.random.default_rng(4)
    n = int(BOUNDS[-1])
    if kind == "float32":
        x = np.where(rng.random(n) < 0.01, np.nan, rng.normal(0, 1e30, n)).astype(np.float32)
        x[40000], x[41000] = np.inf, -np.inf
    else:
        x = rng.integers(-32768, 32768, n).astype(np.int32)
        if kind != "int16":
            x[33000] = 40000                            # found out in the last block that is put in
    s = _store()
    for block in (1, 0, 3, 2):
        assert s.view(0, 0, 0, n) is None and s.view(0, 0, int(BOUNDS[block]), int(BOUNDS[block]) + 1) is None
        assert s.block(0, block, 0) is None and not s.has_seen(0, block, 0)
        before = s.view(0, 0, 16000, 32000)
        assert s.put(0, block, 0, x[BOUNDS[block]:BOUNDS[block + 1]])
        assert s.put(0, block, 0, x[BOUNDS[block]:BOUNDS[block + 1]])           # again: no harm, and not counted twice
        assert s.has_seen(0, block, 0) and np.array_equal(s.block(0, block, 0), x[BOUNDS[block]:BOUNDS[block + 1]], equal_nan=True)
        if before is not None:
            assert np.array_equal(before, x[16000:32000], equal_nan=True)       # a view taken earlier still stands
    assert s.held_blocks(0) == 4 == s.seen_blocks and s.held_blocks(1) == 0
    for a, b in ((0, n), (1, 2), (15999, 16001), (31999, 47124), (47123, 47124), (16000, 32000)):
        v = s.view(0, 0, a, b)
        assert v.dtype == {"int16": np.int16, "float32": np.float32}.get(kind, np.int32)
        assert v.tobytes() == x[a:b].astype(v.dtype).tobytes() and not v.flags.writeable
    for a, b in ((-1, 5), (5, 5), (7, 3), (0, n + 1)):                          # nothing, or not there: the file's own reading says what
        assert s.view(0, 0, a, b) is None
    assert s.view(1, 0, 0, 5) is None and s.view(0, 1, 0, 5) is None


def test_a_block_that_is_not_what_it_should_be_is_turned_away():
    s = _store()
    assert s.put(0, 0, 0, np.zeros(16000, np.int32))
    assert not s.put(0, 1, 0, np.zeros(15999, np.int32))            # cut short
    assert not s.put(0, 2, 0, np.zeros(15123, np.float32))          # of another type
    assert not s.put(0, 3, 0, np.zeros(0, np.int32))                # not in the file
    assert not s.put(0, 4, 0, np.zeros(5, np.int32)) and not s.put(0, -1, 0, np.zeros(1, np.int32))        # no such block
    assert s.seen_blocks == 4 and s.held_blocks(0) == 1 and s.nbytes == 32000       # there is no more to wait for
    assert s.view(0, 0, 0, 16000) is not None and s.view(0, 0, 15999, 16001) is None
    assert s.block(0, 1, 0) is None and s.block(0, 4, 0) is None and s.block(0, -1, 0) is None


def test_readers_see_whole_blocks_while_others_put_them_in():
    n_blocks = 400
    bounds = np.arange(n_blocks + 1) * 1000
    x = np.random.default_rng(1).integers(-32768, 32768, n_blocks * 1000).astype(np.int32)
    x[150_500] = 70_000                                             # every sample moves to a wider array on the way
    s = SampleStore(lambda record, channel: bounds)
    wrong, seen = [], 0

    def writer(blocks):
        for b in blocks:
            s.put(0, b, 0, x[b * 1000:(b + 1) * 1000])

    threads = [threading.Thread(target=writer, args=(range(i, n_blocks, 3),)) for i in range(3)]
    [t.start() for t in threads]
    rng = np.random.default_rng(2)
    while any(t.is_alive() for t in threads) or seen < 50:
        a = int(rng.integers(0, n_blocks * 1000 - 3000))
        v = s.view(0, 0, a, a + 3000)
        if v is not None:
            seen += 1
            if not np.array_equal(v, x[a:a + 3000]):
                wrong.append(a)
    [t.join() for t in threads]
    assert not wrong and s.held_blocks(0) == n_blocks and np.array_equal(s.view(0, 0, 0, len(x)), x)


# -- reading from memory ---------------------------------------------------------------------------------------------

def _mac_document(path):
    """A LabChart for Mac document with a channel at a lower rate, a calculated one and a block that one channel lacks."""
    rng = np.random.default_rng(6)
    ticks = 3 * BLOCK_TICKS + 700
    chans = [SynthMacChannel("Fast", 1, "V", 2.048), SynthMacChannel("Slow", 40, "V", 10.24, units=("cmH2O", 33.9, 1.4, True)),
             SynthMacChannel("Calc", 0, calculation="Arithmetic…", expression="Ch1*2")]
    data = [np.cumsum(rng.integers(-300, 301, ticks)).astype(np.int64),
            np.cumsum(rng.integers(-30, 31, -(-ticks // 40))).astype(np.int64), None]
    write_mac_document(path, chans, [SynthMacRecord(ticks, data, 1_700_000_000.0, comments=[], marks=[])], tick_rate=4000)
    return path


@pytest.fixture(scope="module")
def files(tmp_path_factory, documents):
    folder = tmp_path_factory.mktemp("memory")
    out = {name: d["path"] for name, d in documents.items()}
    for placement in ("complete", "record_start"):
        out[f"slow channels, {placement}"] = p = folder / f"{placement}.adicht"
        write_synthetic(p, test_slow_channels.CHANNELS, test_slow_channels.make_records(), tick_rate=1000, slow_placement=placement)
    out["left-out channels"] = p = folder / "slots.adicht"
    write_synthetic(p, test_channel_slots.CHANNELS, test_channel_slots.make_records(), tick_rate=1000)
    out["Mac document"] = _mac_document(folder / "Mac document")
    return {k: str(v) for k, v in out.items()}


def _load(f):
    """Decode every block once, the way the background loading does; how many there are."""
    blocks = [(rec.index, b, c) for rec in f.records for c in range(f.n_channels) if rec.has_data(c) for b in range(rec.n_blocks(c))]
    for r, b, c in blocks:
        f.decode_block(r, b, c, cache=False)
    return len(blocks)


def _everything(f):
    """Everything a reader can ask for, as bytes."""
    rng = np.random.default_rng(3)
    out = {}
    for rec in f.records:
        for c in range(f.n_channels):
            spans = [(0, None), (0, 1), (rec.ticks - 1, rec.ticks), (rec.ticks + 5, rec.ticks + 9)]
            spans += [tuple(sorted(int(v) for v in rng.integers(0, rec.ticks + 1, 2))) for _ in range(12)]
            for a, b in spans:
                for name, got in (("raw", rec.read_raw(c, a, b)), ("units", rec.read(c, a, b)), ("ticks", rec.read_ticks(c, a, b))):
                    out[rec.index, c, a, b, name] = (got.dtype.str, got.tobytes())
            out[rec.index, c, "values"] = repr([rec.sample_at(c, int(t)) for t in rng.integers(-3, rec.ticks + 3, 40)])
            if rec.has_data(c):
                out[rec.index, c, "overview"] = [v.tobytes() for v in rec.overview(c, 90)]
                out[rec.index, c, "blocks"] = [f.decode_block(rec.index, b, c).tobytes() for b in range(rec.n_blocks(c))]
    return out


@pytest.mark.parametrize("name", ["v29", "v26", "legacy", "slow channels, complete", "slow channels, record_start", "left-out channels",
                                  "Mac document"])
def test_a_recording_in_memory_reads_as_the_file_does(files, name):
    with AdichtFile(files[name]) as f:
        want = _everything(f)
    with AdichtFile(files[name]) as f:
        f.keep(Plan.EVERYTHING)
        total = _load(f)
        assert f.kept_blocks() == f.summarised_blocks() == sum(f.held_blocks(c) for c in range(f.n_channels)) == total > 0
        asked, stats = f.thread_block_requests(), f.cache_stats()
        got = _everything(f)
        assert got == want
        assert f.thread_block_requests() == asked and f.cache_stats() == stats and f._cache.nbytes == 0       # nothing was decoded for it
        samples, _overviews = f.memory_needed()
        assert samples == pytest.approx(f._held.nbytes, rel=0.01)        # what it said it would take is what it took
        x = f.records[0].read_raw(0, 0, 50)
        x[:] = 7                                                       # the caller's own array, as it always was
        assert f.records[0].read_raw(0, 0, 50).tobytes() == want[0, 0, 0, None, "raw"][1][:x.nbytes]
        f.keep(Plan.OVERVIEWS)                                         # given back: it reads from the file again
        assert f.held_blocks(0) == 0 and _everything(f) == want


def test_the_old_formats_read_the_same_from_memory(tmp_path):
    import test_v10
    channels, records = test_v10._channels(), test_v10._records()
    path = test_v10._write(tmp_path / "old.adicht", 15, channels, records)
    with AdichtFile(path) as f:
        want = _everything(f)
        f.clear_cache()
        f.keep(Plan.EVERYTHING)
        _load(f)
        stats = f.cache_stats()
        assert _everything(f) == want and f.cache_stats() == stats


def test_a_block_the_document_lacks_is_waited_for_no_longer(files, monkeypatch):
    """Such a stretch has always been read without it; the sweep used to stop short of a hundred per cent for it."""
    with AdichtFile(files["Mac document"]) as f:
        want = f.records[0].read_raw(0)
        real = f.index.get
        monkeypatch.setattr(type(f.index), "get", lambda self, r, b, c: None if (b, c) == (1, 0) else real(r, b, c))
        f.keep(Plan.EVERYTHING)
        _load(f)
        assert f.kept_blocks() == f.summarised_blocks() == 8 and f.held_blocks(0) == 3 and f.is_kept(0, 1, 0)
        assert f.held(0, 0, 0, 16000) is not None and f.held(0, 0, 15999, 16001) is None
        assert np.array_equal(f.records[0].read_raw(0), np.concatenate([want[:16000], want[32000:]]))
        assert f.summary_store(0, 0).count[1] == 0 and np.isnan(f.summary_store(0, 0).mins[1]).all()


def test_what_is_kept_follows_the_plan(files):
    with AdichtFile(files["v29"]) as f:
        assert f.plan is Plan.ON_DEMAND                                # a program that only reads a file keeps what it always did
        f.decode_block(0, 0, 0)
        assert f.summary_store(0, 0).cells is None and f.is_kept(0, 0, 0) and f._cache.nbytes == 32000
        f.keep(Plan.OVERVIEWS)                                         # the summaries on hand lack the finer half: made again ...
        assert f.summarised_blocks() == 0 and not f.is_kept(0, 0, 0)
        f.decode_block(0, 0, 0)                                        # ... also of a block that is still in the cache
        assert f.summary_store(0, 0).cells is not None and f.is_kept(0, 0, 0) and f.cache_stats() == (1, 1)
        f.keep(Plan.EVERYTHING)
        assert f.summarised_blocks() == 1 and not f.is_kept(0, 0, 0) and f.kept_blocks() == 0
        f.decode_block(0, 0, 0, cache=False)                           # from the cache, and out of it: once is enough
        assert f.is_kept(0, 0, 0) and f.held_blocks(0) == 1 and f._cache.nbytes == 0 and f.cache_stats() == (2, 1)
        f.decode_block(0, 1, 0)                                        # a new block goes straight to memory, not to the cache
        assert f.held_blocks(0) == 2 and f._cache.nbytes == 0
        f.keep(Plan.EVERYTHING)
        assert f.held_blocks(0) == 2                                   # the same plan again changes nothing
        f.keep(Plan.ON_DEMAND)
        assert f.held_blocks(0) == 0 and f.summary_store(0, 0).cells is None and f.is_kept(0, 1, 0)


def test_closing_and_clearing_let_go_of_the_samples(files):
    f = AdichtFile(files["v29"])
    f.keep(Plan.EVERYTHING)
    f.decode_block(0, 0, 0)
    f.clear_cache()
    assert f.held_blocks(0) == 0 and f.kept_blocks() == 0 and f.plan is Plan.EVERYTHING
    f.decode_block(0, 0, 0)
    assert f.held_blocks(0) == 1
    f.close()
    assert f.held_blocks(0) == 0 and f.held(0, 0, 0, 10) is None


def test_no_room_after_all_falls_back_to_reading_on_demand(files, monkeypatch):
    def full(*_a, **_k):
        raise MemoryError

    with AdichtFile(files["v29"]) as f:
        want = f.records[0].read_raw(0)
        f.clear_cache()
        f.keep(Plan.EVERYTHING)
        monkeypatch.setattr(SampleStore, "put", full)
        assert np.array_equal(f.records[0].read_raw(0), want)
        assert f.plan is Plan.OVERVIEWS and f.held(0, 0, 0, 10) is None and f._cache.nbytes > 0


@pytest.mark.parametrize("large", [False, True], ids=["cells", "wider cells"])
def test_no_room_for_the_finer_summaries_after_all(tmp_path, monkeypatch, large):
    """The small ones alone are kept then, and the samples not either; what is read is the same."""
    y = np.cumsum(np.random.default_rng(7).integers(-300, 301, 3 * BLOCK_TICKS)).astype(np.int64)
    if large:
        y[BLOCK_TICKS:] += 50_000_000                                  # beyond 24 bits: cells of 64 bits take the place of the others
    p = tmp_path / "Mac document"
    write_mac_document(p, [SynthMacChannel("A", 1, "V", 10.24)], [SynthMacRecord(len(y), [y], 1.7e9)], tick_rate=4000)
    real = file_module.pages

    def little(shape, dtype):
        if shape[-1] == file_module.SUMMARY_CELLS and np.dtype(dtype) == (np.float64 if large else np.float32):
            raise MemoryError
        return real(shape, dtype)

    with AdichtFile(p) as f:
        want = f.records[0].read_raw(0)
    monkeypatch.setattr(file_module, "pages", little)
    with AdichtFile(p) as f:
        f.keep(Plan.EVERYTHING)
        assert _load(f) == 3 and np.array_equal(f.records[0].read_raw(0), want)
        assert f.plan is Plan.ON_DEMAND and f.summary_store(0, 0).cells is None and f.held_blocks(0) == 0
        assert f.summarised_blocks() == 3 == f.kept_blocks()
        assert f.summary_store(0, 0).maxs[2].max() == want[2 * BLOCK_TICKS:].max()


def test_a_block_that_is_read_while_the_plan_changes_is_kept_whole(files):
    """Its samples and its summary belong together: the sweep does not come back for the one when it finds the other."""
    with AdichtFile(files["v29"]) as f:
        f.decode_block(0, 0, 0)
        real = f._summaries_lock

        class Between:
            """The view reads the block, which is in the cache, just before the plan takes the lock."""
            def __enter__(self):
                if f._summaries_lock is self:
                    f._summaries_lock = real
                    f.decode_block(0, 0, 0)
                return real.__enter__()

            def __exit__(self, *exc):
                return real.__exit__(*exc)

        f._summaries_lock = Between()
        f.keep(Plan.EVERYTHING)
        for _ in range(2):
            if not f.is_kept(0, 0, 0):
                f.decode_block(0, 0, 0, cache=False)
        assert f.is_kept(0, 0, 0) and f.summarised_blocks(0) == 1 == f.held_blocks(0) == f.kept_blocks()


def test_a_block_of_a_calculated_channel_is_the_callers_own(documents):
    with AdichtFile(documents["v29"]["path"]) as f:
        f.keep(Plan.EVERYTHING)
        _load(f)
        for c in (0, 2):                                               # int16 and float32
            want = f.held(0, c, 0, BLOCK_TICKS).copy()
            got = f.decode_block(0, 0, c)
            assert got.dtype == (np.float32 if c else np.int32)
            got[:] = -1
            assert np.array_equal(f.held(0, c, 0, BLOCK_TICKS), want) and np.array_equal(f.decode_block(0, 0, c), want)


# -- the loading ------------------------------------------------------------------------------------------------------

RATE, N_BLOCKS, CHANNELS = 1000, 30, 3
SAMPLES, OVERVIEWS = CHANNELS * 2 * (29 * BLOCK_TICKS + 5000), CHANNELS * N_BLOCKS * (4096 + 512)
INSTALLED = 8 * GB                                      # of which 512 MB are left alone
ROOM = {Plan.EVERYTHING: 4 * GB, Plan.OVERVIEWS: 512 * MB + 2 * OVERVIEWS, Plan.ON_DEMAND: 512 * MB + OVERVIEWS // 2}


@pytest.fixture(scope="module")
def path(tmp_path_factory):
    rng = np.random.default_rng(9)
    r = SynthRecord(29 * BLOCK_TICKS + 5000)
    r.data = {c: np.clip(np.cumsum(rng.integers(-40, 41, r.ticks)), -32768, 32767).astype(np.int32) for c in range(CHANNELS)}
    p = tmp_path_factory.mktemp("loading") / "loading.adicht"
    write_synthetic(p, [SynthChannel(f"Ch{c}") for c in range(CHANNELS)], [r], tick_rate=RATE)
    return str(p)


class Memory:
    """A computer whose free memory the test decides."""

    def __init__(self, free):
        self.free = free
        self.asked = 0

    def __call__(self):
        self.asked += 1
        return self.free, INSTALLED


class Loading:
    """The warmer's job on a thread of its own for the length of a ``with``."""

    def __init__(self, f, free, **kw):
        self.memory = Memory(free)
        self.warmer = Warmer(f, Timeline(f), memory=self.memory, **{"idle_s": 0.0, "prefetch_idle_s": 0.0, **kw})
        self._stop = threading.Event()
        self._thread = threading.Thread(target=lambda: self.warmer.run(self._stop.is_set), daemon=True)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        self._thread.join(5)
        assert not self._thread.is_alive()

    def wait(self, condition, seconds=10.0):
        end = time.monotonic() + seconds
        while not condition():
            assert time.monotonic() < end, "it never happened"
            time.sleep(0.002)


def _done(w):
    return w.progress() == (CHANNELS * N_BLOCKS, CHANNELS * N_BLOCKS)


@pytest.mark.parametrize("plan", list(Plan), ids=lambda p: p.value)
def test_the_loading_keeps_what_there_is_room_for(path, plan):
    with AdichtFile(path) as f:
        assert f.memory_needed() == (SAMPLES, OVERVIEWS)
        with Loading(f, ROOM[plan]) as job:
            job.wait(lambda: _done(job.warmer))
            assert f.plan is plan
            assert [f.held_blocks(c) for c in range(CHANNELS)] == [N_BLOCKS if plan is Plan.EVERYTHING else 0] * CHANNELS
            assert (f.summary_store(0, 0).cells is None) == (plan is Plan.ON_DEMAND)
            assert job.warmer.decoded == CHANNELS * N_BLOCKS and f._cache.nbytes == 0


def test_the_loading_does_not_wait_for_the_user_when_everything_is_kept(path):
    """Until the samples are there a scroll depends on the decoding, so they come while the view moves too."""
    act = Activity(lambda: 0.0)
    act.touch()                                                        # the user never comes to rest again
    with AdichtFile(path) as f:
        with Loading(f, ROOM[Plan.EVERYTHING], activity=act, idle_s=0.4) as job:
            job.wait(lambda: _done(job.warmer))
    with AdichtFile(path) as f:
        with Loading(f, ROOM[Plan.OVERVIEWS], activity=act, idle_s=0.4) as job:
            time.sleep(0.3)
            assert job.warmer.decoded == 0 and f.plan is Plan.OVERVIEWS


def test_half_a_core_while_the_view_moves_and_a_whole_one_at_rest(path, monkeypatch):
    slept = []
    monkeypatch.setattr(warmup.time, "sleep", lambda s: slept.append(s))
    with AdichtFile(path) as f:
        for quiet, busy in ((False, True), (True, False)):
            act = Activity(lambda: 0.0 if busy else 1e9)
            w = Warmer(f, Timeline(f), activity=act, memory=Memory(ROOM[Plan.EVERYTHING]))
            act._last = 0.0
            f.keep(Plan.ON_DEMAND)
            slept.clear()
            t = time.perf_counter()
            stop = iter([False] * (CHANNELS * N_BLOCKS) + [True] * 10)
            w.run(lambda: next(stop))
            took = time.perf_counter() - t
            assert w.decoded == CHANNELS * N_BLOCKS
            assert act.quiet_for(0.4) == quiet
            if quiet:
                assert sum(slept) == 0.0
            else:                                                       # as long a pause as the work took, saved up to 2 ms at least
                assert 0.3 * took < sum(slept) < 1.1 * took and min(slept) >= warmup.MIN_PAUSE_S


def test_memory_that_runs_short_is_given_back_a_step_at_a_time(path, monkeypatch):
    monkeypatch.setattr(warmup, "MEMORY_LOOK_S", 0.02)
    with AdichtFile(path) as f:
        want = f.records[0].read(1)
        with Loading(f, ROOM[Plan.EVERYTHING]) as job:
            job.wait(lambda: _done(job.warmer))
            assert f.plan is Plan.EVERYTHING
            asked = job.memory.asked
            job.wait(lambda: job.memory.asked > asked + 2, 5)           # it goes on looking when everything has been loaded
            job.memory.free = 400 * MB
            job.wait(lambda: f.plan is Plan.ON_DEMAND and f.held_blocks(1) == 0
                     and f.summary_store(0, 1).cells is None)           # (by way of the overviews)
            assert _done(job.warmer) and job.warmer.decoded == CHANNELS * N_BLOCKS          # nothing is decoded again for it
            job.memory.free = ROOM[Plan.EVERYTHING]                     # plenty again: it does not go up and down with it
            asked = job.memory.asked
            time.sleep(0.1)
            assert f.plan is Plan.ON_DEMAND and job.memory.asked == asked
            assert np.array_equal(f.records[0].read(1), want)
            job.warmer.set_warm(False)                                  # until the user asks for it
            job.wait(lambda: f.plan is Plan.OVERVIEWS)
            job.warmer.set_warm(True)
            job.wait(lambda: f.plan is Plan.EVERYTHING and _done(job.warmer))
            assert np.array_equal(f.records[0].read(1), want)


def test_memory_that_runs_short_while_loading_stops_at_the_overviews(path, monkeypatch):
    monkeypatch.setattr(warmup, "LOADING_LOOK_S", 0.0)                  # before every block
    with AdichtFile(path) as f:
        real, n = f.decode_block, []
        job = Loading(f, ROOM[Plan.EVERYTHING])

        def free():
            if len(n) < 40:
                return ROOM[Plan.EVERYTHING], INSTALLED
            return (500 if f.plan is Plan.EVERYTHING else 600) * MB, INSTALLED     # the samples given back are enough

        job.warmer.memory = free
        monkeypatch.setattr(f, "decode_block", lambda *a, **k: (n.append(f.plan), real(*a, **k))[1])
        with job:
            job.wait(lambda: _done(job.warmer))
        assert f.plan is Plan.OVERVIEWS and n == [Plan.EVERYTHING] * 40 + [Plan.OVERVIEWS] * (CHANNELS * N_BLOCKS - 40)


def test_switched_off_it_keeps_no_samples(path):
    with AdichtFile(path) as f:
        with Loading(f, ROOM[Plan.EVERYTHING], warm=False) as job:
            job.wait(lambda: f.plan is Plan.OVERVIEWS)
            time.sleep(0.05)
            assert job.warmer.decoded == 0
            job.warmer.set_warm(True)
            job.wait(lambda: _done(job.warmer))
            assert f.held_blocks(0) == N_BLOCKS
            job.warmer.set_warm(False)
            job.wait(lambda: f.held_blocks(0) == 0)
            assert f.plan is Plan.OVERVIEWS and f.summarised_blocks() == CHANNELS * N_BLOCKS


def test_a_cancelled_job_leaves_the_file_alone(path):
    f = AdichtFile(path)
    gate, inside = threading.Event(), threading.Event()

    class Slow(Memory):
        def __call__(self):
            inside.set()
            gate.wait(5)
            return super().__call__()

    w = Warmer(f, Timeline(f), memory=Slow(ROOM[Plan.EVERYTHING]))
    t = threading.Thread(target=lambda: w.run(lambda: False), daemon=True)
    t.start()
    assert inside.wait(5)
    done = []
    c = threading.Thread(target=lambda: (w.cancel(), f.close(), done.append(1)))
    c.start()
    time.sleep(0.05)
    assert not done                                                     # the plan is being made: the file is not closed under it
    gate.set()
    c.join(5)
    t.join(5)
    assert done and not t.is_alive() and w.decoded == 0


@pytest.mark.skipif(os.name == "nt", reason="the figure is not in /proc on Windows")
def test_the_cache_of_a_new_file_follows_the_memory_that_is_free(monkeypatch):
    monkeypatch.setattr(file_module, "memory_status", lambda: (2 * GB, 8 * GB))
    assert file_module.default_cache_bytes() == 512 * MB
    monkeypatch.setattr(file_module, "memory_status", lambda: (None, None))
    assert file_module.default_cache_bytes() == file_module.CACHE_MIN_BYTES
