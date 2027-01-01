"""Command line interface: ``adichtion <command> ...`` (``adichtion`` alone starts the app).

Commands
--------
info      records, channels, comments of a file
tree      the container's storages and streams
comments  comment list (all records or one)
export    write a selection of a record as LabChart-style text, CSV, a tab table, Excel or MATLAB
verify    compare decoded samples with a LabChart text export (the oracle)
check     decode every block and compare with the min/max LabChart stored
videos    the video clips recorded with the records
infer     recover the definitions of calculated channels from the data
bench     time the viewer's operations on a file, without the GUI (only numbers are reported)
macsettings  channel settings (calculated-channel definitions) of a LabChart 7 for Mac document or settings file
strings   dump the tagged UTF-16 strings of the Map stream (debugging)
"""
from __future__ import annotations

import argparse
import bisect
import itertools
import os
import sys
from typing import Callable, Optional

import numpy as np

from . import __version__
from .chartdata import tagged_strings
from .container import AdichtContainer
from .errors import AdichtionError
from .export import (FORMATS, can_upsample, export_selections, not_stored_message, read_labchart_text, table_plan,
                     upsampling_notice, whole_file)
from .file import AdichtFile, Selection
from . import videoclip


def _open(path: str) -> AdichtFile:
    try:
        return AdichtFile(path)
    except AdichtionError as exc:
        # a file adichtion cannot read: still show what its header says (format version, ...)
        from .container import header_summary
        from .macdoc import is_mac_document
        if not is_mac_document(path):
            print(f"{path}: cannot be read; what its header says:", file=sys.stderr)
            for line in header_summary(path):
                print(f"  {line}", file=sys.stderr)
        sys.exit(f"error: {exc}")
    except Exception as exc:  # noqa: BLE001 - report and exit
        sys.exit(f"error: {exc}")


def cmd_info(a: argparse.Namespace) -> None:
    with _open(a.file) as f:
        if f.kind == "mac":
            n_missing = sum(1 for c in range(f.n_channels) if not f.has_data(c))
            print(f"{a.file}: {f.format_label}, {len(f.records)} records, {f.n_channels} channels"
                  + (f" ({n_missing} calculated channels not stored: LabChart for Mac computed them when drawing)" if n_missing else "")
                  + (f", {len(f.movie_files)} movies ({sum(1 for v in f.videos if v.stamped)} found and timed; "
                     f"see `adichtion videos`)" if f.movie_files else ""))
        else:
            print(f"{a.file}: format v{f.format_version}, {len(f.records)} records, {f.n_channels} channels, "
                  f"Chart Data {'.'.join(map(str, f.chart.format_version))}, Map parsed by {f.parse_mode}"
                  + (f", {sum(1 for v in f.videos if v.has_video)} videos in '{os.path.basename(f.movies_folder)}'" if f.videos else ""))
        print("channels (units of record 1):")
        for ci in f.channels:
            if not f.has_data(ci.index):
                d = f.channel_definition(ci.index)
                print(f"  {ci.index + 1:3d} {ci.title:20} not stored" + (f"  (calculated: {d})" if d else "  (no data)"))
                continue
            rec = f.records[f.first_record(ci.index)] if f.records else None
            rate = rec.sample_rate_hz(ci.index) if rec else float("nan")
            u = ci.units
            conv = ""
            if u is not None:
                conv = (f"{u.slope:.6g} * V + {u.offset:.6g} -> {u.units or '?'}" if u.enabled else "off")
                if u.calibration[0]:
                    conv += f"  [{u.calibration[0]} -> {u.calibration[2]}, {u.calibration[1]} -> {u.calibration[3]}]"
            rng = f"{ci.range_volts:g} V" if ci.range_volts is not None else ("-" if ci.dtype == "float32" else "?")
            lsb = f"{u.lsb:.4g}" if u is not None and u.has_lsb else "?"
            label = rec.value_label(ci.index) if rec else ""
            print(f"  {ci.index + 1:3d} {ci.title:20} {ci.dtype:8} {rate:8g} Hz  range {rng:>7}  lsb {lsb:>9}  values in {label or '(stored units)':10}  conversion {conv}"
                  + (f"  (not in record 1: as in record {rec.index + 1})" if rec and rec.index else ""))
        print("records:")
        for r in f.records:
            vid = ""
            if r.video is not None:
                vid = f"  video {r.video.file_name or '-'}" + (f" (offset {r.video.offset_s:.3f} s)" if r.video.has_video else "")
            print(f"  {r.index + 1:3d} {r.start_local:%Y-%m-%d %H:%M:%S}  {r.duration_s:9.2f} s  {r.ticks:>9} ticks @ {r.tick_rate_hz:g} Hz  "
                  f"{len(r.block_ticks)} blocks  {len(r.comments)} comments{vid}")


