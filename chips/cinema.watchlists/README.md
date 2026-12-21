# Watchlists (cinema.watchlists)

Browse your lists from services connected in Accounts & Services, follow a series, see which list service suits a
title, send the episodes you finish to that service when you turn sync on (Lists, Sync; Off by default), and, when an episode of a followed series starts, announce what comes next (signal
`cinema.next-episode` 1). It provides `cinema.watchlists` majors 1 and 2 (major 2 through the core's
`cinema_watchlists_contract.Over1`).

## Progress sync (`sync.py`)

- **Opt-in:** per service, bound to the account connected when it is turned on, and only titles whose destination is that
  service. Accounts holds the token and the requests; this chip sees an opaque account binding.
- **What is sent:** the entry's progress, raised along an unbroken run of finished episodes. Never lowered, never another
  status by itself except Watching for a title not on the list. An episode finished out of order waits.
- **Queue:** kept in this chip's storage (`queue`), one item per title, saved before each write. Titles are read together
  (10 at once), then written one by one, 2.1 s apart; a stated Retry-After is kept in full. An answer that never came is
  read again before anything is sent again.
- **Your edits stand:** a lowered count, a rewatch or a removed entry is a reset; earlier episodes no longer count. An
  edit made after watching is asked about.
- **Earlier episodes:** previewed on request with a reason for each title left out; only the rows chosen are sent.
- **Out of reach:** the last in-progress list is kept in this chip's disposable cache, by account, and shown (marked as kept)
  while the service cannot be reached, so Continue watching still follows what is finished here.
- **Not done:** an entry is not set to Completed at its last episode; AniList does not document doing so by itself.

Tests: core `tests/test_progress_sync.py` and `tests/watchlists-sync-ui.test.mjs`.

## Conformance

```
python engine/chip_conformance.py <this folder>
```

Roles: `service:cinema.watchlists`, `backend`, `page`, `signals`. Fixtures (synthetic values only):

| File | What it holds |
|---|---|
| `fixtures/storage.json` | one stored follow (synthetic series `anilist:810001`, followed with `conformance-anime`) |
| `fixtures/peers.json` | a stand-in `cinema.media-provider` 2 (`conformance-anime`) whose detail states the followed series: season 1 finished, season 2 with 6 of 12 aired |
| `fixtures/services.json` | major 2 cases with Accounts absent: `services`, `follows`, `following` (ok); `lists` of Trakt (refused/not_supported, not_available); `lists` of an undeclared service, `following` page 0, `follow` without ids (refused/invalid_request) |
| `fixtures/reads.json` | the `sync` read with Accounts absent: nothing to turn on, and turning it on refused |
| `fixtures/signals.json` | episode 3 of season 2 starts: episode 4 of season 2 is announced; a repeat of the same request and an unfollowed series announce nothing (see its `about`: the kit cannot assert absence) |

Major 1 is checked for declaration and withdrawal only (no contract file). No major 2 operation takes a cancel, so
no case is made already cancelled.

## Checklist

- [x] **Ids only.** Follows, bindings and local progress are keyed by stated ids (`work_key`); the next episode is placed
      by the installment's ids in the provider's work, never by its title.
- [x] **Every fact has a source.** List entries carry `provenance` (`service:<id>`); a next episode names the provider
      it was read from and `basis: followed`.
- [x] **`none` only for real absence.** A list that could not be read is a refusal with its code (never an empty page);
      `account_lists` says ok / partial / refused; an unread or unplaceable series announces nothing.
- [x] **Budget declared.** Its contract states each operation's budget (`contracts/cinema.watchlists/2.json`); the
      provider read behind an announcement runs in `ctx.spawn`, bounded by `Announcer.READ_S` (12 s), once per request.
- [x] **Pace declared.** It reaches no network service itself: reads and writes go through Accounts; sync's own requests are
      at least 2.1 s apart and stop for a stated Retry-After; known
      services are re-asked at most every 2 s (`Known.REFRESH`).
- [x] **Nothing kept from a withdrawn activation.** State is in `ctx.storage`; an announcement checks `ctx.stopping`
      before emitting; the conformance run sees no task, write, service or emission after `stop()`.
- [x] **No presentation.** The page part draws only through `cinema.surfaces` descriptors; no element, markup or
      stylesheet of its own (no `styles`).
