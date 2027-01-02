"""A recording there is memory for: it is loaded when it is opened, and from then on every picture shows the samples of its
view at once, however it is moved.  And what happens when there is room for a part of it, or when memory runs short."""
import gc
import io
import json
import weakref

import numpy as np
import pytest
from PySide6.QtCore import QCoreApplication

from adichtion import AdichtFile, perf
from adichtion.blocks import BLOCK_TICKS
from adichtion.memory import Plan
from adichtion.synth import SynthChannel, SynthRecord, write_synthetic
from adichtion.ui import channel_stack, lod
from adichtion.ui.timeline import Timeline
from helpers import loaded as is_loaded
from helpers import at_rest, pump, wait_until

RATE = 1000
BLOCKS = (20, 3)                                    # two records, of 320 s and 48 s
FREE = {Plan.EVERYTHING: 4 << 30, Plan.OVERVIEWS: (1 << 29) + (2 << 20), Plan.ON_DEMAND: 0}
INSTALLED = 8 << 30


@pytest.fixture(scope="module")
def doc(tmp_path_factory):
    rng = np.random.default_rng(31)
    channels = [SynthChannel("A", "int16", ("cmH2O", 13.34, -0.635), 10.0), SynthChannel("B", "int16", ("L/s", -2.5, 0.1), 5.0),
                SynthChannel("C", "float32")]
    records = []
    for i, blocks in enumerate(BLOCKS):
        n = blocks * BLOCK_TICKS
        walk = np.clip(np.cumsum(rng.integers(-40, 41, (2, n)), axis=1), -32768, 32767).astype(np.int32)
        records.append(SynthRecord(n, start_utc=1_700_000_000.0 + 1000.0 * i,
                                   data={0: walk[0], 1: walk[1], 2: np.sin(np.arange(n) / 50.0).astype(np.float32)}))
    path = tmp_path_factory.mktemp("memory") / "memory.adicht"
    write_synthetic(path, channels, records, tick_rate=RATE)
    return str(path)


class Memory:
    """What the computer says of its memory: room for ``plan``."""

    def __init__(self, plan: Plan):
        self.free = FREE[plan]

    def __call__(self):
        return self.free, INSTALLED


def _open(qapp, window, path, plan=Plan.EVERYTHING, loaded=True):
    """The file open on a computer with room for ``plan``, and everything the plan keeps in memory."""
    window.stack.memory = memory = Memory(plan)
    window.open_file_sync(path)
    st = window.stack
    st.warmer.idle_s = 0.0
    if loaded:
        assert wait_until(qapp, lambda: is_loaded(st), timeout=30)
        assert st.file.plan is plan
        st.warmer.prefetch_idle_s = 1e9
        assert at_rest(qapp, st)
    return st, memory


class _Jobs:
    """What the worker is asked for, and the quick pictures drawn meanwhile."""

    def __init__(self, st, monkeypatch):
        self.asked, self.quick = [], []
        submit, curve = st.runner.submit, lod.curve_for_range

        def record(kind, job, *a, **kw):
            self.asked.append(list(job.args[2]))
            return submit(kind, job, *a, **kw)

        def quick(f, tl, c, *a, coarse=False, **kw):
            if coarse:
                self.quick.append(c)
            return curve(f, tl, c, *a, coarse=coarse, **kw)

        monkeypatch.setattr(st.runner, "submit", record)
        monkeypatch.setattr(lod, "curve_for_range", quick)


def _one_picture(st):
    """The events of one move, and nothing that comes later."""
    assert st.one_paint._held
    QCoreApplication.sendPostedEvents()             # (the events there are, not those posted meanwhile)
    assert not st.one_paint._held


def _slow(st):
    """A computer on which a curve takes 4 ms: the time there is for a picture is enough for one or two of them."""
    t = [st._clock()]

    def tick():
        t[0] += 0.004
        return t[0]

    st._clock = tick


