"""More channels than the window has room for: the plots that are scrolled out of sight stay behind while the view moves, and are
where the others are as soon as they are seen, or the view is at rest."""
import numpy as np
import pytest
from PySide6.QtGui import QImage

from adichtion import AdichtFile
from adichtion.blocks import BLOCK_TICKS
from adichtion.synth import SynthChannel, SynthRecord, write_synthetic
from helpers import loaded, pump, wait_until

CHANNELS = 9


@pytest.fixture(scope="module")
def many(tmp_path_factory):
    rng = np.random.default_rng(5)
    n = 6 * BLOCK_TICKS
    record = SynthRecord(n, start_utc=1_700_000_000.0)
    record.data = {c: np.clip(np.cumsum(rng.integers(-40, 41, n)), -32768, 32767).astype(np.int32) for c in range(CHANNELS)}
    path = tmp_path_factory.mktemp("many") / "many.adicht"
    write_synthetic(path, [SynthChannel(f"C{c}", "int16", ("cmH2O", 13.34, -0.635), 10.0) for c in range(CHANNELS)], [record], tick_rate=1000)
    return str(path)


def _at_rest(qapp, st) -> bool:
    return wait_until(qapp, lambda: not st._timer.isActive(), timeout=20)


def _open(qapp, window, path, memory=4 << 30):
    """The file at 20 to 40 s, in a window too low for all its plots, on a computer with room for it (or without)."""
    window.resize(1200, 480)
    window.stack.memory = lambda: (memory, 8 << 30)
    window.open_file_sync(path)
    st = window.stack
    st.warmer.idle_s, st.warmer.prefetch_idle_s = 0.0, 1e9
    if memory:
        assert wait_until(qapp, lambda: loaded(st), timeout=30)
    else:
        window.act_warmup.setChecked(False)
    st.set_range(20.0, 40.0)
    assert _at_rest(qapp, st)
    assert wait_until(qapp, lambda: all(st.plots[c].detail_covers(20.0, 40.0, st.column_s()) for c in st.visible_channels), timeout=20)
    seen = [c for c in st.visible_channels if st.plots[c].vb.in_sight()]
    hidden = [c for c in st.visible_channels if c not in seen]
    assert seen and hidden and seen + hidden == list(range(CHANNELS))
    return st, seen, hidden


def _range(st, c):
    return tuple(st.plots[c].vb.viewRange()[0])


def _picture(p) -> QImage:
    return p.widget.viewport().grab().toImage()


def test_the_plots_out_of_sight_follow_when_the_view_is_at_rest(qapp, window, many):
    st, seen, hidden = _open(qapp, window, many)
    curves = {c: st.plots[c]._curve_x for c in hidden}
    for _ in range(3):
        st.plots[seen[-1]].vb.pan_fraction(0.6)
    qapp.processEvents()
    there = st.view_range()
    assert there[0] == pytest.approx(56.0, abs=0.1)
    assert all(_range(st, c) == there and not st.plots[c].vb.behind for c in seen)
    assert all(_range(st, c) == (20.0, 40.0) and st.plots[c].vb.behind for c in hidden)
    assert all(st.plots[c]._curve_x is curves[c] for c in hidden)           # nor has one been given a curve
    assert all(st.plots[c].detail_covers(*there, st.column_s()) for c in seen)
    assert _at_rest(qapp, st)
    assert all(_range(st, c) == st.view_range() == there and not st.plots[c].vb.behind for c in hidden)
    assert all(st.plots[c].detail_covers(*there, st.column_s()) for c in hidden)


def test_a_plot_that_comes_into_sight_is_where_the_others_are(qapp, window, many):
    st, seen, hidden = _open(qapp, window, many)
    last = st.plots[hidden[-1]]
    st.set_range(50.0, 70.0)
    assert _range(st, seen[0]) == (50.0, 70.0) and _range(st, hidden[-1]) == (20.0, 40.0)
    picture = _picture(last)                            # it is painted before the view is at rest
    assert st._timer.isActive() and _range(st, hidden[-1]) == (50.0, 70.0) and not last.vb.behind
    assert _at_rest(qapp, st)
    pump(qapp, 0.1)
    assert _picture(last).size() == picture.size()
    bar = st.scroll.verticalScrollBar()
    bar.setValue(bar.maximum())
    qapp.processEvents()
    assert last.vb.in_sight() and not st.plots[0].vb.in_sight()


