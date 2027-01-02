"""Background prefetch and warm-up (``adichtion.ui.warmup``, ``AdichtFile.decode_block(cache=False)``).  Qt-free.

Here with a computer that has room for the summaries but not for the samples; ``test_memory.py`` has the other two."""
import threading
import time

import numpy as np
import pytest

from adichtion import AdichtFile
from adichtion.blocks import BLOCK_TICKS
from adichtion.memory import Plan
from adichtion.synth import SynthChannel, SynthRecord, write_synthetic
from adichtion.ui import warmup
from adichtion.ui.timeline import Timeline
from adichtion.ui.warmup import Activity, Warmer, channel_blocks

TICKS = (13 * BLOCK_TICKS + 5000, 7000)             # 14 blocks, the last one short; a single short block
RATE = 1000
N_BLOCKS = 15                                       # per channel


@pytest.fixture(scope="module")
def path(tmp_path_factory):
    rng = np.random.default_rng(5)
    channels = [SynthChannel(f"Ch{i}", "int16", ("cmH2O", 13.34, -0.635), 10.0) for i in range(3)]
    records = []
    for ticks in TICKS:
        r = SynthRecord(ticks)
        r.data = {c: np.clip(np.cumsum(rng.integers(-40, 41, ticks)), -32768, 32767).astype(np.int32) for c in range(3)}
        records.append(r)
    p = tmp_path_factory.mktemp("warm") / "warm.adicht"
    write_synthetic(p, channels, records, tick_rate=RATE)
    return str(p)


@pytest.fixture
def f(path):
    with AdichtFile(path) as f:
        f.keep(Plan.OVERVIEWS)
        yield f


def warmer(f, **kw):
    kw.setdefault("idle_s", 0.0)
    kw.setdefault("prefetch_idle_s", 0.0)
    kw.setdefault("memory", lambda: ((1 << 29) + (1 << 20), 8 << 30))        # 1 MB more than what is left alone
    return Warmer(f, Timeline(f), **kw)


def run_for(w, seconds=None, until=None, timeout=10.0, reports=None):
    """Run the job on a thread until ``until()`` (or ``seconds``), then stop it with its own stale flag."""
    stop = threading.Event()
    out = {}
    reports = [] if reports is None else reports
    t = threading.Thread(target=lambda: out.setdefault("n", w.run(stop.is_set, reports.append)))
    t.start()
    try:
        end = time.monotonic() + (seconds if seconds is not None else timeout)
        while time.monotonic() < end and not (until is not None and until()):
            time.sleep(0.005)
    finally:
        stop.set()
        t.join(5)
    assert not t.is_alive()
    return out["n"], reports


# -- the block map ----------------------------------------------------------------------------------------

def test_channel_blocks_cover_the_file_in_order(f):
    tl = Timeline(f)
    for c in range(3):
        b = channel_blocks(f, tl, c)
        assert len(b) == N_BLOCKS
        assert list(b.record[:14]) == [0] * 14 and b.record[14] == 1
        assert list(b.block[:14]) == list(range(14)) and b.block[14] == 0
        assert np.all(np.diff(b.start) > 0) and np.all(b.stop > b.start)
        assert b.start[0] == 0.0 and b.stop[-1] == pytest.approx(tl.duration_s)
        assert b.stop[13] == pytest.approx(TICKS[0] / RATE) and b.start[14] == pytest.approx(TICKS[0] / RATE)


def test_in_range_is_the_overlapping_blocks(f):
    b = channel_blocks(f, Timeline(f), 0)
    per = BLOCK_TICKS / RATE
    assert b.in_range(0.0, 1.0) == slice(0, 1)
    assert b.in_range(per - 1, per + 1) == slice(0, 2)
    assert b.in_range(per, per + 1) == slice(1, 2)               # a block that ends exactly at t0 is not in range
    assert b.in_range(3 * per + 1, 5 * per - 1) == slice(3, 5)
    s = b.in_range(1e6, 2e6)
    assert s.start == s.stop                                       # beyond the file: nothing


# -- decode_block(cache=False) ----------------------------------------------------------------------------

