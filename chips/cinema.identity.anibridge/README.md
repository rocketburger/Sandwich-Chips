# AniBridge identity mappings for Cinema

A metadata chip (`"provides": "identity"`) that answers typed cross-service relations (work, installment, item) for an
anime title by its exact AniList or MyAnimeList id, from AniBridge's open mappings dataset (MIT; see NOTICE.md). Cinema
downloads and validates the dataset (manifest `"dataset"`); the chip reads only that local copy. It is off until you
turn it on.

It is **metadata api 1**: Cinema reads it through `cinema_compat` as the `identity` operation of
`contracts/cinema.metadata/1.json`. The conformance kit reports it `legacy` at best, never api 2 conformant.

**Why it is still api 1 (2026-11-24):** api 2's host has no identity dataset. Core refuses `"dataset"` in an api 2
manifest, `host` offers no `dataset()` (api 1's `fetch.dataset()` gives the bounded, background-refreshed, last-good
file of up to 12 MiB, keyed by its generation in Cinema's cache), and `host.fetch` is the 2 MB JSON fetch. Moving it
would mean writing its own download and cache, which chips must not. It moves when the host offers the dataset (a core
contract change).

## Conformance

From the core folder:

```
python engine/chip_conformance.py <this folder>
```

`fixtures/responses.json` holds a synthetic v3 dataset (invented ids, over the chip's 1000-source minimum) keyed by the
dataset URL, which the kit serves to Cinema's dataset store; `fixtures/cases.json` lists each call and the contract
outcome it must give: the first lookup, before the dataset is published, fails; the rest expect it published. Cinema
publishes the dataset in the background (a lookup never waits for it), so the later cases pass only once the kit
waits for publication before them.

## Checklist

- [x] **Ids only.** It reads only the `anilist` and `mal` ids it declares, and only mappings whose source is that id;
      never a title, never a reverse edge.
- [x] **Every fact has a source.** Every relation is one the dataset states, and the answer names the dataset
      generation and digest it came from (`revision`); Cinema names the chip as the source.
- [x] **`none` only for real absence.** `no_record` only when the whole validated dataset has no unambiguous mapping
      for the id; no dataset yet is a failure (retried), never `none`.
- [ ] **Budget declared.** api 1 cannot declare a `budget_ms`; Cinema applies the contract's default budget until the
      chip moves to api 2.
- [ ] **Pace declared.** api 1 cannot declare `pace`; the dataset's refresh is bounded by the manifest's
      `max_age_hours` instead, and lookups are local.
- [ ] **Nothing kept from a withdrawn activation.** The built index is held in a module global (provider.py:27) and
      written as index files under the dataset folder; both outlive turning the chip off (api 1 has no lifecycle: a
      legacy limitation pending migration to api 2).
- [x] **No presentation.** Ids and plain episode ranges only.
