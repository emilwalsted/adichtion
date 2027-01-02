# CLAUDE.md — `src/adichtion/ui/`

The PySide6 + pyqtgraph viewer. Modelled on RespMech's UI (theme, titled panels,
x-linked channel stacks, worker threads); the project rules stay in the repo-root
`CLAUDE.md`.

## Structure

- `app.py` — the app entry point (`adichtion` without a subcommand, `python -m adichtion`, the packaged bundle): splash first, then theme and `MainWindow` built behind it, revealed maximised after `MIN_SPLASH_MS`, open dialog, macOS FileOpen events. `MIN_SPLASH_MS` is 3000 (Emil, 29-09-2026). The application icon per platform: `application_icon_choice` (none in the packaged macOS app, `dock_icon()` on macOS from source, `app_icon()` elsewhere).
- `macbundle.py` (Qt-free) — `is_packaged_app`: is this process the packaged `adichtion.app`
  (main-executable slot + our `CFBundleIdentifier` in Info.plist, not a path substring).
- `logo.py` — the a-trace logo as SVG (the single source of palette and geometry: the icon
  drawing up to 64 px, the logo from 128 px) rendered with `QSvgRenderer`: `make_pixmap`,
  `logo_pixmap`, `app_icon` (every size, window/taskbar), `dock_icon` (the logo only, the
  macOS Dock from source). `design/logo/` and `scripts/render_icons.py` render from it.
- `splash.py` — the start-up splash: a sheet of the logo's chart paper with the tile, the
  wordmark and one breathing trace with a selected sniff (`build_splash_svg` is Qt-free).
- `theme.py` — RespMech's palette and style sheet (light/dark, `ADICHTION_THEME`), the
  plot palette (`plot_palette()`), `PLOT_AXIS_WIDTH`, `PLOT_ROW_MIN_HEIGHT`.
- `timeline.py` (Qt-free) — the file axis: blocks end to end, `locate(t)`,
  `selections(t0, t1)`, comments with file times, and `per_channel` (what is worked out once for a channel).
- `lod.py` (Qt-free) — the curves. `detail_for_range` gives the decoded one for the columns of a `PixelGrid`: strokes, or
  the samples to join. It runs on the GUI thread when `at_hand` says that all it needs is in memory (that decodes nothing
  to find out), and on the worker otherwise. `curve_for_range` gives the quick picture (vectorised over
  `AdichtFile.block_table`, one table of the block index per channel, with `Timeline.starts/stops/rates/block_ticks` as the
  per-record arrays). Also the value under the cursor and the statistics of an interval.
- `columns.py` (Qt-free) — the strokes: what the line through the samples covers in each column of device pixels, from the
  samples (`from_samples`) or from min/max cells (`from_cells`). `stroke_curve.py` — `StrokeCurve`, the plot item that
  draws them, and `draw_lines`, which hands an array to Qt as the `QLineF`s it is.
- `channel_stack.py` — `ChannelStack` (splitter of `ChannelPlot`s + `MarkerStrip` + a horizontal
  time scroll bar `hbar`, kept in step with the x range by `_sync_hbar`/`_on_hbar`), cursor/selection, and the curves:
  from memory in the turn of the move (`_curves_from_memory`), otherwise through its own `JobRunner`. `OnePaint` paints
  the window once per move; `ChannelPlotWidget` has the trackpad's gestures.
- `plot_axis.py` — `MinPitchAxis` (the value axis) and `TimedAxis` (the time axis under each plot: the vertical grid lines
  are worked out once for all of them). `quiet_label.py` — `QuietLabel`, a label whose text changes with every move and
  which asks for a new layout only when it needs more room.
- `blas.py` — one thread for numpy's OpenBLAS, set by the app before a file is opened.
- `icons.py` — the toolbar's line icons as SVG strings in the theme's colours (`toolbar_icon(name)`);
  `startup_dialog.py` — the dialog the app opens with (recent files + "Open a file…").
- `main_window.py` — menus, toolbar, the three panels (`info_panel`, `data_panel`,
  `video_panel`), dialogs (`channel_dialog`, `export_dialog`), statistics and export
  jobs on its own `JobRunner` (`runner`) and inference on another (`infer_runner`), where it waits while the user moves
  (`_infer_job`, `infer_channel(between=)`).