def test_decode_without_caching_leaves_the_summary_and_not_the_block(f):
    x = f.decode_block(0, 3, 0, cache=False)
    assert f.summary_store(0, 0).have[3]
    assert f._cache.nbytes == 0 and f.cache_stats() == (0, 1)
    y = f.decode_block(0, 3, 0)                                    # still a miss: it was never kept
    assert f.cache_stats() == (0, 2) and np.array_equal(x, y) and f._cache.nbytes > 0
    f.decode_block(0, 3, 0, cache=False)                           # cached now: served from the cache
    assert f.cache_stats() == (1, 2)


# -- warm-up ----------------------------------------------------------------------------------------------

def test_warm_up_fills_every_summary_and_keeps_the_cache_empty(f):
    w = warmer(f)
    reports = []
    n, _ = run_for(w, until=lambda: reports and reports[-1] == (3 * N_BLOCKS, 3 * N_BLOCKS), reports=reports)
    assert w.progress() == (3 * N_BLOCKS, 3 * N_BLOCKS)
    assert n == 3 * N_BLOCKS and f._cache.nbytes == 0
    assert reports[-1] == (3 * N_BLOCKS, 3 * N_BLOCKS)
    assert all(a[0] <= b[0] for a, b in zip(reports, reports[1:]))                 # the percentage never goes back
    for c in range(3):                                             # the summaries are the real ones
        x = f.records[0].read_raw(c, 0, BLOCK_TICKS)
        store = f.summary_store(0, c)
        assert store.mins[0].min() == x.min() and store.maxs[0].max() == x.max()


def test_warm_up_starts_at_the_view_with_the_visible_channels_first(f, monkeypatch):
    seen = []
    real = f.decode_block
    monkeypatch.setattr(f, "decode_block", lambda r, b, c, cache=True: (seen.append((c, r, b)), real(r, b, c, cache))[1])
    w = warmer(f)
    per = BLOCK_TICKS / RATE
    w.set_view(9.5 * per, [2, 0])                                  # in block 9; channel 2 is the first shown, 1 is hidden
    run_for(w, until=lambda: len(seen) >= 3 * N_BLOCKS)
    assert {c for c, _r, _b in seen[:2 * N_BLOCKS]} == {0, 2} and {c for c, _r, _b in seen[2 * N_BLOCKS:]} == {1}
    assert seen[:2] == [(2, 0, 9), (0, 0, 9)]                      # side by side: a view needs all of its channels
    for part in (seen[:2 * N_BLOCKS], seen[2 * N_BLOCKS:]):        # nearest the centre first, spreading outwards
        blocks = channel_blocks(f, Timeline(f), 0)
        middle = 0.5 * (blocks.start + blocks.stop)
        away = [abs(middle[b + (14 if r else 0)] - 9.5 * per) for _c, r, b in part]
        assert away == sorted(away)
    assert len(set(seen)) == 3 * N_BLOCKS


def test_warm_up_skips_what_the_view_already_decoded(f):
    for b in range(5):
        f.decode_block(0, b, 0)
    w = warmer(f)
    n, _ = run_for(w, until=lambda: w.progress()[0] == 3 * N_BLOCKS)
    assert n == 3 * N_BLOCKS - 5


def test_warm_up_off_decodes_nothing_and_on_again_resumes(f):
    w = warmer(f, warm=False)
    n, reports = run_for(w, seconds=0.3)
    assert n == 0 and w.progress()[0] == 0
    stop = threading.Event()
    t = threading.Thread(target=lambda: w.run(stop.is_set), daemon=True)
    t.start()
    try:
        time.sleep(0.1)
        w.set_warm(True)
        end = time.monotonic() + 10
        while w.progress()[0] < 3 * N_BLOCKS and time.monotonic() < end:
            time.sleep(0.01)
        assert w.progress()[0] == 3 * N_BLOCKS
    finally:
        stop.set()
        t.join(5)


