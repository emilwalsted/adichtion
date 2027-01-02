# Changelog

All notable changes to adichtion. The format follows [Keep a Changelog](https://keepachangelog.com/);
versions follow [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

- **`.adicht` files of older LabChart releases (formats v10 and v15) open**; they used to fail with "implausible cluster
  size 2**0". They have a container and a `Map` stream of their own (docs/FORMAT.md §1.6 and §3.8) around the sample data
  adichtion already knew: records, channels, units conversions, comments and titles are read, and the files can be viewed
  and exported like any other. The formats were described and implemented by a contributor (GitHub pull request #3), who
  compared three recordings with the same files re-saved by LabChart 8 and found identical samples, comments and exports;
  here they have only been tested on synthetic files. `AdichtFile.parse_mode` is `"legacy"` for them. `adichtion check`
  compares the samples of a v15 file with the min/max it stores, as for the later formats. A v10 file stores none: `check`
  decodes every block of it and ends with "readable, not compared".
- When a file cannot be read, the command line now shows what its header says before the error: the signature,
  the container format version (v10, v26, v29, ...), the cluster size and root entry of the header layout, and
  the magic and version of the Map stream when the container opens (`container.header_summary`).
- **A pinch on a trackpad zooms the time axis** around the fingers, and over a y-axis that axis.
- `AdichtFile.keep(plan)` and `adichtion.memory`: how much of what has been decoded stays in memory. A program that uses
  the library gets what it got before, a block cache with a limit, until it asks for more. `AdichtFile.held` gives a
  stretch of the samples that are kept, without a copy.
- `infer_channel(..., between=)`: a function that is called between two steps of the search, in which a program can wait or
  end it.

### Changed

- **The viewer shows the recording at full resolution while it moves.** A curve is drawn with one stroke for each column
  of the screen's pixels, from the lowest to the highest point the samples reach in it, and once the recording is in
  memory it no longer turns coarse during a scroll or a zoom. The old curves were made for half the resolution of a
  high-density screen, and 35 to 79 % of their pixels were not where the samples are. A channel with much noise looks
  denser than before: that is the samples' own range.
- **Scrolling and zooming are smooth:** 60 pictures a second with 9 channels, where there were 22 to 26, and the same with
  21 (measured on an Apple M4 with a 60 Hz screen). Clicks, intervals, and switching channels on and off are more than
  twice as fast, and all channels move in the same picture.
- **A recording is loaded into memory when it is opened, when there is room for it.** What it takes is compared with the
  memory that is free: a recording too large for that keeps its min/max overviews in memory and has its samples read as
  they are needed, and one too large for the overviews is shown as before. Memory is given back when it becomes short
  while the file is open. Half an hour of nine channels at 4 kHz takes 150 MB and is loaded in about a second. *View >
  Index in the background* is now called *Load the recording in the background*; the choice made there is kept.
- **Two fingers on a trackpad move the picture exactly as far as they go**; it used to move more than twice as far in a
  large window. A swipe is either a pan or a zoom to its end, so one that is not quite level no longer zooms on the way.
  This is for systems that say where a swipe begins and ends: macOS, and Linux under Wayland. A mouse wheel, and a
  touchpad on Windows or X11, works as before.
- The sample decoders are two to three times as fast, with the same samples to the bit.
- The definitions of the calculated channels are worked out while you are not moving about in the recording, on one
  processor core instead of all of them.
- `adichtion bench --pan` loads the recording first, as the app does, and reports how much of it was kept in memory.

### Fixed

- **The app could crash right after an export** (about once in 200 in a stress test).
- The lowest channel was drawn lower than the others, as the time axis took its room from it. All rows are now equally
  high until one of them is dragged.
- On macOS the block cache was sized by the installed memory; it now follows the memory that is free, as on Windows and
  Linux.
- **Channels under the wrong names.** When a channel had been switched off in every record of a `.adicht` file, 1.2.0
  and earlier could open the file with each channel after it under the name of the channel before, and did not say so:
  the pressure was shown and exported as "Volume [cmH2O]". Where the records stored different channels, the values could
  be wrong too. Every channel now has its own name, units and values. Those versions say "Map parsed by scan" in
  `adichtion info` for such a file: export it again. Found with synthetic files; no recording of this kind has been
  read here.
- A `.adicht` file in which a record leaves channel slots inactive, or lists fewer channels than the file declares
  (channels added after it was recorded), opens; most were refused with "sub-blocks cannot be divided". The layout is
  known from the recordings of the contributor who added it (GitHub pull request #2) and has only been tested on
  synthetic files here (docs/FORMAT.md §3.4). Such a channel has no samples in that record (`Record.has_data` is false,
  `Record.read` returns nothing) and an empty column in a table with channels the record does store. Its rate, units and
  range are those of the first record that stores it (`AdichtFile.first_record`).
- A `.adicht` file whose channel list the parser cannot follow is refused when it holds sample data for another number
  of channels than it lists: the fallback cannot tell which are missing, and gave the others the wrong names.
- A LabChart for Mac document with an input that was switched off in some blocks can be exported with that input and the
  others in one table; it stopped with "could not broadcast input array". Its column is empty in those blocks, and it is
  named by the units it has in the others, not by "counts".
- A `.adicht` file whose `Map` stream ends within its own header gives a `ChartDataError`, no longer a `struct.error`.
- The export's notice for a `.adicht` file no longer says that its channels below the tick rate are up-sampled "as
  LabChart's own export does": the rule is verified on LabChart for Mac documents only. The notice (in the command
  line, the export dialog and the status bar) now says right after "Up-sampled to N Hz" that the rule is not yet
  checked for `.adicht` files, and it no longer says that floating-point samples are rounded to whole ADC counts:
  they are interpolated without rounding, and a table with both says which are rounded (the data type is taken from
  each record exported). The README, docs/FORMAT.md §4.4 and the docstrings of `Record.read_ticks` and
  `decimate.upsample_like_labchart` say the same.
- For channels at rates the tick rate is not a whole multiple of, the notice now says to export each of them on its
  own, or only with channels at the same rate: two such channels at different rates exported together were refused
  again. The export dialog no longer shows a double full stop before the notice or the video note.
- `adichtion infer` says why it tested nothing for a channel: the file does not store it (a channel asked for with
  `--channels`; a LabChart for Mac document's definition of it is shown), the record holds no sample of it, the ticks
  analysed hold fewer than 100 of its samples, or no other channel is stored at its rate with as many samples to
  compare it with. It said "no hypothesis matched" in each case; when the channels it could compare with are constant
  in the ticks analysed, it now says that too. Its heading for a channel without samples in the record no longer shows
  a data type and units, and `--samples` below 1 is refused.
- docs/MAC_FORMAT.md §4 no longer puts the agreement of LabChart's up-sampling with a rounded linear interpolation at
  85 %: the figure was written before the rule below it was pinned down and verified (99.998 %).

## [1.2.0] – 2026-12-08

`.adicht` files in which some channels are sampled below the tick rate, laid out as in the LabChart 8 for Windows file
reported in GitHub issue #1, now open in the app, the library and the command line. The layout is known from that
report and read on inference: no such file has been read here, only synthetic files built to it (docs/FORMAT.md §4.4).
Files whose channels all run at the tick rate read exactly as before.

### Added

- **A channel's own blocks in the API:** `Record.n_blocks(channel)`, `Record.block_spans(channel)`,
  `Record.block_width_ticks(channel)`, `AdichtFile.block_widths(channel)` and `ChannelRecordInfo.own_blocks`. A
  `.adicht` channel sampled below the tick rate fills blocks of its own, so it usually has fewer than its record.
- `adichtion.export.can_upsample(record, channel)`: whether a channel can be up-sampled to share a table with channels
  at another rate.

### Changed

- **Block numbers are the channel's own** for a channel with blocks of its own: `AdichtFile.decode_block` and
  `block_minmax` count them, `Record.block_ticks` and `BLOCK_TICKS` describe only the record's blocks, and its
  `ChannelRecordInfo.ticks`, `block_ticks` and `blocks[].ticks` count its own samples. Every other channel is numbered
  as before.
- **`Record.read_ticks` holds a channel's last sample to the end of the record** (adichtion's choice: LabChart's own
  export of such a channel has not been seen), and so does `decimate.upsample_like_labchart`, which raised an
  `IndexError` after the last sample's interval. `read_ticks` returns NaN for a record in which a `.adicht` channel
  below the tick rate stores no sample, refuses a rate the tick rate is not a whole multiple of with a message that
  says to export the channel on its own, and up-samples 2^20 ticks at a time, so that its working memory stays near
  100 MB (about 100 bytes a tick before: a gigabyte for a 90-minute record at 2 kHz).
- **A channel below the tick rate in a file whose records are each one block** (16000 ticks at most) reads by the same
  rule as a channel with blocks of its own: the rate of its channel entry, and sample *k* at *k* divided by that rate.
  1.1.0 opened such a file only when the channel's samples divided the record's ticks, took the rate from its samples
  per tick, so that one ending early read too slow (8 samples of a 2 Hz channel in 10,000 ticks at 2 kHz read at
  1.6 Hz), and rounded where its samples fall (docs/beslutninger.md 2026-12-08).

### Fixed

- **Files with channels sampled below the tick rate open** (GitHub issue #1). LabChart 8 for Windows gives such a
  channel a block index of its own, counted at its own rate: one entry per record in the reported file, whose records
  have 675 or 676 blocks. 1.1.0 refused the file with `BlocksFormatError`, and `adichtion check` called it damaged.
  Every part of adichtion now reads each channel through its own blocks: the viewer, the exports, `adichtion check`,
  `verify`, `infer` and `bench`. Inferred, until such a file and a LabChart text export of it can be compared here:
  that a longer channel fills further blocks of 16000 of its own samples, and that sample *k* sits at *k* divided by
  the channel's rate from the record start, as in a LabChart for Mac document. When the Map stream cannot be parsed,
  the fallback scan knows no channel rates and can read such a file wrongly (docs/FORMAT.md §9.2); the app's file
  summary and `adichtion info` say when the scan was used.
- **Exports of such channels:** a table of channels at different rates has a row per tick, and every slower channel is
  up-sampled by the rule LabChart's export follows for a LabChart for Mac document (not yet checked against a LabChart
  export of a `.adicht` file). A channel whose rate does not divide the tick rate cannot be up-sampled, and the export
  says to export it on its own. A table of channels at one rate below the tick rate runs to the longest of them, and a
  shorter channel ends in NaN (`nan` in text, CSV and TSV, NaN in MATLAB, an empty cell in Excel).
- `adichtion verify` compares an export of channels at different rates with the table the export has; 1.1.0 read
  every channel at the first channel's rate and stopped with an error or reported a mismatch, also for a LabChart for
  Mac document's decimated channels. A NaN cell must be NaN on both sides.
- `adichtion infer` compares a channel only with channels stored at its rate and with as many samples, leaves out the
  Spirometry Flow and moving RMS tests for a channel not stored at every tick (integrating over its own sample
  interval), and leaves channels the file does not store out of `--all` and out of every comparison. 1.1.0 stopped
  with an error whenever it tested a channel of a `.adicht` file with channels at different rates, and with `--all`
  or `--channels` on LabChart for Mac documents with channels kept every n-th tick or with calculated channels that
  are not stored.
- Zoomed in between two samples of a channel not stored at every tick (also a LabChart for Mac document's decimated
  channels), the viewer draws the line that joins them, and *Zoom to fit* fits it; it showed nothing there before.
- An export of channels not stored at every tick (also a LabChart for Mac document's decimated channels on their own)
  writes a comment in the last sample's interval on the last row; 1.1.0 dropped it.

## [1.1.0] – 2026-11-17

A file that is damaged or cut short now always gives an `adichtion.AdichtionError` instead of an arbitrary error,
and `adichtion check` says what is damaged and how much can still be read. Python 3.11 or later is required.

### Added

- **`adichtion.AdichtionError`**, the base class of every error the reader raises for a file it cannot read (all of them
  are still a `ValueError`).
- **`adichtion check` reports damage**: `VERDICT: DAMAGED` with what is wrong, in which part of the file, and for a file
  that cannot be opened how many blocks of every record still read.

### Changed

- **Python 3.11 or later is required.** Python 3.10 reached end of life on 1 October 2026 (PEP 619) and gets no more
  security fixes; the tests now run on 3.11 and 3.12. The installers are unaffected: they bundle their own Python, and
  the Ubuntu package uses Ubuntu 24.04's Python 3.12.

### Fixed

- Damaged files raised an `AdichtionError` subclass in most cases, but some damage escaped as `struct.error`,
  `AttributeError`, `OverflowError` or a numpy error, and a damaged LabChart for Mac table of contents made the reader
  allocate gigabytes; found by fuzzing and fixed (docs/FORMAT.md §9).
- The block min/max of a file whose Map stream is read by the scan (the legacy layout) raised `AttributeError`.
- `adichtion check` no longer fills the block cache (1.0 GB less memory on a 2.2 GB file).

## [1.0.1] – 2026-11-16

A maintenance release with one fix; nothing else has changed since 1.0.0.

### Fixed

- PySide6 6.12.0 is excluded from the `ui` extra and from the installers' requirements: on Python 3.10 and 3.11 it
  releases one reference to `None` on every `QPainter.setPen` and `setRenderHint` call, and the viewer aborted with
  "deallocating None" after a few thousand paints.

## [1.0.0] – 2026-10-06

First stable release: the library, the command line and the desktop app, as installers for Windows, macOS and
Ubuntu and as a package on PyPI.

### Added
- **`adichtion export --video original|h264`** writes the video clip of the exported interval beside the data file, as the
  export dialog's *Video* box does (`original` copies without re-encoding and may start at the previous key frame; `h264`
  re-encodes to MP4; several blocks give one clip). It needs ffmpeg (the `imageio-ffmpeg` package, an `ffmpeg` on the PATH,
  or `ADICHTION_FFMPEG`). Nothing is left behind when the clip or the data export fails.
- **Export the video clip with an interval.** When the blocks you export have a video file, the export dialog has a
  *Video* box: tick it to also write the matching clip, either in the file's original format (copied, nothing
  re-encoded; it can start a little before the interval, at the video's previous key frame) or as H.264 in an MP4
  file that plays on every platform (frame accurate). The clip gets the data file's name, with the clip's
  extension (the video's own, or `.mp4`), in the same folder (not in a subfolder as LabChart does). An interval over several blocks gives one
  clip. The box is unticked each time you export. The clip is cut by ffmpeg, which the new `imageio-ffmpeg`
  dependency brings (or an `ffmpeg` on the PATH, or `ADICHTION_FFMPEG`); `adichtion.videoclip` is the Qt-free API.
- **Every export RespMech reads is now a file RespMech can load.** New formats: a tab-separated table
  (`--format tsv`, a `.txt` with one header line) and MATLAB (`--format mat`, level 5, which RespMech and
  scipy read; one `data_block<N>` matrix per block with the channels as rows, plus `titles_block<N>`,
  `units_block<N>`, `samplerate_block<N>`, `record_block<N>`). Both are in the export dialog. The README no
  longer claims that LabChart-style text is readable by RespMech: it is not a table.
- Right-click a row in the file panel's Comments or Blocks table and choose *Mark interval*: the cursor goes to
  the start, the interval is selected and every graph is zoomed to show all of it. For a comment the interval
  runs up to the next comment (to the end of the file for the last one); for a block it is the whole
  block. The Channels table has no such menu.

- Background indexing and prefetch: while you are not touching the window, the viewer reads the rest of the
  file in the background (the visible channels first, starting where you are looking) and keeps a small
  min/max summary of every block, so a first look at a tenth of a long file, or going back to one, waits
  less for the decoder (a synthetic 76 MB, four-channel, 100-minute test file: about 600 ms to about 140 to
  230 ms once indexed, measured offscreen in one test environment; not yet measured on real recordings). After a
  view that needed decoded samples, the blocks half a screen width to each side are decoded ahead and cached, so
  a pan or a zoom out lands on a warm cache. Both pause when you move, click, place the cursor or a new picture
  is drawn (the block being decoded finishes first), pace their decoding to about a third of one processor
  core, and never touch a file that is being closed. The indexing keeps only the summaries (about 1.7 KB per
  block of memory; the block cache is left alone). "Indexing 38 %" shows in the status bar; View, Index in the
  background switches the indexing off (the choice is remembered; the prefetch next to the view stays). The
  decoded values and exports are unchanged.
- Built-in timing for finding what is slow on a real recording: start the app with
  `ADICHTION_PERF=1` and it writes a timeline to stderr (opening the file, each stage of
  installing it, every coarse pass, every detail pass in the worker thread with the blocks
  decoded and the cache hits, slow frames, GUI stalls, and a summary when the window closes);
  `ADICHTION_PERF_FILE=path` also writes it as JSON lines. Off by default: no extra timer.
- The timing also breaks a pan or zoom step into its parts (`ADICHTION_PERF=1`, same command as
  before): the range signal cascade (`stack.x_range`, `stack.sync_hbar`, `stack.range_changed`,
  `strip.relayout`, `vb.linked`, `vb.update_range`), the axes' tick computation
  (`axis.ticks`, `axis.draw_specs`), the curve update (`curve.set_data`), the markers and cursor,
  the worker's results arriving on the GUI thread (`stack.on_progress`), and every top-level Qt
  event of the GUI thread by type and widget class (`ev.Paint.…`, `ev.MetaCall.…`, `ev.Timer.…`;
  `ADICHTION_PERF_EVENTS=0` leaves that part out). Counts of range signals, repaints and
  wheel/drag/swipe inputs are in the summary. `adichtion bench FILE --pan [STEPS]` drives the
  real window through a pan and zoom scenario and reports the same numbers.
- `adichtion bench FILE` times the same operations without the GUI (opening, the whole-file
  range, curve passes for the whole file, 10 minutes, 60 seconds and 5 seconds, coarse and
  detailed, cold and warm, decoding per block, cursor look-ups, and with `--export` the
  export of a 60 second selection), as a table or `--json`. Both report only numbers: no file
  names, titles, comment texts or dates.
- The app icon and logo ("a-trace": one ink trace on chart-recorder paper writing an "a"
  that runs on into a selected spike), as the window and dock icon, the installer icons on
  all three platforms, the About dialog and the top of the README.
- A start-up splash on the same chart paper, shown while the window is built.
- The start dialog lists the recently opened files (and "Open a file…"), as RespMech's does.
- Select an interval by dragging over a channel (as well as click then Shift+click); Alt+drag
  pans, and *View > Drag selects an interval* swaps the two. A sideways swipe pans too, and
  Alt+Left / Alt+Right scroll half a screen.
- Right click on a channel: *Export interval…* with an interval selected, *Export whole
  recording…* otherwise; the export dialog remembers its settings (format, scope, channels,
  decimal separator, options, folder) from the last export.
- Space with an interval selected plays the video from the interval's start and stops at its end.
- *Auto zoom* is now a toggle that fits every channel's y-axis after every zoom or scroll;
  the one-off fit is *Zoom to fit* (Ctrl+A), disabled while Auto zoom is on.
- Toolbar buttons are icons with tooltips (name, what it does, shortcut).
- LabChart for Mac documents (LabChart 7 for Mac's own format, no extension; recognised by
  their first bytes) open in the app, the library and the command line: raw channels
  sample-exact against LabChart's WinChart exports, input ranges, units conversions,
  comments, block times, slow channels at their own rate (the value under the cursor is
  the latest sample). Calculated channels are not stored in these documents: they are
  listed with the stored definition and greyed out in the channel and export dialogs.
  Format notes: `docs/MAC_FORMAT.md`.
- The movies of LabChart for Mac documents (`<name> movies/LabChartMovieN.mov`) play in the
  video panel, synchronised by the capture stamp LabChart wrote for every frame;
  `adichtion videos` shows each block's movie and its offset. A movie that is only a cloud
  placeholder (not downloaded) is reported as unreadable.

### Changed
- **adichtion can be installed from PyPI** (`pip install adichtion` for the library and the command line,
  `pip install "adichtion[ui]"` for the app). Without the `ui` extra, the bare `adichtion` command now says how to
  install the viewer instead of ending in a `ModuleNotFoundError` traceback.

- **The Video menu shows only when the open file has a video.** Without one (or with no file open) the menu is hidden instead of greyed out.
- The file panel opens on Comments, then Channels, then Blocks. The Blocks table's Video column is shown only
  when the file has video clips attached.
- Scrolling and zooming keep the real curves on screen. Before, a view that reached past what had been decoded
  was redrawn as the coarse block outline (one step per storage block, 4 s at 4 kHz) until you stopped moving,
  which showed even on a slow scroll. Now the decoded curve stays, only the strip it does not reach is drawn the
  quick way (from the min/max summaries when the file is indexed, so it looks close to the real thing), and the
  decoding keeps up while you move instead of waiting for you to stop. Measured in a real window on a real
  recording with nine channels: 225 of 250 slow scroll steps showed only the coarse outline before, none now,
  with the time per step unchanged or slightly lower. With auto zoom on, the y-axes are fitted when the move is
  over, as before.
- Export is faster and can be stopped: text and CSV are formatted a block of rows at a time (the files are
  byte for byte what they were; 600,000 rows x 4 channels, CSV about 1.8 s to about 0.8 s measured in a test
  environment), and Excel sheets are written as a stream (600,000 x 5 cells about 32 s to about 4 s). The
  export dialog shows progress and has a Cancel button. A file is written under a temporary name and renamed
  when it is complete, so a cancelled or failed export leaves no half-written file and keeps an existing one.
  A comment that begins with `=` is now written to Excel as text, never as a formula.
- The file panel opens a file with thousands of comments or blocks at once: the Comments and Blocks tables
  are lists that make a row's text only when it is shown (5000 comments: 311 ms to 2 ms in the panel; the
  whole open of a 20-block file with 5000 comments 455 ms to 150 ms, measured offscreen). Looks, columns,
  clicks and tab titles are as before, and a comment's text is now also its tooltip. The "(n found)" count
  of video clips next to the summary is looked up on a thread, so a movies folder on a network drive no
  longer holds the window up (one lookup per block before).
- A `.adicht` file of 64 MB or more is no longer copied into memory when it is opened: its sample stream
  is read straight from the file's memory mapping (362 MB: opening 0.45 s to 0.1 s, peak memory 726 MB to
  381 MB). Smaller files, files with a fragmented cluster chain and Mac documents are copied as before.
  `ADICHTION_ZERO_COPY=0` turns it off, `=1` forces it. A file shortened after it was opened gives an
  error instead of a crash.
- Opening a file no longer freezes the window: it is read on a worker thread, a cancellable
  "Opening ..." dialog appears when it takes more than a moment, and a second open replaces
  the one still running. A file that cannot be read gives the same error box as before.

- Opening and viewing a file with thousands of short blocks is much faster. The quick curve pass and the
  y range now read one table of the block index per channel (built once, in `AdichtFile.block_table`)
  instead of asking every block in turn: whole-file view of a 3000-block file 511 -> 1.4 ms per channel in
  the sandbox, the y range of all channels 208 -> 17 ms, installing the file 4.2 s -> 0.33 s. The block
  labels above the plots are made only for the blocks in view. A whole short block is answered from the
  block index in the quick pass instead of being decoded on the GUI thread. No decoded value and no export
  changes.
- Panning and zooming repaint each channel once per move instead of two to five times. Two causes:
  pyqtgraph applied a view's new transform lazily inside the first repaint, which dirtied the plot
  again and made it paint a second time; and the first picture of a view the decoded curve does
  not cover yet (the block-index envelope) was drawn by the debounced pass 60 ms later, as a
  separate repaint, so it is now drawn in the same turn as the move (while that pass stays under
  8 ms and at most once per frame; a file whose block index is slow to walk keeps the debounced pass). The pictures are
  pixel-identical, light and dark; the decoded curve still sharpens the view when it arrives.
- Viewing a whole long file is faster the second time and no longer pays for every short record.
  Each block that is decoded leaves a small min/max summary (32 buckets) behind, and a detail
  pass whose pixels are at least that wide (a 1/32 block) is drawn from the summaries instead of
  decoding again, also after the block cache has been emptied; the first view of a file still
  decodes. A pixel bucket can then show an extreme at most one summary bucket (500 ticks of a
  full block) beyond its own samples, never miss one. The decoded values, the eight-bucket
  minimum per record (gone: a record narrower than a few pixels now gets as many buckets as it
  has pixels) and the exports are unchanged. The block cache is now limited by memory (a quarter
  of the free RAM, 256 MB to 1 GB; blocks of 16-bit channels kept as 16-bit) instead of by 256 blocks.
- A horizontal scroll bar under the graphs moves the zoomed time axis (enabled only while the
  view is zoomed); the splash stays up for at least 3 seconds; the empty band between the toolbar
  and the first channel is smaller.
- *File > Load LabChart for Mac settings…* is gone: pick the file type *LabChart for Mac
  settings files* in the *Open…* dialog instead.
- The view can no longer be zoomed out past the whole file, and no plot can be scrolled past its
  start or end; every plot (not only the first) now carries the limits, which also fixes plots
  drifting out of step with the others after a drag.
- Picking a comment, or a block, in the file panel scrolls the graphs to centre the marker (zoom
  unchanged); double-click a block to show it across the full width.
- The left axes take the width their tick labels need (the same for every channel) instead of
  a fixed 90 px, so the gap between the unit and the trace shrinks.
- Exporting channels with different sampling rates no longer fails: the table gets a row per
  tick and the slower channels are up-sampled as LabChart's own export does (linear
  interpolation, whole ADC counts); the command line and the export dialog say which channels
  were up-sampled from which rate. A channel that is not stored is refused by name.

### Fixed
- CSV with a decimal comma (`--decimal ,`, the dialog's "comma, e.g. Danish Excel") now separates the fields with
  `;`. Before it used a comma for both, and no program could read the file.
- A comment or channel title with a line break, a tab or the file's own separator no longer breaks a row of a
  text, CSV or tab-separated export (each becomes a space; a comma in a CSV comment is still a semicolon).
- The Excel export is a plain table again: the sheet's first row is the column titles. The block, start, selection
  start and interval used to sit in a row above them, which made the first row of data a text row to Excel
  readers such as pandas and RespMech; they are now in cells to the right of the table.

- OpenCV is kept below 4.13: its FFmpeg 8 returns interlaced DV frames (the LabChart for Mac
  movies) black.
- macOS: the running app's Dock and app-switcher icon was a blurry bare "a" instead of
  the logo. The packaged app now leaves its bundle icon in place, and a run from source
  gives the Dock the full logo only.
- `adichtion macsettings` took property `0x2849` (21 in every file) for the channel count;
  it is `0x287F`. Settings left over from channels beyond the count are now hidden unless
  `--verbose`.
- LabChart for Mac settings: the keys of the calculations' settings move with the extension
  key ranges a file records (`McrE`); read with fixed keys, files from other installations
  lost their Arithmetic expressions and RMS/spirometry sources. They are now resolved per file.

## [0.3.0] – 2026-09-27

### Added
- The desktop app (`adichtion`, or the installers): every channel on one time axis with
  the blocks laid end to end, block labels and comment flags, cursor and interval selection
  with per-channel values and statistics, per-channel y-zoom and draggable heights, a
  channel chooser, calculated channels tinted with their definition, export of the file, a
  block or a selection as text, CSV or Excel, the video frame at the cursor and playback
  with the cursor following (0.1× to 8×).
- `adichtion infer`: recovers the definitions of calculated channels from the data
  (Arithmetic, RMS, Integral, Spirometry Flow with its zero correction, Spirometry Volume
  with the dead-space / volume-ratio correction).
- `adichtion macsettings`: reads channel settings from LabChart 7 for Mac documents and
  settings files.
- Multi-block export and Excel workbooks (`adichtion export --all-records`, `.xlsx`).
- `VideoClip.delay_s` / `file_time()`: the stored offset includes the camera delay.
- Native installers via briefcase: Windows MSI, macOS dmg, Ubuntu .deb.

## [0.2.0] – 2026-09-27

### Added
- The Map stream parsed by its grammar (v26 and v29), per-record units objects, the
  block index with min/max per block, channel-setup XML, video clips.
- Exact float32 decoding (samples reversed within 32-bit words, float32 running sum),
  verified against LabChart MATLAB exports.
- `adichtion check`, `adichtion videos`.

## [0.1.0] – 2026-09-27

### Added
- Reader for LabChart `.adicht` files: container, Map stream, PackBits and bit-plane
  decoders, lazy per-block API, text/CSV export, command line, synthetic-file tests,
  format documentation.