def cmd_videos(a: argparse.Namespace) -> None:
    with _open(a.file) as f:
        if f.kind == "mac":
            if not f.movie_files:
                print("this document names no movie files")
                return
            print(f"movies folder: {f.movies_folder}" + ("" if os.path.isdir(f.movies_folder) else "  (not found)"))
            for v in f.videos:
                path = os.path.join(f.movies_folder, v.file_name)
                if v.stamped:
                    state = f"record start at movie time {v.offset_s:.3f} s (from the frame stamps)"
                elif os.path.exists(path):
                    state = "cannot be read (not downloaded, or not a LabChart movie)"
                else:
                    state = "not found"
                print(f"  record {v.record_index + 1:3d}  {v.file_name}  {state}")
            return
        if not f.videos:
            print("no video stream in this document")
            return
        print(f"movies folder: {f.movies_folder}" + ("" if os.path.isdir(f.movies_folder) else "  (not found)"))
        for v in f.videos:
            rec = f.records[v.record_index] if v.record_index < len(f.records) else None
            path = f.records[v.record_index].video_file if rec else None
            print(f"  record {v.record_index + 1:3d}  {v.file_name or '-':16}  record start at video time {v.offset_s:8.3f} s  "
                  f"video clock {v.start_s:10.3f} .. {v.stop_s:10.3f} s  file {'present' if path else ('missing' if v.has_video else '-')}")


def _damage_site(exc: Exception) -> str:
    """Which part of the file an :class:`AdichtionError` comes from, in the user's terms."""
    from .blocks import BlocksFormatError
    from .chartdata import ChartDataError
    from .macchart import MacChartError
    if isinstance(exc, MacChartError):
        return "the structure of the LabChart for Mac document"
    if isinstance(exc, ChartDataError):
        return "the Map stream (records, channels, comments and the block index)"
    if isinstance(exc, BlocksFormatError):
        return "the sample data (the Blocks_0 stream)"
    return "the container (header, cluster map or directory of streams)"


def _salvage_report(path: str) -> None:
    """For a file that cannot be opened: say how much of it could still be read, record by record.
    Reads only what is there; nothing is repaired and nothing is written."""
    from .blocks import decode_subblock
    from .chartdata import parse_chart_data
    from .file import subblock_at
    from .macdoc import is_mac_document
    if is_mac_document(path):
        print("  readable: nothing (a LabChart for Mac document is read as a whole)")
        return
    try:
        c = AdichtContainer(path)
    except AdichtionError:
        print("  readable: nothing: the container header itself is damaged")
        return
    with c:
        size = len(c.data)
        for e in c.walk():
            if not e.is_storage and e.first > 0 and e.size > 0 and c.offset(e.first) + e.size > size:
                print(f"  stream {e.path} is cut short: it needs {c.offset(e.first) + e.size} bytes, the file has {size}")
        mp, bl = c.find_stream("Map"), c.find_stream("Blocks_0")
        if mp is None or bl is None:
            print("  readable: nothing: the Map or Blocks_0 stream is missing from the directory")
            return
        try:
            chart = parse_chart_data(c.read_stream(mp))
        except AdichtionError as exc:
            print(f"  readable: nothing: the Map stream cannot be read ({exc})")
            return
        if not chart.has_entries or not chart.records:
            print("  readable: unknown: the Map stream holds no block index to locate the samples by")
            return
        try:
            view = memoryview(c.read_stream(bl))
        except AdichtionError:
            view = memoryview(b"")

        def readable(off: int, fits: Callable[[int], bool]) -> bool:
            """Whether the sub-block at ``off`` is whole, holds a sample count ``fits`` accepts, and decodes."""
            try:
                sb = subblock_at(view, off)
                if sb.body_offset + sb.body_size > len(view) or not fits(sb.n_samples):
                    return False
                decode_subblock(view[sb.body_offset: sb.body_offset + sb.body_size], sb)
            except (AdichtionError, IndexError):
                return False
            return True

        for rec in chart.records:
            starts = list(itertools.accumulate((info.ticks for info in rec.blocks), initial=0))
            ends = starts[1:]
            # a channel sampled below the tick rate fills blocks of its own, counted in its own ticks
            # (docs/FORMAT.md §4.4): every block of the record that one of its unreadable blocks overlaps
            # is marked (+1 where the run of such blocks starts, -1 where it ends)
            grid, marks = [], [0] * (len(rec.blocks) + 1)
            for ch in rec.channels:
                if not ch.own_blocks:
                    grid.append(ch)
                    continue
                scale, t = rec.tick_rate_hz / ch.tick_rate_hz, 0
                for blk in ch.blocks:
                    if not readable(blk.offset, lambda n, k=blk.ticks: n == k):
                        s, e = t * scale, (t + blk.ticks) * scale
                        b0, b1 = bisect.bisect_right(ends, s), bisect.bisect_left(starts, e, hi=len(ends))
                        if b0 < b1:
                            marks[b0] += 1
                            marks[b1] -= 1
                    t += blk.ticks
            n_ok, first_bad, lost = 0, None, 0
            for b, info in enumerate(rec.blocks):
                k, t = info.ticks, starts[b]
                lost += marks[b]
                ok = k > 0 and not lost and all(
                    b < len(ch.blocks) and readable(ch.blocks[b].offset, lambda n: not (n % k and k % max(n, 1)))
                    for ch in grid)
                if ok:
                    n_ok += 1
                elif first_bad is None:
                    first_bad = (b, t)
            rate = rec.tick_rate_hz
            where = ""
            if first_bad is not None:
                at = f" at {first_bad[1] / rate:.3f} s" if rate else f" at tick {first_bad[1]}"
                where = f"; the first unreadable block is block {first_bad[0] + 1}{at}"
            print(f"  record {rec.index + 1}: {n_ok} of {len(rec.blocks)} blocks readable in every channel{where}")


