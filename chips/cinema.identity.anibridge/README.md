# AniBridge identity mappings for Cinema

A metadata chip that answers typed cross-service relations (work, installment, item) for an anime title by its exact
AniList or MyAnimeList id, from AniBridge's open mappings dataset (MIT; see NOTICE.md). It is off until you turn it on.

It is **metadata api 2** (0.3.0; api 1 until 0.2.0). It implements the `identity` operation of
`contracts/cinema.metadata/1.json` as `identity(query, host)`.

**0.4.0** adds `entries` and needs host 1.16.0: which AniList and MyAnimeList entries one exact TMDB film or show is, with the season and
the plain episode ranges the dataset states. They are the same mappings, found by their TMDB side; none is inferred. Movies & TV uses it
to tell an anime tracker what was finished. `identity` answers are unchanged and are still for display only.

**0.5.0** (host 1.17.0) reads more of what the dataset states, for `entries` only:
- **Open ranges** (`"1156-": "1156-"`), written to 9999, and targets in several parts (`"1-9": "10-12,15-20"`).
- **Joined and split episodes** (`"1-50": "1-25|2"`). A season episode that holds several of the entry's says so (`spans`); one that is
  only a part of an entry's episode is named as that (`parts`) and finishes nothing. The project's README describes the sign of `|n` the
  other way round from its data, so the finer side is taken from the two counts. Counts that do not fit are not answered.
- **A film named by its IMDb id only**, when the caller gives that id. **A show named by its TVDB id only** is `listed`: it is anime, but
  TVDB numbers seasons in its own way, so no entry is named for a TMDB season.

## Where its data comes from

It never downloads anything itself.

- **Its declared fetch:** its manifest declares one fetch, `mappings`: the release URL, its three GitHub hosts (also in
  `chip.network`) and 12 MiB, kind `dataset`. It consumes `cinema.datasets` 1.
- **On a lookup:** it asks whichever chip provides `cinema.datasets` 1 (the Downloader, for example; none is named) to
  keep that fetch at most a day old. It passes a grant from Cinema for exactly that fetch, and never waits for the
  download.
- **Its answers** come from its own last good copy (`host.fetched`), which is its own, with or without a provider.
- **Without a provider,** it keeps answering from that copy. With no copy at all, a lookup fails (retried), never
  `none`, and Settings says what is missing.
- **Before a copy is published,** Cinema runs its `validate_fetch`:
  - the whole payload must parse, state schema v3, and index at least 1000 sources;
  - its index is written into the staged folder, so it becomes visible only together with that copy.
- **From 0.2.0:** Cinema adopts the 0.2.0 copy (size, sha256, the same URL, this version's check) without a download,
  and keeps the 0.2.0 files, so going back to 0.2.0 still works.

The answers are those of 0.2.0: Sandwich-Chips' `tests/test_downloader_anibridge.py` compares every query over the
same recorded mappings with 0.2.0, frozen in `tests/frozen/`.

## Conformance

From the core folder:

```
python engine/chip_conformance.py <this folder>
```

- `fixtures/responses.json` holds a synthetic v3 dataset (invented ids, over the chip's 1000-source minimum), keyed by
  the fetch's URL.
- The kit publishes it the way a refresh provider would: staged, this chip's `validate_fetch`, then the commit.
- `fixtures/cases.json` lists each call and the contract outcome it must give. The first lookup, before anything is
  published, fails; the rest expect the copy.

## Checklist

- [x] **Ids only.** It reads only the `anilist` and `mal` ids it declares, and only mappings whose source is that id;
      never a title, never a reverse edge.
- [x] **Every fact has a source.** Every relation is one the dataset states, and the answer names the generation and
      digest it came from (`revision`); Cinema names the chip as the source.
- [x] **`none` only for real absence.** `no_record` only when the whole validated copy has no unambiguous mapping for
      the id; no copy yet is a failure (retried), never `none`.
- [x] **Budget declared.** `identity`: 30 s (lookups are local; the download is never waited for).
- [x] **Pace declared.** It makes no request of its own (`pace` 1 a second is declared for the kit); its refresh is the
      provider's, at most daily.
- [x] **Declared dependencies.** It consumes `cinema.datasets` 1 and declares its one fetch; it names no provider.
- [x] **Nothing kept from a withdrawn activation.** Its index is kept in `host.local` (gone with the activation) and,
      on disk, only in its committed derived folder; the module keeps no global state.
- [x] **No presentation.** Ids and plain episode ranges only.