def _decoded_afresh(path, st, c):
    """The curve on screen as the worker makes it, from a file that has just been opened."""
    with AdichtFile(path) as f:
        f.keep(st.file.plan)
        return lod.detail_for_range(f, Timeline(f), c, st._grid().over(*st.plots[c]._detail_cover))


def test_it_is_loaded_while_the_user_moves_the_view(qapp, window, doc):
    window.stack.memory = Memory(Plan.EVERYTHING)
    window.open_file_sync(doc)
    st, f = window.stack, window.file
    st.warmer.idle_s = st.warmer.prefetch_idle_s = 1e9              # nobody is ever quiet for that long
    total = sum(BLOCKS) * 3
    x0 = 10.0
    while st.warmer.progress() != (total, total):
        x0 = (x0 + 0.5) % 300.0
        st.set_range(x0, x0 + 10.0)
        pump(qapp, 0.005)
    assert f.plan is Plan.EVERYTHING and [f.held_blocks(c) for c in range(3)] == [sum(BLOCKS)] * 3
    assert f._cache.nbytes == 0
    assert wait_until(qapp, lambda: is_loaded(st) and window.warm_label.text() == "", timeout=5)


MOVES = {
    "a pan": [(100.0, 120.0), (102.0, 122.0), (104.0, 124.0), (110.0, 130.0), (116.0, 136.0), (122.0, 142.0), (128.0, 148.0)],
    "a pan back": [(100.0, 120.0), (97.0, 117.0), (90.0, 110.0), (80.0, 100.0), (70.0, 90.0)],
    "a zoom in": [(100.0, 120.0), (102.0, 116.0), (105.0, 112.0), (107.0, 109.0), (107.5, 107.9), (107.6, 107.62)],
    "a zoom out": [(100.0, 101.0), (98.0, 104.0), (90.0, 130.0), (40.0, 200.0), (0.0, 368.0)],
    "jumps": [(100.0, 120.0), (300.0, 320.0), (310.0, 330.0), (340.0, 360.0), (5.0, 5.2), (0.0, 368.0), (200.0, 260.0)],
}


@pytest.mark.parametrize("name", sorted(MOVES))
def test_every_picture_shows_the_samples_of_its_view(qapp, window, doc, monkeypatch, name):
    st, _ = _open(qapp, window, doc)
    jobs, decoded = _Jobs(st, monkeypatch), st.file.cache_stats()
    for t0, t1 in MOVES[name]:
        st.set_range(t0, t1)
        _one_picture(st)                            # the curves come with the move, not after it
        for c in st.visible_channels:
            p = st.plots[c]
            assert p.detail_covers(*st.view_range(), st.column_s()) and not len(p._edge_x) and p.level != "coarse"
            x, y, level, column_s = _decoded_afresh(doc, st, c)
            assert (p.level, p._column_s) == (level, column_s)
            assert np.array_equal(p._curve_x, x, equal_nan=True) and np.array_equal(p._curve_y, y, equal_nan=True)
    assert at_rest(qapp, st)                        # the pass that follows the last move finds nothing to do
    assert not jobs.asked and not jobs.quick and st.file.cache_stats() == decoded


def test_a_picture_has_only_so_much_time_for_curves_that_can_wait(qapp, window, doc, monkeypatch):
    st, _ = _open(qapp, window, doc)
    for name in ("CURVES_ZOOM_MS", "CURVES_PAN_MS"):
        monkeypatch.setattr(channel_stack, name, -1.0)          # no time at all
    st.set_range(100.0, 120.0)
    assert at_rest(qapp, st)

    def sharp():
        return [c for c in st.visible_channels if st.plots[c].detail_covers(*st.view_range(), st.column_s())]

    st.set_range(300.0, 320.0)                      # a jump: there is nothing to show meanwhile, so all of them are made
    _one_picture(st)
    assert sharp() == [0, 1, 2]
    st.set_range(304.0, 316.0)                      # a zoom: the curves on screen are a little soft, and stay
    _one_picture(st)
    assert sharp() == []
    assert at_rest(qapp, st) and sharp() == [0, 1, 2]           # at rest there is time for all of them


