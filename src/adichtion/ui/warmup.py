"""Background decoding while the user looks at the data.  Qt-free.

One worker thread (a :class:`~adichtion.ui.workers.JobRunner` of its own, so it never queues in front of a render) goes through
the recording, the blocks nearest the view first, those of the visible channels before the others.  How much it leaves in
memory is a plan (:class:`~adichtion.memory.Plan`), made from the size of the recording and the memory that is free:

* **Everything.**  The samples stay, and every curve can be made from them the moment the view moves.  Until they are there
  a scroll depends on the decoding, so the loading goes on while the user moves the view, with at most half a core
  (``MOVING_DUTY``).
* **Overviews.**  Too large for that: each block leaves its min/max summaries (``AdichtFile.summary_store``), which the wide views are
  made from, and the samples of the close ones are decoded as they are needed.
* **On demand.**  Not even the fine half of the summaries fits: the small one alone.

With the last two the sweep waits until the user has been quiet for ``IDLE_S``, and the blocks just outside the view are decoded ahead
(**prefetch**, :meth:`Warmer.request_prefetch`): a pan or a zoom out then lands on a warm block cache.  The sweep's own blocks
are not cached (``cache=False``), so a file bigger than the cache does not push out what the view is using.

The memory is looked at again every ``MEMORY_LOOK_S``.  When it has become short the recording gives back its samples, and the
next time the fine summaries too; it does not take them again before the file is opened again or the sweep is switched on anew.

A block that cannot be decoded (a damaged file) is passed over and not tried again.  When ``MAX_FAILURES`` in a row fail the
decoding is given up, and only the memory is still looked after.

Everything stops at once when the job is stale (a new file, closing) or the warmer is cancelled.
"""
from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Callable, Optional

import numpy as np

from .. import perf
from ..file import AdichtFile
from ..memory import Plan, choose, memory_status, short_of_memory
from .timeline import Timeline

IDLE_S = 0.4                    # the user is at rest after this long without a move, a click or a render
PREFETCH_IDLE_S = 0.12          # the neighbours of the view are wanted sooner
DUTY = 1.0                      # at most this share of one core while the user is at rest ...
MOVING_DUTY = 0.5               # ... and while not, where the loading goes on then (the GUI thread and the worker share the GIL)
MAX_PAUSE_S = 0.25
MIN_PAUSE_S = 0.002             # the pauses are saved up to at least this: a shorter sleep is not kept to
PREFETCH_SPAN = 0.5             # screen widths decoded on each side of the range a detail pass decoded
PREFETCH_MAX_BLOCKS = 32        # per side and channel
PROGRESS_INTERVAL_S = 0.25
MEMORY_LOOK_S = 2.0             # how often to look at the memory that is free ...
LOADING_LOOK_S = 0.25           # ... and how often while the recording is being loaded
MAX_FAILURES = 200              # so many blocks in a row that cannot be decoded: more than damage, the file is gone or has been cut short
POLL_S = 0.02                   # how often a waiting job looks at the activity and at stale()
IDLE_POLL_S = 0.25              # how often an idle job looks for new work


class Activity:
    """When the user last did something (a thread-safe float): touched on the GUI thread, read by the worker."""

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._last = float("-inf")

    def touch(self) -> None:
        self._last = self._clock()

    def quiet_for(self, seconds: float) -> bool:
        return self._clock() - self._last >= seconds


@dataclass(frozen=True)
class ChannelBlocks:
    """The storage blocks of one channel over every record, in file order, with their file times."""

    record: np.ndarray          # record index of each block
    block: np.ndarray           # block number within the record
    start: np.ndarray           # file time of the block's first tick (s), ascending
    stop: np.ndarray            # file time where it ends (s), ascending

    def __len__(self) -> int:
        return len(self.record)

    def in_range(self, t0: float, t1: float) -> slice:
        """The blocks that overlap file times ``[t0, t1]``."""
        i0 = int(np.searchsorted(self.stop, t0, side="right"))
        i1 = int(np.searchsorted(self.start, t1, side="left"))
        return slice(i0, max(i0, i1))


def channel_blocks(f: AdichtFile, tl: Timeline, channel: int) -> ChannelBlocks:
    tab = f.block_table(channel)
    rec = tab.record
    if not len(rec):
        return _counted_blocks(f, tl, channel)
    rate = tl.rates[rec]
    return ChannelBlocks(rec, np.arange(len(rec), dtype=np.int64) - tab.first[rec], tl.starts[rec] + tab.tick0 / rate, tl.starts[rec] + tab.tick1 / rate)