def test_a_finished_sweep_idles_and_a_new_view_does_not_start_it_again(f):
    w = warmer(f)
    run_for(w, until=lambda: w.progress()[0] == 3 * N_BLOCKS)
    before = w.decoded
    stop = threading.Event()
    t = threading.Thread(target=lambda: w.run(stop.is_set), daemon=True)
    t.start()
    w.set_view(3.0, [0])
    time.sleep(0.4)
    stop.set()
    t.join(5)
    assert w.decoded == before


# -- user activity ----------------------------------------------------------------------------------------

def test_nothing_is_decoded_while_the_user_is_active(f):
    act = Activity()
    w = warmer(f, activity=act, idle_s=0.2, prefetch_idle_s=0.2)
    w.request_prefetch(0, (0.0, 1.0), (1.0, 40.0))
    stop = threading.Event()
    t = threading.Thread(target=lambda: w.run(stop.is_set), daemon=True)
    act.touch()
    t.start()
    try:
        end = time.monotonic() + 0.6
        while time.monotonic() < end:
            act.touch()                                            # a move every few ms
            time.sleep(0.005)
        assert w.decoded == 0 and f.cache_stats() == (0, 0)
        end = time.monotonic() + 5
        while w.decoded == 0 and time.monotonic() < end:           # quiet at last: it starts
            time.sleep(0.01)
        assert w.decoded > 0
    finally:
        stop.set()
        t.join(5)


class FrozenClock:
    """A clock that only moves when told to: ``Activity.quiet_for`` then does not depend on the runner's speed."""

    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


class WatchedActivity(Activity):
    """Counts the ``quiet_for`` calls that answered no: they only happen while the job waits for the user."""

    def __init__(self, clock):
        super().__init__(clock)
        self.refusals = 0

    def quiet_for(self, seconds):
        quiet = super().quiet_for(seconds)
        if not quiet:
            self.refusals += 1
        return quiet


def test_an_interaction_pauses_a_running_sweep_at_once(f, monkeypatch):
    real = f.decode_block
    monkeypatch.setattr(f, "decode_block", lambda *a, **k: (time.sleep(0.02), real(*a, **k))[1])   # also on a slow runner
    clock = FrozenClock()
    act = WatchedActivity(clock)
    w = warmer(f, activity=act, idle_s=0.4)
    stop = threading.Event()
    t = threading.Thread(target=lambda: w.run(stop.is_set), daemon=True)
    t.start()

    def wait_for(cond, what):
        end = time.monotonic() + 10
        while not cond() and time.monotonic() < end:
            time.sleep(0.005)
        assert cond(), what

    try:
        wait_for(lambda: w.decoded >= 3, "the sweep did not start")
        act.touch()
        # a block in flight may finish, but once the job is waiting for the user (it has been refused twice) nothing
        # more may follow, however long the user stays quiet
        wait_for(lambda: act.refusals >= 2, "the job did not wait for the user")
        n = w.decoded
        time.sleep(0.3)
        assert w.decoded == n                                      # paused: the quiet period never started
        clock.now += 1.0                                           # the user has now been quiet for longer than idle_s
        wait_for(lambda: w.decoded > n, "the sweep did not resume")
    finally:
        stop.set()
        t.join(5)


# -- stopping ---------------------------------------------------------------------------------------------

def test_stale_stops_the_job_quickly(f):
    w = warmer(f)
    stop = threading.Event()
    t = threading.Thread(target=lambda: w.run(stop.is_set), daemon=True)
    t.start()
    end = time.monotonic() + 5
    while w.decoded < 2 and time.monotonic() < end:
        time.sleep(0.002)
    stop.set()
    t.join(2)
    assert not t.is_alive()
    assert w.decoded < 3 * N_BLOCKS


def test_cancel_returns_after_the_block_in_flight_and_nothing_follows(f, monkeypatch):
    real = f.decode_block
    inside, release = threading.Event(), threading.Event()

    def slow(r, b, c, cache=True):
        inside.set()
        release.wait(5)
        return real(r, b, c, cache)

    monkeypatch.setattr(f, "decode_block", slow)
    w = warmer(f)
    stop = threading.Event()
    t = threading.Thread(target=lambda: w.run(stop.is_set), daemon=True)
    t.start()
    assert inside.wait(5)
    done = []
    c = threading.Thread(target=lambda: (w.cancel(), done.append(1)))
    c.start()
    time.sleep(0.1)
    assert not done                                                # cancel waits for the block being decoded
    release.set()
    c.join(5)
    t.join(5)
    assert done and not t.is_alive() and w.decoded == 1


