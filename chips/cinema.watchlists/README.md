# Watchlists (cinema.watchlists)

Browse your lists from services connected in Accounts & Services (read-only), follow a series, see which list service
suits a title, and, when an episode of a followed series starts, announce what comes next (signal
`cinema.next-episode` 1). It provides `cinema.watchlists` majors 1 and 2 (major 2 through the core's
`cinema_watchlists_contract.Over1`).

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
- [x] **Pace declared.** It reaches no network service itself: list reads go through Accounts, which paces them; known
      services are re-asked at most every 2 s (`Known.REFRESH`).
- [x] **Nothing kept from a withdrawn activation.** State is in `ctx.storage`; an announcement checks `ctx.stopping`
      before emitting; the conformance run sees no task, write, service or emission after `stop()`.
- [x] **No presentation.** The page part draws only through `cinema.surfaces` descriptors; no element, markup or
      stylesheet of its own (no `styles`).
