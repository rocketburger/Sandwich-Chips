# KinoCheck trailers for Cinema

This plugin is optional and off until you turn it on. It lists trailers for movies and shows from
[KinoCheck](https://www.kinocheck.com/), and Advanced Media plays them:
- on a title's thumbnail when you hover over it or move to it;
- in the title's card, continuing from the same moment.

## Turning it on

In **Settings › Extensions › Cinema plugins**, choose **KinoCheck** and turn it on. No key is needed.

The settings are optional:
- **Trailer language:** `en` (the default) or `de`.
- **API key:** raises the free allowance. It is sent as the `X-Api-Key` header and never shown again.
- **API host:** only if KinoCheck gave you one with the key.

## What it does and does not do

- **Lookups:** by the title's TMDB or IMDb id only, never by title text. One request per title, cached by Cinema.
- **Shows:** the trailer belongs to the show. KinoCheck has no season or episode filter, so an episode shows its show's
  trailer, labelled as the show's.
- **Playback:** KinoCheck names YouTube videos. They play in YouTube's official privacy-enhanced embedded player
  (`youtube-nocookie.com`). Cinema allows only that one player address to load. Nothing is downloaded, extracted or
  rehosted.
- **Limits:**
  - The free limit is about 1000 lookups a day. After a "too many requests" answer, Cinema waits before asking again:
    the time KinoCheck states, or 5 seconds doubled up to 5 minutes.
  - When a video is blocked in your region or cannot be embedded, the card says so and keeps its picture.

## Conformance

This is a **metadata api 2** chip (2.0.0, 2026-11-24; api 1 until 1.0.2): it implements the `title_trailers`
operation of `contracts/cinema.metadata/1.json` as `title_trailers(query, host)`, reading through the host's paced
fetch. It declares the ids it reads (`tmdb`, `imdb`). Its requests, rules and answers are those of 1.0.2; only its
back-off moved to the host. From the core folder:

```
python engine/chip_conformance.py <this folder>
```

`fixtures/responses.json` answers each request by its full URL (query parameters included) with synthetic values in
KinoCheck's shape; `fixtures/cases.json` lists each call and the contract outcome it must give: records by TMDB and
IMDb id, stated absences (an `error` body, 404), a query with no id it reads (Cinema does not ask it:
`none`/`unsupported`), an answer about another title, an unreadable body, 500 and 429.

## Checklist

- [x] **Ids only.** One exact TMDB or IMDb id per request; never title text, never an episode.
- [x] **Every fact has a source.** Videos, titles, languages and categories are only what KinoCheck states (a video
      with no stated language carries none), and the answer must echo the id asked.
- [x] **`none` only for real absence.** Only a 404 or an `error` body is `none`; 429, other failures, an unreadable
      body and an answer about another title fail.
- [x] **Budget declared.** `title_trailers`: 30 s (the contract's default).
- [x] **Pace declared.** One a second, 20 a minute, one at a time: the free allowance is per day, which the host cannot
      state, so requests are spaced well apart. A 429 or 503 is the host's pause for every caller, its Retry-After in
      full.
- [x] **Nothing kept from a withdrawn activation.** No module state: the back-off that was a module global until 1.0.2
      is the host's gate; a request on the wire when it is turned off is the host's to drop.
- [x] **Secrets sealed.** The optional key is a sealed secret the host unseals into `host.settings`; it is sent only as
      the `X-Api-Key` header, and an error names only the HTTP status.
- [x] **No presentation.** YouTube ids, plain titles, language codes and categories; the KinoCheck page `url` is never
      returned.