def test_a_file_that_keeps_failing_is_left_alone(f, monkeypatch):
    monkeypatch.setattr(warmup, "MAX_FAILURES", 5)
    calls, reports = [], []

    def boom(*a, **k):
        calls.append(1)
        raise OSError("gone")

    monkeypatch.setattr(f, "decode_block", boom)
    w = warmer(f)
    n, _ = run_for(w, until=lambda: (0, 0) in reports, reports=reports)
    assert n == 0 and len(calls) == 5 and w.given_up and w.finished and reports.count((0, 0)) == 1


def _damaged(f, monkeypatch, bad, calls):
    """``f`` as if the blocks ``bad`` (record, block, channel) could not be decoded; ``calls`` gets every block asked for."""
    real = f.decode_block

    def decode(r, b, c, cache=True):
        calls.append((r, b, c))
        if (r, b, c) in bad:
            raise ValueError("damaged")
        return real(r, b, c, cache)

    monkeypatch.setattr(f, "decode_block", decode)


def test_a_damaged_stretch_is_passed_over(f, monkeypatch):
    bad, calls, reports = {(0, b, c) for b in range(4, 7) for c in range(3)}, [], []
    _damaged(f, monkeypatch, bad, calls)
    per = BLOCK_TICKS / RATE
    w = warmer(f)
    w.set_view(5.5 * per, [0, 1, 2])                               # the user looks at it: it is the first the sweep comes to
    run_for(w, until=lambda: w.finished, reports=reports)
    assert w.finished and not w.given_up and reports[-1] == (3 * N_BLOCKS, 3 * N_BLOCKS)
    assert w.decoded == 3 * N_BLOCKS - 9 == f.summarised_blocks() and sorted(calls) == sorted(set(calls)) and bad <= set(calls)
    calls.clear()
    w.request_prefetch(1, (2 * per, 4 * per), (5 * per, 9 * per))  # the view next to it: blocks 2, 3 and 5 to 8
    w.set_view(3.5 * per, [1])
    run_for(w, until=lambda: w.decoded >= 3 * N_BLOCKS - 9 + 4)
    assert sorted(calls) == [(0, 2, 1), (0, 3, 1), (0, 7, 1), (0, 8, 1)]


def test_the_memory_is_looked_after_when_the_loading_has_been_given_up(f, monkeypatch):
    monkeypatch.setattr(warmup, "MAX_FAILURES", 5)
    monkeypatch.setattr(warmup, "MEMORY_LOOK_S", 0.02)
    monkeypatch.setattr(warmup, "IDLE_POLL_S", 0.01)
    bad, calls, free = {(0, b, c) for b in range(2, 14) for c in range(3)}, [], [4 << 30]
    _damaged(f, monkeypatch, bad, calls)
    w = warmer(f, memory=lambda: (free[0], 8 << 30))
    w.set_view(0.0, [0, 1, 2])
    seen = []

    def short():                                                   # of memory, once it has given up
        if w.given_up and not seen:
            seen.append((f.plan, f.held_blocks(0)))
            free[0] = 100 << 20
        return f.plan is Plan.ON_DEMAND

    run_for(w, until=short)
    assert seen == [(Plan.EVERYTHING, 2)] and f.plan is Plan.ON_DEMAND and f.held_blocks(0) == 0
    free[0] = 4 << 30
    w.set_warm(False)
    run_for(w, until=lambda: f.plan is Plan.OVERVIEWS)
    assert not w.given_up
    bad.clear()                                                    # (the drive is there again)
    w.set_warm(True)                                               # switched off and on: another try, from the beginning
    run_for(w, until=lambda: w.finished)
    assert w.progress() == (3 * N_BLOCKS, 3 * N_BLOCKS) == (f.kept_blocks(), 3 * N_BLOCKS) and f.plan is Plan.EVERYTHING


