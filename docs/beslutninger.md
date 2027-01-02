# Beslutninger

Daterede beslutninger og afgjorte punkter. Nyeste øverst.

## 2027-01-02 (8) — Before a push the tests are run as on GitHub

Emil's wish, after five tests of the viewer had passed on the Mac, where the suite was run in parts side by side, and failed on
GitHub. A sixth failed on the Mac's slow cores. The viewer was right each time. The tests leaned on the computer they were
written on.

- **On the width of its letters** (two tests), **on the wheel events of macOS** (one), and **on its speed** (three): on how far
  the background had come by the time the test looked.
- **`scripts/tests_as_on_github.py`** runs the whole suite in one process, as `tests.yml` does, three times side by side: as it
  is; with `--elsewhere`, which is narrower letters, the wheel of another system, and on a Mac the slow cores alone; and with
  `--squares`. On the old tests it finds four of the five that failed on GitHub, and the sixth. The fifth is a race that did
  not show. It takes about 11 minutes on the Mac.
- **`--squares` is for the Windows jobs.** Without a screen Qt finds no font on those computers, and draws every letter as a
  square, as wide as the font is high. (Found in the figures of RespMech's CI, which come out the same to the pixel with such
  a font.) `tests/ui/squares.ttf` has that one glyph. One test was still wrong with it after the five were mended: it asked
  for the units of a narrow table to be in full sight beside the longest number.
- **The viewer tests wait with `helpers.at_rest`** before they change something under the view: until no pass is due, the
  worker is done and the axes have found their width.

## 2027-01-02 (7) — An export no longer takes the viewer down

The app could crash right after an export: about once in 200 in a stress test, which took down four processes of four.

- **The cause:** the progress dialog's `canceled` was connected to `cancel.set`, a method of a `threading.Event`. PySide
  watches the object behind a bound method that is no QObject through a weak reference. When the worker thread was the last
  to let go of the event, the connection was taken down on the worker thread while the GUI thread deleted the dialog.
- **The cure:** the signal goes to a method of the window (`MainWindow._cancel_export`). The same test
  then made 111,173 exports without a crash.
- **The rule** (`ui/CLAUDE.md`): a signal is connected to a method of a QObject or to a plain function, never to a bound
  method of an object that a worker thread also holds.

## 2027-01-02 (6) — The recovery of calculated channels waits for a quiet user and uses one core

Recovering the definitions of the calculated channels starts when a file is opened. With the numpy of the dmg (OpenBLAS) it
used every core for the first seconds, 40 s of processor time for 4 s of waiting, and for as long as it ran it took turns with
the GUI thread at the interpreter, which cost a zoom with many channels some of its pictures.

- **`infer_channel(..., between=)`** is called between two steps of the search, every few milliseconds. The viewer waits in
  it while the user is moving about, and raises in it when another file is opened. The answers are the same.
- **The app sets OpenBLAS to one thread** (`ui/blas.py`): the products are so small that ten threads took longer (4.1 s
  against 2.9 s) and gave the same answers. Only the app does it. In a program that uses adichtion as a library the
  threads are the program's own business.

## 2027-01-02 (5) — The picture follows the fingers, and a swipe is one thing to its end

Emil's choice: the movement follows the fingers one to one. A swipe used to move the view a tenth of its width per notch of
a wheel, which in a large window is more than twice as far as the fingers went, and one that was not quite level zoomed
on the way.

- **Two fingers on a trackpad take hold of the picture.** It moves as far as they do and runs on when they let go. That takes a
  system that says where a swipe begins and ends: macOS, and Linux under Wayland (where nothing runs on). A touchpad on
  Windows or X11 sends what a wheel sends, and works as it did.
- **The first 4 points decide whether a swipe is a pan or a zoom**, and it stays that to its end (`ChannelPlotWidget._swipe`).
  Nothing of the first points is lost. A zoom stops when the fingers lift; only a pan runs on.
- **A pinch zooms around the fingers.**
- **Over a y-axis, up and down or a pinch is a zoom of that axis.** Sideways it is the same pan as over the curves.
- **A pan moves by whole device pixels** and keeps the rest for the next event (`ChannelViewBox.translateBy`), so the curves
  on screen move as they are, with nothing worked out again or rounded another way. The grid lines are placed anew with every move,
  as before.
- **A wheel mouse is unchanged:** it has no such phases and steps a tenth of the view per notch.
- **Tried with synthetic events only** (`tests/ui/test_gestures.py`), not yet with a real finger, nor on Windows or Linux.

## 2027-01-02 (4) — One paint of the window per move

Every plot is a scene of its own, and each of them had the whole window painted and sent to the screen: a move of nine
channels got there in ten rounds, one plot after the other. Together with the work per plot it took 36 ms per picture, so a
scroll ran at 23 pictures a second.

- **`OnePaint`** holds the updates of the window back while a move is handled, and then has it painted once. What the
  picture still needs (the curves, see (2)) is made in the same turn, once for however many moves it is of.
- **Less work per plot, with the same pixels:** the grid lines are worked out once for all plots (`TimedAxis`) and drawn
  with a clip, which makes Qt take its fast path; the axis label is set again only when it changes; items that never draw are
  not asked to; nothing of the window is drawn underneath a plot, where a point is a whole number of pixels; the cursor and
  an interval repaint only the strips they leave and reach.
- **The panels are quiet:** the numbers beside the plots change without a new layout of the window (`QuietLabel`,
  `DataPanel._lay_out`).
- **Plots that are scrolled out of sight stay behind** while the view moves (`ChannelViewBox.behind`) and are brought to
  where it is when it is at rest or they come into sight. They took as much of every picture as the ones that are seen.
- **The rows of channels are equally high to draw in.** The lowest holds the time axis as well, which used to take its
  height from the curve.

Measured in a real window (Apple M4, 60 Hz, 1710 x 1040 points at two pixels per point), a 30 min recording of nine channels at
4 kHz: 60 pictures a second while scrolling and zooming, where it was 22 to 26; 21 channels likewise, and 58 from the
moment the file opens, where it was 5. A click on a channel shows in 22 to 28 ms (73), an interval follows the mouse at 60
pictures a second (24), a channel is switched on or off in 20 to 57 ms (160).

**Tried in prototypes and not taken:** pyqtgraph's OpenGL switch (38 to 39 pictures a second, slower than this), one
`QGraphicsScene` for all the plots (12 ms per picture for nine channels, no better than plots without the waste), and two or
four threads for the decoding (46 and 27 pictures a second instead of 60: the interpreter lets one of them work at a
time). One drawing surface of our own for all the curves would be faster still, but is only needed for many channels on
a 120 Hz screen.

## 2027-01-02 (3) — One stroke per column of device pixels

A curve used to be an envelope of as many min/max pairs as the plot had points, joined by a line and drawn on a screen with
two pixels per point. 35 to 79 % of its pixels were not where the samples are, and a quarter of them changed from one
picture to the next while scrolling.

- **Each column of device pixels shows the stretch from the lowest to the highest point that the line through the samples
  reaches inside it** (`ui/columns.py`, `StrokeCurve`). Zoomed in to four columns or more per sample, it is the line
  through the samples themselves. Nothing is left out or smoothed.
- **The columns belong to the zoom, not to the view** (`PixelGrid`), so a stretch of the recording gives the same strokes in
  every pass and nothing shimmers.
- **Measured against every sample of a 30 min recording that is in memory:** no pixel differs in views of 5, 26 and 120 s, at
  rest and in the first picture after a move. In a view of 600 s it is 2 to 4 % and for the whole recording 1 %, never by
  more than one pixel: those are made from min/max cells an eighth of a column wide or less, each given to the column it
  begins in. A picture after a move is the one before it, moved: no pixel differs there either.
- **A channel with much noise looks denser than before.** That is how it is: the strokes are the samples' own range.

## 2027-01-02 (2) — A recording is kept in memory when there is room for it

Builds on the background decoding of 2026-10-05 (1). Emil's rule: the recording goes in memory, but what it takes is weighed against
the memory that is free and the size of the recording, so that the right strategy is chosen. What is in memory can be drawn in
the same picture as the move; what has to be decoded first cannot, however good the guess at where the user is going.

- **The plan** (`adichtion.memory.Plan`, `choose`) is made when the file is opened. The recording may take at most half of
  the memory that is free, and must leave a sixteenth of the installed memory free, at least 512 MB.
  - *Everything:* the samples of every block and its min/max summaries. 30 min of nine channels at 4 kHz take 150 MB, loaded
    in under a second on an Apple M4.
  - *Overviews:* the min/max summaries alone, 20 MB for that recording. Wide views are made from them; the samples of a close
    one are decoded as before, and blocks beside the view ahead of time.
  - *On demand:* the small summaries alone, as in 1.2.0.
- **It can change while the file is open.** The memory is looked at every 2 s, and every quarter of a second during the
  loading, whatever the user is doing. When it has become short, the samples are given back, and the next time the finer
  summaries. They are not taken again until the file is opened again or *View, Load the recording in the background* is
  switched on anew. If an allocation fails all the same, the plan goes the same way down: to *overviews* when there is no
  room for the samples, to *on demand* when there is none for the finer summaries. Nothing is lost.
- **When another file is opened, the memory of the one before goes back first**, so the new plan is made from what is free
  then.
- **A block that cannot be decoded** (a damaged file) is passed over and not tried again. The channel it belongs to keeps the
  coarse curve of the block index in views so wide that a pixel spans a quarter of a block or more. After 200 such blocks in a
  row the loading is given up (the file is gone, or was cut short): what has been loaded is still shown, and
  the memory is still looked after.
- **What is given back is free for other programs at once.** The samples and the summaries lie in pages of their own
  (`memory.pages`). macOS keeps numpy's own arrays of these sizes for the program after they are freed: 0.7 GB stayed when
  a 2.2 GB recording had given its overviews back and was closed. Now the whole process is down to 33 MB.
- **A very large recording** (2.2 GB, 152,000 blocks) takes 5.4 GB and about 20 s to load on a computer with 19 GB free. It
  scrolls at 60 pictures a second from the moment it opens, with room for the overviews alone as well.
- **Free memory is what can be had without pushing another program's data out:** `MemAvailable` on Linux, the smaller of free
  physical memory and what may still be committed on Windows, and on macOS free, purgeable and file-backed pages
  (`host_statistics64`). macOS used to be given half of its installed memory, which also decided the size of the
  block cache (`default_cache_bytes`); that now follows the real figure too, still between 256 MB and 1 GB.
- **The loading goes on while the user moves**, with at most half a core; at rest it uses one. With the two other plans the
  background waits for a quiet user, as before.
- **Two summaries per block:** 32 buckets, as before, and 512 cells. A view is made from them as soon as eight or more go
  into a column of pixels. All the records of a channel lie end to end, so a wide view of hundreds of records takes no
  longer than one of a single record.
- **Nothing changes for the library and the command line:** `AdichtFile.plan` is *on demand* until a program asks for more
  with `AdichtFile.keep`. The one exception is a file whose `Map` stream can only be scanned. Its blocks now leave summaries
  when they are decoded, as those of every other file always did, and `Record.overview(from_summaries=True)` and
  `summary_overview` answer from them: envelopes up to one summary bucket wider than from the samples.
- **The values are the same** whatever the plan (`tests/test_memory.py`, `tests/ui/test_from_memory.py`).

## 2027-01-02 (1) — The bit planes are transposed 64 bits at a time

Decoding decides how fast a recording is loaded, and whether the viewer keeps ahead of a scroll when there is no memory for
it. Most of a block's time went to unpacking every bit to a byte and shifting it into place.

- **`blocks._transpose_bits`** takes eight planes at a time as 8 x 8 bit matrices in 64-bit words and transposes them by three
  rounds of exchanging bits. An int16 block is decoded 2.6 to 3 times as fast, a float32 block 2.2 times.
- **The same to the bit:** `tests/test_planes.py` compares it with the old decoder, which is kept there, on the extremes of
  both types, on planes of odd sizes and on damaged blocks, whose errors are the same too. The integration tests against
  LabChart's own exports pass as before.

## 2027-01-01 — The tests also run on the packages the dmg ships

The test jobs use the versions pip picks on the runner. A trial build showed that the Windows and Ubuntu installers hold
the same versions, but the dmg does not. briefcase installs for macOS 12 (`min_os_version`), which gives it PySide6
6.9.3 and OpenCV 4.10.0.84, and that OpenCV sets no upper bound on numpy, so numpy is 2.6.0. The test jobs had 6.12.1,
4.12.0.88 and 2.2.6. The dmg of 1.2.0 was the same case, with numpy 2.5.5.

- **`tests.yml` has a job for the dmg:** briefcase creates the app, and the suite runs on the app's own packages with
  Python 3.12. The versions are briefcase's choice, as in a release, so the job follows the app when the requirements,
  `min_os_version` or PyPI change.
- **Not chosen: holding numpy in the dmg at the tests' version.** PySide6 and OpenCV would still differ.
- **Checked on the trial build's app:** the suite passes on its packages, and its exports of synthetic recordings are
  the same as those of the tested code.

## 2026-12-31 — The layout of a v10 or v15 channel entry is measured, and v15's min/max are read

The contributor of pull request #3 ran the commit of 2026-12-28 on the three recordings. None was refused, but no channel
entry was followed either: the units object starts 40 bytes after the data-type tag, not 42. The number came from the
first description of the format, and the synthetic writer had the same mistake, so every test passed. With 40 the
entries of all three are followed, every sub-block lies where they say, and the exports are still byte-identical to
those of the LabChart 8 copies.

- **A v15 file's stored min/max go into the block index**, as in v26 and v29, and `adichtion check` compares the samples
  with them ("match" or "MISMATCH"). They are the min/max of the stored counts: equal to the decoded block's in all 320
  entries of the one v15 recording.
- **v10 stores none.** Both fields hold 0x7F887000 (a NaN) in every entry of the two recordings, so they are not read:
  a block's min/max are found by decoding it.
- **The layout is pinned in a test by byte offsets**, not only by the reader and the writer agreeing with each other.

## 2026-12-30 — Actions er låst til et commit, og kun `v*`-tags og `main` kan udgive på PyPI

Emils valg efter en sikkerhedsgennemgang. Workflows brugte actions via et versionstag, og et tag kan flyttes: den, der
styrer en actions repo, kunne have kørt sin egen kode i bygningen af en release.

- **Alle actions står på et helt commit-SHA** med versionen som kommentar, også `pypa/gh-action-pypi-publish` (commit'et,
  `v1.14.2` peger på, har sit eget image; det annoterede tags eget SHA har ikke). `tests/test_workflow_actions_pinned.py`
  kræver det, og repoets indstilling afviser en action uden SHA.
- **Miljøet `pypi`** tager kun imod `v*`-tags og `main`, ud over den påkrævede godkender. `testpypi` er uændret: ingen
  installerer derfra. Opskriften på at skifte en version står i `docs/RELEASING.md` afsnit 6.

## 2026-12-28 — The older formats v10 and v15 are read, and what does not fit is refused

GitHub pull request #3, from a user with three recordings saved by older LabChart releases (`Chart Data 3.3.N`), which
have another container and another Map stream around the same sample data (docs/FORMAT.md §1.6 and §3.8). 1.2.0 refused
them ("implausible cluster size 2**0"). The contributor compared each recording with the same file re-saved by LabChart
8: identical samples, records, comments and exports. No such file is available here. What follows was decided when the
pull request was reviewed.

