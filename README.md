# Sandwich-Chips
Official repository for Sandwich modules and extensions

**Chips** are Sandwich's independently installable packages: features, sources, providers and skins. All official
chips live together in this one repository. Each chip keeps its own manifest, version and artifact, and one signed
catalogue lists them. The core application is in [rocketburger/Sandwich](https://github.com/rocketburger/Sandwich).

| Folder | Holds |
|---|---|
| `chips/<id>/` | One chip's source. Its `manifest.json` carries a `chip` section (format 1): type, publisher, category, requires, conflicts, network. |
| `tools/build_catalogue.py` | Builds deterministic artifacts and a signed `index-<channel>.json` (outside this folder). |
| `catalogue/repository.json` | The official catalogue's identity. Its keys and public URLs are not set yet. |
| `conformance/` | What every chip must pass before it is listed. |

## Status (2026-11-21): every official chip's source is here

Since 2026-11-21 Sandwich core has no `modules/` folder: Accounts, Watchlists, Anime and Advanced Media moved here
too, byte for byte. A chip's changes and notes are committed in this repository; core commits only core.

This repository is the **one canonical source** of these chips. Sandwich core keeps no copy: its build and tests read
them from here, and the running app knows only installed packages.

| Chip | Kind | Version |
|---|---|---|
| `cinema.metadata.tmdb` | metadata: details, groups, trailers, episode details, search standing, edition facts (TMDB; its attribution `notice` is in its manifest; metadata api 2) | 2.0.1 |
| `cinema.metadata.franchises` | metadata: cross-media franchises and a title's other editions (Wikidata, CC0) | 2.0.1 |
| `cinema.metadata.tenrai` | metadata: anime information (Tenrai) | 0.2.1 |
| `cinema.identity.anibridge` | identity: cross-ids and one season's episode correspondence (AniBridge, MIT; NOTICE.md; metadata api 2; its data refreshed by a `cinema.datasets` provider) | 0.3.0 |
| `cinema.downloader` | extension: keeps the datasets other chips declare fresh (`cinema.datasets` 1, through Cinema's `cinema.transfer` 1); opens chosen sources for Cinema's player and saves them to the folder you allow (`cinema.source-execution` 1 and its https handler, through Cinema's `cinema.media-transfer` 1; its Save row action and Saves page through `sources.actions`; cached streams through Cinema's player connector, host 1.5; 0.2.2 was host 1.4, 0.2.0 host 1.3) | 0.3.0 |
| `cinema.chapters.chaptersdb` | chapters (ChaptersDB; metadata api 2) | 0.2.0 |
| `cinema.markers.theintrodb` | markers (TheIntroDB; metadata api 2; needs host 1.1) | 0.2.1 |
| `cinema.editions.cadrame` | Accounts provider: access to Cadrame's public API (CC0), records only; Advanced Media reads what they mean | 0.2.1 |
| `cinema.trailers.kinocheck` | trailers (KinoCheck; metadata api 2) | 2.0.0 |
| `cinema.advanced-playlist` | page extension: Next Up, continuation, playlists | 0.12.0 |
| `cinema.controller` | page extension: controller layouts and pointer (core keeps the controller host) | 0.4.5 |
| `cinema.accounts` | extension: Accounts & Services (Real-Debrid, Premiumize); sealed secrets, and the checks between account providers and who asks | 0.17.1 |
| `cinema.anilist` | Accounts provider and tracker: AniList lists and anime progress; its own sign-in; needs host 1.15.0 | 0.1.1 |
| `cinema.watchlists` | extension: lists, the choice of trackers and the queues to them, follows, next episodes, the Lists page; needs host 1.18.0 | 0.21.0 |
| `cinema.movie-tv` | video extension: Movies & TV (TMDB catalogue with the viewer's own token, sealed; the viewer's own video files; openly licensed copies at the Internet Archive); needs host 1.15.0; `docs/movie-tv-trakt-parity.md` | 0.7.1 |
| `cinema.trakt` | Accounts provider and tracker: Trakt lists and the exact next episode (opt-in), and one play per finished film or episode where the user chose Trakt; its own sign-in; needs host 1.15.0 | 0.3.1 |
| `cinema.advanced-media` | extension: curated manifests, library information, trailers, chapter imports, source editions, Cadrame editions | 0.17.1 |
| `cinema.kodi-provider-bridge` | source: search and browse over the installed Kodi add-ons (consumes the platform listing service) | 1.0.0 |
| `cinema.skin.cinema` | skin (pilot) | 1.2.0 |
| `cinema.skin.atrium` | skin (pilot) | 1.0.1 |
| `cinema.screensaver.dusk` | screensaver | 0.1.0 |

- Core installs them from a **local** catalogue signed with a **throwaway test key**.
- Nothing is published. No releases, keys or catalogues are in this repository.
- Signing-key custody, public hosting URLs and licensing are decisions still open for the owner.
- Internal ids stay `cinema.*` for compatibility with existing profiles.
- `.gitattributes` keeps chip sources byte-exact (no line-ending conversion), so artifact and installed hashes do not
  depend on the checkout.

## The starter (optional, separate; pilot)

`starter/stable.json` lists exactly which chips, at which versions, make up the optional starter for a new Sandwich.
In this pilot, that is the eight adapters, the two skins, Advanced Playlist and Controller. `tools/build_starter.py` builds it as a signed catalogue
from ONE clean commit (read from Git objects, not the working tree), with a receipt (`STARTER.json`) and a README
holding the key fingerprint.

Sandwich imports it only through the ordinary decisions: add the folder, compare and trust the fingerprint, review
each chip's access, confirm a plan (everything installs off), and turn chips on. Declining leaves Sandwich as it is.

## Conformance

```
python tools/check_chips.py --core <Sandwich core checkout>
```

This checks layout, source-only content, the files the manifest names, deterministic artifacts, core's own manifest
validation, and access equal to what the catalogue builder states.
## Trust, in short

A catalogue signature identifies its publisher; it does not make code safe. Chips run inside Sandwich as trusted code,
and the access they declare (capabilities, network hosts, data, secrets) is shown before installing.
- Sandwich installs chips **off**; turning one on is a separate, explicit step.
- Each installed chip is **pinned** to the repository and key it came from. Another repository offering the same id is
  refused unless you switch its source explicitly.

## Building a local test catalogue

```
python tools/build_catalogue.py --new-test-key ../scratch/test.pem
python tools/build_catalogue.py --out ../scratch/catalogue --repository sandwich.test --serial 1 --key-file ../scratch/test.pem
```

Keys and built catalogues must stay outside this folder; the tool refuses otherwise.