def test_memory_that_runs_short_is_given_back_while_the_user_never_rests(f, monkeypatch):
    monkeypatch.setattr(warmup, "LOADING_LOOK_S", 0.02)
    free, act = [(1 << 29) + (1 << 20)], Activity(lambda: 0.0)
    act.touch()                                                    # he goes on and on
    w = warmer(f, activity=act, idle_s=0.4, memory=lambda: (free[0], 8 << 30))
    plans = []

    def step():
        plans.append(f.plan)
        free[0] = 100 << 20
        return f.plan is Plan.ON_DEMAND

    run_for(w, until=step)
    assert plans[0] is Plan.OVERVIEWS and plans[-1] is Plan.ON_DEMAND and w.decoded == 0


def test_a_document_without_a_table_of_its_blocks_is_loaded_too(tmp_path):
    """Its Map stream can only be scanned (docs/FORMAT.md): the blocks are known from the headers in the chain."""
    rng = np.random.default_rng(9)
    records = [SynthRecord(t, data={c: np.cumsum(rng.integers(-40, 41, t)).astype(np.int32) for c in range(2)}) for t in (6 * BLOCK_TICKS + 99, 500)]
    maps = {}
    for layout in ("sequential", "legacy"):
        p = tmp_path / f"{layout}.adicht"
        write_synthetic(p, [SynthChannel("A"), SynthChannel("B")], records, tick_rate=RATE, layout=layout)
        with AdichtFile(p) as doc:
            assert (len(doc.block_table(0).record) == 0) == (layout == "legacy")
            maps[layout] = [channel_blocks(doc, Timeline(doc), c) for c in range(2)]
            w = warmer(doc, memory=lambda: (4 << 30, 8 << 30))
            run_for(w, until=lambda: w.finished)
            assert w.progress() == (16, 16) and doc.plan is Plan.EVERYTHING and [doc.held_blocks(c) for c in range(2)] == [8, 8]
    for a, b in zip(*maps.values()):
        assert np.array_equal(a.record, b.record) and np.array_equal(a.block, b.block)
        assert np.allclose(a.start, b.start) and np.allclose(a.stop, b.stop)


# -- prefetch ---------------------------------------------------------------------------------------------

def test_prefetch_caches_the_blocks_next_to_the_view(f):
    per = BLOCK_TICKS / RATE
    w = warmer(f, warm=False)
    w.request_prefetch(0, (4 * per, 6 * per), (8 * per, 10 * per))            # blocks 4, 5 and 8, 9
    run_for(w, until=lambda: w.decoded >= 4)
    assert w.decoded == 4
    hits0, misses0 = f.cache_stats()
    for b in (4, 5, 8, 9):
        f.decode_block(0, b, 0)
    assert f.cache_stats() == (hits0 + 4, misses0)                 # all served from the cache
    f.decode_block(0, 6, 0)
    assert f.cache_stats()[1] == misses0 + 1                       # the one in between was not prefetched


def test_prefetch_goes_outwards_from_the_view_on_both_sides(f, monkeypatch):
    seen = []
    real = f.decode_block
    monkeypatch.setattr(f, "decode_block", lambda r, b, c, cache=True: (seen.append((b, cache)), real(r, b, c, cache))[1])
    per = BLOCK_TICKS / RATE
    w = warmer(f, warm=False)
    w.request_prefetch(1, (1 * per, 4 * per), (6 * per, 9 * per))             # before: blocks 1-3, after: 6-8
    run_for(w, until=lambda: len(seen) >= 6)
    assert seen == [(6, True), (3, True), (7, True), (2, True), (8, True), (1, True)]


