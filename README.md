# Sandwich-Chips

Chips are the add-on packages of [Sandwich](https://github.com/rocketburger/Sandwich), a media app for Windows: sources, lists, trackers, title
information, skins and screensavers. The official ones in this repository are listed below. Their ids start with `cinema.`, the name the app still shows on screen.

Sandwich is in alpha. You don't download chips here: Sandwich offers them when it first starts, and in Settings after that. It reads the
signed list on this repository's `catalogue` branch.

## The chips

Each chip's version is in its `manifest.json`.

**Watch**

| Chip | What it does |
|---|---|
| `cinema.movie-tv` | Films and shows: find, choose a source (your own files or the Internet Archive), play |
| `cinema.kodi-provider-bridge` | Search and browse with the Kodi add-ons you have installed |
| `cinema.downloader` | Keeps streams playing through a slow or dropped connection, and saves videos to a folder you allow |
| `cinema.advanced-playlist` | Chapters, Play next and a queue |

**Lists and accounts**

| Chip | What it does |
|---|---|
| `cinema.watchlists` | The Lists page, following a series, and sending what you finish to the trackers you chose |
| `cinema.anilist` | AniList: your lists, and a tracker for anime |
| `cinema.trakt` | Trakt: your lists, and a tracker for films and shows |
| `cinema.accounts` | One place for shared accounts, such as Premiumize |

**Title information**

| Chip | What it does |
|---|---|
| `cinema.metadata.tmdb` | Cast, pictures, episodes and release details, from TMDB |
| `cinema.metadata.franchises` | Related films and series, from Wikidata |
| `cinema.metadata.tenrai` | Anime facts, from Tenrai |
| `cinema.identity.anibridge` | Matches anime between services, from AniBridge |
| `cinema.chapters.chaptersdb` | Chapter lists, from ChaptersDB |
| `cinema.markers.theintrodb` | Intro, recap and credits times, from TheIntroDB |
| `cinema.editions.cadrame` | A film's different cuts, from Cadrame |
| `cinema.trailers.kinocheck` | Trailers, from KinoCheck |
| `cinema.advanced-media` | Your kept titles, trailers on cards, imported chapters |

**Look and control**

| Chip | What it does |
|---|---|
| `cinema.skin.cinema` | The standard look |
| `cinema.skin.atrium` | A look used for development; not offered in Sandwich |
| `cinema.screensaver.dusk` | A screensaver: the time over drifting hills, under a sky that follows the hour |
| `cinema.controller` | Controller buttons, trackpads and pointer |

This product uses the TMDB API but is not endorsed or certified by TMDB. Sandwich is not endorsed by any other service named here.

## Trust

- A chip runs as trusted code. A signature says who published it, not that it is safe.
- Sandwich shows what a chip asks for before you install it, and installs it turned off. What you choose in the first-run setup is turned on.
- An installed chip only takes updates from where it came from, unless you move it yourself.

## Branches

- `nightly`: current work.
- `main`: what has been tried and accepted.
- `catalogue`: the signed list and the packages Sandwich downloads. `tools/publish_official.py` writes it.

## Make a chip

Start from a template in the [Sandwich](https://github.com/rocketburger/Sandwich) repository; its `docs/sdk` explains each kind. That repository
may not be open to you yet.

| Folder | Holds |
|---|---|
| `chips/<id>/` | One chip: its code, its `manifest.json` and its test data |
| `conformance/` | What a chip must pass: [conformance/README.md](conformance/README.md) |
| `catalogue/` | What the official list is, and what the first-run setup offers and says about each chip |
| `tools/` | Checking, building and publishing |
| `starter/` | The chips a release carries: `nightly.json` is the current one, `stable.json` an older pilot |
| `proposals/`, `docs/` | Designs and notes |

Check every chip:

```
python tools/check_chips.py --core <Sandwich folder>
```

Build a catalogue to test with, signed with a throwaway key. Keep both outside this folder:

```
python tools/build_catalogue.py --new-test-key ../scratch/test.pem
python tools/build_catalogue.py --out ../scratch/catalogue --repository sandwich.test --serial 1 --key-file ../scratch/test.pem
```

`.gitattributes` keeps chip files byte for byte, so a package's hash is the same from any checkout.

## License

[GPL 2.0 or later](LICENSE). Copyright (C) 2026-2027 rocketburger.

The services and data named here keep their own terms.
