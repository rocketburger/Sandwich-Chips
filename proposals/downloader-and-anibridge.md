# Proposal: `cinema.downloader` and AniBridge 0.3.0 (chip side, 2026-11-24)

**Status: PROPOSED, not implemented.**
- No chip in `chips/` is changed by this proposal.
- AniBridge 0.2.0 stays on metadata api 1.

The core half (contracts, grants, core changes, decisions H1-H5) is Sandwich core's
`research/DOWNLOADER-DESIGN-2026-11-24.md`. This file states only what the chips would own.

## `cinema.downloader` 0.1.0 (optional extension chip)

**Manifest:**
- `type: extension`, with a backend;
- capabilities `services` and `transfer`;
- `provides: [{"contract": "cinema.datasets", "major": 1}]`;
- `consumes: [{"contract": "cinema.transfer", "major": 1}]`;
- `data: {bytes}` for its schedule;
- no `chip.network`: it reaches nothing itself, and core performs every transfer under the grantor's declared hosts.

**It owns:**
- **The schedule:** per grantor+fetch, from `meta.fetched` and the consumer's `max_age_s`, kept in its own storage
  across restarts.
- **Deduplication:** one transfer per grantor+fetch; concurrent `ensure` calls share it.
- **Retries:** 60 s doubled, at most 1 h (today's Dataset policy, moved here, unchanged); a `retry_after` from a
  failure is honoured.
- **Priority:** `open` before `background`, and at most 2 transfers at once overall.
- **Progress** for `status`, and the explicit `refresh`.
- **Publication:** `transfer.publish` once staged. If the grantor refuses its validation, that is a failure with
  back-off.

**It never:**
- reads, opens or interprets a result (it has no path);
- names a consumer;
- holds a grant beyond the grantor's activation (`invalid_grant` ends its schedule for that grant until the next
  `ensure`).

**Its conformance (a new kit role, `service:cinema.datasets`), with core's transfer seam answered from fixtures:**
- ensure, dedup and back-off;
- `refresh` deduplicated;
- `stop()` cancels running transfers with nothing published;
- a revoked grant is refused;
- no path or URL in any answer.

**Later and separate:**
- `cinema.downloads/1`, user jobs, needs the user-folder permission (decision H5);
- a torrent transport would be another chip and another contract;
- neither is designed here.

## AniBridge 0.3.0

**Manifest:**
- api 2, `implements` `identity`;
- `ids: ["anilist", "mal"]`;
- `fetches.mappings`: today's dataset URL, hosts and `max_bytes`, `kind: dataset`;
- `consumes: [{"contract": "cinema.datasets", "major": 1}]`;
- `chip.network`: the three hosts;
- requires host `>=1.2 <2`.

**Code:**
- `identity(query, host)` asks `ensure(host.grant('mappings'), max_age_s=86400)` (non-blocking), then reads
  `host.fetched('mappings')`.
- With no file, it answers `none`/`unavailable`, and Cinema shows the state: `needs` (no provider), `preparing` or
  `failed`.
- Indexes go in `host.files`. `validate_fetch` is today's `validate_dataset`.
- Unchanged: the lookup, normalization, typed relations and episode ranges.

**Acceptance:**
- the same recorded mappings file through 0.2.0 (api 1) and 0.3.0 gives identical relations and episode
  correspondence for every fixture query;
- the api 1 file is adopted, with no re-download;
- the provider missing, off, failed or removed gives explicit states, and answers continue from an existing file;
- rollback to 0.2.0 works.

## Delivery

After core's stage (host 1.2) is reviewed and built, one starter serial adds `cinema.downloader` 0.1.0 and pins
AniBridge 0.3.0. Older hosts list both as incompatible and keep AniBridge 0.2.0.
