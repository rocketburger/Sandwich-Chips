# Downloader for Sandwich

An optional chip, off until you turn it on. It does two separate things:
- **Datasets (since 0.1.0):** it keeps the data other chips **declare** fresh, for them. It provides `cinema.datasets/1`.
- **Source execution (since 0.2.0):** it opens the sources you choose for Cinema's player, and saves them into the one folder you allow. It provides `cinema.source-execution/1` and a built-in https handler (`cinema.source-handlers/1`), and does its IO through Cinema's `cinema.media-transfer/1`. It requires Cinema host 1.3.

## Datasets (unchanged since 0.1.1)

- **When it refreshes:** only when a chip that needs a dataset (AniBridge, for example) asks it to keep its copy at most so old.
  - There is one refresh at a time for each chip's fetch, however often that chip asks.
  - It never refreshes a fresh copy, including one Cinema adopted from an earlier version of that chip.
- **Retries:** a failure waits 60 seconds, doubled each time in a row, up to an hour.
  - A service that asks it to slow down (429 or 503 with Retry-After, in seconds or as a date) is never asked again before the time it names, however long.
  - The wait is kept across restarts.
- **At most two** refreshes run at once. They use Cinema's dataset pool, which media saves never share.
- **It never sees the data:**
  - Cinema downloads, only from the addresses the asking chip declares (and lists in its plan).
  - Cinema publishes the copy only after that chip checks it.
  - The copy is that chip's: removing the Downloader leaves it, and the chip keeps answering from it.
- **Off or removed:** refreshes stop at once and nothing half-downloaded is published.

## Source execution (0.2.0)

Content chips (Anime, any video extension) still find sources and work out their own links. The Downloader takes what they hand over, as a structured request, and does the shared work.

### Play

**What happens:**
- Before Play it checks the link with one small request, reading at most one byte, and nothing at all from a server that ignores the range.
- If the source refuses the link, it asks the **same provider** once for the **same file** again.
- A different file is never played; the answer is "the source now offers a different file".
- It then hands the bare link to **Cinema's player**, which does all the decoding, seeking and buffering. The Downloader never relays or buffers the video.
- It holds a "source session" for as long as that playback lasts. Cinema ends it when playback stops, ends, fails or is replaced.

**Not in this version:**
- a relay for the main player;
- sources that need a sign-in, cookie or header sent with the link;
- refreshing a link seamlessly in the middle of playback;
- HLS rewriting;
- torrents.

These are refused honestly, before anything is played.

### Save