- **Opening a file is asynchronous** (`MainWindow.open_file`): `open_runner` (a third `JobRunner`) runs `_open_job`
  (`AdichtFile(path)`, which touches no Qt); `_on_open_done` installs the file on the GUI thread. `open_file`
  returning True means "started", not "opened". The newest request wins; a cancelled, replaced or late (window
  closing) result is closed unused; `close_file` cancels a pending open; Export and Mac settings wait while one runs.
  Tests and `bench --pan` use `open_file_sync` (the old synchronous path).
- `info_panel.py` — the file panel. **Right click on a Blocks or Comments row = "Mark interval"** (`_row_menu`, `markIntervalRequested(t0, t1)` → `MainWindow.mark_interval`: zoom to the interval with 2 % air, cursor at the start, then the selection; `set_cursor` clears a selection, so the order matters). The interval rules live in `Timeline.block_interval`/`comment_interval` (a comment runs to the next later comment (exclusive end), to the end of the file for the last; row index = index into `timeline.comments`/`blocks`, so never sort or filter these views); Channels has no menu. Blocks and Comments are `_RowsView`s over a `_RowsModel` (a cell's text is made when
  it is shown; never one item per cell: 5000 comments cost 300 ms that way), Channels stays a small `QTableWidget`.
  `_RowsView` keeps `cellClicked`/`cellDoubleClicked`/`rowCount()`. The "(n found)" video count is looked up on a
  thread (`_video_counted`, token-guarded); never call `Record.video_file` for every record on the GUI thread
  (a file-system lookup each: use `video_candidate` for the path alone).