- **The Map stream is searched, and the result is checked against the samples.** The stream holds no total that would
  show a block header was missed. The pull request took what the search found, so a missed header could give a file that
  opened with too many channels and the wrong samples in them. Now the channel count of the header must fit the
  sub-blocks (as for v26 and v29), and every block must hold the samples its ticks call for (`BlocksFormatError`).
- **A channel's units conversion is the one its own entries refer to, record by record.** The pull request matched the
  units objects to the channels by their order in the file and used them for every record, so a conversion changed
  between two records was ignored: right samples, wrong values. The order is still used where the entries cannot be
  followed, but only when there are exactly as many objects as channels; otherwise the channels are in counts.
- **What cannot be read is an error, not a gap:** a tick rate or a units conversion that changes within a record, and
  comments that cannot be read (their block was read as having none). A record start of 1980 is accepted: that is what a
  PC with a flat clock battery says.
- **`adichtion check` ends with "readable, not compared"** for a v10 file. It compares the Map stream's sub-block offsets
  with the `Blocks_0` chain and decodes every block, but such a file stores no min/max, so "match" would say more than was
  checked. (A v15 file does: see 2026-12-31.)
- **`parse_mode` is `"legacy"`** (the contributor's choice), and `ChartData.has_entries` says whether the channel entries
  were read. It is not the synthetic writer's `layout="legacy"`, which is the scan's layout and gives `"scan"`.
- **The writer of the old formats is in `synth.py`** (`write_synthetic(version=10)` or `15`) like that of every other
  layout, so the damage tests and the viewer tests cover them. It writes only what has been seen: int16 channels at the
  tick rate, no video.
- **v26 and v29 files read exactly as before:** the synthetic writer's existing documents are byte-identical, and so is
  everything the API returns for them.

## 2026-12-28 — A record can leave channels out

GitHub pull request #2, from a user with LabChart for Windows recordings in which some records have inactive channel
slots or list fewer channels than the file declares (docs/FORMAT.md §3.4). 1.2.0 refused most such files: the parser
wanted every channel in every record, and the scan could not divide the sub-blocks. Where they did divide, as when one
channel is switched off in every record, the scan opened the file with too few channels and gave them the first titles:
every channel after the slot had its neighbour's name, in the app and in the exports, and nothing said so. That had been
so since 1.0.0 (seen with synthetic files). The pull request made the parser and the sub-block index accept them; what
follows was decided when it was reviewed.

- **An entry is found by its channel number, not by its place in the record's list** (`ChartData.channel_record`). With an
  inactive slot before it an entry stands one place earlier, and the pull request still looked it up by place: every
  channel after such a slot got its neighbour's units and scaling, so wrong values from right samples.
- **What a channel is comes from the first record that stores it** (`AdichtFile.first_record`): the rate, units, range
  and heading in `adichtion info`, the app and the exports. The first record of the file is not enough when a channel was
  added later.
- **In a table such a channel is an empty column (NaN),** as a slow channel without a sample in the record is (2026-12-08):
  a table of several records has one header, and leaving the column out of some records would move the others. It has no
  say in the table's rate. A record that stores none of the channels asked for gives no rows. LabChart's own export of
  such a record has not been seen.
- **`Record.read_ticks` returns NaN for such a channel, one per tick,** and still nothing at all for a channel no record
  stores. This also changes LabChart for Mac documents, deliberately: an input switched off in some blocks gave an empty
  array there, and an export of it with other channels stopped with a numpy error. Its units in those blocks are now the
  ones it has elsewhere (it was called "counts" there); it has no samples for them to convert.
- **`AdichtFile.has_data` is false for a slot no record stores,** as for a Mac document's calculated channels, so the app
  and the exports leave it out; `Record.has_data` asks one record.
- **The scan refuses a file that holds sample data for another number of channels than its header lists**
  (`ChartDataError`). It counts the channels by dividing the sub-blocks and cannot know which are missing; an error is
  better than a signal under another channel's name. A header without a usable count is still accepted.
- **Files whose records store every channel read exactly as before:** the synthetic writer's existing documents are
  byte-identical, and so is everything the API returns for them. The layout itself is known from the contributor's
  report; only synthetic files have been read here.

## 2026-12-08 — Channels sampled below the tick rate are read through blocks of their own

A user's LabChart 8 for Windows file (v29, eight channels at 2000 Hz and eight int16 channels at 2 Hz; GitHub issue #1)
did not open in 1.1.0. A 2 Hz channel counts ticks at its own rate and fills blocks of up to 16000 of its own samples,
so its block index had one entry where the record has 675 blocks; the parser refused that, and the scan it fell back
to could not divide the sub-blocks over the records either (docs/FORMAT.md §4.4).

- **Each channel is read through its own block index.** A channel entry whose rate field differs from the record's
  tick rate is read on blocks of its own (`ChannelRecordInfo.own_blocks`) unless its block index has the record's
  shape (an entry per record block, the record's ticks in all of them or in each); an entry with that shape is read
  on the record's blocks, as before the rate field was read, so a file 1.1.0 read with an odd or damaged rate field
  reads as it did. Blocks of their own must fit the record (FORMAT.md §4.4), and an entry of 0 ticks is dropped like
  an empty record block. `SubBlockIndex` keeps the sub-blocks per channel (`OwnBlocks` for the channels with blocks
  of their own, every sub-block numbered by its place in the stream) and checks that every block of its own holds the
  samples the index counts. Above layer 3 nothing may assume a channel's blocks are the record's: a block number
  passed to `decode_block` is the channel's own: `Record.n_blocks` counts them, `block_spans` and
  `block_width_ticks` give them in record ticks, and `index.sample_bounds` in the channel's samples.
- **Files with every channel at the tick rate read exactly as before,** stream order and sub-block numbers included:
  the synthetic writer's existing documents are byte-identical, and a dump of everything the API returns for 28
  synthetic `.adicht` files of every layout (v26, v29 and legacy, scanned, fragmented and unpacked, rates from 1 Hz to
  40 kHz) is identical to 1.1.0's but for the new `own_blocks` field; for two LabChart for Mac documents it differs
  only where the viewer and `infer` entries below say. The existing tests pass; two gained a case (the fuzzing a base
  with slow channels, the viewer's oracle the padding below). The gated integration tests on the real recordings
  check this before the next release.
- **Sample k is at tick k × tick rate / rate,** as in a LabChart for Mac document, and the channel ends where its
  stored samples end. Considered and rejected: centring each sample in its interval, or spreading the stored samples
  over the whole record; nothing supports either, while the Mac rule is verified for the Mac format. Inferred until a
  file with a LabChart text export of such a channel turns up: the reporter's comparison with LabChart's EDF export
  checks the samples, not the ticks they belong to.
- **A channel below the tick rate in a record of a single block reads by the same rule.** 1.1.0 took its block index
  for the record's (one entry each) and refused it when its samples did not divide the block's ticks; otherwise it
  took the channel's rate from its samples per tick and rounded where they fall. A channel that ends early therefore
  read too slow (a 2 Hz channel with 8 samples in 10,000 ticks at 2 kHz read at 1.6 Hz), and one that does not placed
  its samples by `round(tick × rate / tick rate)`. Now the rate is the entry's and the samples before a tick are
  `ceil(tick × rate / tick rate)`, as for every channel with blocks of its own. Deliberate: one layout, one rule.
- **Up-sampling holds the last sample to the end of the record** (`Record.read_ticks`, a table at the tick rate),
  adichtion's choice: LabChart's own export of such a channel has not been seen. Such a channel can end a few samples
  before the record (10798 where 10800 would fit), and a tick after the last sample's interval raised an error before;
  a Mac document's decimated channels always reach the end, so they read as before. A record without a single sample
  of the channel up-samples to NaN.
- **`read_ticks` up-samples 2^20 ticks at a time,** so its temporaries stay near 100 MB however long the range (the
  result itself takes 8 bytes per tick); the result is byte-identical to the one-pass version.
- **A channel whose rate the tick rate is not a whole multiple of is not up-sampled:** `read_ticks` raises, and the
  export's notice (`export.upsampling_notice`, in the CLI, the dialog and the status bar) tells the user to export
  that channel on its own instead of announcing an up-sampling that would fail.
- **A table of channels at one rate below the tick rate runs to the longest of them;** a channel that stores fewer
  samples ends in NaN, and a comment after the last row (in the last sample's interval, or after the last sample a
  channel stores) goes on the last row. Tables with channels at the tick rate are up-sampled as before. The comment
  rule also changes exports of a LabChart for Mac document's decimated channels on their own: 1.1.0 dropped such a
  comment, inside the selection though it was. Deliberate: an export never loses a comment of its interval.
- **`adichtion verify` compares the table the export would have** (`export.table_plan`): the channels' own rate, or a
  row per tick with the slower channels up-sampled. It read every channel at the first channel's rate before, which
  cannot match an export of channels at two rates. A NaN cell (no sample: a record without one, or a channel that
  ends before another at its rate) must be NaN on both sides, and a table that would up-sample a rate the tick rate
  is not a whole multiple of is refused with a message. `adichtion bench --export` leaves such a channel out of its
  table (`export.can_upsample`).
- **The viewer measures a channel in its own blocks.** A block of a 2 Hz channel at a 2 kHz tick spans 8000 s: the
  envelope level needs a view and a bucket of that width (`Record.block_width_ticks`), the quick pass answers a whole
  record narrower than such a block from the block index (`ui/lod.py` `_reach`; short records keep the tick-rate rule),
  and a view between two of its samples reads one sample beyond each end, so that the line joining them is drawn, and
  *Zoom to fit* fits that line (`ChannelPlot.visible_y_range` takes its height at the view's ends). Both hold for every
  channel not stored at every tick, a LabChart for Mac document's decimated channels included: their curves in such
  views gain those points, and the extra sample can decode a neighbouring block, whose summary a later quick picture
  then uses (the data read is unchanged). The decoded envelope of a channel that ends early keeps its times:
  `Record.overview` ends at the last sample, not at the end of the record.
- **`adichtion infer` compares a channel only with channels stored at its rate and with as many samples,** and for a
  channel not stored at every tick it leaves out the two tests that take a tick for a sample (Spirometry Flow, moving
  RMS) and integrates over its own sample interval. A file with mixed rates made the fits fail on arrays of unequal
  length. A LabChart for Mac document's channels kept every n-th tick go by the same rule.
- **The scan fallback stays as it is.** It knows no channel rates: it refuses a file whose sub-blocks do not divide
  over the record blocks it finds (the reported file: over none), and where they happen to divide it can read the
  samples wrongly (FORMAT.md §9.2). Teaching it the layout would be a guess on top of a guess, for a file whose Map
  stream the grammar could not read anyway.
- **In a file whose channels are all below the tick rate a record's tick count is tied to no sample data**, only to
  its block list (FORMAT.md §9.4), so a table that up-samples such a record can be large. Accepted: the reader itself
  returns only stored samples, and the fuzzing property (FORMAT.md §9.1) holds.

## 2026-11-16 — 1.0.1 is 1.0.0 plus the PySide6 exclusion, released from a branch off v1.0.0

PySide6 6.12.0, still the newest PySide6 on 2026-11-16, aborts the viewer on Python 3.10 and 3.11 (2026-10-16 below),
and 1.0.0 on PyPI allows it, so a new `pip install "adichtion[ui]"` on those versions got a viewer that crashed after a
few thousand paints. 1.0.1 carries that exclusion and nothing else a user would notice. It was built on a branch from
the v1.0.0 tag, and the branch was merged back into main, so the tagged commit is on main as the PyPI gate requires.

- **Not released from main.** Main's decoder hardening (2026-11-03 below) has not yet been run against the real
  recordings, which a decoder change needs before it ships, and main requires Python 3.11: a 1.0.1 from main would have
  left Python 3.10 users on 1.0.0, the version with the crash.
- **What else is on the branch:** the version bump, the warm-up pause test made independent of runner speed, and the
  release workflow's runner pin and website notification (a tag runs the workflows of the tagged commit).
- **The next release comes from main as usual,** with the decoder hardening and the Python 3.11 floor, after the
  integration tests on the real recordings.

## 2026-11-03 — Python 3.11 is the minimum (3.10 is end of life)

Python 3.10's security support ended on 1 October 2026 (PEP 619, read in the PEP's own source on 2026-11-03), so
`requires-python` is now `>=3.11` and the 3.10 classifier is gone. No version bump of its own: the change ships with
the next release and is in the changelog.

- **The test matrix is 3.11 and 3.12 on three OSes.** 3.11 is the minimum, and it is also a version where PySide6
  6.12.0 aborted (2026-10-16 below), so it stays covered; 3.12 is what the Ubuntu package, the PyPI gate and the
  installers build on. Considered and rejected: 3.11 and 3.13 (the newest classifier, and the Flatpak runtime). It
  would leave the version the installers ship untested on Windows and macOS; adding 3.13 as a third column would
  make nine jobs per push for a version nothing here ships on its own.
- **No reason found to keep 3.10:** the installers bundle their own Python, Ubuntu 24.04 has 3.12, and the Flatpak
  runtime has 3.13. Anyone still on 3.10 keeps getting 1.0.0 from PyPI, since pip honours `requires-python`.
- The three tests that skipped without `tomllib` now import it directly, so they always run.

## 2026-11-03 — Damaged files: one error class, a strict reader and a reporting `check`

Fuzzing the readers with mutated synthetic documents (`tests/test_fuzz.py`, docs/FORMAT.md §9) and the review of the change found ten
ways a damaged file escaped as an arbitrary exception or an unbounded allocation; each is fixed with a
regression test.

- **One error class.** `AdichtionError(ValueError)` (`adichtion.errors`, exported from the package) is the base
  of every reader error: `AdichtFormatError`, `ChartDataError`, `BlocksFormatError`, `MacChartError`/
  `MacFormatError`, `VideoStreamError`, `MovieError`. They were all `ValueError` already, so code that caught
  `ValueError` keeps working; new code can catch `AdichtionError` and know it is the file, not a bug.
- **The reader stays strict.** A file whose block index points at no sub-block header, or whose sample count
  does not fit, still refuses to open, rather than opening with holes that every caller would have to
  handle. Considered and rejected: opening anyway and returning NaN or empty blocks for the damaged ones. The
  viewer, export and inference would then silently present a partial recording as whole. What a user needs
  from a damaged file is to know how much is left, so that is what `adichtion check` reports (record by
  record, from the Map stream's block index, without opening the file through `AdichtFile`).
- **Mac parser errors are converted at its boundary.** `read_mac_document` turns `struct.error`,
  `IndexError`, `OverflowError` and `UnicodeDecodeError` from the parser into `MacFormatError`, instead of a
  bounds check in front of every field: the format has dozens of offsets, and a missed check would be the
  next crash. The table of contents is checked explicitly (a chunk reaching past the end of the file), because
  there the damage was a 4 GB allocation, not an exception.
- **`check` decodes without the block cache** (`cache=False`): each block is read once, and on a 2.2 GB file
  the cache added 1.0 GB of memory for nothing (3.4 GB against 2.4 GB peak).
- **No `madvise` at opening.** Telling the OS that the header scan at opening is random reads cut the bytes
  read on a cold cache from 2.0 GB to 619 MB, but made the cold open slower (6.8 s against 2.9 s, measured on
  Linux); not kept. Worth measuring again on a Mac with a real large file before revisiting.
- **Not done:** the block index costs about 4 % of the file size in memory (one `SubBlock` per sub-block); flat
  arrays would cut it, but every user of `SubBlockIndex` would change. Left for a later change.

## 2026-10-16 — PySide6 6.12.0 is excluded (it aborts on Python 3.10 and 3.11)

The CI job on Ubuntu with Python 3.10 died with "Aborted (core dumped)" part-way through the suite; the other five jobs were green.

- **Cause, measured:** with PySide6 6.12.0 on Python 3.10 and 3.11, `QPainter.setPen` and `QPainter.setRenderHint` each give back one
  reference to `None` per call (`sys.getrefcount(None)` falls by exactly the number of calls). After a few thousand calls the
  count reaches zero and the interpreter stops with `Fatal Python error: none_dealloc: deallocating None`. The crash site moves
  from run to run (the viewer repaints pyqtgraph axes, which call both methods), which is why it looked random. Python 3.12 is
  unaffected because `None` is immortal there; 6.11.1 is unaffected on 3.10.
- **Decision:** `PySide6>=6.6,!=6.12.0` in the `ui` extra and in the briefcase `requires` (a test keeps them equal), so a later
  6.12.x that fixes it is allowed. A regression test counts the references to `None` over many painter calls.
- **Not done:** no test was skipped or quarantined.

## 2026-10-06 — Splash-skærmen viser repoet igen, og 1.0.0 tagges

Ønske: før release skal splash-skærmen tilbage til den gamle, hvor GitHub-repoet fremgik.

- **Repo-linjen er tilbage** nederst til højre på splash-skærmen (`github.com/emilwalsted/adichtion`). Den blev fjernet
  2026-10-05, mens repoet var privat; nu er det offentligt. `ui/splash.py` er igen identisk med versionen før fjernelsen, så
  taglinen fra samme dag er bevaret, og `tests/ui/test_logo.py` kræver nu adressen i stedet for at forbyde den.
- **CHANGELOG:** punktet om `export --video` stod under `[Unreleased]`, men koden er på `main` og kommer med i tagget, så det er
  flyttet ind under 1.0.0. Datoen er rettet til 2026-10-06, linjen om at splash-skærmen ikke længere viser repoet er fjernet, og en
  tom `## [Unreleased]` står øverst igen.
- **PyPI venter på Emils godkendelse:** miljøet `pypi` får Emil som påkrævet godkender, før tagget sættes, så installerne udgives
  straks, mens PyPI-jobbet venter på et klik i Actions. En PyPI-version kan ikke erstattes.
- **README og release-noterne er rettet før tagget**, fordi README bliver PyPI-siden for 1.0.0: (a) Windows- og macOS-installerne
  har ingen kommandolinje (macOS-appen sender output til systemloggen via briefcases `std-nslog`, Windows-MSI'en er en GUI-stub
  uden konsol og uden PATH); kommandolinjen kommer med Ubuntu-pakken og Python-pakken. (b) Ubuntu-pakken bruger Ubuntu 24.04's
  Python 3.12 og virker ikke på Debian, så "Debian-based" er rettet. (c) RespMechs app holder kolonne 1 til tid, så første kanal i
  en MATLAB-eksport kan ikke tildeles dér; README anbefaler CSV, tab-tabellen eller Excel til appen. (d) `pip install adichtion`
  alene kan ikke skrive Excel eller videoklip (openpyxl og ffmpeg kommer med `ui`). (e) `Documentation` i `[project.urls]` peger på
  respmech.dk/adichtion.html.
- **Åbne produktvalg, ikke gjort:** en kommandolinje i Windows- og macOS-installerne, og en tidsrække i MATLAB-eksporten (eller en
  ændring i RespMech), så første kanal kan bruges i RespMechs app.

## 2026-10-05 (7) — Kommandolinjen kan skrive videoklip

Ønske: kommandolinje-interface til adichtion, "som med RespMech, så vidt muligt".

- **Hulanalysen viste, at kommandolinjen allerede dækker næsten alt, viseren kan** (info, comments, videos, export med tid eller
  kommentarer, check, verify, infer, macsettings, bench). Det eneste hul var videoklippet, der kun kunne skrives fra eksportdialogen.
- **`export --video original|h264`** bruger `adichtion.videoclip` uændret (samme tilstande, samme filnavneregel: dataens navn med klippets
  endelse, samme mappe) og samme rækkefølge som dialogen: klippet skrives under midlertidigt navn, dataeksporten køres, og først derefter
  omdøbes klippet; fejler dataeksporten, fjernes klippet. Bevidst fravalgt: et selvstændigt `clip`-underkommando (ville duplikere
  udvalgs-flagene) og automatisk klip uden flag (ffmpeg er ikke en hård afhængighed af CLI-installationen).
- **Ikke gjort:** nye læsekommandoer (fx kurver/statistik til terminalen), fordi ingen funktion i viseren mangler en CLI-vej ud over klippet.

## 2026-10-05 (6) — 1.0.0 klargjort (ikke tagget)

Ønske: gør alt klar til release af adichtion 1.0.0.

- **Versionen er 1.0.0 de tre steder** (`__init__.py`, `[tool.briefcase]`, `CHANGELOG.md`; `tests/test_main.py` holder dem lige).
  Changelog-posten er den hidtidige `[Unreleased]` samlet under ÉN `### Added`/`### Changed`/`### Fixed` (den havde fået
  dublerede overskrifter efter mange tilføjelser; ingen punkter er ændret eller fjernet), dateret 2026-10-05: ret datoen, hvis
  tagget sættes en anden dag. En tom `## [Unreleased]` står øverst igen.
- **PyPI-klassifikatoren er `Production/Stable`** (var `Alpha`), fordi 1.0.0 er den første stabile version. Skal den være `Beta`,
  er det en enlinjesrettelse i `pyproject.toml`.
- **Release-noterne** (`release.yml`, `publish-release`) har fået en linje om ffmpeg (GPL-bygget med libx264, medfølger via
  `imageio-ffmpeg`, kilde ffmpeg.org), som `docs/RELEASING.md` afsnit 2 kræver.
- **Ikke gjort (kun Emil):** tagget `v1.0.0`, PyPI-publisher og GitHub-environments (se (5)), de manuelle installer-tjek i
  `docs/RELEASING.md` afsnit 2 og Certum-signering af MSI'en.

## 2026-10-05 (5) — PyPI-udgivelse klargjort

Ønske: gør adichtion tilgængelig via PyPI som RespMech.

- **Samme mønster som RespMech:** `publish-pypi.yml` på `v*`-tagget (samme tag som installers), Trusted Publishing (ingen token),
  environments `pypi`/`testpypi`, manuelt kørsel = TestPyPI-tørløb, `pypa/gh-action-pypi-publish@v1.14.2` (v1.14.0 afviser
  Metadata-Version 2.5, som hatchling udsender; RespMech lærte det på 2.4.0). Testgate på Ubuntu (ikke macOS som RespMech):
  adichtions suite er hurtig og kører grøn på Linux.
- **Ekstra værn i buildjobbet:** bygget version = tag, `CHANGELOG.md` har `## [X.Y.Z]`, og hjulet installeres i en tom venv, hvor
  `adichtion --version` kører og den bare `adichtion` giver en ren besked og exit 1 (ingen PySide6). Det sidste er en rettelse:
  før gav `pip install adichtion` + `adichtion` et `ModuleNotFoundError`-traceback.
- **sdist:** udelukker `.claude/`, `.github/` og alle `CLAUDE.md`; beholder tests, docs, logo-kilder og installer-ikoner, fordi
  testene læser dem. Fravalgt: en minimal sdist uden tests (så kan pakkens egne tests ikke køres fra den).
- **Ikke gjort (kun Emil):** registrering af pending publisher på pypi.org/test.pypi.org, oprettelse af GitHub-environments, selve
  tagget. README'ens relative links og logo vises brudt på PyPI, også når repoet bliver offentligt, indtil README får absolutte URL'er. Buildjobbet afviser et tag uden for main.

## 2026-10-05 (4) — Videoklip ved interval-eksport

Ønske: eksportér et videoklip svarende til det eksporterede interval, som originalformat eller en moderne codec, med
datafilens navn og i samme mappe (ikke i en undermappe som LabChart).

- **ffmpeg som program, ikke OpenCV.** OpenCV-hjulet (4.12) har ingen H.264-encoder (målt: `avc1`/`H264` fejler med
  "Encoder not found"; kun `mp4v`, MJPG, WMV2 m.fl.). Klippene skæres derfor af et `ffmpeg`-program (`videoclip.find_ffmpeg`:
  `ADICHTION_FFMPEG`, ellers den ffmpeg, pakken `imageio-ffmpeg` medbringer, ellers `ffmpeg` på PATH). `imageio-ffmpeg>=0.5` er
  tilføjet `[ui]`-ekstraen og briefcase-`requires` (testen `test_the_bundle_requires_what_the_ui_extra_requires` holder dem ens).
  Prisen er en statisk ffmpeg på ca. 80 MB pr. platform i hver installer, og den er en GPL-bygning (libx264): forenelig med
  adichtions GPL-3.0-or-later, men Emil skal være opmærksom på kildekodeforpligtelsen ved udgivelse og på, at en macOS-dmg
  skal signere/notarisere den medfølgende binær (kan kun ses i et rigtigt installer-bygge). Fravalgt: OpenCV `mp4v` (MPEG-4
  part 2 er ikke moderne og giver store filer), og at skrive frames fra OpenCV til en ffmpeg-pipe (to afkodningsstier, ingen gevinst).
- **"Originalformat" = stream copy** (`-c copy`): samme container og codec, intet tabt, hurtigt. Ulempen er, at et kopieret
  klip kun kan starte på et nøgleframe, så det kan begynde før intervallet (målt på en syntetisk WMV med nøgleframe hvert
  sekund: op til ca. 1,5 s før; en rigtig LabChart-WMV kan have længere afstand); slutningen er nøjagtig. Dialogen siger det.
  Fravalgt: genkodning til "samme codec" (WMV3 har ingen encoder i ffmpeg).
- **H.264 = libx264, crf 20, yuv420p, `+faststart`, i en `.mp4`** (afspilles overalt); billednøjagtigt. Lyd bevares for ét
  klip (aac) og udelades, når flere blokke samles.
- **Flere blokke giver ét klip** (stykkerne i rækkefølge; tiden mellem blokke findes ikke i videoen og udelades). H.264
  skalerer alle stykker til det første stykkes størrelse; kopi kræver samme filtype og lige streams (ffmpeg afviser ellers, og
  fejlen vises). En blok uden videofil udelades og nævnes i dialogens note.
- **Spørgsmålet er en boks i eksportdialogen**, kun synlig når intervallets blokke har en videofil, og **den er fravalgt hver
  gang** (et klip er stort og må ikke skrives af vane); *slags* klip huskes som de andre valg. Findes klippet i forvejen,
  spørges der, før det erstattes.
- **Rettet efter selvreview:** `-map 0` med `-c copy` fejlede på LabChart for Mac-film (synkroniseringssporet
  ses som en datastrøm): nu `-map 0:v -map 0:a?`. Concat-demuxerens `inpoint` er absolut, `-ss` relativ til filens start:
  filens `start` (probe) lægges til. Et stykke efter videoens slutning gav en tom mp4 meldt som succes: stykkerne klippes nu
  mod filens varighed (`fit_segments`), tomme afvises, og et klip uden frames er en fejl. Klippet kan aldrig erstatte selve
  kildevideoen (afvises i dialogen og i `write_clip`), en mappe på klippets navn afvises, og en `commit`-fejl (fx afspiller
  har filen åben på Windows) er en advarsel om klippet, ikke en eksportfejl. Dokumentsti gøres absolut (concat læser stier
  relativt til listefilen). **Kendt grænse, ikke rettet:** Annuller tjekkes, når ffmpeg skriver en fremdriftslinje, så den
  kan reagere sent, hvis ffmpeg venter på et hængende netværksdrev eller en cloud-placeholder; probe har en 60 s grænse.
- **Rækkefølge og annullering:** klippet skæres først (0 til 80 % af statuslinjen) under et midlertidigt navn
  (`<navn>.part<endelse>`), derefter skrives datafilen, og først derefter omdøbes klippet; annullering eller en fejl i
  dataeksporten efterlader ingen af filerne. Kan klippet ikke laves (ingen ffmpeg, afvist af ffmpeg), skrives datafilen alligevel,
  og brugeren får en advarsel.

## 2026-10-05 (3) — Eksport, som RespMech kan indlæse, og MATLAB-format

Fund fra release-noteudkastet til RespMech 2.5.0 og Emils ønske: for de formater RespMech understøtter skal adichtion altid
skrive filer, RespMech kan indlæse, og der skal kunne eksporteres til MATLAB i den nyeste, mest gængse version RespMech
understøtter. Målt mod RespMechs egen `core.io.loaders.load` (både PyPI 2.4.0 og master) og mod pandas/scipy.

- **CSV med decimalkomma bruger `;` som skilletegn** (RespMech: `.csv` er komma-separeret, semikolon-separeret under
  decimalkomma). Før blev komma brugt begge steder, så ingen kunne læse filen. Kommentarer og titler med skilletegn,
  tab eller linjeskift renses til mellemrum (et komma i en CSV-kommentar bliver stadig et semikolon, som før); et
  linjeskift i en kommentar brød før en række.
- **Det LabChart-stilede `txt` forbliver, som LabChart skriver det, og er IKKE en tabel RespMech læser** (RespMech tager
  første linje som kolonnenavne). I stedet nyt format `tsv`: tabulator-separeret, én headerlinje, samme `block`-kolonne
  som CSV ved flere blokke, filendelse `.txt`. Fravalgt: at ændre `txt`s header (ville bryde LabChart-kompatibiliteten
  og `verify`/`read_labchart_text`), og at lade RespMech lære LabChart-headeren (RespMech-repoets sag).
- **Excel-arket er en ren tabel**: første række er kolonnetitlerne. Blok, start, markeringens start og interval står i
  celler til højre for tabellen (header-rækken og første datarække), ikke i en række over titlerne, som gjorde første
  datarække til en tekstrække for pandas og RespMech.
- **MATLAB: level 5 (`save -v6/-v7`, ukomprimeret)**, det RespMech (`scipy.io.loadmat`), MATLAB og Octave alle læser;
  v7.3 (HDF5) læser RespMech ikke. Skrevet med en lille egen skriver (`matfile.py`, kun numpy, streamet i bidder), så
  biblioteket ikke får scipy som afhængighed; testet ved at læse filerne tilbage med scipy og RespMechs loader.
  Layoutet er LabChart for Windows' blokeksport, dvs. RespMechs `windows`-variant: `data_block<N>` (kanaler x samples,
  doubles, i enheder, eller lagrede tællinger med `units=False`), `titles_block<N>`, `units_block<N>`,
  `samplerate_block<N>`, `record_block<N>`. RespMech læser kun `data_block1`: eksportér én blok ad gangen til det.
  Tegn skrives som miUTF8 (scipy dekoder miUINT16 som UTF-8 og ødelagde æøå; fundet af review). Fravalgt: Mac-varianten (RespMech indekserer dér gennem scipys variabelliste inkl. `__header__`, så kolonnenumre
  bliver uigennemskuelige).
- **Kendt rest, ikke ændret:** tidskolonnen er `%.7g` som LabChart (ved en optagelse over ca. 10.000 s ved 1 kHz mister
  den sin millisekund-opløsning); RespMech bruger ikke kolonnen.

## 2026-10-05 (2) — Den afkodede kurve bliver stående under scroll og zoom

Emil (skærmoptagelse på Mac'en efter P1 til P9): selv ved et langsomt scroll viste plottene de grove blokindeks-kurver
(ét min/max pr. lagerblok, 4 s ved 4 kHz), og det forstyrrede. Ingen afkodede værdier, ingen eksportbytes og intet i
det, API'et returnerede i forvejen, er ændret (`Record.quick_overview` og `curve_for_range(..., decode=False)` er nye).

- **To årsager, begge målt.** (1) `_coarse_pass` (P4) erstattede HELE den afkodede kurve med blokindekset, så snart
  visningen gik en pixel ud over den afkodede margen (25 % af visningen). (2) Detaljepasset var debounced 60 ms og
  startede forfra ved hvert træk, så under et uafbrudt scroll kom det aldrig. På en rigtig optagelse (9 viste kanaler,
  rigtigt vindue) viste 225 af 250 scroll-trin a 1 % udelukkende blokindeks-kurver.
- **Den afkodede kurve bliver stående** (`ChannelPlot.detail_usable`, `ChannelStack._draw_quick`): rækker den ind i
  visningen, tegnes kun striben uden for den hurtigt, på plottets anden kurve (`ChannelPlot.edge`); selve kurven røres
  ikke (ingen `setData`, samme `QPainterPath`). Det gælder også zoom: ved zoom ind beholdes kurven, til den er under
  1/8 af pixelopløsningen (`DETAIL_KEEP_DENSITY`; et større spring, fx zoom til et interval, får det hurtige billede af
  hele visningen som før), ved zoom ud står den i midten med en stribe på hver side. Fravalgt: at sætte kurve og stribe
  sammen i én kurve (ville bygge hele stien om ved hvert træk).
- **Striben afkoder aldrig** (`curve_for_range(coarse=True, decode=False)`), undtagen når der er zoomet ind til
  enkelte samples (da læses de, typisk fra cachen, som det hurtige pas altid har gjort for en visning under én blok).
- **Det hurtige billede bruger blok-resuméerne, hvor de findes** (`Record.quick_overview`, `lod._from_index`): 32
  min/max pr. blok fra P2/P9 i stedet for ét, blok for blok blandet med indekset for de blokke, der ikke er afkodet.
  Kun når en blok er mindst `COARSE_SUMMARY_PX` = 4 pixels bred, og højst for `COARSE_SUMMARY_RECORDS` = 12 optagelser
  pr. kurve; ellers den vektoriserede tabel fra P3. Målt på én optagelse med 2000 blokke: 0,09 ms pr. kurve fra
  tabellen, 0,15 til 0,22 ms med resuméer. Uden resuméer er resultatet bit for bit det gamle første billede.
- **Detaljepas også mens visningen bevæger sig** (`_schedule_render`, `RENDER_MAX_WAIT_MS` = 150): debouncen får
  et loft, så en hånd, der bliver ved, får et pas mindst så ofte. Et pas under bevægelse (`_render_now(settled=False)`)
  (a) beder under panorering om næste kurve, FØR visningen når enden af den, der står (`RENDER_AHEAD` = 15 % af
  visningen), og afkoder længere frem i bevægelsens retning (`RENDER_LEAD` = 50 % mod 25 % bagud), (b) lader et
  kørende job, der stadig dækker visningen, blive færdigt i stedet for at erstatte det, og (c) rører ikke y-akserne:
  autozoom tilpasser, når bevægelsen er slut, som før.
- **"Slut" følger trækkenes takt** (`_move_gap`, `SETTLE_GAPS` = 1,5, højst `SETTLE_MAX_MS` = 200): når et billede
  tager længere end debouncen (9 plots i et stort vindue: ca. 50 ms pr. træk på Emils Mac), fyrer timeren mellem to
  træk af et jævnt scroll. Før blev hvert træk så taget for et stop (autozoom og et nyt afkodningsjob pr. træk).
- **Kurver, der ankommer midt i en bevægelse, venter på næste træk** (`_held`, `_show_held`): de sættes i samme
  tur som trækket, så plottet stadig tegnes én gang pr. træk (P4's regel). Uden det gav hvert leveret job 9 ekstra
  gentegninger (p95 pr. trin 98 mod 60 ms i målingen).
- **Et forsinket resultat, der kun dækker en del af visningen, vises, hvis det viser mere, end det der står**
  (`_show_result`); resten tegnes som stribe. Før blev det kasseret.
- **Værn mod forgæves afkodning** (`_too_fast`, `_pan_speed`, `_job_s`): panoreres der hurtigere, end et pas som det
  seneste kan nå at blive færdigt (visningen ville have forladt det afkodede), springes passet over under bevægelsen,
  og passet efter sidste træk afkoder. Uden værnet kostede et hurtigt flick over kolde blokke i en bred visning
  GUI-tråden tid (arbejdstråden og tegningen deler GIL'en).
- **Målt på Emils Mac, rigtigt vindue, rigtig optagelse (9 viste kanaler), gammel mod ny kode, GUI-tid pr. trin:**

  | Scenarie | Trin uden afkodet kurve | GUI-tid pr. trin |
  |---|---|---|
  | 26 s visning, 1 % pr. trin, indekseret | 225/250 -> 0/250 | 58,9 -> 52,9 ms |
  | 370 s visning, 1 % pr. trin, indekseret | 226/250 -> 0/250 | 55,6 -> 51,6 ms |
  | 26 s visning, 1 % pr. trin, kold fil | 179/250 -> 0/250 | 49,7 -> 47,3 ms |
  | 26 s, 15 % pr. trin (flick), kold | 59/60 -> 0/60 helt grove (22 med en stribe) | 48,9 til 50,3 -> 47,8 til 48,3 ms |
  | 26 s, 40 % pr. trin, kold | 39/40 -> 0/40 helt grove (32 med en stribe) | 51,2 til 51,9 -> 52,4 til 52,6 ms |
  | 370 s, 15 % pr. trin, kold | 6 til 9 af 30 helt grove -> 19 af 30 | 82 til 84 -> 47,4 til 47,7 ms |

  `adichtion bench --pan` (standardscenariet): pan 57,3 til 57,6 -> 49,4 ms pr. trin, zoom 45,7 til 46,1 -> 43,3;
  `paint.plot` 708 til 712 -> 684. Tallene svinger et par ms fra kørsel til kørsel; konklusionen er "ikke dyrere", ikke
  et præcist tal for gevinsten. Den sidste række er værnet: kan afkodningen ikke følge med, vises det hurtige billede
  (på en indekseret fil er det resuméerne: 2 af 30 trin med en stribe), og afkodningen venter til bevægelsen er slut.
- **Ikke verificeret her:** følelsen med rigtig trackpad og mus (målingen kalder `pan_fraction` i takt, ikke ægte
  hjulevents, som kommer tættere end billederne) og Windows/Linux. Emil prøver.
- **Ikke gjort:** at lade striben afkode fra cachen, når blokkene ligger der (resuméerne dækker det samme uden kopi);
  færre gentegninger pr. træk (P4's post); at tegne det hurtige billede finere end resuméerne.

## 2026-10-05 (1) — Forhåndsafkodning og baggrundsopvarmning (P9)

Efter P2 (blokresuméer og hukommelsesstyret cache) bruger viseren ledig tid til at blive hurtigere, mens brugeren kigger:
dels afkodes blokkene lige uden for det afkodede område, dels gennemløbes hele filen i lav prioritet, så resuméerne findes.
Ingen afkodede værdier, ingen eksportbytes og intet i API'ets returværdier er ændret (`decode_block` har fået den valgfri
parameter `cache=True`).

- **Valgt: ét `Warmer`-objekt pr. åben fil (Qt-frit, `ui/warmup.py`) på en EGEN `JobRunner` (`ChannelStack.warm_runner`).**
  `JobRunner` er én tråd med en FIFO; et langt opvarmningsjob på `runner` ville have stillet hvert render-job bag sig.
  Forhåndsafkodning og opvarmning deler jobbet og en aktivitetsvagt, så de aldrig kører samtidig med hinanden eller med brugeren.
  Fravalgt: to separate jobs (ville skulle koordinere om CPU og tråd) og en `QTimer` på GUI-tråden (ville selv skabe hakkene).
- **Opvarmningen afkoder med `decode_block(cache=False)`:** kun resuméet bliver tilbage. En fil større end blokcachen
  (`CACHE_MAX_BYTES`) ville ellers have skubbet de blokke ud, brugeren kigger på. Forhåndsafkodningen bruger cachen (det er
  meningen, at den skal være varm).
- **Hvornår:** efter at `Activity` (berøres af hvert træk, klik, markørflyt, render og tegnet kurve) har været stille
  `IDLE_S` = 0,4 s (forhåndsafkodning: 0,12 s). Efter hver blok en pause, så højst `DUTY` = 0,3 af én kerne bruges, og aldrig
  mindre end 2 ms, så GIL'en altid afleveres (GUI-tegningen og arbejdstrådens Python deler den; reviewets afsnit 3.4).
  Målt i sandkassen på fil C (4 kanaler, 2 kHz, 100 min, 600 optagelser, 76 MB): opvarmningen tog 15,6 s i vægtid og ca. 5 s
  CPU for 4800 blokke. Længste hul i en 5 ms-`QTimer` på GUI-tråden var 6,6 til 7,7 ms under opvarmning mod 6,5 til 6,9 ms uden
  (jf. `tests/ui/test_warmup_ui.py`, hvor grænsen er løs, fordi sandkassens tid er støjfyldt).
- **Forhåndsafkodning udløses kun, når detaljepasset faktisk brugte afkodede samples** (`_render_job` sender nu et sidste led i
  nyttelasten: cache-hits+misses under passet var over nul). Niveauet (`samples`/`envelope`) duer ikke som kriterium: et
  `envelope` kan være afkodet og reduceret, og et blok-indeks-svar kan hedde `envelope` uden at have afkodet noget. Rækkevidden er
  `PREFETCH_SPAN` = en halv skærmbredde til hver side (ud over `RENDER_MARGIN`), højst `PREFETCH_MAX_BLOCKS` = 32 blokke pr. side
  og kanal, de nærmeste først, siderne vekslende; et nyt krav for en kanal erstatter resten af det gamle.
- **Opvarmningens rækkefølge** er synlige kanaler først (i visningens rækkefølge), derefter de øvrige; inden for en kanal de blokke,
  der ligger nærmest midten af den seneste visning først (`set_view`, kaldt fra hvert detaljepas). Blokke, der allerede har et
  resumé (visningen eller forhåndsafkodningen nåede dem), springes over uden at blive afkodet. Fremdriften er
  `(blokke med resumé, blokke med data)`, aflæst direkte fra resuméerne: den går aldrig baglæns og er rigtig, uanset hvem der
  afkodede.
- **Indstilling:** View, *Index in the background* (`view/warmup` i `QSettings`, standard til) slår kun OPVARMNINGEN fra;
  forhåndsafkodningen ved siden af visningen er begrænset (højst 64 blokke pr. kanal pr. detaljepas) og bliver. Statuslinjen
  viser "Indexing N %" i en permanent etiket, der altid er synlig med fast minimumsbredde (første visning af en ny etiket lagde
  statuslinjen ud igen: 70 til 110 ms i offscreen-kørslen).
- **Lukning:** `Warmer.cancel()` venter på den blok, der afkodes, og kaldes FØR `MainWindow` lukker den gamle fil (`set_file`
  og `close`). En fil, der bliver ved med at fejle ved afkodning (5 fejl), efterlades i fred.
- **Målt effekt (sandkasse, offscreen Qt, syntetisk fil C, ikke rigtige filer):** et første blik på en tiendedel af filen og
  tilbagevenden til en tiendedel: ca. 600 ms til ca. 140 til 230 ms, når filen er indekseret. "Tilbage til hele filen" er uændret
  (ca. 100 ms), fordi hele filen allerede besvares af blok-indekset; zoom til 20 s uændret (2 til 3 blokke afkodes, 94 til 177 ms
  i begge tilfælde, bimodal støj). Forventningen i opgavens overslag (hurtigere "tilbage til hele filen") holdt altså ikke for
  fil C: gevinsten ligger i mellemzoom, ikke i fuld-fil-visningen.
- **Videoafspilning holder aktiviteten varm** (`set_cursor(follow=True)` hver 40 ms): hverken opvarmning eller forhåndsafkodning kører under afspilning. Bevidst enkelt.
- **Aktivitetsvagten** røres af træk, klik, markør, render og tegnet kurve, IKKE af y-zoom, vinduesstørrelse eller sweven; pausen efter hver blok begrænser prisen. `progress()` og omrokering af sweepet koster få ms pr. 10.000 blokke på arbejdstråden (målt af review) uden for duty-regnskabet; omrokeringen venter nu på ro. GUI-hul-testen er en røgtest, ikke et bevis.
- **Review-fund, der blev rettet:** (1) `progress()` var en Python-løkke over alle optagelser x kanaler hvert 0,25 s og kostede 276 ms pr. kald ved 80.000 blokke (20.000 optagelser): filen tæller nu selv sine resuméer (`summarised_blocks()`, O(1)). (2) Opvarmningens 0,4 s-ventetid udsultede forhåndsafkodningen under løbende panorering: ventetiden afbrydes nu af et prefetch-krav. (3) Omrokering efter et nyt udsnit genløb alle færdige blokke: kun det, sweepet ikke har passeret, sorteres igen. (4) `used`-flaget brugte filens fælles cache-tællere (andre tråde gav falske forhåndsafkodninger): nu en tæller pr. tråd (`thread_block_requests()`). (5) Rapporter fra forrige fil ignoreres via job-id; et render-resultat fra forrige fil droppes ved filskift; sweepet starter ved visningen også når indekset besvarer passet; `bench --pan` kører uden opvarmning. Målt efter rettelserne på reviewets egen fil med 20.000 optagelser (80.000 blokke): længste hul i GUI-hjerteslaget 84 mod 84 ms uden opvarmning (før rettelserne 166 til 191 mod 75 til 80 ms); `_next_warm` højst 25 ms (før 60).
- **Hukommelse:** hvert resumé koster ca. 1,7 KB (objekt-overhead; selve tallene er 512 B). En fil med titusinder af korte optagelser giver titusinder af resuméer (80.000 blokke: ca. 133 MB ifølge reviewet); opgavens eksempel (2 timer, 8 kanaler, 4 kHz, ca. 14.000 blokke) ca. 25 MB. Slås opvarmningen fra, bliver resuméerne dovne som i P2.
- **Tallene er fra én sandkassekørsel** og varierer med maskinen (reviewet målte 28,5 s vægtid og 9,0 s CPU for samme gennemløb som de 15,6 s og 5 s ovenfor; andelen af en kerne, ca. 32 til 37 %, holdt).
- **Ikke gjort:** at udfylde manglende min/max i blokindekset for LabChart for Mac-dokumenter (`block_minmax(fill=True)`) som en del
  af opvarmningen; en pause under tegning ud over `Activity` (en tegning, der ikke følger af en bruger- eller render-hændelse, ses
  ikke); prioritering mellem flere åbne filer (der er kun én).
- **Ikke verificeret her:** den oplevede glathed, CPU-/blæserstøj og hukommelse på en rigtig maskine med rigtige filer, jf. P1.
  Emil kører en rigtig fil, kigger efter hak under opvarmningen ("Indexing N %" i statuslinjen), prøver menupunktet og gentager
  målingen (`adichtion bench FIL --pan` og scripts i performance-reviewet).

## 2026-10-04 (9) — Hurtigere tekst-/CSV-/Excel-eksport med fremdrift og annullér (P8)

Målt i sandkassen (600.000 rækker, fire kanaler, syntetisk fil, softwarerenderet Qt): CSV 1,76 s, tekst 1,45 s, Excel
omkring 32 s (opgavens tal fra reviewet). Tiden lå i `_fmt` pr. værdi og en Python-løkke pr. række, i Excel i
openpyxl pr. celle. Dialogen havde en ubestemt statuslinje uden annullér.

- **Tekst/CSV:** rækkerne formateres en blok ad gangen (`CHUNK_ROWS` = 50.000). Hver kolonne formateres med `%.7g`
  (`_strings`), og de enkelte rækker samles med ÉT `%` over hele blokken. De samme tegn som før: `tests/test_export_fast.py`
  sammenligner BYTE for BYTE med den gamle værdi-for-værdi-skriver (bevaret i testen som `legacy_write_text`) for
  txt/csv, begge decimaltegn, alle valgmuligheder, flere optagelser, kommentarer ved bloksamlinger, NaN/uendelig og
  float32. En ADC-kanal har langt færre forskellige værdier end rækker, så hver forskellig BITMØNSTER i en blok formateres én gang
  (ikke hver forskellig værdi: `-0.0` skal beholde sit fortegn, så `np.unique` kører på int64-visningen).
  Tidskolonnen gentager sig aldrig og springer det over. Målt: CSV 1,76 s til 0,75 til 0,95 s (ca. 2 gange, ikke de 3 gange
  opgaven satte som mål), tekst 1,45 s til ca. 0,75 s. Resten er afkodning (ca. 0,2 s) og Pythons egen `%.7g`.
  Støjen i sandkassen er stor (gentagne målinger 0,72 til 0,95 s); gentag på Mac'en.
- **Excel: ingen ny afhængighed.** `xlsxwriter` blev målt (200.000 rækker x 5 kolonner: 4,5 s mod openpyxls 8,1 s, kun
  1,8 gange) og fravalgt: for lidt vundet, og det ville have byttet en afhængighed ud i installers og `.deb`. I stedet streames
  arkenes `<sheetData>` som XML (`_xlsx_streamed`): openpyxl skriver selv en TOM skrivebeskyttet projektmappe med arkenes
  navne (alle pakkedele, typer, relationer, typografier uændret), og hvert ark får openpyxls egen kappe om `<sheetData>`
  med vores rækker indeni, i samme celleform som openpyxl (`<c r t="n"><v>%.16g</v></c>`, NaN/uendelig som `<v />`, tekst som
  `inlineStr`). 600.000 x 5 celler: ca. 3,5 s (ca. 9 gange). Er openpyxls kappe ikke den forventede (en anden version),
  falder skriveren tilbage til den gamle celle-for-celle-vej (`fast=False`, også testorakel).
- **Kendt forskel, bevidst:** en kommentar, der begynder med `=`, blev før lavet til en FORMEL af openpyxl; nu er den tekst
  (en kommentar er aldrig en formel). Tegn, XML ikke kan bære, skrives som Excels `_xHHHH_` (openpyxl afviste dem med en fejl). En bogstavelig `_x0041_` i en kommentar skrives som `_x005F_x0041_`: Excel viser den rigtigt, men openpyxl/pandas læser den tilbage med escapen (den gamle vej ville have fået Excel til at vise »A«).
- **Fremdrift og annullér:** `export_selections(..., progress=(done, total), stale=...)`; `ExportCancelled` rejses mellem
  blokke. En eksport skriver til `<mål>.part` og omdøber, når den er færdig: en annulleret eller fejlet eksport efterlader ingen
  halvskrevet fil og rører ikke en eksisterende fil med samme navn (før blev målet åbnet og afkortet med det samme).
  Mål, der ikke er en almindelig fil (enhed, rør), skrives direkte. Eksportdialogen har nu `Cancel` og viser procent.
  Vinduet, der lukkes under en eksport, annullerer den (arbejdstrådens `stale()`), i stedet for at vente på, at den bliver færdig.
- **Ikke gjort:** fremdrift pr. optagelse (kun samlet procent, den samme information); afbrydelse i selve afslutningen af
  Excel-filen (zip-lukningen er kort). Annullering sker ved næste blok, højst 50.000 rækker.
- **Ikke verificeret her:** at Excel selv åbner den streamede projektmappe uden reparationsdialog (LibreOffice kan ikke
  engang indlæse en triviel xlsx i sandkassen), og tidsgevinsten på rigtige filer. Emil kører `scripts/verify_exports.py` og
  `pytest tests/test_integration_samples.py` på Mac'en, åbner en eksporteret `.xlsx` i Excel og gentager målingen
  (`python scripts/bench`-scriptene i performance-reviewet eller `adichtion bench FIL --export`).

## 2026-10-04 (8) — Kommentar- og blokliste som model/view, klippoptælling på tråd (P7)

`InfoPanel.set_file` byggede ét `QTableWidgetItem` pr. celle: 5000 kommentarer 311-324 ms i panelet (fil D fra
performance-reviewet, 20 blokke), og `r.video_file` lavede ét `os.path.exists` pr. optagelse i oversigtslinjen.

- **Valgt:** Comments og Blocks er `QTableView` over en `_RowsModel` (`QAbstractTableModel`, der laver en celles
  tekst først, når viewet beder om den). Fast rækkehøjde og `setResizeContentsPrecision(200)` gør, at hverken række-
  højde eller kolonnebredde spørger alle rækker. `info.set_file` er nu ca. 2 ms (samme måling, offscreen); hele åbningen
  af filen ca. 455 ms til ca. 150 ms. Channels-tabellen er uændret `QTableWidget` (få rækker, `item(r, c)` bruges af tests).
- **Fravalgt: udfyld fanen første gang den vises.** Det flytter kun ventetiden til første klik på fanen og
  kræver, at alt, der læser tabellen, ved at fanen kan være tom; modellen er både enklere og hurtig for alle faner.
- **`_RowsView` beholder `cellClicked`/`cellDoubleClicked`/`rowCount()`** som `QTableWidget` havde dem, så panelets
  signaler og de eksisterende tests står uændret. Kommentarteksten er nu også tooltip (nyt, billigt). Der var ingen
  sortering at bevare (tabellerne har aldrig kunnet sorteres; rækkerne står i filens rækkefølge).
- **Klippoptælling:** `Record.video_candidate` (ren stiberegning, intet filsystem) er nyt; `video_file` bruger den og laver
  stadig ét opslag pr. kald. Panelet tæller de fundne klip på en baggrundstråd og tilføjer "(n found)" til oversigten,
  når nogle mangler (samme tekst og placering som før; vises altså lidt senere). Et sent svar for en tidligere fil
  forkastes med et token. `video_panel` kalder fortsat `video_file` for den viste optagelse alene.
- Ingen afkodede værdier, ingen eksportbytes og intet i API'ets returværdier er ændret. Udseendet af tabellerne
  (kolonnebredder, rækkehøjde i selve tabellerne, valgfarve) er kun set headless: Emil bør kigge på dem på Mac'en.

## 2026-10-04 (7) — Zero-copy datastrøm over en størrelsesgrænse (P6)

`AdichtFile._blocks` var en kopi af hele `Blocks_0` (362 MB: 0,45 s og 726 MB spidshukommelse ved åbning).
Nu er den et `memoryview` over containerens mmap, når strømmen er én sammenhængende klyngekæde
(`AdichtContainer.stream_view`; kæden kontrolleres i ét udsnit af klyngekortet), ellers kopi som før.

- **Mellemvalget, ikke ren zero-copy:** kun filer på mindst 64 MB (`file.ZERO_COPY_MIN_BYTES`) får
  vinduet; `ADICHTION_ZERO_COPY=0`/`1` og `AdichtFile(zero_copy=)` overstyrer (argument, så miljø, så størrelse).
  Mac-dokumenter læses som hidtil ind i hukommelsen (ikke ændret, opgavens punkt 3 valgt fra).
- **Risici, som opgaven bad Emil afveje:** (a) mmap'en holdes åben til `close()` for ALLE filer, også
  før denne ændring, så Windows' lås mod omdøb/slet er ikke nyt og ikke afhængig af grænsen; (b) netværksdrev
  og skyplaceholdere kan give sidefejl i GUI-/arbejdstråden ved afkodning, nu også for store filer; (c) en
  fil, der afkortes efter åbning, ville give SIGBUS/access violation. Delvist afbødet: hver afkodning af
  en ny blok (zero-copy) sammenligner filens størrelse med mappingens (`_check_not_truncated`), så den
  opdagelige afkortning giver `AdichtFormatError`. Racet er ikke lukket, og ændring uden afkortning opdages ikke.
- **Oprydning:** `close()` frigiver containerens views og sluger `BufferError`, hvis en slice stadig lever (en
  arbejdstråd midt i en afkodning eller en traceback); mappingen lukkes da, når sidste slice dør. Brug efter
  `close()` giver `ValueError`, ikke et nedbrud (testet med fire tråde mod close, ingen SIGSEGV).
  `iter_subblocks` og `_subblocks_from_map` frigiver deres views i `finally`.
- Ikke gjort: afvisning af ikke-lokale drev (kræver platformsheuristik); ukendt `ADICHTION_ZERO_COPY`-værdi
  falder lydløst tilbage til størrelsesreglen. Ikke målt på rigtige filer eller på Windows: Emil prøver, at en
  åben fil kan omdøbes/slettes, at et netværksdrev opfører sig, og kører `tests/test_integration_samples.py`.

## 2026-10-04 (6) — Filen åbnes på en baggrundstråd (P5)

`MainWindow.open_file` startede før `AdichtFile(path)` i GUI-tråden (0,45 s for 362 MB, flere sekunder for 2 GB).
Nu åbnes filen på en egen `JobRunner`-tråd og installeres på GUI-tråden, når den er klar.

- **Nyeste åbning vinder** (frem for at afvise): en macOS FileOpen eller et dobbeltklik under en åbning må ikke
  gå tabt. Resultatet af en annulleret, erstattet eller sen åbning (vinduet lukkes) lukkes ubrugt.
- **Dialogen** er en vindues-modal `QProgressDialog` med Annullér, vist efter 300 ms; indtil da er statuslinjen
  eneste tegn. Eksport og indlæsning af Mac-indstillinger venter, mens en åbning kører.
- **`open_file` returnerer True = startet.** `open_file_sync` er den gamle synkrone vej til tests og `bench --pan`.
- Den annullerede åbnings tråd kan ikke afbrydes midt i konstruktøren; den løber færdig og lukkes.
- Træk-og-slip findes ikke i viseren (ingen `dropEvent`), så der var ingen sådan vej at samle.
- Ikke målt på rigtige filer: effekten på en stor fil er Emils at bekræfte på Mac'en.

## 2026-10-04 (5) — Blokindeks som flade tabeller og vektoriseret hurtigpas (P3)

Reviewet målte, at `lod.curve_for_range`, `global_range` og åbningen af `ChannelStack` gennemløb alle
optagelser én ad gangen i GUI-tråden (ca. 0,24 ms pr. optagelse). Filer med tusinder af korte optagelser
fik sekunders frysning ved hver rendering.

- **`AdichtFile.block_table(channel, fill=False)`** bygger én gang pr. kanal et `ChannelBlockTable`: flade
  numpy-arrays af alle lagerblokke i alle optagelser (optagelse, start- og sluttick, min/max i
  `Record.read`s enheder, `first[r]`..`first[r+1]` = optagelsens blokke). Enhedsomregningen sker én gang pr.
  distinkt enhedsobjekt på alle dets blokke, og min/max sættes i orden elementvis (negativ hældning), så
  tallene er identiske med `Record.block_envelope` (undtagen når første blok mangler min/max og hældningen er negativ: den gamle kode bytter kun efter første element, tabellen elementvis). En blok uden gemt min/max er NaN i begge; `fill=True`
  afkoder dem som `block_minmax` (kun det kald, ikke selve tabellen, afkoder). En ufuldstændig tabel bygges
  igen, når nogen beder om `fill`, eller når en anden har udfyldt blokke siden (`_envelope_gen`).
  `clear_cache()` glemmer tabellerne. Tabellen holdes i filen, ikke i Timeline: den afhænger kun af filen.
- **Hurtigpasset og det udfyldende pas deler ét kodevej** (`_index_curves`): for alle optagelser, som
  blokindekset kan besvare, ét sæt `np.fmin/fmax.at` over de berørte blokke (ét udsnit af tabellen) i stedet
  for en Python-løkke pr. optagelse; de få øvrige (enderne af intervallet, eller et interval inde i én
  optagelse) tager den gamle vej `_record_curve`, uændret. Kurvens opbygning er den gamle: samme antal
  buckets pr. optagelse (`max(1, round(...))`), samme NaN-skillelinje mellem optagelser, samme x-værdier.
  Den gamle implementering ligger som reference i `tests/ui/test_lod_table.py`; detaljepasset er lig den
  inden for float-tolerance; hurtigpasset dækker mindst den gamle kurve og er lig den, hvor den gamle brugte indekset.
- **To nye regler for hvad indekset besvarer** (`_from_index`): en HEL optagelse i én bucket er blokindekset
  eksakt (optagelsens egen min/max, hvad afkodning giver), i begge pas; og i hurtigpasset op til
  `COARSE_WHOLE_BUCKETS` = 8 buckets pr. hel optagelse (hver viser da optagelsens min/max, et første billede
  som den afkodede kurve erstatter). Før afkodede hurtigpasset hver kort optagelse i GUI-tråden første gang
  (3000 optagelser: sekunder koldt). Hurtigpasset dækker mindst det gamle (testet som indeslutning), kun bredere.
- **`global_range`** er nu nanmin/nanmax over tabellen.
- **Blok-etiketterne i markørstrimlen** (`MarkerStrip`) oprettes lazy: de var en `pg.TextItem` pr. optagelse
  (3000 stk. = ca. 1,9 s af installationen), og hver flytning gennemløb dem alle. Nu gennemløbes kun de
  synlige blokke, og efter en vist etiket hoppes til første blok, der starter fri af den (`searchsorted`), så
  højst ca. bredde/etiketbredde etiketter findes. Etiketbredden måles én gang pr. antal cifre.
- **Afvigelser fra den gamle kurve (kendte, bevidste):** (a) tabellen bytter min/max elementvis, den gamle kode
  kun efter første blok; en negativ hældning med konstant første blok gav før et for snævert y-område, nu det
  sande (en rettelse); (b) en hel kort Mac-optagelse uden gemt min/max giver NaN i hurtigpasset (før afkodet i
  GUI-tråden), det udfyldes i detaljepasset; (c) detaljepasset udfylder kun de manglende blokke i de optagelser,
  der besvares fra indekset (`_fill_missing`, med `stale()`-tjek), aldrig hele kanalen; (d) optagelser på et par
  ticks beholder deres samples (`covered > 2 * n_part`). Blokresuméerne, en afkodning efterlader, gør at en
  senere kurve kan afvige op til ét resuméebucket ved bucketenderne (P2's dokumenterede tolerance).
- **Målt (sandkasse, syntetiske filer, offscreen Qt):** fil E (2 kanaler, 3000 optagelser): hurtigpas fuld
  visning 511 -> 1,4 ms pr. kanal, y-område alle kanaler 208 -> 17 ms, `_install_file` 4153 -> 327 ms; fil C
  (600 optagelser): 939 -> 133 ms. Målet "under 10 ms" og "under 500 ms" er nået i sandkassen; Mac'en er ikke
  målt.
- **Fravalgt:** at flette optagelser smallere end en pixel ind i fælles buckets (opgavens "højst to gange
  pixelbredden i punkter"): kurven får som før en bucket pr. optagelse, dvs. højst n_buckets plus én pr. sådan
  optagelse (P2's regel); 3000 optagelser giver ca. 9000 punkter (to pr. optagelse plus skillelinjen), som tegner uden problem (ikke målt over nogle titusinder punkter; filer med langt flere optagelser bør have flettede buckets, som en senere opgave), og en sammenflettet
  kurve ville miste skillelinjerne mellem optagelser. Heller ikke vektoriseret: `interval_stats` og de
  optagelser, der kræver afkodning (n buckets pr. optagelse, ikke hele optagelsen); de er arbejdstrådens og
  små i antal. `Record.overview`/`block_envelope` er uændrede (CLI og eksport får de samme tal).
- **Ikke i tabellen:** Mac-dokumenter er med (samme `channel_record`/`block_minmax`); kun en test på syntetiske
  Mac-dokumenter med manglende min/max og en kanal uden data er mulig i sandkassen. Rigtige dokumenter:
  `pytest tests/test_integration_macdocs.py` på Mac'en.

## 2026-10-04 (4) — Ét gentegning pr. plot pr. flytning (P4)

Emils Mac-målinger (P1b): hvert plot tegnedes 3 til 5 gange pr. brugerhandling, og selve tegnepasset (akser,
gitter) kostede kun 3 til 4,5 ms. Aksetegning og gitter er derfor ikke ændret; opgaven blev at samle opdateringerne.

- **Årsag 1, pyqtgraph:** `ViewBox` anvender sin nye transform først i `prepareForPaint`, dvs. inde i det
  første paint-event. Kæden `sigTransformChanged` (kurven, akserne, tekstelementerne) beder da om endnu en
  opdatering, som kommer efter det område, første paint tegnede. Resultat: to paints pr. plot pr. flytning
  (målt med et event-filter på hvert plots viewport og `QGraphicsScene.changed`). `ChannelViewBox.updateViewRange`
  kalder nu `updateMatrix()` med det samme (kun når viewet har en størrelse), så transformen er aktuel, når
  event-løkken tegner.
- **Årsag 2, grov kurve 60 ms efter:** den debouncede `_render` satte den grove kurve som et selvstændigt paint.
  `ChannelStack._coarse_pass` kører nu i samme tur som flytningen (fra `_on_x_range`), og `ChannelPlot.coarse_key`
  (x0, x1, buckets) får den debouncede pass til ikke at tegne den samme kurve igen. Detaljepasset i arbejdstråden
  og dets job-indsendelse er uændret og stadig debounced.
- **Forbehold og værn:** et synkront grovpas koster GUI-tråden tid pr. input. Filer med tusinder af optagelser
  har et langsomt blokindeks (P3). `COARSE_SYNC_BUDGET_MS = 8` med et glidende gennemsnit (`_coarse_ms`) slår
  derfor det synkrone pas fra, så snart et pas koster mere, og den debouncede vej (som før) tager over. Højst ét
  synkront pas pr. billede (`COARSE_SYNC_MIN_GAP_S` 16 ms): reviewet målte 10 gange så mange grovpas i en burst af
  kønlagte input uden den grænse. Det første pas efter åbning er ubeskyttet (accepteret; før kom det 60 ms senere).
- **Forsinket detaljeresultat:** `_on_progress` kasserer et resultat, der ikke dækker det aktuelle view (viewet er
  flyttet siden jobbet startede), så det ikke overskriver det friske grove billede.
- **Målt (sandkasse, offscreen, syntetisk fil: 9 kanaler, 4 kHz, 68 MB, `bench --pan`):** `paint.plot` 1633 -> ca. 705
  på 75 input (2,4 -> 1,04 pr. plot), pan pr. trin 325 -> 163 til 187 ms. Skærmbilleder (lyst og mørkt tema,
  fem visninger) er pixel-identiske før og efter. Mac'en er ikke målt endnu.
- **Ikke gjort (bevidst):** gitter og tickniveauer (opgavens oprindelige punkt 1 og 2), fordi målingerne ikke
  støtter dem. Cursorflyt giver stadig to paints pr. plot (selve cursoren og den lille værdi-etiket øverst i hvert plot,
  som er et børne-widget); det er en anden og billigere post.

## 2026-10-04 (3) — Blok-resuméer, hukommelsesstyret cache og ingen 8-bucket-gulv (P2)

Reviewet (afsnit 3.2) og Emils Mac-målinger viste, at en fuld-fil-visning afkodede hele filen igen
og igen: cachen på 256 blokke kan ikke rumme en fil, og hver optagelse havde et gulv på 8 buckets.

- **Resuméer pr. blok i samplerummet** (`file._ChannelSummaries`, 32 buckets, rå min/max i dekoderens
  dtype, konverteret ved brug med `Record.convert`, så de følger enhedsskift og negative hældninger).
  De lagres ved den første afkodning af en blok, pr. (optagelse, kanal), uden for blokcachen og med
  filens levetid; `clear_cache()` glemmer dem også (kold start til `adichtion bench`). Ca. 256 byte pr.
  blok og kanal.
- **Tolerancen er dokumenteret og testet:** et detaljepas fra resuméer bruges kun, når en pixelbucket er
  mindst lige så bred som den bredeste resuméebucket (ca. 1/32 blok). Et resuméebucket føder alle
  pixelbuckets, det overlapper, så en pixelbucket kan vise et ekstremum højst ét resuméebucket (500 ticks
  ved en fuld blok) uden for sine egne samples og aldrig misse et. Samme regel gælder ved enderne af det
  ønskede interval. Ellers afkodes som før.
- **`Record.overview(..., from_summaries=False)` er opt-in:** eksisterende kaldere (CLI, eksport, bench)
  får uændrede værdier; kun `lod.curve_for_range` slår det til.
- **Cachen er styret af bytes** (25 % af ledig RAM ved åbning, mindst 256 MB, højst 1 GB; Linux
  `MemAvailable`, Windows `GlobalMemoryStatusEx`, ellers halvdelen af den installerede RAM). Blokke af
  16-bit-kanaler gemmes som int16, hvis alle værdier passer, og udleveres som en ny int32-array, så
  `decode_block` returnerer det samme som før. `cache_blocks=` virker stadig (antalsgrænse oveni).
- **Gulvet `max(8, …)` er væk** (nu `max(1, …)`): en optagelse smallere end en pixel får én bucket, så
  kurven har højst `n_buckets` plus én pr. sådan optagelse.
- **Fravalgt:** baggrundsopvarmning af resuméerne (P9), vektoriseret hurtig-pas over alle optagelser (P3),
  og at lade `overview` bruge resuméer som standard (ville ændre CLI/eksport-tal ved en bivirkning).
- Ingen afkodede værdier og ingen eksportbytes ændres. `SubBlockIndex.channel_dtype` huskes pr. kanal
  (den gennemløb før alle sub-blokke ved hvert kald og kostede kvadratisk tid i `Record.convert`).

## 2026-10-04 (2) — Panoreringstrinnet deles op i sine dele (P1b)

Emils Mac-målinger viste ca. 80 ms GUI-blokering pr. panoreringstrin, men kun ca. 40 ms var tegning;
resten var umålt. `ADICHTION_PERF=1` kan nu fordele et trin (liste i `src/adichtion/ui/CLAUDE.md`).

- **Tidtagning pr. Qt-event-type** (`QApplication.notify`, kun med måling slået til) frem for kun
  at gætte på kendte kandidater: den dækker også det, vi ikke har mistænkt (layout, timere, kø-signaler fra
  arbejdstråden). Kun det yderste event tælles (en indlejret `sendEvent` er en del af det), og kun GUI-tråden.
  Navnene er `ev.<type>.<modtagerklasse>` med typen fra en fast liste; begge er kode, ikke data.
  `ADICHTION_PERF_EVENTS=0` slår det fra, hvis den egen overhead mistænkes for at forstyrre.
- **`perf.quiet_span` og `perf.count`:** frekvente trin aggregeres (antal, sum, maks) og udskrives kun fra
  `slow_ms`; tællere (gentegninger, områdesignaler, input) står i opsummeringen. Forhold mellem
  tællerne viser signalkaskaden direkte (fx 4 områdesignaler pr. hjul-trin ved 4 plots).
- **`bench --pan` kører det rigtige vindue** (ikke en model af det), med pauser på hændelsesløkken i stedet
  for en tæt `processEvents`-løkke. Trinnene går gennem samme kode som musen (`pan_fraction`, `scaleBy`),
  ikke syntetiske museevents. Tal fra sandkassens softwarerenderer er kun relative; de afgørende tal er Emils.
- Intet i adfærden ændres: ingen afkodede værdier, ingen eksportbytes, ingen optimering endnu (den afhænger af
  Emils tal, P4).

## 2026-10-04 — Indbygget tidsmåling: kun tal, og intet når den er slået fra

Performance-reviewet kunne kun måle i en sandkasse med softwarerenderet Qt, så forslagene
P2 til P9 kan ikke vurderes uden tal fra Emils Mac med rigtige optagelser. `ADICHTION_PERF=1`
(stderr, valgfrit `ADICHTION_PERF_FILE` som JSON-linjer) og `adichtion bench FIL` giver dem.

- **Kun tal ud af processen.** En hændelse er et navn skrevet i koden plus numeriske felter;
  `perf.event` afviser alt andet (undtagen et af tre faste LOD-niveauer). Filnavne, kanaltitler,
  kommentartekster, datoer og forsøgsperson-id'er kan derfor ikke havne i en log, hvad enten
  det er med vilje eller ved en fejl. `adichtion bench` udskriver heller ikke stien (et
  filnavn kan bære et id). Testene låser det.
- **Slået fra er den ikke bare billig, men fraværende.** `perf.span` giver ét delt tomt
  objekt, `MainWindow` opretter ingen `StallMonitor` (ingen 5 ms-timer), og `paintEvent` på
  kanalplottene går direkte til `super()`. Cache-tællerne (`AdichtFile.cache_stats()`) er to
  heltal under den lås cachen allerede tager.
- **Frame-tid er afstanden mellem to gentegninger inden for samme træk** (gentegninger mere end
  0,5 s fra hinanden er adskilte bursts, ikke langsomme frames); hvert plot måles for sig, så
  med flere kanaler ligger gentegningerne efter hinanden. Kun frames fra 40 ms og GUI-hul fra
  50 ms udskrives enkeltvis, alle indgår i opsummeringen.
- **`bench` måler alle kanaler pr. kurvepas** (som en rendering tegner dem) og rapporterer kold
  (cachen og de udfyldte envelopes ryddet) og varm (andet kald). Vinduer længere end filen
  gentages ikke. Ingen visning i appen endnu (valgfri i opgaven).
- Fravalgt: `cProfile`/sampling-profiler (tal pr. trin er det, P2 til P9 skal bruge, og en
  profiler ændrer tiderne); et separat `bench`-script uden for pakken (kommandoen skal findes i
  den installerede app, hvor Emil kører den).

## 2026-09-29 (2) — Mac-dokumenternes film, genberegning og eksport med opsampling

Emils svar på de tre spørgsmål fra 28-09-2026 (6):

- **Filmene** ligger i en anden kopi af studiemappen (backuppen), i `<dokument> movies/`
  som på Windows. Hver film har et "Synchronisation track" med ét 8-byte-stempel pr.
  billede: optagetidspunktet i µs på Mac'ens `Microseconds()`-ur, samme ur som
  dokumentets `mTim`. Dermed er filmen synkroniseret uden gætteri: filmtid = blok-tid +
  en fast forskydning pr. film (3–5 ms på fire film fra 2016 og 2017, ens for alle
  billeder til 1 µs). `adichtion.qtmovie` læser kun `moov` og stemplerne; appen afspiller
  som for `.adicht` (`offset + t`). Kameraets egen forsinkelse før billedet når Mac'en er
  ikke registreret og korrigeres derfor ikke (Windows-formatet gemmer en målt værdi).
  Filerne var ikke hentet ned (0-byte-pladsholdere); de fire film blev læst
  med range-forespørgsler, og appen melder en pladsholder som ulæselig.
- **OpenCV under 4.13**: filmene er interlaced DV, og OpenCV 4.13 (FFmpeg 8) returnerer
  dem sorte; 4.10–4.12 afkoder dem som FFmpeg selv. Kravet står begge steder i
  `pyproject.toml`, og en test holder dem ens.
- **Genberegning af beregnede kanaler: ikke nu, måske senere.** De vises fortsat som
  "calculated, not stored" med definitionen.
- **Eksporten opsampler og siger det.** Har de valgte kanaler forskellige rater, får
  tabellen en række pr. tick, og de langsomme kanaler opsamples som LabCharts egen
  eksport: lineær interpolation, afrundet til hele counts væk fra nul, sidste værdi holdt
  efter sidste sample (`Record.read_ticks`). Verificeret mod de 10 WinChart-eksporter:
  99,998 % identiske; resten er ét count ved eksakte halve, som LabChart af og til
  runder mod nul (ingen afrundingsmodel genskaber det). Kommandolinjen og
  eksportdialogen skriver, hvilke kanaler der er opsamplet fra hvilken rate; filen selv
  er uændret i formatet (ingen ekstra headerlinjer, så RespMech m.fl. læser den som før).
  Kanaler med samme rate beholder den (ingen opsampling).

## 2026-09-29 — UI-rettelser: tidsrullebjælke, splash, tomrum, én Open-dialog

- **Vandret rullebjælke** under graferne (`ChannelStack.hbar`): håndtaget er det synlige
  tidsspænd, positionen dets start; deaktiveret, mens hele filen er i billedet. Skalaen er
  1 000 000 trin over filens varighed, så timelange filer holder sig inden for QScrollBars
  int32. Bjælken sætter kun x-området (`set_range`), som Alt+træk gør.
- **Splash mindst 3 s** (`MIN_SPLASH_MS` 1200 -> 3000).
- **Tomrum:** markørstrimlen 44 -> 38 px og centralwidgettens topmargin 6 -> 2 px. 32 px
  var for lidt: blokmærkat og kommentarflag overlappede. Målt med skærmbilleder af den
  syntetiske fil, ikke på en rigtig Mac.
- **Menupunktet *Load LabChart for Mac settings…* er fjernet.** *Open…* har tre filtyper
  (`.adicht`, Mac-dokumenter, Mac-indstillingsfiler); den valgte filtype afgør, om filen åbnes
  som optagelse eller læses ind som definitioner i den åbne fil. Fravalgt: at sniffe filen
  automatisk, fordi et Mac-dokument og en indstillingsfil deler magic-bytes og begge kan læses
  som indstillinger; valget ligger hos brugeren, som før. Uden åben optagelse forklarer en
  besked, at man skal åbne optagelsen først.

## 2026-09-28 (6) — LabChart for Mac-dokumenter læses gennem samme API

- **Emils ønske:** understøttelse af LabChart 7 for Mac's egne dokumenter (gemt uden
  filtypenavn), med studiemappen som materiale og fundene løbende i en MD-fil
  (`docs/MAC_FORMAT.md`).
- **Læseren:** `macdoc.py` gør et dokument til samme `ChartData` + et blokindeks med
  `AdichtFile`s grænseflade; API, eksport, CLI og app er uændrede ovenpå. Dokumentet genkendes
  på de første bytes, ikke på navnet. Verificeret mod de 10 WinChart-eksporter i mappen:
  rådata sample-eksakt (1 485 kanal×blok-kombinationer), LSB/enheder, kommentarer og
  starttider (±5 ms; eksporten afrunder til 10 ms).
- **Beregnede kanaler lagres ikke i dokumenterne** (LabChart for Mac regnede dem ved
  tegning). De genberegnes IKKE: det følger reglen om, at læseren aldrig genberegner, og en
  genberegning ville ikke være LabCharts tal. De vises som "calculated, not stored" med den
  lagrede definition og er grå i kanal- og eksportdialogerne. **Åbent for Emil:** skal appen
  kunne genberegne dem (som et bevidst, markeret valg, verificeret mod eksporternes float32-
  kanaler, hvor de findes)? (Besvaret 29-09-2026: ikke nu.)
- **Langsomme kanaler beholder deres egen samplerate** (100 Hz på en 4 kHz-tick): ingen
  opsampling, som WinChart-eksporten laver (dens mellemværdier er LabCharts interpolation,
  ikke lagrede data). Værdien under markøren er den seneste sample. Eksport af kanaler med
  forskellige samplerater i én tabel afvises som før, nu med rategrupperne i beskeden.
  **Åbent for Emil:** skal eksporten kunne opsample eller lave én tabel pr. rate? (Besvaret
  29-09-2026: opsample og sig det.)
- **Blokke uden gemt min/max** (hver blok af EMG-kanalerne i 4 dokumenter, 15 % af de
  langsomme kanalers blokke): GUI-tråden dekoder dem ikke; arbejdstråden udfylder dem.
- **Tider:** blokkenes start er lokal vægurstid uden zone, gemt med UTC-offset 0, som
  eksporten gør.
- **Film:** dokumenterne navngiver LabChartMovieN.mov pr. blok (`Cnt1`/`CntD`), men ingen af
  filerne findes i mappen, så tidskoblingen kan ikke afkodes; kun navnene vises. (Løst
  29-09-2026 med filerne fra backuppen.)
- **Rettet undervejs:** `macsettings` læste egenskab `0x2849` (21 i alle filer) som
  kanalantallet; det er `0x287F` (lig antallet af `Map4`-kanaler i alle 15 dokumenter).
  Og beregningernes indstillingsnøgler er ikke faste: LabChart tildeler hver udvidelse et
  nøgleområde, som filens `McrE` registrerer, og som flytter sig mellem installationer (tre
  dokumenter og to indstillingsfiler har andre områder). `macchart.extension_keys` slår
  nøglerne op i registret; med faste nøgler manglede de flyttede filers udtryk og kilder.

## 2026-09-28 (5) — Dock-ikonet: den pakkede Mac-app sætter intet applikationsikon

- **Symptom** (Emil, på en Retina-Mac med dmg'en fra *Build installers* på `main`):
  Finder viste det rigtige logo, men Dock-flisen og Cmd-Tab viste et sløret, pixeleret
  nøgent "a", så længe appen kørte.
- **Årsag (Qt-kæden verificeret i Qts kilde og i CI-loggen; det sidste Dock-trin udledt af
  symptomet, ikke målt på en Mac):**
  `ui/app.py` kaldte `QApplication.setWindowIcon(app_icon())`. Qt gør det til
  `NSApp.applicationIconImage` og erstatter dermed bundlets ikon i Dock'en, mens appen
  kører. dmg'en indeholder PySide6 **6.9.3**, ikke den nyeste: `min_os_version = "12.0"`
  får briefcase til at installere med `--platform macosx_12_0`, og PySide6 6.10+ findes
  kun som macosx_13_0-hjul. I Qt 6.9.1–6.10.0 kasserer `imageFromQIcon:withSize:` flisens
  størrelse, så NSImage'ets størrelse aldrig sættes; ifølge Apples dokumentation af
  `NSImage.size` tages den så fra den første repræsentation, og `app_icon()` tilføjer
  16 px først, det nøgne "a" (16 pt). At Dock'en derefter viser netop den repræsentation
  forstørret, frem for en af de større logo-repræsentationer i samme NSImage, er udledt:
  det passer med symptomet, men er ikke målt. (Qt 6.10.1 rettede det; 6.10.2+ vælger én
  pixmap i flisens størrelse.)
- **Rettelse:** i den pakkede macOS-app sætter `main()` intet applikationsikon
  (`application_icon_choice`); `adichtion.icns` er så Dock- og app-skifter-ikonet, det
  samme som Finder viser. Bundlet genkendes af `ui/macbundle.py`: stien skal være
  præcis `<X>.app/Contents/MacOS/<fil>`, og Info.plist'ens `CFBundleIdentifier` skal
  være vores (`MACOS_BUNDLE_ID`, som en test holder lig pyprojects `bundle` + appnavn). En
  ren `.app/Contents/MacOS`-delstrengstest er IKKE nok: framework-Python (python.org,
  Homebrew) kører selv inde i `Python.app`. Kørt fra kildekoden på macOS sætter appen
  `logo.dock_icon()`, kun det fulde logo (128–512 px), så ingen Qt-version kan give
  Dock'en det nøgne "a". Windows og Linux er uændrede (`app_icon()`, alle størrelser).
  `MainWindow.setWindowIcon` er urørt. Et vinduesikon når kun Dock'en via
  `QCocoaIntegration::focusWindowChanged`, og kun når appen hverken har et bundle-ikon
  (`CFBundleIconFile`) eller et `QGuiApplication`-ikon (verificeret i Qt 6.9.3's og
  6.11.2's kilde, ikke på en Mac). I den pakkede app forhindrer `adichtion.icns` det, fra
  kildekoden `dock_icon()`; ellers rammer vinduesikonet kun titellinjens dokumentknap, og
  kun med `setWindowFilePath`, som appen ikke bruger. Fjernes ikonet fra kildekode-kørslen,
  kan en ikke-bundlet Python (pyenv, uv, conda) give Dock'en det nøgne "a" igen.
- **Fravalgt:** at løfte `min_os_version` til 13.0 for at få PySide6 ≥ 6.10.2 (ville
  også rette det, men dropper macOS 12); at vende `app_icon()`s rækkefølge (afhænger af
  Qt-versionens rækkefølgeregel og giver stadig "a" i 6.10.2+, når `NSDockTile.size` ×
  pixelforhold ≤ 64 px; om det nogensinde sker, er ikke målt).
- **Ikke ændret:** `.icns`'en og beslutningen "ikon-tegningen op til 64 px" fra (2).
  I `.icns` er 32 og 64 px (16 og 32 pt @2x) stadig det nøgne "a", skarpt og med vilje;
  det ses i Finders listevisning og Aktivitetsovervågning på Retina, og formentlig ved en
  meget lille Dock (udledt af en model af NSImages repræsentationsvalg, ikke observeret:
  32 pt eller mindre på Retina; på en 1×-skærm afhænger det af, om macOS foretrækker
  1×-repræsentationer, og `.icns`'en har ingen 1×-chunk under 128 px). Ændres det, er det
  en ny designbeslutning. En test låser nu hver `.icns`-chunks tegning.
- **Retter (3) og (2):** det blå ikon i (3) var ikke Briefcases build-mappe: Emil havde
  installeret dmg'en fra en *genkørsel* af en kørsel fra aftenen før, og en genkørsel
  bygger sin oprindelige commit (`docs/RELEASING.md` §5). Briefcase-forklaringen gælder
  stadig for lokale builds. (2)s "samme renderer som appens dock-ikon" gælder kun kørsel
  fra kildekoden; den pakkede app viser `.icns`'en.

## 2026-09-28 (4) — UI-rettelser: zoom, sync, interval, ikoner, autozoom

- **Zoom- og scrollgrænser sættes på ALLE plots** (og på markørstrimlen), med `maxXRange`
  = filens længde. Før lå grænserne kun på det første plot; et træk på et andet plot lod
  dets x-område stå ude af trit med resten (målt: (50,65) mod (30,45) efter et træk forbi
  slutningen). Fuldt zoom-ud = hele filen over hele plotbredden.
- **Træk markerer et interval; Alt+træk panorerer** (ændrer "venstre-træk panorerer som i
  RespMech" fra tidligere, efter Emils ønske 28-09-2026, punkt 7). Panorering findes
  fortsat: Alt+træk, midterknap, sidelæns stryg (`ChannelPlotWidget`) og Alt+←/→ (en halv
  skærm). Fordi opgaven både ønsker træk-som-markering (punkt 7) og nævner træk-som-panorering
  (punkt 2), er rollerne et valg: *Vis > Træk markerer et interval* (til/fra, husket) bytter
  dem. Standard = markér. Et træk under 4 px er et klik. Markøren sættes ved trækkets start,
  som ved Shift+klik.
- **Højreklik på en graf**: "Export interval…" med et interval, ellers "Export whole
  recording…" (eksportdialogen får `default_scope`). Toolbarens Export uden interval bruger det
  huskede omfang, ellers blokken under markøren.
- **Eksportdialogen husker** format, omfang, kanalvalg (også en afkrydsning, hvis antallet af
  kanaler passer), decimaltegn, de tre valg og sidste mappe (`QSettings`, gruppe `export`).
  Omfang: eksplicit ønske > interval > husket > blok > hele filen.
- **Space med et interval** spiller fra intervallets start til dets slutning (inden for
  blokkens klip) og lader intervallet stå markeret; uden interval som før.
- **Auto zoom / Zoom to fit**: den gamle "Auto zoom" (engangs-tilpasning af y, Ctrl+A) hedder nu
  *Zoom to fit*; *Auto zoom* er en til/fra-knap (Ctrl+Shift+A, husket) der tilpasser y efter
  hver afsluttet bevægelse (efter renderens debounce, og igen når den dekodede kurve
  ankommer). *Zoom to fit* er deaktiveret, mens Auto zoom er slået til. `ChannelStack.auto_zoom()`
  er blevet til egenskaben `auto_zoom`; engangsmetoden hedder `zoom_to_fit()`.
- **Toolbar med ikoner** (`ui/icons.py`, egne linjeikoner i temaets farver, normal/aktiv/
  deaktiveret/til) og tooltips med navn, virkning og genvej.
- **Startdialogen** viser de senest åbnede filer og "Open a file…"; uden nylige filer går appen
  som før direkte til fildialogen (færre klik for en førstegangsbruger).
- **Liste-valg centrerer markøren**: kommentar (og blokrække) i filpanelet flytter markøren og
  ruller graferne, så den står i midten, zoom uændret (ved filens kanter stopper visningen).
  Opgaven nævner "video i listen"; listen med videoer er blok-fanen (én række pr. blok, med
  klippet i sidste kolonne), så en blokrække behandles på samme måde, og dobbeltklik på en
  blok viser hele blokken som før.
- **Y-aksens bredde er delt og målt**: alle kanaler får samme bredde, den bredeste
  tick-etiket kræver (trin på 4 px, med hysterese), i stedet for fast 90 px. Gevinsten afhænger
  af data (korte etiketter giver mest).
- Ikke afprøvet på en rigtig Mac/Windows-skærm: ikonernes udseende i mørkt tema, trackpadens
  sidelæns stryg og musefølelsen.

## 2026-09-28 (3) — "gammelt blåt ikon på Mac": revideret, ikke en kodefejl

- **Fundet ved en henvendelse** (en helt klassisk "checker det slog
  igennem?"-forespørgsel): appens ikon i repoet er allerede den nye a-trace-tegning, uden
  spor af den tidligere accent-blå ikon (`#2C6E9B`, den blå firkant med hvid kurve `ui/logo.py`
  havde FØR redesignet i "2026-09-28 (2)" nedenfor). `tests/ui/test_logo.py`s
  `test_installer_icons_exist_and_are_the_drawing` sammenligner de indtjekkede
  `installer/adichtion-*.png` pixel for pixel med den nuværende tegning og var grøn hele
  vejen; koden og de bundlede aktiver er indbyrdes konsistente.
- **Konklusion (revideret, ikke observeret på en rigtig Mac):** det blå ikon, Emil så, er
  formentlig et Briefcase-fænomen, ikke en fejl her. Briefcase kopierer kun
  `installer/adichtion.*` ind i app-bundlets ressourcer ved `briefcase create`; et senere
  `build`/`run` på et allerede eksisterende `build/`-træ genbruger det gamle ikon,
  medmindre `--update-resources` bruges (macOS lægger desuden sin egen ikon-cache
  oveni). Se `docs/RELEASING.md` §5 for den konkrete rettelse. Kilde: Briefcases egen
  dokumentation og beeware/briefcase#1766, ikke en test kørt i denne sandkasse (Qt/Briefcase
  bygger ikke installers her).

## 2026-09-28 (2) — logoet i appen, splash

- **Tegningen bor i appen**: geometri og palet ligger i `src/adichtion/ui/logo.py` (ren
  Python, Qt kun ved rendering), fordi appen og installer-ikonerne skal bære den samme kilde
  og to kopier ville drive fra hinanden. `design/logo/adichtion_logo.py` importerer modulet
  og skriver SVG'erne og PNG-renderne; en test fejler, hvis de indtjekkede SVG'er ikke
  længere er modulets output. (Erstatter "kilden er design/logo/adichtion_logo.py" nedenfor.)
- **Installer-ikoner fra hver størrelse**: `scripts/render_icons.py` renderer med Qt (samme
  renderer som appens dock-ikon) hver størrelse for sig, så 16–64 px er ikon-tegningen
  (a'et alene) og 128 px og op logoet; `.ico`/`.icns` samles af de størrelser, ikke ved at
  skalere 1024-renderen ned. Pillow skriver ikke 16- og 32-px 1×-slots i `.icns`; macOS
  skalerer dem fra 2×-slottene.
- **Splash på kurveskriverpapir** (`ui/splash.py`, efter RespMechs mønster: vises som det
  første, vinduet bygges bagved, afsløres efter mindst 1,2 s): samme papir og net som logoet,
  flisen til venstre, ordmærket i blæk med ravfarvet streg, tagline "Read and export .adicht
  files without LabChart" (Emil: nævn .adicht, så ordspillet i navnet ses, og fremhæv
  eksport, som LabCharts gratis Reader ikke kan), og langs bunden én blæk-kurve med rolig vejrtrækning og ét sniff
  markeret som udsnit. Klik lukker den ikke (der er intet bagved endnu). About-dialogen
  viser logoet.

## 2026-09-28 — app-ikon og logo: "a-trace"

- **Valgt koncept** (Emil, efter to runder med i alt tolv forslag): kurveskriverpapir
  (creme med grønt millimeternet), hvorpå én blæk-kurve skriver et lille a og fortsætter i
  et sniff-lignende udslag; udslaget er markeret som udsnit med et ravfarvet bånd, app'ens
  kernehandling. Papiret peger tilbage på kurveskriveren, som LabChart er opkaldt efter.
- **To tegninger på samme flise**: logoet (net, bånd, kurve med a og udslag) fra 128 px og
  op; ikonet (a'et alene med blæk på papiret) fra 64 px og ned. Samme fliseproportioner som
  RespMech (87,5 % af lærredet, 25 % hjørneradius), så de to apps står ens i docken.
- **Bevidst ulig naboerne**: ADInstruments' mærke er et mørkeblåt (#005581) ordmærke med en
  håndtegnet zigzag-spids; LabChart-ikonet er en blå gradient-cirkel med hvid ring, én hvid
  krusedulle og en stjerne. Derfor ingen cirkel, ingen blå flise, ingen hvid krusedulle,
  ingen stjerne. Fravalgt undervejs: dekodede kanaler ud af en lukket fil, regnbue-kanaler
  med kommentar-nål (så generisk ud og nålen lignede et flag i lille størrelse), rent
  monogram på lilla, dokument med kurve, åbnet klamme, stablede records.
- **Kilden er `design/logo/adichtion_logo.py`** (ren Python, skriver SVG; ingen filtre,
  masker eller clipPaths, så Qt's SVG-renderer tegner det som en browser). Palet og
  geometri står dér og i `design/logo/README.md`. Implementering i `ui/logo.py`,
  `installer/`-ikonerne og README udestår (tjekliste i samme README).

## 2026-09-27 (nat, 2) — én kommando og installérbare pakker

- **Appen hedder `adichtion`, ikke `adichtion-app`** (Emils krav). Ét entry
  point (`adichtion.__main__:main`): uden argumenter, eller med en
  `.adicht`-sti, starter appen; med en underkommando (`info`, `export`, …)
  eller `--help`/`--version` kører kommandolinjen. `python -m adichtion` og
  den pakkede app kører det samme. En test holder listen af underkommandoer i
  `__main__` lig med argparse'ns, så en ny kommando ikke ender med at starte
  appen.
- **Standalone-installers som RespMech: briefcase.** Windows-MSI (usigneret;
  signeres lokalt bagefter som for RespMech), macOS-dmg (Developer ID +
  notarisering kun når Apple-secrets er sat, ellers ad hoc) og Ubuntu 24.04
  `.deb` (bygget i Docker med `--target ubuntu:noble`, så pakken afhænger af
  distributionens egen Python). AppImage er fravalgt: briefcase-dokumentationen
  siger, at det ikke fungerer med binære wheels (numpy, PySide6, OpenCV).
  Workflowet `Build installers` kan køres manuelt (kun artifacts) eller af et
  `v*`-tag, som også opretter GitHub-releasen; tagget kræver Emils go
  (`docs/RELEASING.md`).
- **Versionen står to steder plus changelog**: `__version__` og
  `[tool.briefcase] version` (briefcase kan ikke læse en dynamisk version)
  samt en `## [X.Y.Z]`-post i `CHANGELOG.md`, som Debian-pakken kræver. En
  test fejler, hvis de tre ikke stemmer.
- **`.adicht` registreres som appens dokumenttype** (dobbeltklik åbner filen;
  macOS' FileOpen-event håndteres i `AdichtionApplication`); rollen er
  "viewer", appen skriver aldrig i en optagelse.
- Ikonet er appens eget tegnede logo (`ui/logo.py`) renderet til
  `installer/` i de størrelser, platformene vil have.

## 2026-09-27 (sen aften) — UI'ets grundform

Afgjort med Emil ved spørgsmål inden byggeriet:

- **Alle blokke vises i forlængelse af hinanden** på én tidsakse (som LabChart),
  med blokgrænser og bloklabels i en stribe over kanalerne; ikke én blok ad
  gangen. Filtid = sekunder fra første bloks start med blokkene stødende op
  til hinanden; datapanelet nævner blok, tid i blokken og klokkeslæt.
- **Ordet i UI'et er "block"** (LabCharts eget), `Record` i koden.
- **Video: OpenCV (opencv-python-headless)**, fast afhængighed i
  `[ui]`-ekstraen. Først stillbillede ved markøren; samme aften udvidet med
  **afspilning**: play/pause fra markøren, til start/slut af blokkens klip,
  hastighed 0,1×–8× (halvér/fordobl). Afspilningen er et ur, ikke en
  medieafspiller: filtiden skrider frem med valgt hastighed, markøren følger
  med på alle kanaler og i panelerne, visningen blader med, og der pauses ved
  blokkens slutning (klippet hører til blokken). Billeder hentes pr. tik med
  "nyeste vinder", så en langsom dekoder springer billeder over frem for at
  sakke bagud.
- **Markering: klik = punkt, Shift+klik = interval** fra markøren til klikket;
  venstre-træk panorerer som i RespMech (afløst 2026-09-28 (4): træk markerer nu).
- Øvrigt fra spec'en: menulinje + toolbar + arbejdsområde, maksimeret start
  med åbn-dialog, x-akser altid låst sammen, individuel y-zoom, kanalhøjder
  der kan trækkes og udlignes ved kanalvalg, beregnede kanaler tonet med
  definitionen som overlay, tre paneler under kanalerne (fil, data ved
  markøren, video).
- **Tegning**: blokindeksets min/max tegnes straks, dekodede samples følger
  fra en arbejdstråd; brede visninger bruger indekset direkte (ingen
  dekodning, når en pixel dækker en kvart blok eller mere). Viseren
  genberegner aldrig en beregnet kanal.
- **Udtryk**: RespMechs tema (palet, QSS, pyqtgraph-farver) er portet til
  `ui/theme.py`; panelerne, splitterne og kanalstakken følger RespMechs
  opbygning.

## 2026-09-27 (nat) — beregnede kanalers definitioner og videoens offset

- **Definitionerne på beregnede kanaler hentes ad to veje, og filens data er
  dommeren.** `adichtion.macchart` læser dem fra LabChart 7 for Macs dokumenter
  og indstillingsfiler ("ADInst Data Res File": Mcro-chunks 30001/30002 som
  property-records), og `adichtion.infer` genfinder dem numerisk ved at teste
  LabCharts standardberegninger mod dataene. Mac-filens *aktuelle*
  indstillinger kan være yngre end `.adicht`-eksporten (et dokument havde to
  kanaler mere og et ændret udtryk), så den numeriske vej afgør, hvad der
  faktisk ligger i filen. Dokumentation: `docs/CALCULATED_CHANNELS.md`.
- **Beregningernes sample-adfærd er fastlagt på dataene** (verificeret på alle
  elleve 2016-filer): Arithmetic sample for sample; RMS som centreret vindue
  (w/2 før, w/2−1 efter; 200 samples = 50 ms i studiet) på kildens counts;
  Integral som rektangulær sum fra sample 0, nulstillet pr. record; Spirometry
  Flow som `cal × (råflow − nul(t))` med nulniveauet interpoleret lineært fra
  recordens første til dens sidste råsample; Spirometry Volume som integral med
  ADI's volumenkorrektion (dødrum 0,4 L, der genfyldes af den ene fase, og
  division med *k* af den anden fases flow ud over dødrummet, hele samples).
  Rå-input i 2016-filerne er afrundet til hele counts, mens beregningerne kørte
  på det uafrundede signal; derfor er "inden for ½ count" den bedste
  nøjagtighed for kanaler med rå-input, og "eksakt" (float32) for kanaler af
  float32-input. Statusordene i dokumentationen følger det.
- **Læseren regner ikke selv beregnede kanaler ud.** Det lagrede er LabCharts
  resultat og forbliver referencen; `infer` viser definitionen og dens
  nøjagtighed, og UI'et skal vise den som oplysning. Genberegning (fx med et
  andet dødrum) er en mulig senere funktion, aldrig en stiltiende erstatning.
- **Videoens `offset` er den kompenserede position**: `offset = start −
  video_start + forsinkelse`, hvor forsinkelsen er den kameraforsinkelse, man
  måler i LabCharts video-opsætning (visuel feedback) før optagelsen; den er
  fast inden for en fil og varierer mellem filer (0,17 s i begge sete filer).
  Afspilning: billedet til record-tid *t* ligger ved `offset + t`;
  `VideoClip.delay_s`/`file_time` eksponerer det. UI-spec'en skal stadig give
  brugeren mulighed for at justere manuelt. Afgjort med Emil.
- **Fortegnet i spirometrikorrektionen er optagelsens sag, ikke læserens.**
  I studiets filer ramte korrektionen det negative flow, som dér er
  inspiration (Arithmetic-kanalerne kalder det "In", og en 5 L negativ
  udsving efter 0,1 L positiv kan kun være en inspiration). Læseren rapporterer
  fortegnet; fortolkningen ligger hos brugeren.
- **Ikke afkodet i Mac-indstillingerne**: RMS-vinduet (nøglerne 0x2DC5..0x2DC8
  er konstante `(340, 2, 1.0, 84)` og ikke vinduet), Integral-kildens nøgle,
  dødrummet (0,4 L er default og står ikke i filen) og valget bag Spirometry
  Flows nulkorrektion. Dataene giver dem i stedet; punktet genåbnes kun med
  nye filer, hvor de afviger.

## 2026-09-27 (aften) — Map-grammatikken, float32 og video

- **Map-streamen parses efter sin grammatik, ikke ved scanning.** `chartdata.py`
  læser record → bloklist → kanalindgange (enhedsobjekt, v29-kanalopsætning,
  blokindeks med offset og min/max) sekventielt og opløser objektreferencer.
  Den gamle scanning er bevaret som fallback (`ChartData.parse_mode == "scan"`),
  så en fil med en ukendt variant stadig kan læses; UI'et skal vise det som en
  advarsel, for i scan-tilstand kendes hverken LSB eller blokindeks.
- **Enheder er pr. record.** Hver record bærer (eller refererer) et
  enhedsobjekt pr. kanal; `Record.read` bruger sin egen records objekt. Der
  gættes ikke længere på en dokumentbred kobling, og `AdichtFile.units_for`
  tager et record-argument (default 0). Konverteringen er slået til, når bit
  16 i objektets flag er sat; kalibreringsstrenge uden flag er gamle rester og
  ignoreres.
- **Alle kanaler skaleres med filens LSB**, også beregnede (float32) kanaler:
  `værdi = slope × (LSB × lagret) + offset` (til) eller `LSB × lagret` (fra).
  Det gør `set_range_volts`/`--range-volts` til en nødløsning for
  scan-tilstand, ikke en normal vej. Verificeret sample-eksakt mod LabCharts
  MATLAB-eksport (rå EMG, Pdi, RMS).
- **float32-dekoderen er rettet og verificeret**: samplerne ligger i omvendt
  rækkefølge inden for hvert 32-bit-ord, første sample gemmes absolut, og
  summen skal køres i float32 (`numpy.cumsum(dtype=float32)`). Den tidligere
  "re-base ved sample 31" var et artefakt af den forkerte rækkefølge og er
  fjernet. Verifikationsstatus for float32 er nu **sample-eksakt** (to
  MATLAB-eksporter) og ikke længere "kun intern konsistens".
- **PackBits-kode 128 er en kørsel på 129**, ikke en no-op (Apples TN1023).
  Fejlen ramte 10 af ca. 4000 int16-blokke i én fil; testen mod filens egne
  min/max pr. blok fanger den slags fremover (`adichtion check`).
- **Upakkede sub-blokke bærer ikke 32-bit-flaget**; datatypen tages fra
  kanalindgangen. Uden rettelsen blev upakkede float32-blokke læst som int16.
- **Blokindekset fra Map-streamen er den primære vej til sub-blokkene**
  (`_subblocks_from_map`); gennemløbet af `Blocks_0` bruges kun som fallback og
  til kontrol (`walk_subblocks`, integrationstest). Min/max pr. blok
  eksponeres som `Record.block_envelope`, og `Record.overview` bruger dem, når
  opløsningen tillader det, så et helt records oversigtsplot koster ingen
  dekodning.
- **Video**: LabCharts videomodul gemmer én fil pr. record i
  `<dokumentnavn> movies/Record<N>.wmv` og et lille stream i dokumentet
  (genkendt på sin GUID) med start/stop/offset pr. record. `AdichtFile.videos`,
  `Record.video` og `Record.video_file` eksponerer det; `offset_s` er LabCharts
  eget tal for records starttid i videofilen. Om 0,17 s-konstanten i offsettet
  er en kameraforsinkelse, afgøres først, når en video afspilles synkront i
  UI'et; UI-spec'en skal give brugeren mulighed for at justere offsettet.
  *(Afgjort samme nat, se ovenfor: konstanten er den målte kameraforsinkelse.)*
- **Beregnede kanalers definitioner findes ikke i v26-filerne** (hele
  Map-streamen er nu forklaret, og der er ingen andre streams). v26-filerne
  bærer kun resultatet (float32-data) plus enhedsobjekt og titel; det er
  formentlig sådan LabChart for Mac skriver "Windows-format". Punktet er
  lukket for v26; for nyere filer med beregnede kanaler (v29+) skal det
  undersøges, om `Settings/ChannelSettings` bærer definitionerne, når Emil har
  en sådan fil. *(Definitionerne hentes nu fra Mac-filerne og fra dataene, se
  ovenfor.)*
- **Terminologi i UI'et**: filens "Record<N>.wmv" viser, at ADI selv kalder
  LabCharts blokke *records* i filsystemet; det taler for at bruge "record" i
  UI'et og nævne "block" som LabCharts ord. *(Omgjort senere samme dag: UI'et
  siger "block", se ovenfor.)*

## 2026-09-27 — grundlaget

- **Projektet er et bibliotek først, en app bagefter.** `src/adichtion/` er
  læselaget (container → Map-stream → blokke → `AdichtFile`), og UI-laget
  kommer oven på `AdichtFile`/`Record` uden at røre lagene under. Emil har
  yderligere specifikationer til UI'et; det er bevidst ikke påbegyndt.
- **Model: RespMech.** Samme opbygning (src-layout, hatchling, GPL-3.0-or-later,
  CLI + senere PySide6/pyqtgraph-GUI, briefcase til installers). Licensen er
  valgt som RespMechs; ændres den, skal `pyproject.toml`, `LICENSE` og README
  følges ad.
- **Sandheden er filerne, ikke SDK'et.** Formatet er reverse engineered fra
  optagelserne og verificeret mod LabCharts egne eksporter; ADI's
  Windows-DLL bruges ikke og skal ikke bruges (det er hele pointen med
  projektet: alle platforme).
- **Verifikationsstatus skelnes eksplicit** i `docs/FORMAT.md` (verified /
  consistent / inferred) og må først ændres, når der er data for det.
- **Blok-terminologi**: LabCharts "block" hedder `Record` i koden (som i ADI's
  SDK); "block" i koden er 16000-tick-lagerenheden.
- **Ingen persondata i repoet.** Rigtige optagelser og eksporter ligger uden
  for git; tests bruger syntetiske filer fra `adichtion.synth`. Integrations-
  tests kører kun med `ADICHTION_SAMPLES` sat.
- **Åbne formatspørgsmål** (se `docs/FORMAT.md` §7) løses med data, ikke
  gætteri.
