# Proposal: source execution in the Downloader (2026-11-27)

**Status (2026-11-29):** implemented and **published**: Downloader 0.2.0 (`sandwich.local` serial 6, for host 1.3.0) and 0.2.1/0.2.2 in source, with **0.2.2 published** in serial 7 (for host 1.4.0; `>=1.4.0 <2`). The restored profile still has 0.1.1 from `sandwich.starter`: nothing newer is **installed**. Section 11 of the core design holds the review corrections, section 12 what was implemented and exercised, and section 14 the duty matrix after the modularity closure. **The next step is proposed in** `research/DOWNLOADER-ROADMAP-RESILIENT-STREAMING-2026-11-29.md` (core repo): resilient cached streaming as Downloader 0.3.0 (host 1.5.0, plus one narrow engine call).

**Full design:** in the core repo, `research/SOURCE-EXECUTION-DESIGN-2026-11-27.md`. It covers the contracts, SourceRequest schema, streams, save jobs, compatibility, first slice and hard choices. This page is the chip-side summary.

## Implemented and published vs next

| | Downloader 0.1.1 (published; installed in the restored profile) | Downloader 0.2.x (implemented; 0.2.0 published serial 6, 0.2.2 published serial 7) |
|---|---|---|
| **Provides** | `cinema.datasets/1` | the same, **plus** `cinema.source-execution/1` (stream sessions and save jobs) and `cinema.source-handlers/1` (the built-in `https` handler) |
| **Consumes** | `cinema.transfer/1` (kind `dataset`) | the same, **plus** `cinema.media-transfer/1` (new core IO, own pool), `cinema.source-handlers/1` (optional, any number) and `cinema.media-provider/2` (optional, to refresh an expired link from the same provider) |
| **Capabilities** | `services`, `storage`, `transfer` | the same, **plus** `media-transfer`; 0.2.2 also `backend.reads`, `ui.surfaces`, `sources.actions` (its Save row action and Saves page) |
| **Data** | declared small datasets, at most 12 MiB, last-good generations in the consumer's own folder | media streams (no bytes pass through the Downloader for https) and user saves into a user-granted destination, with partial files and atomic completion |
| **Host** | `>=1.2.1 <2` | 0.2.0: `>=1.3.0 <2`; 0.2.2: `>=1.4.0 <2` |

**Dataset behaviour stays exactly as in 0.1.1:**
- the same contract, code path (`backend.py` dataset jobs), back-off, the 2-at-once limit and conformance section;
- long-lived streams and saves never enter the small-file last-good contract or its transfer pool.

## Responsibilities

**Content chips (Anime, the video template, any provider):**
- discover and list sources;
- resolve their own scheme, for example Anime's hash → Accounts `debrid_resolve` → links;
- hand off a `resolve` answer as today, or (minor 1) a structured `request`.
- They never import the Downloader, and need not change at all for the first slice.

**Downloader:**
- interprets and executes a SourceRequest through replaceable handlers;
- streams: probe, readiness, refresh, session lease and release;
- saves: queue, retries, pause/resume/cancel, restart recovery;
- the same-content check on every refresh, so a different file is never delivered.

**Handlers (`cinema.source-handlers/1`):**
- found by contract, never by chip ID;
- negotiation through `describe()` (accepts, intents, features, requires_relay);
- no match → `unsupported {need}`.
- The built-in handler is `https`. Later handlers would be HLS, a generic `debrid-hash` interpreter over Accounts' read-only queries, and torrent (reserved, not built).

**Accounts:**
- keeps every credential and service adapter;
- the Downloader may consume its public read-only queries (`debrid_availability`, `debrid_resolve`);
- acquisition (cloud writes) is a separate future operation group, never used as an implicit fallback.

**Core:**
- neutral IO (`cinema.media-transfer/1`: probe, ranged reads, destination grants, atomic rename);
- enforcement (https, budgets, header allowlist);
- the playback session and handoff to the player.

**Player (Kodi engine):** demux, decode, render, seek.

## First slice (implemented as 0.2.0, corrected in 0.2.1/0.2.2)

**Scope:** a direct https source for both Play and Save, through the Downloader.
- **Consumers:** the offline proof provider and the video template, with no change to either. Anime passes through the same compatibility wrap, also with no change.
- **Not needed:** a relay, an engine change, an Accounts change or a torrent transport.

**Chip-side files (as written):**
- `chips/cinema.downloader/execution.py` (new);
- `backend.py` (provide the two new contracts beside the datasets contract);
- `manifest.json` (0.2.0, capability, consumes, host);
- fixtures and the README;
- `starter/stable.json`;
- the conformance section in core's `engine/chip_conformance.py`.

The acceptance list is section 8.2 of the design.

## Deferred (future feature only)

**Chapter-aware sparse range cache** for faster chapter and seek thumbnails: not designed in detail and not implemented. See the core design's section 13.1.
- **Who does what:** consumers state timeline targets; a demux reader maps them to keyframe and container byte ranges; the Downloader would cache generic bounded ranges of one representation.
- **Order and keys:** visible points come first, then their neighbours; playback has priority, and a change of view cancels.
- **Never:** the cache is keyed by the actual representation and its validators, and the active player is never seeked.
- **Today:** the direct-play path neither relays nor caches player bytes. The resilient cached-streaming slice (core roadmap of 2026-11-29) adds a RAM interval store; chapter consumers stay deferred and would be low-priority readers of that store.