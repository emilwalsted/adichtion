# The LabChart `.adicht` file format (reverse engineered)

This document describes the ADInstruments LabChart data file format as far as
it has been reverse engineered for `adichtion`. Everything here was derived
from the files themselves (see *Evidence* at the end); nothing comes from
ADInstruments documentation or from disassembling their software.

Verified on:

| files | LabChart | format version | cluster | tick rate | channels |
|---|---|---|---|---|---|
| 2 recordings from 2022–23 (PowerLab 16/35, spirometry + mouth pressure, video) | 8.1.16 | v29 | 4096 B | 1000 Hz | 3 × int16 |
| 11 recordings from 2016–17 (diaphragm EMG, oesophageal/gastric pressure, spirometry) | 8.1.x | v26 | 1024 B | 4000 Hz | 9–11 × int16 + 9–14 × float32 |

Older LabChart releases wrote the formats v10 and v15, which have another
container (§1.6) and another `Map` stream (§3.8) around the same sample data
(§4). They are known from three recordings of a contributor, not from files
available here.

LabChart for Mac's own documents are a different, big-endian format; they are
described in [`MAC_FORMAT.md`](MAC_FORMAT.md) and read through the same API.

All integers are little-endian. "int32/int64" are signed unless noted.
Statements are marked **verified** (checked against LabChart's own output),
**consistent** (checked against redundant information inside the files) or
**inferred** (the reading that makes the bytes make sense).

## 1. Container: "ADInstruments Compound File"

A structured-storage container in the spirit of Microsoft OLE/CFBF, but ADI's
own: fixed-size clusters, a doubly linked cluster map and a tree of storages
holding named streams.

### 1.1 Header (512 bytes)

| offset | type | content |
|---|---|---|
| 0x000 | UTF-16LE | `"ADInstruments Compound File"`, zero padded to 0x80 |
| 0x080 | int32 | format version (26 for the 2016 files, 29 for 2023) |
| 0x084 | int32 | header size = 512 |
| 0x088 | int32 | allocation chunk in bytes = 131072 |
| 0x08C | int32 | 0x7FFFFFFF |
| 0x090 | 8 bytes | 0 |
| 0x098 | int32 | log2(cluster size): 10 → 1024 B, 12 → 4096 B |
| 0x09C | int64 | cluster capacity of the map (a multiple of the entries per map page) |
| 0x0A4 | int64 | −capacity |
| 0x0AC | int64 | first cluster of the cluster-map pages |
| 0x0B8 | entry | root directory entry (160 bytes, §1.4), name `ADIRootStorage` |

### 1.2 Cluster addressing

Cluster `c` starts at file offset `512 + (c − 2) × cluster_size`: the first
data cluster after the header is **cluster 2**; clusters 0 and 1 are virtual.
The physical file usually ends short of a whole 128 KiB allocation chunk.

### 1.3 Cluster map

Pages of `cluster_size / 8` entries, each entry `(int32 next, int32 prev)`,
`0` = none. Page `k` describes clusters `k × entries_per_page …`. The pages
are contiguous from the cluster named in header field 0x0AC to the end of the
file. Entry 0 is special (`next` = first free cluster, `prev` = INT32_MIN);
entries beyond the physical file are pre-initialised as a plain chain.

A stream is the chain `first → next → … → last`; all streams seen so far are
contiguous, so readers can slice directly.

### 1.4 Directory entries and tables

A directory table is `int32 count, int32 −count` followed by `count` entries
of 160 bytes:

| offset | type | content |
|---|---|---|
| 0x00 | UTF-16LE | name, 72 bytes, zero padded |
| 0x48 | int64 | first cluster |
| 0x50 | int64 | size in bytes |
| 0x58 | int64 | last cluster |
| 0x60 | 40 bytes | zero |
| 0x88 | int32 | flags (0) |
| 0x8C | int32 | type: 1 = storage, 2 = stream (0 seen for empty streams) |
| 0x90 | 16 bytes | zero |

The root entry's `first` is the cluster holding the root table (its `size` is
the table's byte size). A storage entry's `first` cluster holds its own table.
Tables have always fitted in one cluster.

Typical v29 tree:

```
Settings/                 (storage)
  ChannelSettings, MacroStorage, MenuSettings, DisplaySettings, SettingsRegistrar, ZOrderStream
  ChildDocuments/         DeviceManagerStg_0/{DeviceManagerStm_0, ChartTrigSettings},
                          PowerLabStg/{PLSettings, PLDescr}, ScopeView, Scripts, ADIStdPart0..2
Version                   ("LabChart 8.1.16")
ChildDocuments/           ScopeView, Scripts, ADIStdPart2..4 (ADIStdPart4 = the video module, §6),
                          DataPadStorage/Spreadsheet*Stream (when a Data Pad exists)
Map                       the "Chart Data" document: records, blocks, comments, channels, units (§3)
Blocks_0                  the sample data (§4)
```

The v26 files have only `blocks_0`, `IncMap` (empty) and `Map`: the settings
storage is absent. They hold data, titles, units conversions, block indexes
and comments, but no channel-setup XML, no device settings and no video
stream.

### 1.6 The containers of older LabChart releases (formats v10 and v15)

Known from a contributor (GitHub pull request #3), who described the layout from
three recordings of theirs: two v10 files (one with one record; one with two
records and a cluster map of two pages) and one v15 file, all `Chart Data
3.3.N`. Each was compared there with the same file re-saved by LabChart 8 as v29
(§8). None of the recordings is available here, where only synthetic files have
been read (`synth.write_synthetic(version=10)` and `version=15`). An older
container is known by a version of 19 or less in the header; versions other than
10 and 15 have not been seen, and are refused by the magic of their Map stream.

* The v15 container is laid out as v10; only its Map stream differs (§3.8).
* Header: `0x80` version 10 (or 15), `0x84` header size 512, `0x88` chunk 65536,
  `0x8C` 0x7FFFFFFF; nothing from `0x90` to `0xFF`; `0x100` int32 log2(cluster
  size), `0x104` int32 capacity of the cluster map (one map page); `0x108` the
  root entry (128 bytes, below). There is no pointer to the map.
* Clusters: the first cluster after the header is **cluster 1**
  (`offset = 512 + (c − 1) × cluster_size`) and holds the first page of the
  cluster map, with the same `(next, prev)` entries as §1.3. Page k > 0 sits in
  cluster `k × cluster_size / 8`, the first cluster it describes (seen in the
  file with two pages: 4096 clusters of 16 KiB).
* Directory entries are **128 bytes**: name (UTF-16LE, 64 bytes; the bytes after
  its NUL are left-over memory), `0x44` int32 first cluster, `0x48` int32 type,
  `0x4C` int32 size, `0x50` int32 last cluster. Tables have no count: the
  storage's size gives the number of entries (`size / 128`).
* Tree: `Settings/{PowerLab/{PLSettings, PLDescr}, MacroStorage, MenuSettings,
  SettingsRegistrar}`, `Map`, `Blocks_0`, `Version`.

## 2. Serialisation conventions inside streams

The streams are serialized object graphs in the style of MFC's `CArchive`:

* A **prefixed string** is `int32 n, int32 −n` followed by `n` UTF-16LE code
  units, the last being the terminating NUL.
* A **tagged string** is the tag `0x80000001` (bytes `01 00 00 80`) followed by
  a prefixed string.
* **Lists** are `int32 n, int32 −n` followed by `n` items.
* An **object slot** is a uint32: `0x80000000 | id` introduces a *new object*
  with the running id `id` (ids are assigned in order of appearance, shared by
  all object kinds of the stream); a plain `id` is a *reference* to an object
  serialized earlier; `0` is an empty slot. Records after the first reference
  the units objects and channel setups of the first record instead of
  repeating them (**consistent**: every reference seen resolves to an object
  of the same channel).

The redundant `−n` makes every length field self-checking, which is what made
the format discoverable. Nothing is aligned.

## 3. The `Map` stream ("ADInstruments Chart Data")

The stream follows a fixed grammar (**consistent**: 13 files of both versions
parse to the last byte, and every offset in it points at a sub-block header):

```
header
record  { int32 next_record_number, int32 0, record }*
int32 -1, titles
trailer
```

### 3.1 Header

| type | content |
|---|---|
| 4 bytes | magic `aa aa 14 55` (v26) / `aa aa 15 55` (v29) |
| int32 | 2 |
| 8 bytes | zero |
| uint16 | 25 |
| 25 bytes | `"ADInstruments Chart Data\0"` (Latin-1) |
| int16 × 3 | 3, 5 (v26) / 7 (v29), **number of recorded channels** |
| 9 bytes | zero |

### 3.2 Records

LabChart calls them *blocks*; the ADI SDK and this library call them
**records** (a continuous recording; a new one starts every time sampling is
restarted).

| type | content |
|---|---|
| int32 | record structure version: 2 (v26 files), 3 (v29 files) |
| int32, int32 | 1, 0 |
| int64 | tick rate in Hz (the highest sampling rate of the record) |
| float64 | start time, seconds since 1970-01-01 UTC |
| float64 | UTC − local time in seconds (−3600 for CET; 0 in the v26 files) |
| 12 bytes | zero |
| int32 | number of 16000-tick blocks in all previous records |
| int64 | ticks in the record |
| tagged string | record name (always empty so far) |
| object slot | v26: a small object `{int32 1, tagged string ""}` in the first record (it takes object id 1), a reference to it afterwards; v29: 0 |
| uint32 | 0 (v26) / 0x30000000 (v29) |
| block list | §3.3 |
| list of channel entries | `int32 n, int32 −n` (n = channels in the header; fewer in a record that leaves the last ones out, §3.4), then §3.4 |

Records are separated by `int32 k, int32 0` where `k` is the 1-based number
of the record that follows; after the last record comes the `int32 −1` of the
titles table.

### 3.3 Block list and comments

Records are stored in **blocks of 16000 ticks** (the last one shorter; a
trailing block of 0 ticks has been seen once, it has no sample data). The
block list is `int32 n, int32 −n`, then per block a 16-byte entry

`int32 3, int32 ticks, uint32 flags, int16 0, int16 n_comments`

with `flags` 0x80000000 on the first block of the first record, 0xC0000000 on
the first block of later records and 0 otherwise, followed by `n_comments`
comment records:

`int32 2, int32 0, int32 comment id, int16 channel (−1 = all channels, else 0-based), int16 tick within the block, tagged text`

The absolute tick of a comment is the block's start tick plus the 16-bit tick.
Comment ids are global to the file and may have gaps (deleted comments).

### 3.4 Channel entries

One per channel, in channel order, in every record of the files listed at the
top (a record can also leave channels out: see the end of this section):

| type | content |
|---|---|
| uint8 | 1 (0 for an inactive slot: nothing follows, see below) |
| uint32 | 0x801B0000 (entry tag) |
| int32 | entry version: 2 (v26), 3 (v29) |
| int32 | channel index (0-based) |
| uint32 | 0x80000000 (v26) / 1 (v29) |
| uint32 | data type tag: 0x80020001 = int16 samples, 0x80020003 = float32 samples |
| int32 × 3 | 1, 0, 1 |
| 12 bytes | zero |
| int32 × 2 | 1, 0 |
| int64 | sampling rate (Hz): the record's tick rate, or the channel's own rate when it is sampled below it (§4.4) |
| object slot | **units object** (§3.5) or a reference to one |
| int32 | 1 |
| object slot | v29 only: **`ChannelDataSource`** object or reference: `int32 2, tagged "ChannelDataSource", tagged XML` (§3.6) |
| int64 | ticks in the record (counted at the channel's own rate for a channel below the tick rate: its number of samples) |
| int32 | record index |
| int32 | 16000 (block length in ticks; in the one file reported with a channel below the tick rate, that channel gave its tick count here, which was shorter: §4.4) |
| int32 | 16000 (samples per full block for this channel) |
| block index | `int32 n, int32 −n` (n = blocks with data: the record's, or the channel's own for a channel below the tick rate, §4.4) then per block the 36-byte entry below |

Block index entry:

| type | content |
|---|---|
| uint32 | data type tag as above |
| int64 | 0 |
| int32 | ticks in the block (at the channel's own rate for a channel below the tick rate) |
| int32 | 0 |
| float32 | minimum of the stored samples (counts or float32 values) |
| float32 | maximum |
| int64 | **byte offset of the sub-block header in `Blocks_0`** |

The index makes every block addressable without walking the `Blocks_0` chain
and gives a free min/max envelope per 4 s (at 4 kHz) of every channel. The
minima/maxima are exact for int16 channels and within a few float32 ulp for
calculated channels (**verified**, all 141,056 sub-blocks of 13 files).

**A record can leave channels out** (**inferred**, from a contributor's report,
§8; no such file has been read here). An *inactive* slot is a single zero byte
where the entry would begin with 1, and a record can list fewer slots than the
header counts, typically when channels were added after it was recorded. Either
way the channel has no block index and no sub-blocks in that record. The entries
after an inactive slot keep their channel index, so an entry is found by that
index, not by its place in the list. More slots than the header counts, or an
entry that names another channel than its slot, is a `ChartDataError`.

The reader gives a channel no samples in a record that leaves it out
(`Record.has_data` is False, `Record.read` is empty) and an empty column (NaN)
in a table with channels the record does store. What the channel is, its rate,
units and range, comes from the first record that stores it
(`AdichtFile.first_record`). A channel that no record stores has no data in the
file at all (`AdichtFile.has_data` is False).

### 3.5 Units object

| type | content |
|---|---|
| uint32 | 0x80000000 \| id |
| int32, int32 | 5, 2 |
| float64 | **LSB**: value of one stored unit (§5) |
| 8 bytes | zero |
| uint8 | 0 (ADC channels) / 0x6B (calculated channels) |
| int16 × 4 | display related (e.g. −2, 70, −2, 1478), not interpreted |
| 9 bytes | `00 00 00 01 00 00 00 00 00` (v26) / `00 00 00 07|01 00 00 00 01 00` (v29), not interpreted |
| tagged string | input units: `"V"` for ADC channels, `""` for calculated channels |
| float64 | slope (units per input unit) |
| float64 | offset (units) |
| int32 | conversion type as stored: 1 = two-point calibration, 4 = scale/offset (`0.0 → a, 1.0 → b`), 3 (integrated volume), 2 = none, 0 = stale (calibration strings left over, conversion off) |
| int32 | 1 or 8 (decimals?) |
| int32 | flags: **bit 16 (0x10000) = conversion enabled** |
| int32 | 0 or 0x40000000 |
| tagged string | units name, e.g. `" cmH2O"` (a leading space in v26; may be empty even when the conversion is on) |
| tagged string × 4 | the two calibration points as displayed: input 1, input 2, output 1, output 2 (locale decimals, e.g. `"4,5455 V"`, `"60"`) |
| uint8 | 0 |

`value = slope × (LSB × stored) + offset` when the flag is set, else
`LSB × stored` (**verified** for both cases and both data types, §7). Slope and
offset are exactly the two-point calibration LabChart shows. Calibration
strings can be present with the conversion switched off: LabChart keeps the
last settings of an input even after the channel is reused for something
else (five EMG channels of the 2016 files carry pressure calibrations).

### 3.6 Channel setup XML (v29 only)

The `ChannelDataSource` object's XML, `<_ChannelSetup value-code="k"> …`,
holds among others `<PhysicalGainIndex …>10 V</PhysicalGainIndex>` (the input
range), `<SpeedIndex …>1000 /s</SpeedIndex>` (sampling rate) and
`<Device>PowerLab 16/35-NNNN</Device>`. The range agrees with the LSB of the
units object (`range × 1.024 / 32768`, **consistent** in all v29 channels).
Later records reference the first record's object unless a setting changed,
in which case a new object is written.

### 3.7 Channel titles and trailer

`int32 −1, int32 N, int32 −N`, then `N` tagged strings: the titles of
channels 1…N, N being the number of channels the hardware offers (16 or 32);
unused channels carry the default `"Channel k"` (one file has the title
`"Flow (r"` where another has `"Flow (raw)"`: titles are stored as LabChart
had them, cut or not).

Trailer: v26 — 16 zero bytes; v29 — `int64` (≈ total raw sample bytes),
`int64` (size of `Blocks_0`), tagged empty string.

### 3.8 The `Map` streams of the older formats (v10 and v15)

From the same three recordings as §1.6, and **inferred** where nothing else is
said. The stream has the magic `aa aa 08 55` (v10) or `aa aa 0d 55` (v15), the
header of §3.1 (`"ADInstruments Chart Data"`, version 3.3.N, N = recorded
channels) with one zero byte after the version instead of nine, and
`int32 n, int32 −n` (n = blocks in the file). In v10 strings are `int32 length`
(NUL included) + Latin-1 bytes, without the tag of §2; in v15 they are the tagged
UTF-16 strings of §2. The rest is laid out **block by block**, not record by
record:

* block header: `int32 1, float64 tick period (s), float64 record start (Unix
  UTC), float64 (UTC − local, s), float64 (−2 on the first block of a record,
  else 0), int32 0, int32 ticks in the block, int32 record number (from 0), int32
  block number within the record, int16 channel count, uint8 1, int32 offset of
  the block's first sub-block in Blocks_0`;
* per channel: an int32 id, the data-type tag (`0x80020001` int16), float64 1,
  float64 0, `int32 samples` twice, `int32 0, float32 min, float32 max` of the
  block's stored values (v10 stores none: both hold 0x7F887000, a NaN), then the
  units object: a new one the first time (`0x80000000 | id, int32 3 (v10) or 4
  (v15), int32 2, float64 LSB`, 26 bytes laid out as in §3.5 (8 zero bytes,
  uint8, int16 × 4, 9 bytes), base units string, `float64 slope, float64
  offset, int32 mode, int32, int32 flags` (and one more int32 in v15), units
  string, four calibration strings, one zero byte), the plain id of an earlier
  one afterwards; every channel but the last ends with `uint8 1, int32` offset
  of the next channel's sub-block;
* comments: `int16 n`, then per comment `int16 id, int16 channel (−1 = all),
  uint16 tick in the block, string` (v10) or, as in §3.3, `int32 2, int32 0,
  int32 id, int16 channel, uint16 tick in the block, tagged string` (v15).

A record is the run of blocks that carry its number. The channel titles close the
stream: `int32 N, int32 −N` and N strings, then 16 bytes.

**How it is read.** No total in the stream is known to say how long a record is
or where the next block begins, so the reader searches for what is constant (the
block headers; in every channel entry the tag, float64 1 and float64 0) and then
checks what it found against the samples:

* the sub-blocks in `Blocks_0` must divide over the blocks into the header's
  number of channels, and every block must hold the samples its ticks call for. A
  block header that was missed or misread is found this way;
* a tick period must be between 0.1 µs and an hour, and the same in all blocks of
  a record; a record start may be anything from 1970 on, since the clock of an
  old PC with a flat battery says 1970 or 1980;
* a channel gets, in every record, the units object its own entries refer to
  there, so a conversion changed between two records is followed. One that
  changes within a record is refused: the later formats have one per channel and
  record (§3.4), and so has this library;
* where the entries cannot be followed, the units objects are matched to the
  channels by their order if there are exactly as many of them as channels;
  otherwise the samples are given in counts. `ChartData.has_entries` tells the
  two cases apart, and the viewer's information panel says so;
* a block whose comments cannot be read is an error, never a block without
  comments.

The min/max of a v15 file go into the block index, and `adichtion check`
compares the samples with them, as for the later formats. The contributor found
them equal to the decoded block's in all 320 entries of the one v15 recording. In
a v10 file a block's min/max are found by decoding it, and `check` has nothing to
compare the samples with (§9.3).

## 4. The `Blocks_0` stream: sample data

`55 55 03 aa` (magic), then a chain of **sub-blocks**, one per
`(record block, channel)`, block-major: block 0 → channel 1, 2, …; block 1 → …
The §3.4 block index points at every sub-block; walking the chain gives the
same positions (**consistent**). A channel sampled below the tick rate has
sub-blocks of its own (§4.4); where LabChart puts them in the chain is not
known, so the reader takes the stream order of such a file from the offsets in
the block index.

### 4.1 Sub-block header (16 bytes)

| type | content |
|---|---|
| int32 | `n`: the sub-block occupies `n + 4` bytes in total |
| int32 | 0 for packed sub-blocks; a non-zero value (checksum?) for unpacked ones |
| int32 | `−n` |
| uint32 | flags: `0x100` \| `0x1` (float32 samples) \| `0x4` (packed) \| `0x80000000` (unpacked, stored raw) |

Then the body of `n − 12` bytes: for packed sub-blocks `int32 raw_size`
(samples × bytes per sample; 32000 for a full int16 block, 64000 for float32)
followed by the PackBits data; for unpacked sub-blocks the plain little-endian
sample array. LabChart stores a sub-block unpacked when packing would not have
made it smaller (seen only for float32 channels, 1.8 % of sub-blocks).
**Unpacked sub-blocks do not carry the `0x1` flag**: the data type of an
unpacked block is the channel's (from §3.4 or from the channel's packed
sub-blocks), and its sample count is `body / 4` for float32 channels.

### 4.2 PackBits

PackBits with header byte `k`: 0…127 → copy `k+1` literal bytes, 128…255 →
repeat the next byte `257−k` times. Unlike Apple's TN1023, **`k = 128` is a
run of 129**, not a no-op (LabChart emits it; treating it as a no-op drops
129 bytes and corrupts the upper bit planes of that block — 10 of 4,000
int16 blocks in one file). The decompressed buffer is a set of **bit
planes**.

### 4.3 Bit planes

Each plane is `4 × ceil(samples / 32)` bytes (whole 32-bit words). Plane `p`
holds one bit of every sample's symbol. Unused high planes are all zero and
collapse under PackBits to `81 00` pairs, which is where the compression comes
from.

**int16 channels (17 planes, plane 0 = LSB, LSB-first bit order):** sample `i`
is at bit `i mod 8` of byte `i div 8` of the plane. The symbol is
`m = 2·|d| + (1 if d < 0 else 0)` with `d = x[i] − x[i−1]` and `x[−1] = 0`,
i.e. the first sample is stored as-is. Reconstruction is a cumulative sum in
int16 arithmetic (deltas wrap modulo 2¹⁶; a saturated input really does jump
from −173 to +32592 in one sample). **Verified** sample-exact.

**float32 channels (32 planes, plane 0 = bit 31, word-reversed sample
order):** sample `32k + j` is at bit `31 − j` of the k-th little-endian 32-bit
word of the plane, i.e. the 32 samples of every word are stored in reverse
order. The symbol is the IEEE-754 bit pattern of the float32 **difference**
`d[i] = x[i] − x[i−1]` with `d[0] = x[0]` (first sample as-is). LabChart
accumulates in float32; `numpy.cumsum(d, dtype=float32)` reproduces its
values bit for bit. Every block is self-contained. **Verified** sample-exact
(§7); an earlier reading of this library ("re-base at sample 31") was an
artefact of the wrong sample order.

### 4.4 Sample rates

The channels of the files listed at the top are all sampled at the tick rate
(16000 samples per 16000-tick block, and the channel entry says so); the reader
derives the rate of such a channel from `samples / ticks` of its sub-blocks.

A channel sampled **below** the tick rate is laid out differently. One such
file is known, from a user's report (GitHub issue #1): LabChart 8 for Windows
with a PowerLab 8/35, format v29, eight channels at 2000 Hz and eight int16
channels at 2 Hz. The user read it as follows and compared the result with
LabChart's own EDF export; adichtion reads it the same way (**inferred**: no
such file has been read here):

* the channel entry (§3.4) gives the channel's own rate (2) where the other
  channels give the tick rate, and counts the record's ticks at that rate:
  10798 in a record of 10,799,784 ticks at 2000 Hz, which is its number of
  samples;
* the channel has a block index of its own, shorter than the record's: one
  entry of 10798 ticks where the record has 675 blocks, and the block length
  field holds the tick count, being shorter than 16000. That such a channel
  fills blocks of up to 16000 of its own samples is the reporter's inference
  from the "samples per full block" field (16000): no channel of the file had
  more than 16000 samples in a record, so none had a second block;
* each block index entry counts ticks at the channel's rate and points at a
  sub-block that holds exactly that many samples.

The reader reads a channel entry on blocks of its own when its rate differs
from the record's tick rate and its block index does not have the record's
shape (one entry per block of the record, with the record's ticks in all of
them together or in each). An entry with that shape is read on the record's
blocks whatever its rate says, as before the field was read: a channel with
blocks of its own can have that shape only in a very short record (of one tick
when its rate is at most half the tick rate), and a damaged rate field reads as
before. Blocks of its own must fit the record: a
rate between 0 and the tick rate, no more ticks than
`ceil(record ticks × rate / tick rate)` (the samples at `k × tick rate / rate`
inside the record), no entry below 0 ticks and entries that add up to the
channel's tick count, else `ChartDataError`. An entry of 0 ticks holds no
sample and is dropped, as an empty block of the record is (§3.3). At opening
every such block must hold exactly the samples its entry counts (§9.2).

Sample *k* of such a channel is taken to be at tick `k × tick rate / rate`, as
in a LabChart for Mac document (`MAC_FORMAT.md` §4), so the samples before tick
*t* number `ceil(t × rate / tick rate)`, never more than are stored. Up-sampled
to the tick rate (`Record.read_ticks`, an export with channels at both rates),
such a channel follows the rule LabChart's export follows for the slow channels
of a LabChart for Mac document (`MAC_FORMAT.md` §4: linear interpolation, ADC
counts rounded to whole counts half away from zero; floating-point samples,
which a Mac document does not store, are not rounded). For a `.adicht` channel
this is inferred: LabChart's own export of such a channel has not been seen.
The channel can end a few samples short of the record (10798 where 10800 would
fit: the last at tick 10,797,000 of 10,799,784): up-sampled, its last value is
held to the end of the record, which is adichtion's choice. A record in which
such a channel stores no sample at all reads as empty, and up-sampled as NaN.
Up-sampling needs the tick rate to be a whole multiple of the channel's rate:
`read_ticks` refuses another rate, and an export that would need it tells the
user to export that channel on its own.

The scan of §3, the fallback for a Map stream that does not follow the
grammar, knows no channel rates. It refuses such a file when the sub-blocks do
not divide evenly over the record blocks it finds (as with the reported file:
83,392 sub-blocks over none) or divide into another number of channels than the
header lists, but where they happen to give that number it can read the sample
data wrongly without noticing (§9.2).

### 4.5 Calculated channels

The 2016 files store their *Channel Calculation* outputs (RMS, BTPS, Pdi,
spirometry flow/volume) as float32 channels with a units object each; the
2023 files store no calculated channels (their *Volume* channel exists only
as its raw input). Whether calculated data is present therefore depends on
the LabChart version/settings that wrote the file. A calculated channel's
*definition* (source channel, function, parameters) is **not stored** in the
v26 files: the Map stream is fully accounted for (§3) and there is no other
stream. The units name a calculated channel inherits from its source can be
stale (an RMS channel of an EMG input labelled `" cmH2O"`, with the
conversion off). The definitions can be read from the LabChart for Mac
document or settings file the `.adicht` was exported from, or recovered from
the data; `CALCULATED_CHANNELS.md` covers both and gives the sample-level
behaviour of Arithmetic, RMS, Integral, Spirometry Flow and Spirometry Volume
as established on the files.

## 5. Physical units

Every channel's units object carries the **LSB**, the value of one stored
unit:

* ADC channels: `LSB = range × 1.024 / 32768` V, e.g. 312.5 µV for the "10 V"
  range, 62.5 µV for 2 V, 6.25 µV for 200 mV: the converter spans ±1.024 ×
  range over 2¹⁶ counts (**verified** against exports and the v29 XML range);
* calculated channels store their values in "counts" of a virtual range:
  `2⁻¹⁵` (= 1 V range / 32768 without the 1.024 factor) for channels derived
  from converted channels (Pdi, BTPS, spirometry), the source channel's LSB
  for channels derived from raw inputs (RMS of an EMG channel: 6.25 × 10⁻⁵).

Then `value = slope × (LSB × stored) + offset` when the conversion is enabled,
else `LSB × stored`. **Verified** on the MATLAB export of a 2016 recording:
raw EMG (counts × LSB), Pdi (float32, conversion on: `1.024 × 2⁻¹⁵ ×
stored`) and three RMS channels (float32, conversion off) are sample-exact;
the pressure channels (int16, two-point calibration) match to the
interpolation the export applied to them.

## 6. Video (LabChart video capture)

LabChart writes one video file per record into the folder
`<document name> movies` next to the `.adicht`, named `Record<N>.wmv` with
`N` the 1-based record number (`RecordN` = LabChart block N), and keeps a
stream in `ChildDocuments/ADIStdPart<k>` that starts with the GUID
`a46425de-6022-4944-b4c6-b13bc0eaa648`:

| type | content |
|---|---|
| 16 bytes | GUID above |
| 4 bytes | `aa aa 15 55` |
| int32 | 3 (version) |
| int32 | number of records |
| per record | `float64 start, stop, video_start, offset`, tagged file name |
| int32 | 3 |
| tagged string | empty |

`start`/`stop` are the video-capture clock (seconds) when the record started
and stopped (`stop − start` exceeds the record by ~0.1 s), `video_start` the
clock at the first frame of the file, and `offset` is the position in the
video file that corresponds to the record's first sample, **including the
camera delay**: `offset = start − video_start + delay`, where `delay` is the
video latency the user measures in LabChart's video setup (a visual feedback
procedure) before recording. The delay is set per recording, so it is constant
within a file and differs between files (0.17 s in both files seen). To show
the frame belonging to record time `t`, seek to `offset + t`; `VideoClip.delay_s`
exposes the measured delay for information and for a manual correction in a
viewer. (Semantics **confirmed** by the author of the recordings; the constant
is consistent in all 27 entries.) Records without video have four −1.0 values
and an empty name; an unfinished capture leaves a `VidC<n>.tmp` name.

## 7. Open questions

* The int32 in the sub-block header of unpacked sub-blocks (checksum?).
* The meaning of the small fields not interpreted in §3.4–3.5 (display range
  int16s, the 9-byte groups, `0x30000000`) and of the record-level object of
  the v26 files.
* Units conversion types 3 (integrated volume) and the spirometry/BTPS
  channels have not been checked against an independent export (the MATLAB
  export available was made from a re-analysed copy whose spirometry
  differs); the formula is the same as for the verified type 4 channel. Their
  values are, however, reproduced from their input channels to float32
  precision (`CALCULATED_CHANNELS.md` §3), which checks the scaling
  indirectly.
* Whether the 16-bit tick field of comments limits blocks to < 32768 ticks (all
  files seen use 16000-tick blocks).
* Channels sampled below the tick rate (§4.4) are known from one user's
  report only. Where LabChart puts their blocks in the `Blocks_0` chain, how a
  channel with more than 16000 samples in a record is split into blocks (no
  such channel has been seen), the alignment of their samples to the ticks, how
  many samples LabChart stores at the end of a record and how LabChart's own
  export up-samples such a channel have not been checked against a file here.
* Records that leave channels out (§3.4) are known from one contributor's
  report only: when LabChart writes an inactive slot rather than a shorter
  list, and what its own export writes for such a channel, have not been
  checked against a file here.
* The older formats v10 and v15 (§1.6, §3.8) are known from one contributor's
  three recordings, all with int16 channels sampled at the tick rate; the sizes
  of the channel entry and the units object in §3.8 are measured on them. Not
  settled: what calculated channels or channels below the tick rate look like;
  which titles belong to the recorded channels when an input in the middle is off
  (the stream holds more titles than channels, and the reader takes the first
  ones); and whether v11 to v14 or v16 to v19 exist.
* The `IncMap` stream (empty in all files) and the settings streams of v29
  files (display scales, hardware channel map, Data Pad) are not read. A v29
  file with calculated channels has not been seen; when one turns up,
  `Settings/ChannelSettings` is the place to look for their definitions.
* Of the LabChart for Mac settings (`CALCULATED_CHANNELS.md` §1): the RMS
  window length, the Integral extension's source and reset mode, the
  spirometry dead-space volume and the option behind the Spirometry Flow
  zero correction are not decoded; the data gives them instead.

## 8. Evidence

* **Map grammar and block index**: all 13 files parse sequentially to the last
  byte; every block-index offset equals the position found by walking the
  `Blocks_0` chain (141,056 sub-blocks); decoded min/max of every block equals
  the stored value (int16 exactly, float32 within 1e-6 relative).
* **int16 decoding and units**: sample-exact against five LabChart text exports
  (81,250 + 50,000 samples, two v29 files, several records) for the
  mouth-pressure channel in converted units, up to one scale factor for the
  flow channel (exported in L/s), and against the MATLAB export below for
  five EMG channels (counts).
* **float32 decoding and units**: sample-exact against two LabChart MATLAB
  exports (2 × 125,400 samples) of a 2016 recording for the arithmetic
  channel Pdi (conversion on) and three RMS channels (conversion off); the
  export window was located by matching the raw EMG counts.
* **PackBits 128**: the 10 int16 blocks decoded 129 bytes short of the 34,000
  expected are exactly those containing a `80` header; treating it as a
  129-run gives 34,000 bytes and the stored min/max.
* **Comments**: comment times coincide with the export window boundaries
  (e.g. a comment at 1884.000 s vs. an export ending at 1884.019 s).
* **Container**: parsed and walked on files of both format versions; every
  stream chain is contiguous and `size` matches the content.
* **Video**: 27 entries in two files; the file names exist in the `movies`
  folders (except the `.tmp` one), `stop − start` tracks the record
  durations, `offset − (start − video_start)` is constant (0.17 s) and is the
  camera delay measured before the recording, per the author of the files.
* **Channels below the tick rate**: one file, described by the user who
  reported it (GitHub issue #1), who read it in this layout and found every
  channel's sample count equal to LabChart's EDF export and its values equal
  up to the export's rounding. Here only synthetic round trips, with the
  blocks of their own in two places of the chain
  (`synth.write_synthetic(slow_placement=)`: after the record block in which
  they fill up, or before the record's first block; `tests/test_slow_channels.py`),
  and the fuzzing of §9.1.
* **Channels left out of a record**: 11 LabChart for Windows recordings with
  inactive slots (and channels below the tick rate), described by the
  contributor who read them (GitHub pull request #2): all of them open, every
  sample equals an earlier implementation of the same reading, and one block of
  one file agrees with LabChart's own text export to within 5e-6 on every
  channel it stores. The recordings are clinical and cannot be shared. Here only
  synthetic round trips (`synth.SynthRecord.slots`,
  `tests/test_channel_slots.py`) and the fuzzing of §9.1.
* **The older formats v10 and v15**: three recordings, read by the contributor
  who described them (GitHub pull request #3) and compared with the same files
  re-saved by LabChart 8 as v29: the `Blocks_0` streams are byte-identical, and
  records, channels, comments and the CSV export of every record are the same.
  That checks the container, the sample data, the units conversion and the
  comments against LabChart itself, for the version of the reader submitted
  there; the checks of §3.8 were added afterwards. Here only synthetic round
  trips (`synth.build_old_container`, `synth.build_old_map_stream`;
  `tests/test_v10.py`) and the fuzzing of §9.1.
* **Calculated channels**: on the longest record of each of the eleven 2016
  files, every float32 channel is reproduced from the other channels by a
  standard calculation, exactly or within half a count of the raw inputs
  (`tests/test_integration_samples.py`); the Spirometry Volume rule was
  checked on every record of three files (44 records) and the Spirometry
  Flow zero correction likewise. The definitions read from the Mac settings
  and templates of the study (`adichtion macsettings`) agree with the
  numerical result wherever both exist.

## 9. Damaged files and very large files

### 9.1 What the reader promises

A file that is damaged, cut short or not an ADInstruments file at all makes the
reader raise a subclass of `adichtion.AdichtionError` (itself a `ValueError`),
never an `IndexError`, `struct.error`, numpy error or `MemoryError` from deep
inside a decoder. An undamaged file reads back exactly. A damaged file that
still opens may give wrong sample values (the damage was not detectable from
the file's own structure); `adichtion check` finds those through the stored
min/max (§3.3). This is tested, not assumed: `tests/test_fuzz.py` mutates
synthetic documents of every layout (v29, v26, the legacy layout, a fragmented
container, the older formats v10 and v15, a file with channels below the tick
rate, one whose records leave channels out and a LabChart for Mac document) with
bit flips, truncation, zeroed
and 0xFF runs, swapped runs and extreme values in header and length fields,
reads every channel of every record and the block min/max, and requires the
result within 20 s and 256 MiB of allocation. The quick run (150 cases plus
fixed sweeps) is part of `pytest -q`; `--runslow` adds 3000 random cases.

### 9.2 Where damage is detected

| part of the file | detected by | error |
|---|---|---|
| header: magic, cluster size (2^8 to 2^20), header size (512 up to the file size) | `AdichtContainer` | `AdichtFormatError` |
| cluster map: a link or the first map page outside the file | `map_entry`, `cluster` | `AdichtFormatError` |
| directory: a table entry outside the file | ignored: the entry is not a table (as before) | |
| `Map`/`Blocks_0` missing from the directory | `AdichtFile` | `AdichtFormatError` |
| Map stream grammar | `parse_chart_data` (falls back to the scan of §3 where the grammar fails) | `ChartDataError` |
| Map stream of an older format (§3.8): no block header, a tick rate or units conversion that changes within a record, comments that cannot be read | `parse_v10` | `ChartDataError` |
| an older format: a block header missed, or one with another tick count than its samples | `AdichtFile` at opening | `AdichtFormatError`, `BlocksFormatError` |
| a channel below the tick rate whose rate, tick count or block index does not fit its record (§4.4) | `parse_chart_data` | `ChartDataError` |
| block index points outside `Blocks_0` or at no sub-block header (`n`, `−n`) | `AdichtFile` at opening | `BlocksFormatError` |
| a sub-block's sample count is negative or does not fit its block's ticks | `AdichtFile` and `SubBlockIndex` at opening | `BlocksFormatError` |
| a block of a channel below the tick rate holding another number of samples than its block index entry counts | `SubBlockIndex` at opening | `BlocksFormatError` |
| a file with channels below the tick rate (§4.4) or left out of a record (§3.4) whose Map stream the grammar cannot read | the scan: sub-blocks that do not divide over the record blocks, or that give another number of channels than the header lists | `BlocksFormatError`, `ChartDataError`; where they give the listed number, not detected: the samples can be read wrongly |
| a packed body too small for its sample count (PackBits expands at most 2 bytes into 129) | decoding the block, before allocating | `BlocksFormatError` |
| bit planes or an unpacked body too short for the sample count | decoding the block | `BlocksFormatError` |
| a body whose PackBits stream is short but whose planes still fit | not detected: the missing planes read as zero; `check` sees the min/max differ | |
| LabChart for Mac: table of contents, a chunk reaching past the end of the file | `MacResFile` | `MacChartError` |
| LabChart for Mac: any field that points past its chunk or holds an impossible value | `read_mac_document` | `MacFormatError` |
| a file shortened after it was opened | `AdichtFile.decode_block` | `AdichtFormatError` |

A container keeps its cluster map in the last clusters of the file (§1.3), so
a `.adicht` file that is cut short loses the map and cannot be opened at all,
however much of the sample data is still there. A damaged sub-block header, by
contrast, stops only the file's opening, not the decoding of the other blocks:
`adichtion check` then reports, record by record, how many blocks still read.

### 9.3 `adichtion check` on a damaged file

`check` ends with `VERDICT: match`, `MISMATCH` (a block decodes, but not to the
min/max stored for it) or `DAMAGED` (exit code 1 for both of the last two). It
stops earlier, with exit code 1 and no verdict, when the file cannot be read at
all from the disk, when its Map stream was read by the scan (nothing to check
against) or when the block index and the `Blocks_0` chain disagree; a chain
that cannot be walked at all counts as `DAMAGED`. For a v10 file (§3.8) the last
line is `VERDICT: readable, not compared` (exit code 0): every block decodes and
lies where the Map stream says, but the file stores no min/max to compare the
samples with. For
`DAMAGED` it prints what is wrong, the part of the file (container, Map stream,
sample data, LabChart for Mac structure) and, when the file cannot be opened,
for every record how many of its blocks read in every channel and where the
first unreadable one starts (a block of a channel below the tick rate that
does not read makes every record block it overlaps unreadable), for example:

    DAMAGED: the file cannot be opened: block index of record 1 channel 1 block 2 points at offset 94332, which holds no sub-block header
      where: the sample data (the Blocks_0 stream)
      record 1: 2 of 3 blocks readable in every channel; the first unreadable block is block 2 at 16.000 s
      record 2: 1 of 1 blocks readable in every channel
    VERDICT: DAMAGED

A block that fails only when it is decoded is named with its time span, and the
other blocks are still checked. `check` decodes every block once without
keeping it in the block cache.

### 9.4 Very large files

Measured 2026-11-03 on Linux (Python 3.11, 4 cores, 15 GB RAM) on a synthetic
v29 file of 2.21 GB (`synth.write_large_synthetic`: 4 int16 channels at
1 kHz, 2 records, 38,088 storage blocks, 3.5 days of recording per record).
Every number is one run; "anonymous" is the memory the process itself
allocated (`RssAnon`), as opposed to pages of the mapped file, which the
operating system can drop at any time.

| operation | time | peak resident memory |
|---|---|---|
| open (warm file cache / cold) | 1.6 s / 2.9 s | 2.2 GB, of which 106 MiB anonymous |
| open, a 220 MB file of the same kind | 0.1 s | 246 MB, of which 23 MiB anonymous |
| read 10 minutes of one channel | 1.3 s (process total) | 2.2 GB, 126 MiB anonymous |
| block table of one channel (whole file) | 1.4 s (process total) | 2.2 GB |
| `adichtion export` of 1 hour, 4 channels, CSV | 6.1 s | 2.5 GB |
| `adichtion check` (152,352 sub-blocks), before / after this change | 120 s / 106 s | 3.4 GB / 2.4 GB (the block cache) |
| viewer curves (`adichtion bench`): whole file, coarse / detail, cold | 35 ms / 34 ms | |
| viewer curves, 10 minutes / 60 s / 5 s, detail, cold | 270 ms / 156 ms / 154 ms | |
| viewer, 20 pan and 10 zoom steps (`bench --pan`, offscreen) | 88 / 78 ms per step | 2.5 GB |

The sample data is read through the file's mapping (`AdichtFile.zero_copy`),
so it never becomes memory of the process; what grows with the file is the
block index (one object per sub-block, about 4 % of the file size). Opening
touches every sub-block header once; on a cold cache the operating system's
read-ahead then pulls in the whole file (2.0 GB for 2.4 MB of headers). Telling
it the access is random (`madvise(MADV_RANDOM)`) cut that to 619 MB but made
the cold open slower (6.8 s against 2.9 s) and was not kept. The viewer never
draws more than about 9,600 points per curve at any zoom level: whole-file and
long views come from the stored block min/max, shorter ones from min/max
envelopes of the decoded blocks (`ui/lod.py`); the exported data is always the
decoded samples. A container whose `Blocks_0` stream is not one contiguous
run of clusters (fragmented, §1.3; not seen in a real file) is copied into
memory instead, and then costs its full size.

In a file whose channels are all sampled below the tick rate no sample data
counts the record's ticks, so a record's tick count is limited only by its
block list (§3.3: at most 16000 ticks per 16-byte entry). Reading such a
channel costs memory for its own samples only, but a table that up-samples it
to the tick rate (an export of channels at two rates below it) takes 8 bytes
per tick for the time and for every channel.