- `warmup.py` (Qt-free) — background decoding while the user looks: `Warmer` (one per open file; `run(stale, report)` is
  the job of the stack's own `warm_runner`, a second `JobRunner` so it never queues in front of a render), `Activity`
  (when the user last did something) and `channel_blocks` (a channel's storage blocks with their file times). It makes the
  plan for what is kept in memory (`_mind_memory`, `adichtion.memory.choose`, `AdichtFile.keep`) and has two jobs. The
  **sweep** goes over the whole file, visible channels first and nearest the view first, with `decode_block(cache=False)`:
  the samples stay with `Plan.EVERYTHING`, the min/max summaries alone with the two others, and the block cache is left
  to the view. **Prefetch** (`ChannelStack._request_prefetch`, after a detail pass that needed decoded samples) caches the
  blocks half a screen to each side, nearest first. With `Plan.EVERYTHING` both go on while the user moves, with half a core
  (`MOVING_DUTY`); otherwise they wait until `Activity` has been quiet (`IDLE_S` 0.4 s, prefetch `PREFETCH_IDLE_S`
  0.12 s). At rest they use one core (`DUTY`). They stop at `stale()` and report `(done, total)` for the status bar. A block that
  cannot be decoded is passed over for good (`_bad`), and `MAX_FAILURES` of them in a row end the decoding (`given_up`), not
  the job: it goes on looking after the memory. `finished` says that there is nothing left to wait for.
- `perfmon.py` — `StallMonitor`, the 5 ms `QTimer` that measures the GUI thread's stalls; created by
  `MainWindow` only when `ADICHTION_PERF` is set (`adichtion.perf`, which also times `open`, `install.*`,
  `render.coarse`, `render.detail` and the plots' repaints).
- `panbench.py` — `adichtion bench FILE --pan`: loads the recording into a real `MainWindow`, runs a pan and zoom scenario
  and returns the `ADICHTION_PERF` numbers and the plan it ran with (Qt imported inside `run_pan` only).
- **The pan timeline (`ADICHTION_PERF=1`).** Per move: `input.wheel|drag|swipe` (the whole synchronous
  handling of one input, `pinch` too, with `input.<kind>` and `input.<kind>.x_range` counted: range signals per input),
  `stack.x_range` (the master's signal) containing `stack.sync_hbar` and `stack.range_changed` (every
  listener of `ChannelStack.rangeChanged`), `vb.linked` and `vb.update_range` (the x-linked ViewBoxes),
  `strip.relayout`, and then `stack.one_paint`: the one paint of the window, with `curve.from_memory` (a curve made for this
  picture) and every `frame.paint` inside (a plot's repaint, with `axis.draw_specs` around its `axis.ticks`, `markers.paint`
  and `cursor.paint` in it; the grid lines the plots share work their `axis.ticks` out once, outside `axis.draw_specs`). Also `cursor.set`, `cursor.values`, `curve.set_data`, `plot.auto_y`,
  `stack.render` (the debounced pass, with `render.coarse` inside), `stack.on_progress` (a decoded curve
  arriving on the GUI thread), `stack.axis_width`. Counts: `signal.x_range` (master), `signal.x_range.all`
  (every view's), `paint.plot` (plot repaints), `render.result_stale`, `render.skipped_fast`. Events: `memory.plan` (the
  plan and the bytes it was made from), `memory.given_back`. Spans nest, so totals are not
  additive. `ev.<Type>.<receiver class>` is every top-level Qt event of the GUI thread, timed by
  `perfmon.timed_notify` from `AdichtionApplication.notify` (only when the timing is on; `OnePaint`'s own event is in
  `ev.Other`).
  The names are code (event type from a fixed set, a class of this program or its toolkits, at most 200 distinct names, else `ev.Other`), never data. A modal dialog's own event loop is inside the event that opened it, so that event shows the dialog's open time. `bench --pan` reports `event_types_timed` 0 when it runs in a process that already had a QApplication (no `notify` hook then).
- `workers.py` — `JobRunner` (one thread, coalesced jobs per kind, `stale()`/`report()`)
  and `FrameGrabber` (OpenCV, latest request wins).

## Rules

- **What is in memory is drawn in the same picture as the move** (`docs/beslutninger.md` 2027-01-02 (2) to (4)). Every move ends
  in one event, `OnePaint._RELEASE`: it makes the curves the picture lacks from what is in memory (`_curves_from_memory`),
  lets the plots go and paints the window once. Anything new that changes a plot on a move belongs in the turn of the move or in
  `_curves_from_memory`, not in a timer, and a widget that shows the range goes on `stack.one_paint.widgets`. Whatever
  happens in `before`, the plots must be let go of: they stay frozen otherwise.
- **How much is kept is a plan, and every view has to work with each of the three** (`adichtion.memory.Plan`). Ask
  `lod.at_hand` whether a curve can be made now, never `f.plan`: the recording may be half loaded, and memory can be given
  back between two lines of code. `f.held`, `f.summaries` and their `cells` can be None at any time; take them once and
  check what you took. Tests set `stack.memory` before a file is opened to get a plan (`tests/ui/test_from_memory.py`).
- **Background decoding is polite (P9).** Anything that decodes on its own initiative (prefetch, the sweep) runs on
  `ChannelStack.warm_runner`, never on `runner` (a long job there delays every render behind it), and goes through `Warmer`,
  which waits for `ChannelStack.activity` unless the recording is being loaded into memory. It never fills the block cache
  with blocks nobody asked for (`decode_block(cache=False)`). `Warmer.cancel()` is called before the file is closed
  (`set_file`, `close`): it returns only when no block is being decoded, which is what makes closing safe. The activity is
  touched by a move, a click, the cursor, a change of width, a render and a drawn curve (not by hovering, nor by a y-zoom that
  leaves the axis as wide as it was); anything new that reacts to the user should `touch()` it, or the background will not
  know to wait. The status bar
  label (`MainWindow.warm_label`) is always shown and has a fixed minimum width: showing it the first time laid the
  status bar out again and cost 70 to 110 ms in the offscreen run.

- **Only the workers decode long ranges.** The GUI thread may decode a block or two
  (the value under the cursor) and makes curves only from what is in memory (`lod.at_hand`); anything else that
  is proportional to the visible span goes through `JobRunner.submit(kind, fn)` and comes back via `progress`/`done`
  signals with a job id the receiver checks. `AdichtFile`'s block cache is lock-guarded, so both threads may decode.
- **One stroke per column of device pixels** (`columns.py`, `StrokeCurve`). The columns are those of the zoom
  (`ChannelStack._grid`, a `PixelGrid` that keeps its phase while the view is panned), so two passes at one zoom agree to the
  last bit where they overlap and nothing shimmers. Pans therefore move by whole device pixels (`ChannelViewBox.translateBy`,
  `_on_hbar`). The strokes are never antialiased and their pen is 1.0 wide: any other width takes Qt's general path, which is
  many times slower. A curve made for another zoom is joined by a line until the one for this zoom is there. A new width or
  another screen means other columns, so both ask for a render.
- **Coarse first, but never over a decoded curve.** What is not in memory is drawn the quick way at once (`coarse=True`: the
  block index, or the block summaries where blocks are 4 px wide or more), and then the decoded curve replaces it.
  `ChannelPlot.detail_covers(t0, t1, column_s)` decides whether the decoded curve is good enough: it spans the view AND was
  made for columns of just that width, or is the line through the samples. Forgetting the resolution made a whole-file curve
  "cover" a 0.5 s zoom. A decoded curve that reaches into the view is NOT replaced by the quick picture
  (`detail_usable`, `ChannelStack._draw_quick`, `docs/beslutninger.md` 2026-10-05 (2)): it stays on
  `ChannelPlot.curve` untouched and only the strip beside it goes on `ChannelPlot.edge`, computed with
  `decode=False`. Replacing the whole view with the block index on every move past the margin is what made
  slow scrolls look blocky; don't bring it back. Anything that reads what a plot shows
  (`visible_y_range`) counts both curves.
- **Render passes while the view moves** serve what is not in memory. `_schedule_render` debounces (60 ms) with a ceiling
  (`RENDER_MAX_WAIT_MS`), so a steady scroll gets passes; `_render` tells a pass made mid-move
  (`settled=False`) from the one after the last move by the pace of the moves (`_move_gap`: a frame can take
  longer than the debounce). A mid-move pass asks ahead in the pan direction (`RENDER_AHEAD`, `RENDER_LEAD`),
  leaves a job that still serves the view running (`_render_live`), skips when the pan outruns the decoding
  (`_too_fast`, counted as `render.skipped_fast`) and never fits the y-axes. Curves that arrive mid-move are
  held (`_held`) and shown in the turn of the next move, or by the settled pass: that keeps the one repaint
  per plot per move below.
- **A plot that is scrolled out of sight stays behind while the view moves** (`ChannelViewBox.behind`): no new time
  range, no curve. The pass at rest and anything that needs every plot (`zoom_to_fit`, `set_visible_channels`) call
  `_catch_up` or `_complete` first, and a plot that comes into sight catches up before it is painted. Never read the
  range or the curve of a shown plot without one of these. `in_sight` asks the plot's viewport: the visible region of
  the plot widget itself is always empty, because the viewport covers it.
- **pyqtgraph auto-range is off** on every ViewBox (`disableAutoRange()`); the stack owns
  the x range (linked to the first shown plot) and each plot its y range. With it on, new
  data silently re-fitted y to the whole curve including the decode margins.
- **Body mouse = x only** (`ChannelViewBox`): the wheel zooms time, a left drag selects an
  interval (`sigSelectDrag`; under 4 px it is a click) and Alt+drag or the middle button pans;
  `ChannelStack.set_drag_selects(False)` swaps the drag roles. The y-axis wheel and the corner `+ − A` buttons zoom y.
  Plain click = cursor, Shift+click = interval, right click = `sigContextMenu`; the ViewBox emits its own
  `sigClicked`.
- **Two fingers on a trackpad are not a wheel** (`ChannelPlotWidget._swipe`, `tests/ui/test_gestures.py`): events with a scroll
  phase move the picture as far as the fingers went; the first `LOCK_PT` points settle whether the swipe is a pan or a zoom and
  it stays that, momentum included; a zoom ends when the fingers lift. Events without a phase are a wheel mouse
  (`_wheel_step`), and so is a touchpad on Windows or X11. A pinch (`viewportEvent`) zooms around the fingers. Over the y-axis
  what would zoom the time zooms that axis; a pan is a pan there too.
- **x limits go on EVERY view** (`ChannelStack._apply_limits`: each plot and the strip, with
  `maxXRange`), not on the master alone: a drag on a plot without limits left that plot's
  range out of step with the rest (measured (50,65) against (30,45)). `set_range` also
  re-syncs the views as a safety net (not those that are behind).
- **The left-axis width is shared and measured** (`ChannelStack._update_axis_width`, from
  `MinPitchAxis.needed_width`): every channel gets the widest tick labels' width, in steps of
  4 px with a hysteresis, so the plots line up and the gap stays small. Nothing may use
  `theme.PLOT_AXIS_WIDTH` as the live width any more; use `stack.axis_width`.
- **Auto zoom** (`ChannelStack.set_auto_zoom`) fits the y-axes in the pass at rest (`_render_now(settled=True)`)
  and again when a decoded curve arrives; *Zoom to fit* is the one-off.
- **Lists centre the marker**: a comment or block picked in the file panel calls
  `set_cursor(t, center=True)` (zoom kept, clamped at the file's edges); interval playback keeps
  the selection (`set_cursor(..., keep_selection=True)`, `VideoPanel.play(stop_at=...)`).
- **A signal goes to a method of a QObject or to a plain function**, never to a bound method of an object that a
  worker thread also holds (`event.set`). PySide watches such an object with a weak reference, and when the worker is the
  last to let go of it the connection is taken down on the wrong thread: exports crashed about once in 200
  (`docs/beslutninger.md` 2027-01-02 (7)).
- **Export runs with a progress dialog** (`MainWindow.run_export`): `QProgressDialog` with a Cancel button
  (`canceled` calls `_cancel_export`, which sets a `threading.Event`; `_export_job` turns it, or the runner's `stale()`,
  into `ExportCancelled` and returns `None`, shown as "Export cancelled."); `report((done, total))` arrives as
  `progress` and is shown as a percentage.
  `QProgressDialog.cancel()` does not emit `canceled` (only the button does): tests click the button.
  **Never call `QProgressDialog.setValue` on a dialog that may be showing** (`_export_progress` sets the dialog's
  `QProgressBar` instead): for a modal dialog it calls `processEvents()`, the worker's `done` is then handled inside
  the progress slot, `_finish_export` deletes the dialog, and `setValue` returns into freed memory. It segfaulted
  on the macOS CI runners and only there (a use-after-free that usually reads intact memory);
  `test_the_export_is_never_finished_from_inside_a_progress_update` checks the nesting, not the crash.
- **The video clip of an export** (`videoclip.py`, the dialog's *Video* box, `_export_job`): the box shows only when the
  exported blocks have a video file (`videoclip.has_video`, stops at the first found) and starts unticked every time;
  only the kind of clip (original copy or H.264) is remembered. The job cuts the clip FIRST (0 to 80 % of the bar),
  keeps it as `<name>.part<ext>`, writes the data, then `PendingClip.commit()`s; a cancel or a failed data export calls
  `discard()`, so neither file is left. A clip that cannot be made (`ExportRequest.video_error`) does not stop the data
  export; `_finish_export` warns. ffmpeg runs as a subprocess (never on the GUI thread), found by `videoclip.find_ffmpeg`
  (which starts a program once to check it: the dialog calls it only when a video is first on offer, never otherwise).
- **The export dialog remembers** its choices in `QSettings` group `export`; tests point
  `QSettings` at a temp dir (`tests/ui/conftest.py`), never the user's real settings.
- **One `GraphicsObject` per plot for many lines** (`MarkersItem`, `CursorItem`): they paint
  in one call using `viewRect()` for the height and return `None` from `dataBounds` so they
  never feed a range calculation. Never one `InfiniteLine` per comment.
- **One repaint per plot per move, and one paint of the window** (`tests/ui/test_repaints.py`). `ChannelViewBox.updateViewRange`
  applies the view transform at once (pyqtgraph does it inside the first paint, which dirties the plot again: two paints
  per plot). `OnePaint` holds the updates back during the move and releases them in one event, in which it delivers the
  scenes' own queued calls itself: `sendPostedEvents` handles only what was there when it was called.
  `ChannelStack._coarse_pass` draws the quick envelope in the same turn as the move (`ChannelPlot.coarse_key` keeps the
  debounced pass from drawing it twice; it is skipped while a pass costs more than `COARSE_SYNC_BUDGET_MS` and runs at
  most once per `COARSE_SYNC_MIN_GAP_S`). A detail result that shows less of the view than the curve on screen is
  dropped in `_show_result`.
- **Keep a picture cheap.** Nine plots share 16 ms, so what every plot does on a move has to take far less than one. An
  item with nothing to show is hidden (`edge`, `CursorItem`). The cursor updates only the strips it leaves and reaches.
  Thin translucent lines are drawn with a clip inside the widget, without which Qt takes its general path, ten times
  slower (`plot_axis.py`). A label whose text changes with the move is a `QuietLabel`: one `QLabel.setText` lays the
  whole window out again. Measure in a real window: a calculation done once per picture takes about twice as long as in a
  tight loop.
- **Wide views use the block index, not a decode**, until every block in view has been summarised:
  `lod.curve_for_range` takes the index envelope whenever a bucket spans a quarter block or more; a whole-file view of a 200 MB
  file then renders in under a second instead of ten. The block is the channel's own
  (`Record.block_width_ticks`: 8000 s for a 2 Hz channel at a 2 kHz tick, `docs/FORMAT.md` §4.4), and
  the quick pass takes a whole record narrower than such a block from the index as well (`lod._reach`).
- **A missing min/max is never filled on the GUI thread.** LabChart for Mac documents leave
  many blocks without one (NaN in the index): the coarse pass and `global_range` call
  `block_envelope(..., fill=False)`, the worker's pass fills them (`fill=True`, cached in
  `AdichtFile`), and a channel with no stored min/max at all sits in `ChannelStack._y_unset`
  until its first decoded curve sets the y-range. Filling on the GUI thread would decode
  every such block of a whole-file view there (some documents store no min/max at all for
  their EMG channels).
- **Channels without data** (`AdichtFile.has_data` False: a Mac document's calculated
  channels, a slot no record of a `.adicht` file stores) get no plot and no data-panel row, and
  are greyed out with a note in the channel and export dialogs; the file panel still lists them
  with their definition. A channel that only some blocks store has its plot, empty in the others,
  and its heading (units, rate) from `AdichtFile.first_record(c)`, not from the first block.
- **Mac movies are clips like any other** once timed (`VideoClip.stamped`): the panel seeks
  `offset_s + t` and its caption says "synchronised by the movie's frame stamps" instead of a
  camera delay. A movie file that exists but cannot be read (a cloud placeholder) gets its
  own message, not "not found". The export dialog shows `upsampling_notice` in its note and
  the window repeats it in the status bar after the export.
- **Inference and statistics never share the render thread** — a 12-channel inference
  blocked every render for ten seconds when they did. The inference also stands still while the user moves
  (`_infer_job`): on any thread it takes turns with the GUI thread at the interpreter.
- **Threads are joined on close** (`JobRunner.stop()` marks every job stale and waits;
  `FrameGrabber.stop()`); tests close the window, so a job that ignores `stale()` shows up
  as a slow test, not a crash.
- **Playback is a clock, not a media player** (`video_panel.py`): a 40 ms timer advances
  file time at the chosen rate from the wall-clock moment play was pressed (re-anchored on
  a rate change or a click), emits `positionChanged`, and the window moves the cursor with
  `set_cursor(t, follow=True)`; frames are requested per tick and the grabber serves only
  the latest, reading forward when the target is close (`grab_frame(..., last_pos)`) and
  seeking otherwise. The panel ignores `set_position` calls that are its own tick coming
  back (`_driving`); an external cursor move while playing re-anchors the clock. The data
  table is rebuilt at most 10×/s while playing; overlays and readout follow every tick.
- **No run-time application icon in the packaged macOS app.** `QApplication.setWindowIcon`
  replaces the bundle's icns in the Dock and Cmd-Tab with an NSImage Qt builds from the
  QIcon; in PySide6 6.9.3 (what the dmg ships) that image is sized by the icon's first,
  16 px representation (the bare "a"). A window icon reaches the Dock only through
  `QCocoaIntegration::focusWindowChanged`, when the app has neither a bundle icon nor a
  `QGuiApplication` icon: the packaged app is covered by its `CFBundleIconFile`, a run from
  source by `logo.dock_icon()` (large full-logo pixmaps only). Keep both, or `MainWindow`'s
  `app_icon()` (16 px first) can end up in the Dock under a non-bundled Python.
- **`theme.apply_theme` is a no-op for an application that already has the theme** (a mark on the application
  object, valid while its style sheet is the one set with it). `setStyle`, `setPalette` and `setStyleSheet` on the
  application polish every widget alive even when nothing changed: `main()` called inside the test suite spent 3.2 s
  there on the Mac (over 800 widgets left by earlier tests, 2 ms alone), enough to run
  `test_app_main_opens_the_file_from_the_command_line` out of its 15 s on the Windows runners now and then. Don't set
  an application-wide style, palette or sheet anywhere else.
- Tests grab the widgets offscreen (`widget.grab().save(...)`) when a look needs checking;
  the platform plugin prints "does not support propagateSizeHints", which is noise. Offscreen has one pixel per point
  (`QT_SCALE_FACTOR=2` gives two) and says nothing about speed.
- **Processes that run these tests side by side need a settings file each**, or they change it under one another:
  set `ADICHTION_TEST_SETTINGS` to a name of its own in every one of them, and give each its own `--basetemp`.

- **The Video menu is hidden, not just disabled, when the open file has no video** (`MainWindow.menu_video`, set in `_update_actions` from `VideoPanel.has_videos`, the same test as the Video box).