def test_the_channels_take_turns(qapp, window, doc, monkeypatch):
    st, _ = _open(qapp, window, doc)
    st.set_range(100.0, 120.0)
    assert at_rest(qapp, st)
    made = []
    real = lod.detail_for_range
    monkeypatch.setattr(lod, "detail_for_range", lambda f, tl, c, *a, **kw: made.append(c) or real(f, tl, c, *a, **kw))
    _slow(st)
    st._turn, turns = 0, []
    for k in range(1, 7):
        made.clear()
        monkeypatch.setattr(st, "view_range", lambda r=(100.0 + k / 10, 120.0 - k / 10): r)
        monkeypatch.setattr(st, "column_s", lambda s=(20.0 - k / 5) / 1300: s)
        st._curves_from_memory()
        turns.append(list(made))
    assert turns == [[0], [1], [2], [0], [1], [2]]


def test_a_pan_has_its_curves_made_ahead_a_few_at_a_time(qapp, window, doc, monkeypatch):
    st, _ = _open(qapp, window, doc)
    st.set_range(100.0, 120.0)
    assert at_rest(qapp, st)                        # the curves have their margins
    monkeypatch.setattr(channel_stack, "CURVES_PAN_MS", 5.0)        # time for one of them
    _slow(st)

    def covers():
        return [st.plots[c]._detail_cover for c in st.visible_channels]

    here = pytest.approx((95.0, 125.0))
    assert covers() == [here] * 3
    st._turn = 0
    for k, t0 in enumerate((101.0, 101.5, 102.0), 1):       # the curves end 4 s ahead: under 35 % of the view
        st.set_range(t0, t0 + 20.0)
        _one_picture(st)
        made = covers()
        assert made[k:] == [here] * (3 - k)
        x0 = st.view_range()[0]                     # a quarter behind and one and a quarter ahead
        assert made[k - 1] == pytest.approx((x0 - 5.0, x0 + 45.0)) and all(c == made[i] for i, c in enumerate(covers()))
    st.set_range(104.0, 124.0)                      # all of them reach far enough
    _one_picture(st)
    assert covers() == made
    st.set_range(97.0, 117.0)                       # a turn, and nearly where they begin
    _one_picture(st)
    x0 = st.view_range()[0]
    assert covers() == [pytest.approx((x0 - 25.0, x0 + 25.0)), made[1], made[2]]


def test_what_is_loaded_first_is_shown_from_memory_first(qapp, window, doc, monkeypatch):
    """Half way through the loading: a view in the part that is there, and one that is not."""
    st, _ = _open(qapp, window, doc, loaded=False)
    st.warmer.cancel()
    f = st.file
    assert at_rest(qapp, st)
    f.keep(Plan.ON_DEMAND)                          # (whatever was loaded before the cancel)
    f.keep(Plan.EVERYTHING)
    for c in range(3):
        for b in range(6):                          # the first 96 s
            f.decode_block(0, b, c, cache=False)
    jobs = _Jobs(st, monkeypatch)
    st.set_range(30.0, 50.0)
    _one_picture(st)
    assert at_rest(qapp, st)
    st.set_range(70.0, 94.0)                        # the margin reaches past what is there: the view alone
    _one_picture(st)
    assert all(st.plots[c]._detail_cover == pytest.approx((70.0, 94.0)) for c in range(3)) and not jobs.asked and not jobs.quick
    assert at_rest(qapp, st) and not jobs.asked and not jobs.quick
    st._coarse_ms, st._coarse_end = 0.0, 0.0
    st.set_range(200.0, 220.0)                      # not loaded: the quick picture, and the worker
    _one_picture(st)
    assert sorted(jobs.quick) == [0, 1, 2]
    assert wait_until(qapp, lambda: all(st.plots[c].detail_covers(200.0, 220.0, st.column_s()) for c in range(3)), timeout=20)
    assert jobs.asked == [[0, 1, 2]]