def test_the_first_plot_leads_when_it_is_out_of_sight_too(qapp, window, many):
    st, _, _ = _open(qapp, window, many)
    bar = st.scroll.verticalScrollBar()
    bar.setValue(bar.maximum())
    qapp.processEvents()
    assert not st.plots[0].vb.in_sight() and st.plots[CHANNELS - 1].vb.in_sight()
    st.plots[CHANNELS - 1].vb.pan_fraction(0.5)
    qapp.processEvents()
    assert st.view_range() == _range(st, 0) == _range(st, CHANNELS - 1) != (20.0, 40.0)
    assert st.plots[1].vb.behind and _range(st, 1) == (20.0, 40.0)
    st.set_visible_channels(range(1, CHANNELS))         # the next one takes over, in the middle of the move
    assert _range(st, 1) == _range(st, CHANNELS - 1) == st.view_range() != (20.0, 40.0)


def test_switching_channels_leaves_the_view_where_it_is(qapp, window, many):
    """A plot is at the time it was switched off at, or scrolled out of sight at, and the first one shown leads the others."""
    st, _, _ = _open(qapp, window, many)
    st.set_visible_channels([c for c in range(CHANNELS) if c != 1])
    st.set_range(50.0, 60.0)
    assert _at_rest(qapp, st) and _range(st, 1) != (50.0, 60.0)
    st.set_visible_channels(range(1, CHANNELS))         # the first off, and the one that was off on again: now it leads
    assert st.view_range() == (50.0, 60.0) and all(_range(st, c) == (50.0, 60.0) for c in range(1, CHANNELS) if not st.plots[c].vb.behind)
    assert _at_rest(qapp, st) and all(_range(st, c) == (50.0, 60.0) for c in range(1, CHANNELS))
    st.set_visible_channels([])
    st.set_visible_channels(range(CHANNELS))            # none, and all of them: nobody knows better than the first
    assert _at_rest(qapp, st) and len({_range(st, c) for c in range(CHANNELS)}) == 1


@pytest.mark.parametrize("memory", [4 << 30, 0])
def test_a_fit_reaches_the_plots_that_are_behind(qapp, window, many, memory):
    st, _, hidden = _open(qapp, window, many, memory)
    st.set_auto_zoom(False)
    st.set_range(60.0, 80.0)
    assert all(st.plots[c].vb.behind for c in hidden)
    st.zoom_to_fit()
    for c in hidden:
        p = st.plots[c]
        assert not p.vb.behind and _range(st, c) == (60.0, 80.0)
        (lo, hi), (y0, y1) = p.visible_y_range(), p.vb.viewRange()[1]
        assert y0 < lo < hi < y1 and hi - lo > 0.85 * (y1 - y0)
    with AdichtFile(many) as f:                         # (the quick picture shows whole blocks, so it may span more)
        x = f.records[0].read(hidden[-1], 60_000, 80_000)
    assert y0 < x.min() and x.max() < y1


def test_while_it_moves_the_plots_in_sight_alone_are_decoded_for(qapp, window, many, monkeypatch):
    st, seen, hidden = _open(qapp, window, many, 0)
    asked = []
    submit = st.runner.submit
    monkeypatch.setattr(st.runner, "submit", lambda kind, job, **kw: asked.append(list(job.args[2])) or submit(kind, job, **kw))
    st.set_range(60.0, 80.0)
    st._render_now(settled=False)
    assert asked == [seen] and all(st.plots[c].coarse_key is not None for c in seen)
    assert _at_rest(qapp, st)
    assert set(hidden) <= set(asked[-1])
    assert wait_until(qapp, lambda: all(st.plots[c].detail_covers(60.0, 80.0, st.column_s()) for c in st.visible_channels), timeout=20)


def test_the_curves_of_a_changing_zoom_are_for_the_view_alone_until_it_is_at_rest(qapp, window, many):
    st, seen, hidden = _open(qapp, window, many)
    cover = {c: st.plots[c]._detail_cover for c in st.visible_channels}
    assert all(cover[c] == pytest.approx((15.0, 45.0)) for c in cover)              # a quarter of the view on both sides
    st.set_range(22.0, 38.0)
    qapp.processEvents()
    assert all(st.plots[c]._detail_cover == (22.0, 38.0) for c in seen) and all(st.plots[c]._detail_cover == cover[c] for c in hidden)
    assert _at_rest(qapp, st)
    assert all(st.plots[c]._detail_cover == pytest.approx((18.0, 42.0)) for c in st.visible_channels)