def cmd_check(a: argparse.Namespace) -> None:
    """Decode every block and compare with the min/max LabChart stored in the Map stream.  A damaged
    file is reported as DAMAGED: what is wrong, in which part of the file, and how much could still
    be read (``docs/FORMAT.md`` §9)."""
    try:
        f = AdichtFile(a.file)
    except AdichtionError as exc:
        print(f"DAMAGED: the file cannot be opened: {exc}")
        print(f"  where: {_damage_site(exc)}")
        _salvage_report(a.file)
        print("VERDICT: DAMAGED")
        sys.exit(1)
    except OSError as exc:
        sys.exit(f"error: {exc}")
    with f:
        if not f.chart.has_entries:
            sys.exit("the Map stream was not parsed by the full grammar; nothing to check against")
        old = f.parse_mode == "legacy"          # v10 or v15 (docs/FORMAT.md §3.8)
        n = bad = unchecked = damaged = 0
        if old:
            # such a file is read by walking the chain; the Map stream says where every sub-block should be
            stored = [ch.blocks[b].offset for rec in f.chart.records for b in range(len(rec.blocks)) for ch in rec.channels]
            if stored != [s.offset for s in f.index.subblocks]:
                sys.exit("MISMATCH: the block index of the Map stream and the Blocks_0 chain disagree")
        elif f.kind != "mac":
            try:
                walk = f.walk_subblocks()
            except AdichtionError as exc:
                walk = None
                damaged += 1        # the indexed blocks may all read; the chain between them is still damaged
                print(f"DAMAGED: the Blocks_0 chain cannot be walked: {exc}")
            if walk is not None and [(s.offset, s.body_size) for s in walk] != \
                    [(s.offset, s.body_size) for s in f.index.subblocks]:
                sys.exit("MISMATCH: the block index of the Map stream and the Blocks_0 chain disagree")
        for rec in f.records:
            for ch in range(f.n_channels):
                if not rec.has_data(ch):        # not stored in the file, or left out of this record
                    continue
                # a Mac document's index holds the envelope of the signal before decimation:
                # a decimated channel's samples lie inside it (MAC_FORMAT.md §3)
                inside = f.kind == "mac" and f.index.decimation(rec.index, ch) > 1
                starts, stops = rec.block_spans(ch)     # in record ticks, also for a channel with blocks of its own
                for b, blk in enumerate(f.channel_record(rec.index, ch).blocks):
                    try:
                        x = f.decode_block(rec.index, b, ch, cache=False)    # each block once: no cache to fill
                    except AdichtionError as exc:
                        damaged += 1
                        rate = rec.tick_rate_hz
                        start, stop = float(starts[b]), float(stops[b])
                        span = f"{start / rate:.3f}-{stop / rate:.3f} s" if rate else f"ticks {start:.0f}-{stop:.0f}"
                        print(f"DAMAGED: record {rec.index + 1} channel {ch + 1} block {b + 1} "
                              f"({span} of the record): {exc}")
                        continue
                    if not len(x):
                        continue
                    if np.isnan(blk.min) or np.isnan(blk.max):
                        unchecked += 1
                        continue
                    mn, mx = float(x.min()), float(x.max())
                    tol = 0.0 if x.dtype == np.int32 else 1e-6 * max(1.0, abs(mn), abs(mx))
                    n += 1
                    wrong = (mn < blk.min - tol or mx > blk.max + tol) if inside else \
                        (abs(mn - blk.min) > tol or abs(mx - blk.max) > tol)
                    if wrong:
                        bad += 1
                        print(f"record {rec.index + 1} channel {ch + 1} block {b + 1}: decoded {mn:g}..{mx:g}, stored {blk.min:g}..{blk.max:g}")
        not_compared = old and unchecked > 0 and n == 0         # v10 stores no min/max
        if not_compared:
            print(f"{unchecked} blocks decoded, each where the Map stream says it is. This file (format v{f.format_version}) stores "
                  "no min/max of its blocks: the samples are compared with nothing"
                  + (f"; {damaged} blocks unreadable (the other blocks read)" if damaged else ""))
        else:
            print(f"{n} blocks checked, {bad} mismatches" + (f", {unchecked} blocks without a stored min/max" if unchecked else "")
                  + (f", {damaged} blocks unreadable (the other blocks read)" if damaged else ""))
        print("VERDICT:", "DAMAGED" if damaged else "readable, not compared" if not_compared else ("match" if bad == 0 else "MISMATCH"))
        sys.exit(0 if bad == 0 and damaged == 0 else 1)