def test_with_room_for_the_overviews_alone_the_wide_views_are_made_at_once(qapp, window, doc, monkeypatch):
    st, _ = _open(qapp, window, doc, Plan.OVERVIEWS)
    assert [st.file.held_blocks(c) for c in range(3)] == [0, 0, 0]
    assert all(p._column_s for p in st.plots)       # the whole recording, in strokes now that all of it has been read
    jobs = _Jobs(st, monkeypatch)
    for t0, t1 in ((10.0, 360.0), (30.0, 365.0), (0.0, 345.0), (0.0, 368.0)):
        st.set_range(t0, t1)
        _one_picture(st)
        assert all(st.plots[c].detail_covers(t0, t1, st.column_s()) and st.plots[c]._column_s for c in range(3))
    assert at_rest(qapp, st) and not jobs.asked and not jobs.quick
    st.set_range(100.0, 110.0)                      # a close one: the samples have to be decoded
    assert wait_until(qapp, lambda: all(st.plots[c].detail_covers(100.0, 110.0, st.column_s()) for c in range(3)), timeout=20)
    assert jobs.asked and st.file.plan is Plan.OVERVIEWS


def test_the_button_a_fits_the_curve_of_the_present_view(qapp, window, doc):
    """Pressed before the picture of a move has been drawn (a busy computer), too."""
    st, _ = _open(qapp, window, doc)
    p = st.plots[0]
    fitted = []
    for wait in (True, False):
        st.set_range(100.0, 101.0)
        assert at_rest(qapp, st)
        p.btn_y_auto.click()
        st.zoom_reset()
        if wait:
            assert at_rest(qapp, st)
        p.btn_y_auto.click()
        fitted.append(tuple(p.vb.viewRange()[1]))
    lo, hi = p.visible_y_range()
    assert fitted[0] == fitted[1] and fitted[0][0] < lo < hi < fitted[0][1]


def test_curves_from_the_block_index_are_made_again_when_it_is_loaded(qapp, window, doc, monkeypatch):
    """The whole recording is shown while it is loaded, in the coarse curve of the index at first; a plot that is switched off
    meanwhile is no different when it comes back."""
    monkeypatch.setattr(lod, "STROKE_RECORDS", 1)       # (as if the two records were hundreds)
    monkeypatch.setattr(channel_stack.Warmer, "run", lambda self, stale, report: None)      # (the test decodes the blocks)
    st, _ = _open(qapp, window, doc, loaded=False)
    f = st.file
    assert at_rest(qapp, st) and all(p.from_block_index for p in st.plots)
    submit = st.runner.submit
    monkeypatch.setattr(st.runner, "submit", lambda kind, job: submit(kind, lambda stale, report: None))    # (nor does the worker)
    f.keep(Plan.EVERYTHING)
    marked, asked = [], []
    real, schedule = channel_stack.ChannelPlot.mark_outdated, st._schedule_render
    monkeypatch.setattr(channel_stack.ChannelPlot, "mark_outdated", lambda p: marked.append(p.index) or real(p))
    st.set_visible_channels([0, 1])
    assert at_rest(qapp, st)
    monkeypatch.setattr(st, "_schedule_render", lambda: asked.append(1) or schedule())
    for c in range(3):
        for r, blocks in enumerate(BLOCKS):
            for b in range(blocks):
                f.decode_block(r, b, c, cache=False)
        for _ in range(3):                              # the background says how far it has come
            st._on_warm_progress(st._warm_job, "warm", (f.kept_blocks(), sum(BLOCKS) * 3))
        assert marked == list(range(c + 1)) and len(asked) == c + 1         # each once, and no pass for nothing
    st.set_visible_channels(range(3))
    assert at_rest(qapp, st) and all(p._column_s for p in st.plots)
    monkeypatch.setattr(lod, "STROKE_RECORDS", 200)
    for c in range(3):
        x, y, *_ = _decoded_afresh(doc, st, c)
        assert np.array_equal(st.plots[c]._curve_x, x, equal_nan=True) and np.array_equal(st.plots[c]._curve_y, y, equal_nan=True)


