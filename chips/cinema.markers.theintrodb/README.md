# TheIntroDB markers for Cinema

A metadata chip (`"provides": "markers"`) that answers intro, recap, credits and preview times for one title from
TheIntroDB's public API (v4): a movie by its TVDB, TMDB or IMDb id, an episode by its show's id and its coordinates in
TVDB's default order. An API key is optional. It is off until you turn it on.

It is **metadata api 1**: Cinema reads it through `cinema_compat` as the `markers` operation of
`contracts/cinema.metadata/1.json`, pending its migration to api 2. The conformance kit reports it `legacy`, never
api 2 conformant.

## Conformance

From the core folder:

```
python engine/chip_conformance.py <this folder>
```

`fixtures/responses.json` answers each request by its full URL (query parameters included, as Cinema's fetch sends
it) with synthetic values in the service's shape; `fixtures/cases.json` lists each call and the contract outcome it
must give: records, stated absences (404, a segment documented as none), 5xx and 429, answers about another title
(other coordinates, another media type), segments of which none is readable, and queries it does not ask.

## Checklist

- [x] **Ids only.** One exact id (TVDB, TMDB or IMDb) and, for an episode, TVDB default-order coordinates the answer
      must echo; never an episode title or a guessed order.
- [x] **Every fact has a source.** Times, confidence, submission counts and the measured length are TheIntroDB's
      own; Cinema names the chip as the source (the `markers` output has no `retrieved_at` field).
- [x] **`none` only for real absence.** Only a 404 or segments the service documents as none (end_ms 0) are `none`;
      other failures, unechoed coordinates and segments of which none is readable fail.
- [ ] **Budget declared.** api 1 cannot declare a `budget_ms`; Cinema applies the contract's default budget until the
      chip moves to api 2.
- [ ] **Pace declared.** api 1 cannot declare `pace`; TheIntroDB's documented limit (30 per 10 s) is not stated to or
      kept by Cinema until api 2.
- [x] **Nothing kept from a withdrawn activation.** It keeps no state: no module globals, no cache, no store.
- [x] **No presentation.** Numbers and segment kinds only.
