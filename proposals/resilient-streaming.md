# Proposal: resilient cached streaming in the Downloader (0.3.0; 2026-11-29)

**Status:** design only, for review. Nothing is implemented. The full design (the roadmap, the engine grounding, the APIs, acceptance) is in the core repo: `research/DOWNLOADER-ROADMAP-RESILIENT-STREAMING-2026-11-29.md`.

## What the Downloader would own

- **Stream mode:** choosing `cached` or `delegate` (today's bare-address delegation) for the `https` handler. `cached` applies only when core says `cinema.player-resource/1` `describe().session_capture` is true.
- **The stream session:**
  - identity: the exact representation (selected path and size, plus the origin's strong validator);
  - demand generations: a seek starts one; small tail or head reads count as metadata;
  - release on core's `release`, owner gone or turn-off.
- **A RAM interval store:**
  - committed spans, and missing spans fetched single-flight;
  - accounting that includes in-flight buffers;
  - `memory_max` (a preference; default 256 MiB), a rewind window and a metadata allowance.
  - Consumed bytes never reach disk.
- **A scheduler:**
  - priority: the waiting read first, then the nearest hole, then contiguous usable coverage ahead;
  - request sizes from 1 MiB, doubling up to 8 MiB when stable;
  - reconnect at the first missing byte, with Retry-After;
  - reacquire on expiry through the provider, accepted only with the same size and strong validator, else an honest failure (nothing spliced).
- **The reader** it publishes to core's connector: `read(offset, max, deadline)`.

## What it would not own

- **Core:** the loopback listener and token, exact Range serving, honest early close, lifetimes, range IO with validator checks, and its network rules.
- **The engine:** owned capture of the session resource.
- **Accounts:** credentials and service policy. The provider: reacquire.
- **The skin:** drawing.
- **Saves and datasets:** they keep their own paths and pools.

## Versions

- **Requires:** host `>=1.5.0 <2` (capability `player-resource`; `cinema.media-transfer/1` minor 1). 0.2.2 stays the version for host 1.4.0.
- **Without the engine call:** the host offers no session capture, and Play stays today's delegation.

## Later (separate)

- adaptive parallel ranges;
- shared fetches with saves;
- suffix rescue and hedges;
- disk spill with write and space allowances;
- node mode;
- HLS and context;
- torrents;
- chapter-thumbnail consumers.
