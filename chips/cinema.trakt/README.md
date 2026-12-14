# Trakt (cinema.trakt 0.2.0)

A separate provider for Accounts & Services: your Trakt lists, read-only, for Lists (Watchlists). Off by default.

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

## What is not done

- **Not tried live.** No Trakt client ID or account was available; everything ran on synthetic answers.
- **Refresh:** Trakt's schema marks `redirect_uri` as required also for a refresh, though a device sign-in has none. It
  is sent only when `trakt-app.json` states one. Trakt's answer without it is the first thing to check live.
- No scrobble, history, ratings, watchlist change or calendar. Nothing in this chip can write.
- A refresh answered after the extension was turned off cannot be saved, and Trakt's refresh tokens work once: you
  would then have to sign in again.
- **No app of Cinema's own.** Trakt's [API use policy](https://developer.trakt.tv/docs/api-use-policy) asks no individual
  approval for permitted uses, such as a media player. Registering and approving the code need the account holder; the
  steps are in `docs/movie-tv-trakt-parity.md`. Trakt deletes an app that is not used for 30 days.

## Checklist

Fixtures (synthetic) run with core's `engine/chip_conformance.py`; `tests/test_trakt.py` covers sign-in, refresh,
opt-in and the path through Accounts and Lists to Movies & TV.

- [x] **Credentials sealed.** One bundle through `ctx.secrets`; never in a URL, log, answer or error.
- [x] **Fixed origins.** Two https hosts, listed paths only, no redirects; the API host is only ever read.
- [x] **Failures are failures.** Unreachable, limited, refused and unreadable each have a fixed code, never an empty list.
- [x] **Cancelled and stopped.** A cancelled request and a stopped chip answer nothing and ask nothing.
- [x] **Pace.** A 429 stops every request for the time Trakt states (at most 5 minutes); watched films are kept 5 minutes.
- [x] **Least data.** The connection is checked with Trakt's activity times, not the profile; no name or id is kept.