def cmd_tree(a: argparse.Namespace) -> None:
    from .macdoc import is_mac_document
    if is_mac_document(a.file):
        from .macchart import MacResFile
        m = MacResFile(a.file)
        print(f"{a.file}: ADInst Data Res File, {len(m.chunks)} chunks, table of contents at {m.toc_offset}")
        for c in sorted(m.chunks, key=lambda c: c.offset):
            print(f"  {c.type!r:8} id {c.id:<6} offset {c.offset:>12,} length {c.length:>12,}")
        return
    with AdichtContainer(a.file) as c:
        print(f"{a.file}: format v{c.version}, cluster {c.cluster_size} B, {c.n_clusters} clusters, cluster map at {c.map_first}")
        for e in c.walk():
            kind = "storage" if e.is_storage else "stream "
            print(f"  {kind} {e.path:50} first={e.first:<8} last={e.last:<8} size={e.size:>12,}")


def cmd_comments(a: argparse.Namespace) -> None:
    with _open(a.file) as f:
        recs = f.records if a.record is None else [f.records[a.record - 1]]
        titles = f.channel_titles
        for r in recs:
            for cm in r.comments:
                ch = "all" if cm.channel < 0 else (titles[cm.channel] if cm.channel < len(titles) else f"ch{cm.channel + 1}")
                print(f"record {r.index + 1:3d}  #{cm.id:<4} {cm.tick / r.tick_rate_hz:10.3f} s  {r.start_local.timestamp() + cm.tick / r.tick_rate_hz:.3f}  [{ch}]  {cm.text}")


def _parse_channels(spec: Optional[str], n: int) -> list[int]:
    if not spec:
        return list(range(n))
    out: list[int] = []
    for part in spec.split(","):
        part = part.strip()
        if "-" in part:
            lo, hi = part.split("-")
            out.extend(range(int(lo) - 1, int(hi)))
        else:
            out.append(int(part) - 1)
    for c in out:
        if not 0 <= c < n:
            sys.exit(f"error: channel {c + 1} does not exist (file has {n})")
    return out


