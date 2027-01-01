# Movies & TV (cinema.movie-tv 0.8.0)

A native Cinema video extension for films and shows, built on the video-extension template like Anime. It is off by
default and runs no Kodi add-on. It needs Cinema with host 1.17.0.

## The flow

1. **TMDB.** When Cinema's TMDB extension is on and has a key, there is nothing to do: titles come through it. To use
   another token for this extension only, connect an API Read Access Token in Settings, Extensions, Movies & TV. With
   neither, every operation answers `needs_connection` with a sentence saying so.
2. **Search, or Browse**: trending, popular, in cinemas / on the air, top rated, by genre; films or shows.
3. **Open a film**: its facts, the other films of its TMDB collection, and its sources. A film has no episode list.
   **Open a show**: its seasons and specials, and the first season's episodes. Each season is its own entry.
4. **Open an episode** (only aired ones are listed; a note counts the announced ones).
5. **Choose a source.** Your own files come first. Cinema opens one of those itself; an Internet Archive copy
   is opened by its https address. Resume and Next Up work the same for all.

## Tracking (0.7.0)

This extension states that it presents the scopes `movie`, `tv` and `anime`. Its Settings page therefore has one row for Movies, one for
TV shows and one for Anime, each with the installed trackers that take it, or None. It names no tracker and reports nothing itself. A tracker is told the
exact TMDB id of the film or episode, never a title or a season number.

**Anime opened here** (a setting, `anime.py`):

| Choice | What you finish is |
|---|---|
| Report as anime (the default) | anime: for the tracker chosen for Anime, never for the one chosen for films or shows |
| Report as a movie or TV show | a film or an episode, by its TMDB id, as any other |