**Where files go:** only into the folder you allow: "Cinema saves" in your Videos folder. Cinema itself asks you (the first Save, or Allow on the Downloader's Saves page), and revoking it stops its saves at once.

**The queue:** up to 16 waiting and one saving at a time. Each save can be paused, resumed and cancelled, and shows its progress.

**Resume:**
- A paused or interrupted save continues only when Cinema can prove the file at the source is unchanged: the same validator, the same size and the exact byte range.
- Otherwise it starts again from the beginning and says so on the save. It never joins old and new bytes.

**Retries:** a failure waits 30 seconds, doubled each time in a row, up to 15 minutes and at most 6 times. A service's Retry-After is honoured in full.

**Completion:**
- Cinema checks the size, then moves the file into place **without ever overwriting** a file.
- If the name is taken it uses "Name (2)", "Name (3)", and so on.
- A finished file is yours: removing the Downloader leaves it.

**After a restart:**
- A save continues by itself **only** when its provider can hand the same source back from a durable reference (the optional `reacquire`).
- Otherwise it waits ("Open this title again to continue"), and opening the same file again continues it. Anime and the video template wait.

**What it keeps:** in its own storage it keeps only what was chosen (the file, the title's identity, which provider) and the save's progress. It never keeps the link, a header, a cookie or a credential.

### Handlers

Handlers are found by contract (`cinema.source-handlers/1`), never by chip name:
- another chip's handler that accepts a source is used before the built-in one;
- a source no handler accepts is answered "unsupported".

Accounts keeps every account and credential. Nothing here signs in, adds to a cloud or writes to a list.

## Conformance

From the Sandwich core folder:

```
python engine/chip_conformance.py <this folder>
```

The kit runs it against Cinema's real `cinema.transfer/1` and `cinema.media-transfer/1`. Their network is answered by fixtures only:
- `fixtures/responses.json`: the datasets;
- `fixtures/media.json`: an offline origin for media, which substitutes name resolution and the TLS connection only.

The grants are made for the stand-in consumer of `fixtures/grantor.json`, and `fixtures/services.json` lists each call and the answer it must give.

**Datasets:**
- many `ensure` calls make one transfer;
- the copy is published into the consumer's store;
- a failure is backed off, with no new transfer while it lasts;
- a 429's Retry-After is honoured;
- no answer carries a path or a URL.

**Source execution:**
- `describe` states direct player delivery and no relay;
- a stream opens a ready session with the stated address after a probe that read at most one byte;
- `release` ends it;
- a request with a secret reference is refused before anything is sent;
- a save completes into the granted folder;
- no answer carries a path.

**After `stop()`:** nothing is left running.

The full acceptance suite is in Cinema's `tests/test_source_execution.py`. It covers:
- restart recovery;
- safe resume;
- no-overwrite completion;
- concurrent saves;
- folder revocation;
- datasets refreshing during saves;
- Anime offline.

## Checklist

- [x] **Declared.** It provides `cinema.datasets` 1, `cinema.source-execution` 1 and `cinema.source-handlers` 1.
  - It consumes `cinema.transfer` 1 and `cinema.media-transfer` 1; `cinema.source-handlers` 1 and `cinema.media-provider` 1/2 are optional.
  - It uses the capabilities `services`, `storage`, `transfer` and `media-transfer`.
  - It names no consumer, provider or chip.
- [x] **Never blocks.** `ensure`, `status`, `refresh` and `forget` answer at once. A save's `open` answers its job at once; Play's `open` waits only for the bounded probe and at most one reacquisition.
- [x] **One job per consumer and fetch.** It is keyed on `describe`'s grantor and fetch, never on a grant reference; a new grant of the same consumer (a new activation) takes over the same job.
- [x] **Freshness from the consumer's copy.** `describe` gives the published copy's fetch time and generation: no data, path or URL.
- [x] **Back-off kept.** It is kept in its own storage, and nothing is written once it is stopping.
- [x] **Nothing kept from a withdrawn activation.** Its jobs live in the instance, and its transfers end with it.
- [x] **The same file or nothing.** A refresh, a reacquisition or an attached save must name the selected path and size; otherwise the answer is `content_changed`.
- [x] **No secrets kept.** Saves store no address, header value, cookie or credential.

## 0.7.0 (2026-11-29; SOURCE for review, unpublished; requires host 1.10.0)

Saves on a node the user paired (`nodes.py`, over Cinema's `cinema.paired-nodes/1`; Cinema's docs/sdk/PAIRED-NODES.md):

- **Off by default:** the preference "Saves on a paired node" (`node_saves`) is Off. Off, or without a node choice, every save is local exactly as in 0.6.0, and no node is contacted.
- **Per job, the user's choice:** only a save request whose `core.node` the HOST set (the node, one of its folders, and a single-use ticket made after the user confirmed sending this job's link there) goes to that node.
- **Checked once, pinned:** the link is probed once on this PC, with no reacquisition; a size and a strong ETag are required. Then one grant is submitted.
- **The same operations:** status, list, pause, resume and cancel mirror the node's job. The record keeps no address, header value or ticket.
- **No fallback, no automatic retry:** a refused or unreachable node job is shown as such, never saved here instead, and a local save never moves to a node. After a restart, an unfinished node job shows cancelled (Cinema tells the node to stop it).
- **Pending, honestly:** a cancel the node has not confirmed shows **Stopping** (Cinema keeps asking) until the node ends the job or its grant expires; after a restart too. A job whose node was unpaired before Cinema learned its end shows failed with that reason, never running or saved. The idle runner asks about unfinished node jobs every 2 s, whether or not a page is open.
- **Streams through a node (Off by default, `node_streams`):** a source row offers **Play through a node** only while it is on, Cinema's player can own a session and a node is paired. The host asks which node and confirms that stream's link. The stream is one of this module's ordinary cached sessions (the same scheduler, memory budget, disk policy, Cinema's player connector and frame readers) whose range bytes come from the node (`nodes.NodeRanges`, the same three calls as Cinema's range IO). The link is probed once here; a size, ranges and a strong ETag are required; a source with headers is never sent. No reacquisition and no fallback: a refused link, a changed representation, an unreachable node, expiry or unpairing ends the stream with that reason.
- **Tests:** Cinema's `tests/test_paired_node_tls.py` (Routing) runs this production module against a disposable TLS node on loopback.

## 0.6.0 (2026-11-29; published serial 13, active under alpha de; requires host 1.9.0)

- **Frame readers (Step 4):** the engine's frame reader of a stream this chip keeps, which serves chapter and timeline pictures, reads the SAME buffer through Cinema's connector (`read{purpose: "frame"}`).
  - **What decides the bytes:** the engine's own demuxer and decoder. The container index places each seek, and the decoded frame's own PTS picks the picture.
  - **What the Downloader sees:** byte offsets only, never chapters or times.
- **A side reader:** a frame read never classifies, moves or seeks the player's position, never starts a new generation, and never ends a player's wait.
- **Priority:** its holes are fetched after the player's demand, the player's read-ahead while its reserve is low, and a save's waits.
- **Bounds:**
  - fetches are 1 MiB ranges, at most 64 MiB per session; after that a frame hole answers "not yet" and the engine's own budget ends that frame;
  - what it read is kept a little (2 MiB from each read), sharing the 8 MiB metadata allowance, so the RAM window and the memory budget are unchanged.
- **The same session:** the same representation, validators and lineage as playback; release, failure or a representation change ends frame reads too.
- **Publishing (review F1):** `frame_readers` is declared ONLY when the session is pinned to one representation by a STRONG upstream ETag (every range conditional on it; a change fails the session, never spliced). With no validator, a weak ETag or Last-Modified alone, it is not declared: Cinema then sends no ETag and refuses the tagged frame reader, so frames are honestly unavailable while playback goes on. An engine without the frame reader's tag is refused frames by Cinema, so there is no misread seek.
- **Budget (review F3):** completed AND in-flight frame ranges count against the 64 MiB at every claim (each clamped to what is left), so two workers cannot pass it together. A frame read waiting when it runs out is refused at once.
- **Evidence:** Cinema `tests/test_session_frames.py`, offline with the engine's own FFmpeg 6.0.1 over Cinema's real loopback resource; see Cinema research/SESSION-FRAMES-2026-11-29.md.

## 0.5.0 (2026-11-29; published serial 12, active under alpha dd; requires host 1.8.0)

- **An optional disk reserve, OFF by default.** Two new Settings choices:
  - **Disk reserve per stream:** Off (the default), 1, 2 or 4 GiB (`stream_disk_mb`).
  - **Disk reserve writes per day:** 2, 8 (default) or 32 GiB (`stream_disk_writes_mb`), a separate budget counting every byte written, rewrites included.
  - Both are read when a new cached stream opens. Anything stored that is not a declared choice is Off (or the default budget).
- **Off means zero:** no scratch file is opened and not one byte is written, however much memory evicts.
- **On, memory still comes first:** bytes are fetched into the RAM store as before.
  - **What is written:** only WHOLE 1 MiB blocks ahead of the RAM window, within the disk space beyond it, fetched only when the RAM window is full and the writer can take every block of the range.
  - **History costs nothing extra:** played bytes are never written for history; blocks already on disk stay there as rewind until their slot is needed.
  - **Where:** one core scratch file (`cinema.media-transfer/1` minor 3), with a fixed space (slots reused, never grown past it) and the write budget (core refuses past both).
  - **No second fetch:** a block on disk, or queued for it, is held, never fetched again.
- **Integrity:**
  - each block's sha256 is kept in memory and checked on every read back; a mismatch drops it, and it is fetched again (never served);
  - any disk failure or a revoked scratch turns the reserve off, and the stream goes on from memory and the network;
  - disk bytes are used only by the session that validated them (its exact representation and lineage; nothing crosses sessions).
- **Lifetimes:** the scratch file is deleted when the stream ends (core also deletes it on the module's end and at the next start after a crash). It is never a save and never a visible file. A stream whose player stopped while a save goes on drops its reserve (the reserve serves the player only).
- **Playback priority:** a full writer queue drops a block (counted) instead of making anything wait; disk ranges run after playback's and a save's demand, one at a time.
- **Charging (review S1):** every write is CHARGED in full before it is submitted, whatever then happens: confirmed, short, failed part way, or confirmed after the stream began closing. `written` counts only bytes core confirmed. A failed write turns the reserve off and is never retried.
- **The daily ledger (review S2):** `disk_writes` (`day`, `charged`) in its own storage. The day is the UTC calendar day and never goes backwards (a clock set back keeps the later day).
  - **Write-ahead:** a reserve writes only from allowance granted in 64 MiB steps, each saved in the ledger BEFORE it is given. The ledger therefore never holds less than was written.
  - **Unused allowance:** at a normal close the unused part goes back to the reserve's own day only. A crash keeps it charged (over-, never under-counted), so no number of crashes or concurrent streams passes the day's budget.
  - **Failing closed:** a ledger that cannot be read or saved, or one that is present but malformed (a bad day or charge), means no disk writes (playback goes on from memory). Only a ledger that was never written starts at zero.
  - **Durability:** the ledger is the module's own storage (written aside, then atomically replaced, without fsync). The daily cap holds across PROCESS crashes. After a power loss or an OS crash, the last grants may be lost; no power-loss guarantee is made.
  - **Midnight:** a reserve opened before midnight (UTC) gets nothing from the new day.
- **Not claimed:** these are LOGICAL writes (what the Downloader asked core to write). The drive's own writes (filesystem metadata, the controller's write amplification, paging) are not measured, and no drive-wear figure is promised. After crashes, the ledger's charge can be well above what was written: for example 256 MiB charged for 24 MiB written in a test of 4 crashed streams.
- **Evidence:** Cinema `tests/test_disk_reserve.py` (actual disposable IO through core's real scratch files) and `tests/test_media_scratch.py`; see Cinema research/SSD-RESERVE-2026-11-29.md.

## 0.4.0 (2026-11-29; published serial 11, active under alpha dc; requires host 1.7.0)

**Shared bytes for the SAME representation:** a stream and a save of it fetch each byte from the origin once.
- **The same representation:** BOTH of these must match. Each is necessary; neither is enough alone.
  - **What Cinema chose** (`execution.representation_key`): the provider, Cinema's exact selection and its identity, the declared size, and a strong ETag or Last-Modified.
  - **The same validated source lineage** (`execution.source_lineage`, review R1):
    - a fingerprint, held in memory only and never stored or answered, of the provider, the transport, the exact stated address and the stated request context (headers, secret references);
    - validated by Cinema's IO on that very address: the session's opening probe, or a range a session accepted under its recorded size and validators;
    - a link the session reacquired joins only that way.
  - **A save's existing bytes** count only once its own transfer has validated them under the same lineage in this run.
  - **Matching metadata from another resource is not enough:** a provider's name is NOT an account boundary, and another address or request context is another lineage. Matching title, size, ETag or Last-Modified from another resource never proves the same bytes.
  - **Without proof:** nothing is shared, and each consumer fetches its own, as before.
- **Stream, then save:** the save commits the stream session's held bytes in order to its own partial file, through Cinema's job-owned `write` (cinema.media-transfer/1 minor 2: fsynced, at the durable end, under the session's size and validators).
  - Its holes are fetched by the session's own claims.
  - A partial of another representation is never continued: it starts again, said on the job.
- **Save, then stream:**
  - A stream opening for a save under way takes it over. Cinema's own transfer stops at its durable length, and the save goes on from the stream session.
  - The player is served the save's durable bytes from its partial (Cinema's job-owned `read`), not fetched again.
  - **Bound to one generation (review R2):** each backing read states the file's generation. Once the file holds another representation (a restart, a fresh transfer), Cinema refuses the read, the backing is dropped, and the stream fetches instead.
  - **Late bytes (review R3):** bytes of a backing read still in flight when the session ended, or when its backing was replaced or dropped, are discarded, as late network bytes are.
- **One scheduler, one budget:**
  - the save is a consumer of the session's store with its OWN linear position: it never moves the playback cursor;
  - the player's demand and seeks come first, and its read-ahead too while its ready reserve is low (`SAVE_YIELD`); a save never preempts the player;
  - the same two fetches per stream, the same slots, and the same memory budget, in flight included;
  - a save keeps at most `SAVE_KEEP` (16 MiB) from its position. Bytes evicted before it took them are fetched again and counted (`save_refetched`).
- **Who ends what:**
  - stopping playback ends only the player's reader; a deliberate save keeps the session until it finishes;
  - pause, cancel or a revoked folder end only that save, and the stream plays on;
  - the module's end (owner gone) ends all of it: the job stays, to continue at the next start;
  - if the session ends first (its source changed or failed), the save goes back to Cinema's own transfer, which resumes only under its validators.
- **Not here:** no save, download or grant is ever implied by playback; no disk cache for streams.
- **Evidence (offline, 3.11 and Kodi's 3.8.15):**
  - Cinema's `tests/test_shared_bytes.py` (21 tests): the production Downloader, core's media IO and partial files, and the player connector, with every origin byte counted by offset;
  - `tests/test_downloader_shared_bytes.py` (8 scheduler cases, including gated in-flight backing reads).
  - No native run.
- **Requires Cinema host 1.7.0** (`>=1.7.0 <2`) for minor 2. Hosts 1.6.0 (db) and older list 0.4.0 incompatible and keep 0.3.2 (or 0.3.1).

## 0.3.2 (2026-11-29; requires host 1.6.0)

- **Adaptive parallel ranges, at most two fetches per stream,** through Cinema's existing range IO. It starts with one fetch.
- **When a second fetch starts,** all of these must hold:
  - the representation is pinned (its validator is known);
  - the first fetch was saturated under demand (the player waited, or the usable reserve shrank) over a 1 s window;
  - no hold is in force;
  - a spare slot is free among this Downloader's cached streams (`StreamSlots`). Cinema allows 3 range reads per module; each stream's first fetch has its own slot, so no stream is starved.
- **Judging a second fetch:** by **usable delivery**, meaning how fast the contiguous ready edge advances (bytes beyond a gap never count), once it has completed a range.
  - It must beat one fetch's rate by 25%. Otherwise the stream goes back to one fetch, its speculative rest is cancelled, and a hold starts at 4 s and doubles up to 60 s.
  - A clear loss (below 75%) ends the trial at once.
  - Busy, Retry-After or a network failure means back to one fetch at once.
- **Correctness:**
  - each fetch claims a range that never overlaps a held span or another live claim;
  - every claim is reserved against the SAME per-stream budget (128/256/512 MiB), so held plus reserved bytes stay within it whatever the worker count;
  - a waiting read preempts speculative work;
  - a seek cancels and closes obsolete fetches, and their late bytes are discarded;
  - a refused link is reacquired once for both workers (a revision);
  - Retry-After and back-off are one barrier for both workers that nothing shortens;
  - release closes every fetch, including blocked ones;
  - Cinema's `busy` is backpressure, never a source failure (bounded).
- **Evidence (offline, `tests/test_downloader_parallel_ranges.py`, 9 tests; 3.11 and Kodi's 3.8.15):**
  - **One origin limited to 8 MiB/s per connection,** read as fast as served for 3 s: 46.7 MB against 24.9 MB with one fetch, and the next 24 MiB took 1.59 s against 3.05 s.
  - **One origin limited to 8 MiB/s in total:** 33.3 MB against 33.0 MB with one fetch, after 2 trials and 2 drops back to one.
  - Further cases cover overlap, the budget, two sessions sharing the pool, busy, seek with late completions, tail metadata, concurrent expiry (and a changed validator), the shared barrier, and release while both fetches are blocked.
- **Limits:** no native run; real origins differ from these controlled ones; no hedged duplicate requests.
- **Lifecycle correction (P1 review):** a reacquisition that completes after release changes nothing and restarts nothing.
- **Requires Cinema host 1.6.0** (`>=1.6.0 <2`; 2026-11-29). Two things it relies on:
  - **Host 1.5.1 and later:** a range read blocked in a response body ends within about 50 ms of its close, with one transport owner per fetch (Cinema `research/range-cancellation-2026-11-29/README.md`).
  - **Host 1.6.0's engine** keeps the player waiting through a starved source: the clock pauses and resumes, and a seek during starvation (an index read included) waits and lands on its own target. A released source fails, and only the declared end is an end (Cinema `research/FAR-SEEK-CAUSE-2026-11-29.md`).
  - **Older hosts:** 1.5.1 (alpha da) and 1.5.0 (alpha cz), whose engine cannot wait, list 0.3.2 incompatible at discovery and keep 0.3.1.
  - **Evidence:** one native confirmation, on a 90 s fixture through this exact artifact's files (Chips `7ea88d0`).
  - **Its limits:**
    - an unindexed or damaged-index file seeks by reading forward, and on a slow source that waits as long as delivering everything in between;
    - a packet over 2 MiB that starves mid-packet still waits inside its read;
    - real 4K and live sources are unverified;
    - on any host, a chunked or unknown-length body is still cancelled only at its 10 s read timeout.
- **Also new since the source batch:** a focused test, in which an index read and then a target seek during a hold each preempt speculative work, within two fetches and the memory budget.

## 0.3.1 (2026-11-29; published serial 9)

- **Memory per stream:** a Settings choice (Settings > its options) of **128, 256 or 512 MiB**, default **256 MiB**, which is 0.3.0's fixed budget.
  - It is the existing chip preference machinery: a declared `preferences` entry, kept in its own storage as `stream_memory_mb`.
  - More memory can hold more video ahead of the player. How many seconds that is depends on the video's bitrate, so no duration is promised.
  - The buffer stays in memory. The Downloader does not save it as a file; that is not a claim about the system's paging.
- **When it applies:** read when a new cached stream opens. A stream already playing keeps the budget it opened with.
- **Bad values:** anything stored that is not one of the choices (text, a bool, another number), or an unreadable store, gives the default.
- **Accounting is unchanged:** retained segments plus the range in flight stay within the chosen budget, with the same rewind, metadata, seek and cooldown behaviour.
- Requires host 1.5.0, as 0.3.0.

## 0.3.0 (2026-11-29)

- **Cached streams** (`streaming.py`): when Cinema's player connector can own a session resource (`cinema.player-resource/1`, `describe().session_capture`) and the link answers ranges with a known size, Play is a cached session.
  - **How:** Cinema's player reads a stable loopback resource whose bytes the Downloader fetches ahead of it, through Cinema's range IO (`cinema.media-transfer/1` minor 1), into a RAM store.
  - **Memory:** 256 MiB at most, in-flight included. Consumed bytes outside a 16 MiB rewind window are dropped, and **nothing is written to disk**.
  - **Order:** the read the player waits on comes first, then the nearest hole, then contiguous usable coverage ahead. A seek is a new generation that ends obsolete work; a small read at the other end of the file (an index) does not move playback.
  - **Requests:** they start at 1 MiB and double on clean delivery, up to 8 MiB.
  - **Recovery:**
    - a dropped range resumes at its first missing byte under If-Range, and Retry-After is honoured;
    - an expired link is reacquired from the same provider and used only when the size and strong validator match;
    - without a validator, or with another representation, the session stops honestly and nothing is spliced.
  - **Otherwise,** and with sources that state headers or context, Play is delegated as before.
- The executor's `read` (`cinema.source-execution/1` minor 1) serves Cinema's connector; `release`, turn-off and the end of playback end the session and free its memory.
- **Requires Cinema host 1.5.0** (`>=1.5.0 <2`; capability `player-resource`). Hosts 1.4.0 (cy) and older list it incompatible at discovery; 0.2.2 stays the version for them.
- **Corrections before release (2026-11-29 review, still 0.3.0, unpublished):**
  - **C1:** the store holds non-overlapping segments, so overlapping retention windows no longer duplicate bytes.
  - **C2:** reads no longer copy the whole cache; unchanged retention copies nothing.
  - **C3:** Retry-After and back-off are a monotonic deadline that reads and seeks cannot shorten.
- Owned cached playback also needs the engine's session capture (approved as H1, not yet built). Until an engine offers it, `describe` states `delivery: ["player_direct"]` and Play is delegated.

## 0.2.2 (2026-11-27)

- **Its own page part** (`ui/main.mjs`; capabilities `ui.surfaces`, `backend.reads`, `sources.actions`): **Save** on each video source row, through Cinema's neutral row-action hook (Cinema draws the control; the trusted request is built by Cinema), and its **Saves** page, a semantic surface the active skin draws. Its job states, wording and actions are its own; they were in Cinema's page before. It polls its saves only while that page is open, and everything of it goes when it is turned off.
- **The save folder** stays Cinema's own confirmation (`cinema.sources.destination`): the Downloader asks, it never grants or sees a folder.
- **Support is decided here, by its handlers** (Cinema no longer vetoes a well-formed request before asking). The built-in https handler never takes a stream whose source states headers (the player gets a bare address and could not send them); a save sends them through Cinema's IO. An unsupported request is answered with what no handler met: transport, context or headers.
- Reads `state`, `jobs`, `job` for its page part (fixtures/reads.json).
- **Requires Cinema host 1.4.0** (`>=1.4.0 <2`; the capability `sources.actions` is new in host 1.4.0). A host 1.3.0 (alpha cx) lists it incompatible at discovery and never plans it; 0.2.0 stays the version for host 1.3.0.

## 0.2.1 (2026-11-27)

- A completion Cinema refuses is said for what it is: the folder no longer allowed (failed, said so), or this instance turned off while it completed (nothing published; the transferred file is completed at the next start). 0.2.0 said both as "did not match".
- Cinema host 1.3.0 (from core's correction of the same day) publishes a save only under the Downloader instance that asked and the folder's current grant; a revocation or a turn-off can no longer land a file after it.

## 0.2.0 (2026-11-27)

- Source execution, first slice: direct https Play (source sessions with direct playback delegation) and Save (a queue, pause, resume and cancel, safe resume, no-overwrite completion, restart recovery through a provider's optional reacquire).
- Requires Cinema host 1.3.0 (`cinema.media-transfer/1`).
- Datasets are unchanged.