def cmd_export(a: argparse.Namespace) -> None:
    with _open(a.file) as f:
        channels = _parse_channels(a.channels, f.n_channels)
        missing = [c + 1 for c in channels if not f.has_data(c)]
        if a.channels and missing:
            sys.exit(f"error: {not_stored_message(f, missing)}")
        channels = [c for c in channels if f.has_data(c)]
        if a.range_volts:
            for item in a.range_volts:
                ch, v = item.split("=")
                f.set_range_volts(int(ch) - 1, float(v))
        fmt = a.format or {"csv": "csv", "xlsx": "xlsx", "mat": "mat", "tsv": "tsv"}.get(os.path.splitext(a.output)[1].lstrip(".").lower(), "txt")
        if a.all_records:
            selections = whole_file(f)
            what = f"all {len(selections)} records"
        else:
            if not 1 <= a.record <= len(f.records):
                sys.exit(f"error: record {a.record} does not exist (file has {len(f.records)})")
            rec = f.records[a.record - 1]
            if a.between:
                sel = rec.selection_between(a.between[0], a.between[1])
                if sel is None:
                    sys.exit(f"error: no comment starting with {a.between[0]!r} in record {a.record}")
            else:
                start = 0.0 if a.start is None else a.start
                stop = rec.duration_s if a.stop is None else a.stop
                sel = rec.selection(start, stop)
            selections = [sel]
            what = f"{sel.start / rec.tick_rate_hz:.3f}-{sel.stop / rec.tick_rate_hz:.3f} s of record {a.record}"
        pending = None
        clip_note = ""
        if a.video:
            segments, missing = videoclip.video_segments(f, selections)
            if not segments:
                sys.exit("error: there is no video file for this interval (use the 'videos' command to see the file's clips)")
            video_path = os.path.splitext(a.output)[0] + videoclip.clip_extension(a.video, segments)
            if os.path.normcase(os.path.realpath(video_path)) == os.path.normcase(os.path.realpath(a.output)):
                sys.exit("error: the data file and the clip would get the same name: choose another output extension")
            try:
                pending = videoclip.write_clip(segments, a.video, video_path)
            except (videoclip.VideoExportError, ValueError) as exc:
                sys.exit(f"error: {exc}")
            clip_note = videoclip.segment_note(a.video, segments, missing)
        try:
            n = export_selections(f, selections, channels, a.output, fmt=fmt, header=not a.no_header,
                                  decimal=a.decimal, units=not a.raw, comments=not a.no_comments)
            note = upsampling_notice(f, selections, channels)
        except (ValueError, RuntimeError) as exc:
            if pending is not None:
                pending.discard()
            sys.exit(f"error: {exc}")
        except BaseException:
            if pending is not None:
                pending.discard()
            raise
        if pending is not None:
            try:
                pending.commit()
            except OSError as exc:                       # the data file is written; only the clip's name is not free
                pending.discard()
                sys.exit(f"error: the clip could not be saved as {os.path.basename(video_path)} ({exc.strerror or exc})")
        if a.no_header and fmt in ("csv", "tsv", "xlsx"):
            print("note: without the header line RespMech takes the first row of data as column titles")
        if len(selections) > 1 and fmt in ("csv", "tsv"):
            print("note: several blocks give a leading 'block' column, which shifts the column numbers (RespMech: export one block)")
        print(f"wrote {n} rows x {len(channels)} channels ({what}) to {a.output}")
        if pending is not None:
            print(f"wrote the video clip to {video_path}")
            if clip_note:
                print(f"note: {clip_note}")
        if note:
            print(f"note: {note}")


def cmd_verify(a: argparse.Namespace) -> None:
    """Compare a LabChart text export with the decoded data of the same record."""
    header, t, vals, _comments = read_labchart_text(a.export)
    with _open(a.file) as f:
        rec = f.records[a.record - 1]
        channels = _parse_channels(a.channels, f.n_channels)
        if len(channels) != vals.shape[1]:
            sys.exit(f"error: export has {vals.shape[1]} value columns but {len(channels)} channels were selected")
        if not len(t):
            sys.exit("error: the export has no rows of data")
        try:
            # the table the export would have: the channels' own rate, or a row per tick with the slower
            # channels up-sampled when their rates differ (as adichtion's export writes it; a LabChart text
            # export of channels at two rates has not been seen)
            rate, up = table_plan(rec, channels)
        except ValueError as exc:
            sys.exit(f"error: {exc}")
        odd = [ch for ch in up if not can_upsample(rec, ch)]
        if odd:
            ch = odd[0]
            sys.exit(f"error: channel {ch + 1} is sampled at {rec.sample_rate_hz(ch):g} Hz and the tick rate "
                     f"{rec.tick_rate_hz:g} Hz is not a whole multiple of that, so it cannot be up-sampled to the "
                     "export's table; verify an export of it on its own")
        first = int(round(t[0] * rate))             # the tick, or the sample at the table's rate, of the first row
        ok = True
        for col, ch in enumerate(channels):
            name = f"channel {ch + 1:3d} {f.channel_titles[ch]:20}"
            if up:
                x = rec.read_ticks(ch, first, first + len(t), units=not a.raw)
            else:
                # the ticks before which the channel has taken the first row's and the last row's samples
                t0, t1 = (bisect.bisect_left(range(rec.ticks + 1), k, key=lambda tick: rec.tick_to_sample(tick, ch))
                          for k in (first, first + len(t)))
                x = rec.read(ch, t0, t1, units=not a.raw)
            y = vals[:, col]
            m = min(len(x), len(y))
            if m == 0:
                if np.isnan(y).all():       # what an export writes where the channel has no sample (below)
                    print(f"{name}: no samples at the export's rows, and none in the export")
                else:
                    print(f"{name}: the record has no samples at the export's rows")
                    ok = False
                continue
            x, y = x[:m], y[:m]
            # NaN is no sample: a record without one, or the rows after the last sample of a channel that ends
            # before another at its rate (docs/FORMAT.md §4.4).  It must be NaN on both sides; the rest is compared.
            gap = np.isnan(x)
            if (gap != np.isnan(y)).any():
                print(f"{name}: {int((gap != np.isnan(y)).sum())} of {m} rows hold a value on one side only")
                ok = False
                continue
            if gap.all():
                print(f"{name}: no samples at the export's rows, and none in the export")
                continue
            x, y = x[~gap], y[~gap]
            n = len(x)
            if a.fit:
                A = np.vstack([x, np.ones_like(x)]).T
                (k, b), *_ = np.linalg.lstsq(A, y, rcond=None)
                res = np.abs(y - (k * x + b)).max()
                print(f"{name}: y = {k:.9g} * x + {b:.6g}, max residual {res:.3g} over {n} samples")
                ok &= res < 1e-3 * max(1.0, np.abs(y).max())
            else:
                err = np.abs(y - x)
                print(f"{name}: max |diff| {err.max():.3g} over {n} samples (export decimals {header.get('Interval', '?')})")
                ok &= err.max() < 1e-4 * max(1.0, np.abs(y).max())
        print("VERDICT:", "match" if ok else "MISMATCH")
        sys.exit(0 if ok else 1)


