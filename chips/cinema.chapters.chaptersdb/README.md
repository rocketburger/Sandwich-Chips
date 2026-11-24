# ChaptersDB chapters for Cinema

A metadata chip (`"provides": "chapters"`) that answers conventional chapter-set candidates for one title from
ChaptersDB.com's public read API (v1): a movie by its exact IMDb id, an episode by its own TVDB id (`episode.tvdb`).
No key is needed. It is off until you turn it on.

It is **metadata api 1**: Cinema reads it through `cinema_compat` as the `chapters` operation of
`contracts/cinema.metadata/1.json`, pending its migration to api 2. The conformance kit reports it `legacy`, never
api 2 conformant.

## Conformance

From the core folder:

```
python engine/chip_conformance.py <this folder>
```

`fixtures/responses.json` answers every request by its exact URL with synthetic values in the service's shape;
`fixtures/cases.json` lists each call and the contract outcome it must give (a record, a stated absence, failures, an
answer about another title, sets of which none is usable, and queries with no id it reads).

## Checklist

- [x] **Ids only.** A movie is asked only by its exact IMDb id, an episode only by its own TVDB id, and the answer
      must echo that id; never a slug, a title or an SxxEyy label.
- [x] **Every fact has a source.** It answers only the sets, times, names, notes and votes the service lists; Cinema
      names the chip as the source (the `chapters` output has no `retrieved_at` field).
- [x] **`none` only for real absence.** Only a 404 or an empty chapter list is `none`; 5xx, 429, another title, an
      unreadable list and sets of which none is readable fail (a set with a non-strict time is handed on as unusable,
      never repaired: Cinema's chapter candidates report it as `unusable_sets`, not as no match).
- [ ] **Budget declared.** api 1 cannot declare a `budget_ms`; Cinema applies the contract's default budget until the
      chip moves to api 2.
- [ ] **Pace declared.** api 1 cannot declare `pace`; the chip asks once per title on demand, but nothing states or
      enforces a rate until api 2.
- [x] **Nothing kept from a withdrawn activation.** It keeps no state: no module globals, no cache, no store.
- [x] **No presentation.** Plain values (milliseconds, names as listed); names pass the contract's plain-text check.