def _counted_blocks(f: AdichtFile, tl: Timeline, channel: int) -> ChannelBlocks:
    """The same for a document that has no table of its blocks (one whose Map stream can only be scanned): from the number of
    samples in each of them."""
    none = np.zeros(0, dtype=np.int64)
    record, block, start, stop = [none], [none], [np.zeros(0)], [np.zeros(0)]
    for r, rec in enumerate(f.records):
        if rec.has_data(channel):
            at = tl.starts[r] + f.index.sample_bounds(r, channel) / rec.sample_rate_hz(channel)
            record.append(np.full(len(at) - 1, r, dtype=np.int64))
            block.append(np.arange(len(at) - 1, dtype=np.int64))
            start.append(at[:-1])
            stop.append(at[1:])
    return ChannelBlocks(*map(np.concatenate, (record, block, start, stop)))


class Warmer:
    """The background decoder of one open file.  ``run`` is the job (``fn(stale, report)``) of a
    :class:`~adichtion.ui.workers.JobRunner`; everything else is called from the GUI thread."""

    def __init__(self, f: AdichtFile, tl: Timeline, activity: Optional[Activity] = None, warm: bool = True,
                 idle_s: float = IDLE_S, prefetch_idle_s: float = PREFETCH_IDLE_S, duty: float = DUTY,
                 memory: Callable[[], tuple[Optional[int], Optional[int]]] = memory_status):
        self.f = f
        self.tl = tl
        self.activity = activity if activity is not None else Activity()
        self.idle_s = idle_s
        self.prefetch_idle_s = prefetch_idle_s
        self.duty = min(1.0, max(0.01, duty))
        self.memory = memory                          # () -> (free, installed) bytes
        self.channels = [c for c in range(f.n_channels) if f.has_data(c)]
        self.decoded = 0                              # blocks decoded by this warmer (both jobs)
        self._warm = bool(warm)
        self._lock = threading.Lock()                 # the requests below
        self._step = threading.Lock()                 # held while one block is decoded
        self._wake = threading.Event()
        self._cancelled = False
        self._failures = 0                            # blocks in a row that could not be decoded
        self._bad: set[tuple[int, int, int]] = set()  # (channel, record, block) of all of them
        self._owed_s = 0.0                            # pauses not taken yet
        self._planned_for: Optional[bool] = None      # whether the sweep was on when the plan was made
        self._look_at = 0.0                           # when to look at the memory again (monotonic)
        self._complete = False                        # the sweep has been through the file, as it was ordered last
        self._finished = False                        # ... and there is nothing left of it
        self._requests: dict[int, tuple[tuple[float, float], tuple[float, float]]] = {}   # channel -> (before, after)
        self._queue: dict[int, deque] = {}            # worker only: what is left of each channel's request
        self._view: Optional[tuple[float, list[int]]] = None
        self._order_dirty = True
        self._maps: dict[int, ChannelBlocks] = {}
        self._order: Optional[tuple[np.ndarray, np.ndarray]] = None     # (channel, flat block index) of the sweep
        self._pos = 0
        self._total: Optional[int] = None

    # -- requests (GUI thread) ----------------------------------------------------------------------------
    @property
    def warm(self) -> bool:
        return self._warm

    def set_warm(self, on: bool) -> None:
        self._warm = bool(on)
        self._wake.set()

    def request_prefetch(self, channel: int, before: tuple[float, float], after: tuple[float, float]) -> None:
        """Decode (and cache) the blocks of the file-time ranges ``before`` and ``after`` the view for ``channel`` when
        the user is quiet, the ones next to the view first; replaces the channel's earlier request."""
        with self._lock:
            self._requests[channel] = (before, after)
        self._wake.set()

    def set_view(self, centre_s: float, channels: list[int]) -> None:
        """Where the user is looking: the warm-up starts there, with ``channels`` (the visible ones, in order) first."""
        with self._lock:
            self._view = (float(centre_s), [c for c in channels if c in self.channels])
            self._order_dirty = True
        self._wake.set()

    def cancel(self) -> None:
        """Stop for good, and return only when no block is being decoded (the file may be closed next)."""
        self._cancelled = True
        self._wake.set()
        with self._step:
            pass

    @property
    def cancelled(self) -> bool:
        return self._cancelled

    # -- progress ------------------------------------------------------------------------------------------
    def progress(self) -> tuple[int, int]:
        """``(blocks that are kept as the plan says, blocks of every channel with data)``: the truth, whoever decoded them,
        and without a walk over them (the file counts as it goes).  Those that cannot be decoded are counted as done."""
        if self._total is None:
            self._total = sum(len(self._blocks(c)) for c in self.channels)
        return min(self.f.kept_blocks() + len(self._bad), self._total), self._total

    @property
    def given_up(self) -> bool:
        return self._failures >= MAX_FAILURES

    @property
    def finished(self) -> bool:
        """Whether the sweep is done with the file: it has been through it, or has given up."""
        return self._finished or self.given_up

    # -- the job (worker thread) --------------------------------------------------------------------------
    def run(self, stale, report=None) -> int:
        """Decode until stale or cancelled; returns the number of blocks decoded.  Posts ``(done, total)`` through
        ``report`` now and then while warming, and once more when the sweep is complete; ``(0, 0)`` when it is given up."""
        last_report, told = 0.0, False
        while not self._stopped(stale):
            self._mind_memory()
            if self.given_up:
                if report is not None and not told:
                    report((0, 0))                    # the status bar must not keep the last percentage
                told = True
                self._rest()
                continue
            told, prefetch = False, self._has_prefetch()
            if not prefetch and (self._complete or not self._warm):
                self._rest()
                if self._complete and not self._finished:
                    with self._lock:
                        self._complete = not self._order_dirty      # the user went somewhere else: sweep again from there
                continue
            if not (self._warm and self.f.plan is Plan.EVERYTHING):     # (that goes on while the user moves the view)
                # before looking for the next block: re-ordering the sweep is work as well
                quiet = (self._wait_quiet(stale, self.prefetch_idle_s) if prefetch else
                         self._wait_quiet(stale, self.idle_s, lambda: self._has_prefetch() or not self._warm))
                if quiet is False:
                    break
                if quiet is None:
                    continue
            if prefetch:
                item = self._pop_prefetch()
                if item is not None:
                    self._decode(*item, cache=True, kind="prefetch")
                continue
            item = self._next_warm()
            if item is None:
                self._complete = True
                done, total = self.progress()
                self._finished = done >= total        # nothing left to sweep: a later move needs no second look
                if report is not None:
                    report((done, total))
                continue
            self._decode(*item, cache=False, kind="warm")
            now = time.monotonic()
            if report is not None and now - last_report >= PROGRESS_INTERVAL_S:
                last_report = now
                report(self.progress())
        return self.decoded

    def _rest(self) -> None:
        self._wake.wait(IDLE_POLL_S)
        self._wake.clear()

    def _mind_memory(self) -> bool:
        """Make the plan, when the job begins and when the sweep is switched on or off, and give memory back, one step at a
        time, when it has become short.  True when the plan is another one than before."""
        now = time.monotonic()
        if self._planned_for is self._warm and (now < self._look_at or self.f.plan is Plan.ON_DEMAND):
            return False
        with self._step:                                    # (the file may be closed once the job has been cancelled)
            if self._cancelled:
                return False
            free, installed = self.memory()
            if self._planned_for is not self._warm:
                samples, overviews = self.f.memory_needed()
                plan = choose(samples, overviews, free, installed)
                if plan is Plan.EVERYTHING and not self._warm:      # nothing goes to fetch the rest of it
                    plan = Plan.OVERVIEWS
                self._planned_for = self._warm
                self._order, self._complete, self._finished = None, False, False      # from the beginning: what is kept has changed
                self._failures = 0
                self._bad.clear()
                perf.event("memory.plan", everything=int(plan is Plan.EVERYTHING), overviews=int(plan is Plan.OVERVIEWS),
                           samples_mb=samples / 1e6, overviews_mb=overviews / 1e6, free_mb=(free or 0) / 1e6)
            elif short_of_memory(free, installed):
                plan = Plan.OVERVIEWS if self.f.plan is Plan.EVERYTHING else Plan.ON_DEMAND
                perf.event("memory.given_back", free_mb=(free or 0) / 1e6)
            else:
                plan = self.f.plan
            another = plan is not self.f.plan
            if another:
                self.f.keep(plan)
        self._look_at = now + (LOADING_LOOK_S if self._warm and not self._complete and not self.given_up else MEMORY_LOOK_S)
        return another

    def _stopped(self, stale) -> bool:
        return self._cancelled or bool(stale())

    def _wait_quiet(self, stale, idle_s: float, interrupt: Optional[Callable[[], bool]] = None) -> Optional[bool]:
        """Wait until the user has been quiet for ``idle_s``: True when so, False if the job must stop first, and None
        when ``interrupt()`` became true meanwhile (the longer wait of the sweep must not starve a prefetch request) or there
        is another plan: a user who keeps moving does not keep the memory from being looked after."""
        while not self._stopped(stale):
            if self._mind_memory() or interrupt is not None and interrupt():
                return None
            if self.activity.quiet_for(idle_s):
                return True
            time.sleep(POLL_S)
        return False

    def _blocks(self, channel: int) -> ChannelBlocks:
        m = self._maps.get(channel)
        if m is None:
            m = self._maps[channel] = channel_blocks(self.f, self.tl, channel)
        return m

    def _has_prefetch(self) -> bool:
        with self._lock:
            return bool(self._requests) or any(self._queue.values())

    def _resolve(self, channel: int, before: tuple[float, float], after: tuple[float, float]) -> list[tuple[int, int]]:
        """``(record, block)`` of the blocks in the two ranges, nearest the view first, the sides alternating."""
        blocks = self._blocks(channel)
        b = blocks.in_range(*before)
        a = blocks.in_range(*after)
        near_before = np.arange(b.start, b.stop)[::-1][:PREFETCH_MAX_BLOCKS]       # the block next to the view first
        near_after = np.arange(a.start, a.stop)[:PREFETCH_MAX_BLOCKS]
        out: list[tuple[int, int]] = []
        for k in range(max(len(near_before), len(near_after))):
            for side in (near_after, near_before):
                if k < len(side):
                    i = int(side[k])
                    out.append((int(blocks.record[i]), int(blocks.block[i])))
        return [(r, b) for r, b in out if (channel, r, b) not in self._bad] if self._bad else out

    def _pop_prefetch(self) -> Optional[tuple[int, int, int]]:
        """The next block to prefetch as ``(channel, record, block)``; the newest request of a channel replaces
        what is left of its older one."""
        with self._lock:
            fresh, self._requests = self._requests, {}
        for channel, (before, after) in fresh.items():
            self._queue[channel] = deque(self._resolve(channel, before, after))
        for channel in list(self._queue):
            q = self._queue[channel]
            if q:
                record, block = q.popleft()
                return channel, record, block
            del self._queue[channel]
        return None

    def _next_warm(self) -> Optional[tuple[int, int, int]]:
        """The next block the sweep still has to decode, or None when it has been through the whole file."""
        with self._lock:
            dirty, view = self._order_dirty, self._view
            self._order_dirty = False
        if self._order is None or dirty:
            self._build_order(view)
        chans, idx = self._order
        while self._pos < len(idx):
            channel, i = int(chans[self._pos]), int(idx[self._pos])
            self._pos += 1
            blocks = self._blocks(channel)
            record, block = int(blocks.record[i]), int(blocks.block[i])
            if not self.f.is_kept(record, block, channel) and (channel, record, block) not in self._bad:
                return channel, record, block               # (not one the view or a prefetch has decoded already)
        return None

    def _build_order(self, view: Optional[tuple[float, list[int]]]) -> None:
        """The blocks of the visible channels first, then those of the others; within each group the ones nearest the view's
        centre first, whatever the channel.  Only what the sweep has not passed yet is ordered again (all of it the first
        time), so a re-order after a move costs in proportion to the work left, not to the size of the file."""
        centre, shown = view if view is not None else (0.0, self.channels)
        rank = shown + [c for c in self.channels if c not in shown]
        if self._order is None:
            left = {c: np.arange(len(self._blocks(c)), dtype=np.int64) for c in rank}
        else:
            chans, idx = self._order
            chans, idx = chans[self._pos:], idx[self._pos:]
            left = {c: idx[chans == c] for c in rank}
        self._pos = 0
        if not rank:
            self._order = np.zeros(0, dtype=np.int64), np.zeros(0, dtype=np.int64)
            return
        chans = np.concatenate([np.full(len(left[c]), c, dtype=np.int64) for c in rank])
        idx = np.concatenate([left[c] for c in rank])
        mid = np.concatenate([0.5 * (self._blocks(c).start[left[c]] + self._blocks(c).stop[left[c]]) for c in rank])
        by = np.lexsort((np.abs(mid - centre), ~np.isin(chans, shown)))         # (stable: the channels in order where two are as near)
        self._order = chans[by], idx[by]

    def _decode(self, channel: int, record: int, block: int, cache: bool, kind: str) -> None:
        started = time.perf_counter()
        with self._step:
            if self._cancelled:
                return
            try:
                self.f.decode_block(record, block, channel, cache=cache)
                self.decoded += 1
                self._failures = 0
            except Exception:                               # noqa: BLE001 - background work never takes the viewer down
                self._failures += 1
                self._bad.add((channel, record, block))
                return
        took = time.perf_counter() - started
        perf.count(f"{kind}.block")
        # a pause in proportion to the work
        duty = self.duty if self.activity.quiet_for(self.idle_s) else min(self.duty, MOVING_DUTY)
        self._owed_s += took * (1.0 - duty) / duty
        if self._owed_s > 0.0 and self._owed_s >= MIN_PAUSE_S:
            time.sleep(min(MAX_PAUSE_S, self._owed_s))
            self._owed_s = 0.0