def cmd_strings(a: argparse.Namespace) -> None:
    from .macdoc import is_mac_document
    if is_mac_document(a.file):
        sys.exit("a LabChart for Mac document has no Map stream; `adichtion tree` lists its chunks")
    with AdichtContainer(a.file) as c:
        mp = c.read_stream(c.find_stream("Map"))
        for off, s in tagged_strings(mp):
            print(f"{off:#08x}  {s[:120]!r}")


def _no_hypothesis(f: AdichtFile, rec, channel: int, ticks: int) -> str:
    """Why `adichtion infer` lists no hypothesis for ``channel`` over the first ``ticks`` ticks of ``rec``: what
    made `infer_channel` test nothing, or that nothing it tested matched (and that the channels it could compare
    with are constant there, when they are)."""
    from .infer import _MIN_SAMPLES, _comparable    # infer_channel's own limit and sources
    if not f.has_data(channel):
        d = f.channel_definition(channel)
        return "not stored in this file" + (f" (calculated: {d})" if d else "")
    total = rec.n_samples(channel)
    if total == 0:
        return f"no samples in record {rec.index + 1}"
    got = rec.tick_to_sample(ticks, channel)
    if got < _MIN_SAMPLES:
        more = ("" if ticks >= rec.ticks else "; raise --samples" if total >= _MIN_SAMPLES
                else f"; the record holds {total}")
        return (f"only {got} sample{'' if got == 1 else 's'} in the ticks analysed: too few to test "
                f"(it takes {_MIN_SAMPLES}{more})")
    if ticks < _MIN_SAMPLES:                        # only a channel with more samples than ticks gets here
        return f"only {ticks} ticks analysed: too few to test (it takes {_MIN_SAMPLES})"
    comparable = _comparable(rec, channel, 0, ticks)
    if not comparable:
        return (f"nothing to compare it with: no other channel is stored at its rate "
                f"({rec.sample_rate_hz(channel):g} Hz) with as many samples in the ticks analysed")
    if all(np.ptp(rec.read(c, 0, ticks)) == 0 for c in comparable):     # the linear tests skip a constant source
        one = len(comparable) == 1
        more = "; raise --samples" if ticks < rec.ticks else ""
        return (f"no hypothesis matched: the other channel{'' if one else 's'} stored at its rate "
                f"({', '.join(f'Ch{c + 1}' for c in comparable)}) {'is' if one else 'are'} constant in the ticks "
                f"analysed{more}")
    return "no hypothesis matched (not a standard calculation of the other channels, or its inputs are not in the file)"


