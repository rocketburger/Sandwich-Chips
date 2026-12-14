# TMDB metadata plugin for Cinema

Optional and installed separately; Cinema does not bundle or enable it. It fills the
information panel with a synopsis (when the addon gave none), a backdrop (when the item
has no artwork), cast with portraits, director, studio, country, a content rating for
your country, and the release or air date.

Cinema uses TMDB and the TMDB APIs but is not endorsed, certified, or otherwise approved
by TMDB.

## Install

Drag this whole folder (`cinema.metadata.tmdb`) onto Cinema's window, or copy it into the
Extensions folder (`%LOCALAPPDATA%\Cinema\Extensions`, opened from **Settings ›
Extensions › Open Extensions folder**). Cinema installs it within a few seconds, with no
restart needed. Then choose **TMDB** in Settings › Extensions › Cinema plugins, **Turn
on**, and set:

- **API Read Access Token or API key** (required): from your TMDB account's API
  settings page. The Read Access Token is preferred: it is sent as an
  `Authorization: Bearer` header. A v3 API key can only be sent as a URL parameter.
  The value is stored in Cinema's profile (`metadata-settings.json`) and is never shown
  again or sent to the page.
- **Language** (optional, default `en-US`).
- **Your country** (optional, default `US`): which country's certification to show, and (1.7)
  which of several same-named editions of a format comes first in Search (the one from your country).

## How items are matched

Matching is by the ids the addon set, conservatively:

- **Movies:** `tmdb`, then `imdb` (through TMDB's find), then a title search that must
  give exactly one exact-title result (and year, when known).
- **Shows:** `tmdb`, then `tvdb` or `imdb`, then the same strict search.
- **Episodes:** the show's `tvshow.tmdb`, then `tvshow.tvdb` or `tvshow.imdb`, then the
  episode's own `imdb` or `tvdb` (the episode TMDB finds must have the same season and
  episode), then a strict search on the show title. A bare `tmdb` id on an episode is
  ignored, because addons use it for the show or for the episode. The season and episode
  numbers are required and checked against TMDB's answer.

## Editions (version 1.7)

Many titles share a name: a format made in many countries, a remake, two films of one name. TMDB keeps each as its own
title. With every title it already reads, the plugin also states what tells them apart, from TMDB's own fields: the
countries it is from, its original title and language, its network, its number of seasons and the years it aired. A
show also states its seasons as TMDB lists them, with a season's own name when it has one (a spin-off counted as a
season, for example). No request is added for this.

## Title pages (version 1.1)

The card also gets a tagline, genres and runtime. It gets these rows:
- **Cast & crew:** up to 20 cast, then directors, writers and creators.
- **More like this:** TMDB's recommendations, up to 20.
- **The collection:** the other films of a movie's collection, in release order.

Each person and title is a link. Cinema keeps TMDB's id behind an opaque token the page cannot read. Choosing it asks
this plugin for that identity (`resolve`):
- **A person's page:** photo, biography, born and died, birthplace, and Known for, by popularity. Talk shows, news shows
  and appearances as oneself are left out.
- **A title's page:** the same fields as a card.

A person page is one request; a title page is at most two (the title, then its collection).

Anything ambiguous or unmatched shows nothing extra. Never shown: review scores, trailers
(TMDB lists YouTube pages, which Cinema cannot play) or where to stream.

## Collections, studios and topics (version 1.4)

Search also asks TMDB for groups matching your words: film **collections**, production **companies** and **keywords**
(shown as topics). That is three requests per search, one page each, never one per title.

- A **collection** opens with all its films. They are sorted by release date, which is a sorting, not a viewing order.
- A **company** opens with the films and shows TMDB credits it on, sorted by popularity, one page at a time. Its country
  and stated parent company are shown. A production credit is not ownership or a shared story. Same-named companies
  stay separate, and subsidiaries are never added.
- A **topic** (keyword) opens with the titles TMDB tags with it. Tags are incomplete and are not a canon.

Each film or show opens its own card, where Find in add-ons looks for it by its id. Opening a group is at most three
requests; each "More" is one.

## Catalogue reads for source chips (version 2.2)

A source chip that declares Cinema's `cinema.metadata-catalog/1` (Movies & TV) can use this connection, so TMDB is set up
once. It can ask six things only: search, one of TMDB's fixed lists, the title of an IMDb or TVDB id, a collection, one title,
one season. This plugin builds the request, sends it with its own key, and answers plain facts. The chip cannot name an
address or a parameter, and never sees the key, a request or a response. Adult titles are left out. Turning this plugin off
ends it. Needs Cinema's host 1.13.0; on an older one 2.1.0 stays.

## Network behaviour

- HTTPS only, through Cinema's fetch (8 s per request, 2 MB limit).
- At most four requests and 12 s per item.
- Results are cached in memory for the session. Failures (offline, rate limit, rejected
  key) are retried after a minute.
- After an HTTP 429 there are no requests until Retry-After: Cinema's host keeps that pause for every call (metadata api 2, 2.0.0).
- Images are cached by Cinema's artwork cache.

Only the error type is logged, never the key, URLs or responses.

## Checklist

The metadata starter's checklist, marked for this chip. `fixtures/` holds synthetic TMDB answers (no real key or
person) for details, standing, episodes, trailers and the catalogue reads; run them offline from Cinema's folder with
`python engine/chip_conformance.py <this folder>`.

- [ ] **Ids only.** Not met: with no `tmdb`, `imdb` or `tvdb` id, `details` matches a Kodi library item by its title
      (and year) through TMDB's search, so the manifest declares no `ids` (a recorded kit exception). With neither an
      id it reads nor a title it asks nothing.
- [ ] **Every fact has a source.** Not met: Cinema names this chip as the source and a film's details, standing,
      trailers and a season's episodes fail when TMDB answers about another id, but answers carry no `retrieved_at`,
      and a show's or an episode's record is not yet checked against the id asked.
- [x] **`none` only for real absence.** Only a 404 (or TMDB listing no video) is a stated absence; a failure, a
      throttle, a null or empty body and an answer about another film or season fail.
- [x] **Budget declared.** Every operation declares `budget_ms` (30 s; 40 s for groups), within the contract, and every
      request goes through `host.fetch`; the chip adds its own four requests and 12 s per lookup.
- [x] **Pace declared.** `pace` is 20 requests a second, kept by the host for every call.
- [x] **Nothing kept from a withdrawn activation.** No module state: each call builds its own client from `host`.
- [x] **No presentation.** Plain values and TMDB's own fields only; its answers to the fixtures carry no markup.
