# TheIntroDB markers for Cinema

A metadata chip that answers intro, recap, credits and preview times for one title from
TheIntroDB's public API (v4): a movie by its TVDB, TMDB or IMDb id, an episode by its show's id and its coordinates in
TVDB's default order. An API key is optional. It is off until you turn it on.

It is **metadata api 2** (0.2.0, 2026-11-24; api 1 until 0.1.2): it implements the `markers` operation of
`contracts/cinema.metadata/1.json` as `markers(query, host)`, reading through the host's paced fetch. Its requests,
rules and answers are those of 0.1.2.

Since 0.2.1 it declares its `ids` (`tvdb`, `tmdb`, `imdb`; an episode's `tvshow.` forms come with them), so Cinema asks
it nothing for any other id. It needs **host 1.1** (`"requires": {"host": ">=1.1 <2"}`), which gives a declared-ids
plugin the markers query's episode `numbering` as well (it places only `tvdb-default`); an older host lists 0.2.1 as
incompatible and keeps 0.2.0.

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
- [x] **Budget declared.** `markers`: 30 s (the contract's default).
- [x] **Pace declared.** 2 a second, 120 a minute: under TheIntroDB's documented 30 per 10 s (its 5,000 a day is not a
      pace the host can state). A 429 or 503 is the host's pause for every caller, its Retry-After in full.
- [x] **Secrets sealed.** The optional key is a sealed secret the host unseals into `host.settings`; it is sent only as
      the `Authorization` header.
- [x] **Nothing kept from a withdrawn activation.** It keeps no state: no module globals, no cache, no store; a
      request on the wire when it is turned off is the host's to drop.
- [x] **No presentation.** Numbers and segment kinds only.