def cmd_infer(a: argparse.Namespace) -> None:
    """Test the standard LabChart calculations against the calculated channels of one record."""
    from .infer import infer_record

    if a.samples < 1:
        sys.exit("error: --samples must be at least 1")
    with _open(a.file) as f:
        if not 1 <= a.record <= len(f.records):
            sys.exit(f"error: record {a.record} does not exist (file has {len(f.records)})")
        rec = f.records[a.record - 1]
        channels = _parse_channels(a.channels, f.n_channels) if a.channels else None
        n = min(rec.ticks, a.samples)
        print(f"record {a.record}: {rec.ticks} ticks @ {rec.tick_rate_hz:g} Hz, analysing the first {n} "
              f"({n / rec.tick_rate_hz:.1f} s); channel numbers are 1-based")
        results = infer_record(rec, channels, length=a.samples, only_float=not a.all)
        if not results and f.kind == "mac":
            print("a LabChart for Mac document stores the definitions of its calculated channels, not their "
                  "data: see `adichtion macsettings` (or `adichtion info`)")
        elif not results:
            print("no calculated (float32) channels in this file; use --all or --channels to test raw channels")
        for c, hyps in results.items():
            kind = (f" ({f.index.channel_dtype(c)}, {rec.value_label(c) or 'stored units'})"
                    if f.has_data(c) and rec.n_samples(c) else "")
            print(f"Ch{c + 1} {f.channel_titles[c]!r}{kind}:")
            if not hyps:
                print(f"    {_no_hypothesis(f, rec, c, n)}")
            for h in hyps[: a.top]:
                print(f"    {h}")