def test_memory_running_short_gives_the_samples_back_and_the_view_goes_on(qapp, window, doc, monkeypatch):
    from adichtion.ui import warmup
    monkeypatch.setattr(warmup, "MEMORY_LOOK_S", 0.05)
    st, memory = _open(qapp, window, doc)
    st.set_range(100.0, 120.0)
    assert at_rest(qapp, st)                        # the curves have their margins
    shown = [(st.plots[c]._curve_x, st.plots[c]._curve_y) for c in range(3)]
    memory.free = 1 << 20
    assert wait_until(qapp, lambda: st.file.plan is Plan.ON_DEMAND, timeout=10)         # the samples first, then the fine summaries
    assert [st.file.held_blocks(c) for c in range(3)] == [0, 0, 0]
    assert all(st.plots[c]._curve_x is x and st.plots[c]._curve_y is y for c, (x, y) in enumerate(shown))      # the picture stays
    jobs = _Jobs(st, monkeypatch)
    st.set_range(200.0, 220.0)
    assert wait_until(qapp, lambda: all(st.plots[c].detail_covers(200.0, 220.0, st.column_s()) for c in range(3)), timeout=20)
    assert jobs.asked
    for c in range(3):
        x, y, *_ = _decoded_afresh(doc, st, c)
        assert np.array_equal(st.plots[c]._curve_x, x) and np.array_equal(st.plots[c]._curve_y, y)
    memory.free = FREE[Plan.EVERYTHING]             # memory to spare again: it is not loaded over and over
    pump(qapp, 0.3)
    assert st.file.plan is Plan.ON_DEMAND


def test_the_memory_is_given_back_with_the_file_and_when_the_indexing_is_switched_off(qapp, window, doc, synthetic):
    st, _ = _open(qapp, window, doc)
    first = weakref.ref(st.file._held)
    window.act_warmup.setChecked(False)
    assert wait_until(qapp, lambda: st.file.plan is Plan.OVERVIEWS and first() is None, timeout=10)
    window.act_warmup.setChecked(True)              # on again: loaded again
    assert wait_until(qapp, lambda: st.file.held_blocks(0) == sum(BLOCKS) and st.warmer.progress()[0] == sum(BLOCKS) * 3, timeout=30)
    old, asked = [weakref.ref(st.file._held), weakref.ref(st.file.summaries(0))], []
    was = st.memory
    st.memory = lambda: asked.append(old[0]()) or was()
    window.open_file_sync(synthetic["path"])
    assert wait_until(qapp, lambda: asked, timeout=10) and asked[0] is None     # before the plan for the new one is made
    pump(qapp, 0.1)
    gc.collect()
    assert [r() for r in old] == [None, None]
    window.close_file()


def test_the_plan_and_the_curves_are_timed_in_numbers_alone(qapp, window, doc, tmp_path):
    out = io.StringIO()
    perf.configure(True, str(tmp_path / "perf.jsonl"), stream=out)
    try:
        st, memory = _open(qapp, window, doc)
        st.set_range(100.0, 120.0)
        _one_picture(st)
        names = perf.summary()
    finally:
        perf.configure(False)
    assert names["curve.from_memory"]["count"] >= 3
    text = (tmp_path / "perf.jsonl").read_text()
    plan = [json.loads(line) for line in text.splitlines() if '"memory.plan"' in line]
    assert len(plan) == 1 and plan[0]["everything"] == 1 and plan[0]["overviews"] == 0
    assert plan[0]["free_mb"] == pytest.approx(memory.free / 1e6, abs=0.01) and 0.0 < plan[0]["samples_mb"] < plan[0]["free_mb"]
    assert "adicht" not in text + out.getvalue()
