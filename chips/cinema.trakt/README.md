# Trakt (cinema.trakt 0.3.0)

A separate provider for Accounts & Services: your Trakt lists for Lists (Watchlists), and the tracker `trakt` for the scopes
`tv` and `movie`. Off by default. Host 1.15.0 or later.

## Who owns what

- **This chip** owns the Trakt connection: sign-in, the sealed tokens, their refresh, and turning Trakt's answers into
  the contract's pages. Its Settings part connects and disconnects it.
- **Accounts & Services** owns who may ask: it checks every request and answer. No consumer sees a token.
- **Lists** reads it like any other list provider. The exact next episode needs Lists 0.15.0 and host 1.12.0.
- Add-ons (POV and others) keep their own Trakt sign-in. This chip never reads or changes it.

## Turning it on

1. Turn the extension on, and connect in Settings, Extensions, Trakt.
   - Cinema has no registered Trakt app yet (`trakt-app.json` is absent), so you paste your own **client ID**
     (app.trakt.tv, Settings, Apps). Never a client secret: none is asked for, kept or sent.
   - Cinema shows a code; you type it at Trakt's own page, which Cinema opens in the browser.
2. Set **Read my Trakt lists** to On. It is Off by default; while Off no list operation is offered or answered.

## Lists and identity

A contract provider has one id namespace, so one connection is registered under two names:

| Name | Kind | Ids | Lists |
|---|---|---|---|
| `trakt` | `tv` | `tmdb_tv` | planning (watchlist), current, completed, repeating, dropped |
| `trakt-movies` | `movie` | `tmdb_movie` | planning (watchlist), current (paused partway), completed (watched) |

- The ids are the TMDB ids Trakt states, the same ones `cinema.movie-tv` looks up. An entry without one is left out.
- Trakt has no "paused" list, nor film equivalents of dropped and repeating; those read as empty.
- **The next episode is Trakt's own answer**: season, number and the episode's TMDB id, passed on unchanged. Next up then
  opens that season's entry, also when it is the first episode of a new season. If Trakt states none, or Movies & TV has
  no such season, nothing is guessed.
- **A show's progress is a count over the whole show**, so it is never read as an episode number.
- No pictures: Trakt requires its images to be cached and not linked to directly.

## Reporting what was watched (0.3.0)

- **Only where the user chose Trakt** (Settings, Extensions, Movies & TV, Tracking, or one title). Watchlists decides and asks;
  connecting, or turning this chip on, reports nothing.
- **Plays, not a count.** Trakt adds one play per viewing (`POST /sync/history`), so this is the `history` model of
  `cinema.accounts` 2.4. One film or one episode per request; a show or season, which Trakt would mark watched whole, cannot be sent.
- **Exact ids.** `tmdb_movie` or `tmdb_episode`, as the media extension stated it, is looked up at Trakt (`/search/tmdb/<id>`); only
  a result that states that same TMDB id is used. No title, season number or other catalogue's id is ever used instead.
- **Uncertain answers.** Trakt's documentation does not say that it refuses the same play twice. A write whose answer was lost is
  `write_unconfirmed` and is never repeated here; Watchlists reads the item's history (`/sync/history/episodes/<id>`) first, more
  than once, because Trakt says its reads may be cached.
- **The account** is known by a keyed hash of the uuid Trakt states for the user; the uuid stays in the sealed bundle.
- **Read-only.** "Reports to Trakt" set to Read-only, or a 403 or 423 from Trakt, makes the tracker state that it cannot be written.

## What is not done

- **Not tried live.** No Trakt client ID or account was available; everything ran on synthetic answers.
- **Refresh:** Trakt's schema marks `redirect_uri` as required also for a refresh, though a device sign-in has none. It
  is sent only when `trakt-app.json` states one. Trakt's answer without it is the first thing to check live.
- No scrobble, ratings, watchlist change, removal of a play or calendar.
- A sign-in made with 0.2.0 is used as it is. Going back to 0.2.0 afterwards needs a new sign-in: the kept bundle has a new shape.
- A refresh answered after the extension was turned off cannot be saved, and Trakt's refresh tokens work once: you
  would then have to sign in again.
- **No app of Cinema's own.** Trakt's [API use policy](https://developer.trakt.tv/docs/api-use-policy) asks no individual
  approval for permitted uses, such as a media player. Registering and approving the code need the account holder; the
  steps are in `docs/movie-tv-trakt-parity.md`. Trakt deletes an app that is not used for 30 days.

## Checklist

Fixtures (synthetic) run with core's `engine/chip_conformance.py`; `tests/test_trakt.py` covers sign-in, refresh,
opt-in and the path through Accounts and Lists to Movies & TV.

- [x] **Credentials sealed.** One bundle through `ctx.secrets`; never in a URL, log, answer or error.
- [x] **Fixed origins.** Two https hosts, listed paths only, no redirects; one write, of one film or episode.
- [x] **Failures are failures.** Unreachable, limited, refused and unreadable each have a fixed code, never an empty list.
- [x] **Cancelled and stopped.** A cancelled request and a stopped chip answer nothing and ask nothing.
- [x] **Pace.** A 429 stops every request for the time Trakt states (at most 5 minutes); watched films are kept 5 minutes.
- [x] **Least data.** The connection is checked with Trakt's activity times, not the profile; no name is
  kept. The user's uuid is read only when a play is about to be reported, and stays sealed.
