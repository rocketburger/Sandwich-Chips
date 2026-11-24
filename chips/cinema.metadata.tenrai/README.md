# Tenrai (MyAnimeList data) for Cinema

Optional, and off until you turn it on in Settings › Extensions › Cinema plugins. For a title that states a
MyAnimeList id, it asks Tenrai's public API (`https://api.tenrai.org/v1`, beta; no account or key) for that exact entry
and answers its facts (synopsis, titles, cover, genres, studio, rating, status, first air date, MyAnimeList's score) and
its YouTube trailers. It never searches by title. Data from MyAnimeList via Tenrai, with no uptime or freshness
guarantee; artwork and text remain their owners'.

Operations (`cinema.metadata` 1, metadata api 2): `details` and `trailers`, each by `ids.mal` only. Settings: Trailers
(on or off) and an optional trailer region (a two-letter country code).

## Run its conformance checks

`fixtures/` holds synthetic answers in Tenrai's shape (no real entry): a record, a stated absence (404), failures (500,
429, an empty envelope) and an answer about another entry. From Cinema's folder:

```
python engine/chip_conformance.py <this folder>
```

## Checklist

- [x] **Ids only.** It declares `ids: ["mal"]`, is given only that id and is not asked without it; it never searches.
- [x] **Every fact has a source.** Cinema names this chip as the source, every answer carries `retrieved_at`, and the
      score names its own source (MyAnimeList).
- [x] **`none` only for real absence.** Only a 404 (or an entry listing no trailer at all) is a stated absence;
      failures, throttling, an unreadable envelope and an answer about another entry fail and are not kept.
- [x] **Budget declared.** details and trailers declare 30 s each, within the contract; every request goes through
      `host.fetch`.
- [x] **Pace declared.** `pace`: at most 3 requests a second and 90 a minute, below Tenrai's published limits.
- [x] **Nothing kept from a withdrawn activation.** Answers are kept only in `host.cache` (this activation's, bounded
      by the manifest's `cache`); no module state.
- [ ] **No presentation.** Not met: values are plain (no markup), but the trailer the record lists is titled with the
      English word "Trailer" rather than a title the service states.
