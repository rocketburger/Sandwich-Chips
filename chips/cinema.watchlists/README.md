# Watchlists (cinema.watchlists)

Browse your lists from services connected in Accounts & Services, follow a series, see which list service suits a
title, report what you finish to the trackers you choose (none until you do), and, when an episode of a followed series starts, announce what comes next (signal
`cinema.next-episode` 1). It provides `cinema.watchlists` majors 1 and 2 (major 2 through the core's
`cinema_watchlists_contract.Over1`).

## Where it is reported (`trackers.py`, `policy.py`, 0.18.0)

- **Discovery:** the installed trackers come from Cinema's `cinema.tracking-directory` 1, what each takes now from its running
  account provider. This chip names no tracker, service or scope. Core's `docs/sdk/TRACKERS.md` has the contract and the states.
- **Choice:** per scope, in the settings of the extension that presents it: one tracker, several, or None. One title can have
  its own. Bound to the account connected then. Finding or connecting a tracker chooses nothing.
- **A chosen tracker that cannot be used** keeps its choice and says why. Off, removed, read-only: nothing is queued for it.
  Signed out or unreachable: what is finished waits for that account. Nothing is ever sent to another tracker instead.
- **Rules from before 0.18.0** still apply, shown as "Your earlier rule", until a choice is made for that scope. They
  reach no other tracker or account than they did.

- **An item another catalogue names (0.19.0):** a tracker that keeps a number is told by the reference's `counterpart` (the entry and
  episode an explicit mapping states it is) when the reference has no id of that tracker's own. Otherwise it is not reported.
- **Specials (0.20.0)** are reported to such a tracker as any other episode: the number is the one in the exact entry named. A counterpart
  with `first` counts each episode from there.

## Plays (`plays.py`, 0.18.0)

- For a tracker that keeps a history: one play per viewing, one film or episode at a time, named by its exact id.
- The same item finished again within 4 hours is the same viewing. The history is read before a write.
- A lost answer is never sent again by itself: the history is read after 1, 5, 30 and 120 minutes, then Lists, Sync asks.
- **Catch-up (0.21.0):** by itself, when Cinema starts, when a tracker is chosen and once a day. Each film or episode finished here that
  goes to this tracker is looked for in its history from then on; a missing one is added at the time it was watched (50 compared a look,
  then the next). A viewing that was there or was sent once is left alone afterwards, so removing it there stands. Older records without
  the exact id are asked of the video extension that has them, else named as left out.

## Progress (`sync.py`)

- **Opt-in:** per tracker, bound to the account connected when it is chosen, and only titles whose destination is that
  tracker. Accounts holds the token and the requests; this chip sees an opaque account binding.
- **What is sent:** the entry's progress, raised along an unbroken run of finished episodes. Never lowered, never another
  status by itself except Watching for a title not on the list or planned. An episode finished out of order waits for the ones between,
  at most until the next catch-up.
- **Queue:** kept in this chip's storage (`queue`), one item per title, saved before each write. Titles are read together
  (10 at once), then written one by one, 2.1 s apart; a stated Retry-After is kept in full. An answer that never came is
  read again before anything is sent again.
- **Your edits stand:** a lowered count, a rewatch or a removed entry is a reset; earlier episodes no longer count. An
  edit made after watching is asked about.
- **Catch-up (0.21.0):** by itself, at the same moments as for plays: the count goes to the last episode finished here, also over ones
  not recorded. Left to the user in Lists, Sync: a paused, dropped or completed title, and what was finished before they switched to
  another account. What they chose not to send is not brought back. A reason is given for each title left out.
- **Out of reach:** the last in-progress list is kept in this chip's disposable cache, by account, and shown (marked as kept)
  while the service cannot be reached, so Continue watching still follows what is finished here.
- **Not done:** an entry is not set to Completed at its last episode; AniList does not document doing so by itself.

Tests: core `tests/test_tracker_choice.py`, `tests/test_progress_sync.py` and `tests/watchlists-sync-ui.test.mjs`.

## Conformance

```
python engine/chip_conformance.py <this folder>
```

Roles: `service:cinema.watchlists`, `backend`, `page`, `signals`. Fixtures (synthetic values only):

| File | What it holds |
|---|---|
| `fixtures/storage.json` | one stored follow (synthetic series `anilist:810001`, followed with `conformance-anime`) |
| `fixtures/peers.json` | a stand-in `cinema.media-provider` 2 (`conformance-anime`) whose detail states the followed series: season 1 finished, season 2 with 6 of 12 aired |
| `fixtures/services.json` | major 2 cases with Accounts absent: `services`, `follows`, `following` (ok); `lists` of an undeclared service, `following` page 0, `follow` without ids (refused/invalid_request) |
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
