# ChaptersDB chapters for Cinema

A metadata chip that answers conventional chapter-set candidates for one title from
ChaptersDB.com's public read API (v1): a movie by its exact IMDb id, an episode by its own TVDB id (`episode.tvdb`).
No key is needed. It is off until you turn it on.

It is **metadata api 2** (0.2.0, 2026-11-24; api 1 until 0.1.2): it implements the `chapters` operation of
`contracts/cinema.metadata/1.json` as `chapters(query, host)`, reading through the host's paced fetch. It declares the
ids it reads (`imdb`, `episode.tvdb`), so Cinema asks it nothing for any other id. Its requests, rules and answers
are those of 0.1.2.

## Conformance

From the core folder:

```
python engine/chip_conformance.py <this folder>
```

`fixtures/responses.json` answers every request by its exact URL with synthetic values in the service's shape;
`fixtures/cases.json` lists each call and the contract outcome it must give (a record, a stated absence, failures, an
answer about another title, sets of which none is usable, and queries with no id it reads, which Cinema does not ask it
(`none`/`unsupported`)).

## Checklist

- [x] **Ids only.** A movie is asked only by its exact IMDb id, an episode only by its own TVDB id, and the answer
      must echo that id; never a slug, a title or an SxxEyy label.
- [x] **Every fact has a source.** It answers only the sets, times, names, notes and votes the service lists; Cinema
      names the chip as the source (the `chapters` output has no `retrieved_at` field).
- [x] **`none` only for real absence.** Only a 404 or an empty chapter list is `none`; 5xx, 429, another title, an
      unreadable list and sets of which none is readable fail (a set with a non-strict time is handed on as unusable,
      never repaired: Cinema's chapter candidates report it as `unusable_sets`, not as no match).
- [x] **Budget declared.** `chapters`: 30 s (the contract's default; an episode takes two requests).
- [x] **Pace declared.** The service states no limit: 2 a second, 60 a minute, one at a time. A 429 or 503 is the
      host's pause for every caller, its Retry-After in full.
- [x] **Nothing kept from a withdrawn activation.** It keeps no state: no module globals, no cache, no store; a
      request on the wire when it is turned off is the host's to drop.
- [x] **No presentation.** Plain values (milliseconds, names as listed); names pass the contract's plain-text check.