def cmd_bench(a: argparse.Namespace) -> None:
    """Time opening, curve passes, block decoding, cursor look-ups and (optionally) an export."""
    import json

    from .bench import format_table, run_bench

    # no path in any message: a file name can carry a subject id, and this command's output may be sent in
    if not os.path.isfile(a.file):
        sys.exit("error: the file does not exist")
    if a.width < 1:
        sys.exit("error: --width must be at least 1")
    if a.export is not None and a.export <= 0:
        sys.exit("error: --export needs a positive number of seconds")
    if a.pan is not None and a.pan < 1:
        sys.exit("error: --pan needs at least one step")
    if a.output:
        try:
            open(a.output, "a", encoding="utf-8").close()
        except OSError as exc:
            sys.exit(f"error: cannot write the output file ({exc.strerror})")
    try:
        report = run_bench(a.file, width=a.width, export_seconds=a.export)
    except Exception as exc:  # noqa: BLE001 - report and exit
        sys.exit(f"error: the file could not be measured ({type(exc).__name__})")
    if a.pan is not None:
        try:
            from .ui.panbench import run_pan
            import PySide6, pyqtgraph  # noqa: F401,E401 - the UI extra
        except ImportError:
            sys.exit("error: --pan drives the viewer window and needs the UI extra (pip install 'adichtion[ui]')")
        try:
            report["pan"] = run_pan(a.file, steps=a.pan)
        except Exception as exc:  # noqa: BLE001 - report and exit
            sys.exit(f"error: the pan scenario could not be run ({type(exc).__name__})")
    if a.output:
        with open(a.output, "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=2)
            fh.write("\n")
    print(json.dumps(report, indent=2) if a.json else format_table(report))


def cmd_macsettings(a: argparse.Namespace) -> None:
    """Channel settings of a LabChart 7 for Mac document or settings file."""
    from .macchart import KEY_N_CHANNELS, MacChartError, MacResFile, channel_settings, document_properties

    try:
        f = MacResFile(a.file)
        settings = channel_settings(f)
    except (OSError, MacChartError) as exc:
        sys.exit(f"error: {exc}")
    kind = "document (with data)" if f.is_document else "settings file"
    n_doc = document_properties(f).get(KEY_N_CHANNELS)
    print(f"{a.file}: LabChart for Mac {kind}, {len(f.chunks)} chunks" + (f", {n_doc} channels" if n_doc else ""))
    hidden = 0
    for ch, s in settings.items():
        if n_doc and ch > n_doc and not a.verbose:     # settings left over from channels the document no longer has
            hidden += 1
            continue
        print(f"  {ch:3d} {s.title!r:24} {s.describe()}")
        if a.verbose:
            for key, value in sorted(s.properties.items()):
                print(f"        {key:#06x} = {value!r}")
    if hidden:
        print(f"  ({hidden} more channel settings beyond channel {n_doc}, left over from earlier setups; --verbose shows them)")


def main(argv: Optional[list[str]] = None) -> None:
    p = argparse.ArgumentParser(prog="adichtion", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--version", action="version", version=f"adichtion {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("info", help="records, channels and comment counts"); s.add_argument("file"); s.set_defaults(fn=cmd_info)
    s = sub.add_parser("tree", help="container storages and streams"); s.add_argument("file"); s.set_defaults(fn=cmd_tree)
    s = sub.add_parser("comments", help="list comments"); s.add_argument("file"); s.add_argument("--record", type=int); s.set_defaults(fn=cmd_comments)
    s = sub.add_parser("strings", help="dump tagged strings of the Map stream"); s.add_argument("file"); s.set_defaults(fn=cmd_strings)
    s = sub.add_parser("videos", help="video clips of the records (LabChart video capture)"); s.add_argument("file"); s.set_defaults(fn=cmd_videos)
    s = sub.add_parser("check", help="decode every block and compare with the min/max stored in the file"); s.add_argument("file"); s.set_defaults(fn=cmd_check)

    s = sub.add_parser("export", help="export a selection of one record")
    s.add_argument("file"); s.add_argument("-o", "--output", required=True)
    s.add_argument("--record", type=int, default=1, help="1-based record number (default 1)")
    s.add_argument("--channels", help="1-based channel list, e.g. 1,2,5-7 (default all)")
    s.add_argument("--start", type=float, help="start time in seconds from record start")
    s.add_argument("--stop", type=float, help="stop time in seconds from record start")
    s.add_argument("--between", nargs=2, metavar=("START_TEXT", "STOP_TEXT"), help="select from a comment to the next matching comment")
    s.add_argument("--format", choices=FORMATS, help="txt: LabChart-style text; csv; tsv: tab-separated table with one header line (a .txt RespMech reads); "
                                                   "xlsx; mat: MATLAB level 5. Default: from the output file's extension (.csv .xlsx .mat .tsv; txt otherwise)")
    s.add_argument("--all-records", action="store_true", help="export every record (LabChart block) of the file")
    s.add_argument("--decimal", default=".", help="decimal separator (e.g. ',' for Danish Excel)")
    s.add_argument("--no-header", action="store_true"); s.add_argument("--no-comments", action="store_true")
    s.add_argument("--raw", action="store_true", help="write stored values (ADC counts) instead of converted units")
    s.add_argument("--range-volts", action="append", metavar="CH=VOLTS", help="override the input range of a channel, e.g. 7=10 (rarely needed)")
    s.add_argument("--video", choices=videoclip.MODES,
                   help="also cut the video of the interval into a clip named like the output file: 'original' keeps the file's own "
                        "container without re-encoding (may start at the previous key frame), 'h264' re-encodes to MP4 (needs ffmpeg). An existing clip of that name is replaced")
    s.set_defaults(fn=cmd_export)

    s = sub.add_parser("verify", help="compare decoded samples with a LabChart text export of the same record")
    s.add_argument("file"); s.add_argument("export"); s.add_argument("--record", type=int, default=1)
    s.add_argument("--channels", help="channels matching the export's value columns (default all)")
    s.add_argument("--raw", action="store_true", help="compare stored values instead of converted units")
    s.add_argument("--fit", action="store_true", help="allow an unknown linear scaling per channel")
    s.set_defaults(fn=cmd_verify)

    s = sub.add_parser("infer", help="recover the definitions of calculated channels from the data of one record")
    s.add_argument("file"); s.add_argument("--record", type=int, default=1, help="1-based record number (default 1)")
    s.add_argument("--channels", help="1-based channels to explain (default: every float32 channel)")
    s.add_argument("--samples", type=int, default=200_000, help="ticks analysed from the record start (default 200000)")
    s.add_argument("--top", type=int, default=3, help="hypotheses listed per channel (default 3)")
    s.add_argument("--all", action="store_true", help="also test the raw (int16) channels")
    s.set_defaults(fn=cmd_infer)

    s = sub.add_parser("bench", help="time the viewer's operations on a file (open, curves, decoding, cursor, export)")
    s.add_argument("file")
    s.add_argument("--width", type=int, default=1200, help="pixel buckets per curve (default 1200)")
    s.add_argument("--export", type=float, nargs="?", const=60.0, metavar="SECONDS",
                   help="also time the export of this many seconds from the middle of the longest record (default 60)")
    s.add_argument("--pan", type=int, nargs="?", const=50, metavar="STEPS",
                   help="also drive the viewer window through STEPS pan steps (default 50) and half as many zoom steps, "
                        "and report what the GUI thread spent on them (needs the UI extra; QT_QPA_PLATFORM=offscreen for headless)")
    s.add_argument("--json", action="store_true", help="print the report as JSON instead of the table")
    s.add_argument("-o", "--output", help="also write the JSON report to this file")
    s.set_defaults(fn=cmd_bench)

    s = sub.add_parser("macsettings", help="channel settings of a LabChart 7 for Mac document or settings file")
    s.add_argument("file"); s.add_argument("-v", "--verbose", action="store_true", help="every property of every channel")
    s.set_defaults(fn=cmd_macsettings)

    a = p.parse_args(argv)
    a.fn(a)


if __name__ == "__main__":  # pragma: no cover
    main()