def test_a_newer_prefetch_request_replaces_the_older_one(f, monkeypatch):
    seen = []
    real = f.decode_block
    monkeypatch.setattr(f, "decode_block", lambda r, b, c, cache=True: (seen.append(b), real(r, b, c, cache))[1])
    per = BLOCK_TICKS / RATE
    act = Activity()
    w = warmer(f, warm=False, activity=act, prefetch_idle_s=0.15)
    stop = threading.Event()
    t = threading.Thread(target=lambda: w.run(stop.is_set), daemon=True)
    act.touch()
    t.start()
    w.request_prefetch(0, (0.0, 0.0), (1 * per, 4 * per))
    w.request_prefetch(0, (0.0, 0.0), (10 * per, 12 * per))        # before the first one was started
    end = time.monotonic() + 5
    while len(seen) < 2 and time.monotonic() < end:
        time.sleep(0.01)
    stop.set()
    t.join(5)
    assert seen == [10, 11]


def test_prefetch_is_capped_per_side(f, monkeypatch):
    from adichtion.ui import warmup
    monkeypatch.setattr(warmup, "PREFETCH_MAX_BLOCKS", 2)
    w = warmer(f, warm=False)
    w.request_prefetch(0, (0.0, 0.0), (0.0, 14 * BLOCK_TICKS / RATE))
    n, _ = run_for(w, seconds=0.4)
    assert n == 2


def test_thread_block_requests_count_only_the_calling_thread(f):
    f.decode_block(0, 1, 0)
    mine = f.thread_block_requests()
    t = threading.Thread(target=lambda: [f.decode_block(0, b, 1, cache=False) for b in range(4)])
    t.start()
    t.join()
    assert f.thread_block_requests() == mine                       # another thread's decodes (and the shared stats) do not count
    f.decode_block(0, 2, 0)
    assert f.thread_block_requests() == mine + 1


def test_the_file_counts_its_summaries_once_each(f):
    assert f.summarised_blocks() == 0
    f.decode_block(0, 3, 0)
    f.decode_block(0, 3, 0, cache=False)                           # the same block again: still one summary
    f.decode_block(0, 3, 1)
    assert f.summarised_blocks() == 2
    ts = [threading.Thread(target=lambda: [f.decode_block(1, 0, c, cache=False) for c in range(3) for _ in range(20)])
          for _ in range(4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert f.summarised_blocks() == 5                              # three more, however many threads raced for them
    f.clear_cache()
    assert f.summarised_blocks() == 0


def test_a_long_sweep_wait_does_not_starve_a_prefetch_request(f):
    act = Activity()
    w = warmer(f, activity=act, idle_s=0.5, prefetch_idle_s=0.1)
    stop = threading.Event()
    t = threading.Thread(target=lambda: w.run(stop.is_set), daemon=True)
    act.touch()
    t.start()
    try:
        end = time.monotonic() + 1.2
        while time.monotonic() < end:
            act.touch()                                            # the user keeps panning: never 0.5 s of quiet ...
            time.sleep(0.2)
            w.request_prefetch(0, (0.0, 0.0), (0.0, 3.0))          # ... but a screen's worth of calm for the prefetch
        assert w.decoded >= 1 and f.summary_store(0, 1) is None    # the prefetch ran; the sweep (channel 1 too) did not
    finally:
        stop.set()
        t.join(5)


def test_a_new_view_reorders_only_what_is_left_and_nothing_is_decoded_twice(f, monkeypatch):
    seen = []
    real = f.decode_block
    monkeypatch.setattr(f, "decode_block", lambda r, b, c, cache=True: (seen.append((c, r, b)), real(r, b, c, cache))[1])
    w = warmer(f)
    stop = threading.Event()
    t = threading.Thread(target=lambda: w.run(stop.is_set), daemon=True)
    t.start()
    try:
        end = time.monotonic() + 5
        while len(seen) < 10 and time.monotonic() < end:
            time.sleep(0.002)
        w.set_view(13.5 * BLOCK_TICKS / RATE, [1])
        end = time.monotonic() + 10
        while w.progress()[0] < 3 * N_BLOCKS and time.monotonic() < end:
            time.sleep(0.01)
    finally:
        stop.set()
        t.join(5)
    assert w.progress() == (3 * N_BLOCKS, 3 * N_BLOCKS)
    assert len(seen) == len(set(seen)) == 3 * N_BLOCKS             # every block once, none repeated after the re-order