- A title is anime when an identity extension's mapping (AniBridge, through core's `cinema.media-entries` 1) lists its exact TMDB id (or a film's IMDb id,
  a show's TVDB id), or TMDB states that it is animation in Japanese or from Japan alone. When the mapping lists only specials of a show,
  only those specials are anime. While the mapping cannot be read, Japanese, Chinese and Korean animation is held as anime.
- The tracker is told the entry and the episode number that mapping states. Specials too. An episode that
  holds two of the entry's counts as both; one that is only a part of an entry's episode counts when its last part is finished. When the
  mapping states no entry, or two for one episode, nothing is reported anywhere.
- Resume, following and Next Up do not change: the title keeps its TMDB ids.

## Which TMDB connection is used

| Own token here | TMDB extension | Titles come from |
|---|---|---|
| accepted | any | the own token |
| refused by TMDB | any | nothing, and it says so. It never switches connection by itself |
| none | on, with a key | the TMDB extension, through core's `cinema.metadata-catalog/1` |
| none | off, no key or not installed | nothing; the sentence names both ways |

Through the TMDB extension this chip can ask six things only (`shared.py`): search, a fixed list, the title of an id, a collection,
a title, a season. That extension builds and sends the request. This chip never sees its key, and Disconnect here does not touch it.
Cinema bounds such a read at 12 seconds, whatever *Search time limit* says.

## Source 1: your own video files

Allow the folders in **Settings, Chips, Your video folders** (type the full path). This chip sees file names inside them,
never where they are on the PC, and it never reads a file: Cinema does. Turn the source off with *Your video folders*.

| Name of the file, or of a folder above it | What happens |
|---|---|
| `{tmdb-123}` or `[tmdbid=123]`, the one nearest the file | Exactly that film or show. It is never offered for another |
| The whole name and the year | That title |
| The whole name, no year | Listed as "not verified", never played by itself |
| Anything else, a trailer or a sample | Not listed |

An episode's file must also name its season and number in TMDB's numbering: `S02E01` or `2x01`. Example:
`Shows/Express {tmdb-9900101}/Season 2/S02E01.mkv`.

## Source 2: the Internet Archive

Only items whose uploader **states** a Creative Commons or public-domain licence are listed. An item with no licence is never listed. A public-domain statement counts only for a title up to 1989.

- The licence is the uploader's statement. Cinema cannot verify it, and every search that lists something says so.
- A film must be named exactly (or state its IMDb id), with the same year give or take one. Another year is another
  film. No year: listed as "not verified", and never played by itself.
- An episode must be named by season and episode, or by its own title after the show's.
- A file shorter than 60% of the stated running time is a clip and is left out.
- Most films and shows have none there.

## Identity

| Thing | Ids it states | Never |
|---|---|---|
| Film | `tmdb_movie`, `tmdb`, `imdb` | |
| Show | `tmdb_tv`, `tmdb`, `imdb`, `tvdb`; as the work, `tmdb.tv` | |
| Season (the installment) | `tmdb_season`, `tmdb.tv.season` (`<show>:s<n>`) | an id of the show |
| Episode | `tmdb_episode`, the show's ids as `tvshow.*` | a bare show id |

TMDB numbers films and shows separately, so `lookup` refuses a bare `tmdb` and takes `tmdb_movie` / `tmdb_tv`. Cinema
keys progress by the installment and the episode number, so a show id on a season would make S2E1 the same as S1E1.
When TMDB numbers a season other than 1 to N, the order is stated as not established and no next episode is claimed.

## Files

| File | Role |
|---|---|
| `backend.py` | start/stop; loads its siblings by path; registers `cinema.media-provider` 1 and 2 as `movie-tv` |
| `provider.py` | the operations, locators, identity, server-held tokens, cancellation and time limits |
| `catalog.py` | TMDB read into checked records; kept in memory for 15 minutes |
| `library.py` | your own files: which title and episode a name says it is |
| `archive.py` | the Internet Archive: licences, title and episode matching, files |
| `controls.py` | the declared controls (descriptor and manifest preferences), filter and sort |
| `connection.py` | this extension's own TMDB token, optional: check, seal, disconnect |
| `shared.py` | the TMDB extension's connection, asked through core when there is no own token |
| `transport.py` | the only network access: two fixed https origins, no redirects, size and time bounds |
| `ui/main.mjs` | its Settings part |

## What it does not do yet

- A file with two episodes in its name, subtitle files beside a video, and linking an unclear name by hand are not supported.
- **An own TMDB token has not been tried live.** Titles through the TMDB extension have (core's `research/movie-tv-tmdb-2026-12-13/`).
- **The Internet Archive was tried live** on 2026-12-13 with this chip's own reader: three films were found with their
  licences, and a byte range from the middle of each chosen file came back correctly through the archive's redirect.
  Playing one in Cinema has **not** been tried.
- **Shows are rarely found.** Items for whole seasons often name files by hash or number. Such a file does not say which
  episode it is, so it is not listed.
- TMDB states dates, not times, so a coming episode has no hour.
- A season's card states no show-level id, so plugins that add cast or artwork by show id add nothing to it.

## Checklist

The video template's checklist (`templates/cinema.video-template/README.md`). Fixtures (synthetic titles, ids, files)
run with core's `engine/chip_conformance.py`; `tests/test_movie_tv.py` covers the rest.

- [x] **Ids only.** Titles are addressed by the TMDB id TMDB gave. Names are compared only to find files at the
      Internet Archive, whole and with the year; what does not say enough is marked "unverified".
- [x] **Every fact has a source.** Title and episode facts are TMDB's; licence and file facts are the archive's.
- [x] **`none` only for real absence.** Unreachable, limited, refused and unreadable each have their own answer.
- [ ] **Budget declared.** Every operation checks `cancelled()` and every fetch is bounded. A source search first reads
      TMDB (up to two requests, each with the chosen limit) and then searches for at most that limit again.
- [ ] **Pace declared.** A 429 holds that origin for the time it states; requests are otherwise bounded per search (one
      query and at most six items), not spaced in time.
- [x] **Nothing kept from a withdrawn activation.** `stop()` clears tokens, searches and the catalogue, and refuses.
- [x] **No presentation.** Titles, labels and notes are plain text.
