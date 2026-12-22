# AniList (cinema.anilist 0.1.0)

An optional provider for Accounts & Services: the user's own AniList lists, and the tracker `anilist` for the scope `anime`.
Off by default. It was part of Accounts & Services until 0.16.0.

## Who owns what

- **This chip** owns the AniList sign-in, the sealed token, the fixed queries and the only three mutations (raise an entry's
  episode count, add an entry as watching, move an entry to watching when the user chose that).
- **Accounts & Services** (0.17.0 or later) checks who may ask and every request and answer. No consumer sees a token.
- **Watchlists** decides whether, what and when to report, from the user's choice of trackers. This chip only declares:
  scope `anime`, one number per title (`progress`), named by an `anilist` id and nothing else.
- The Anime extension's catalogue is public and does not need this chip.

## Upgrading from Accounts & Services 0.16.0

Secrets belong to the extension that sealed them, so the token is not moved. In order:

1. Update Accounts & Services, Watchlists and Cinema. Until this chip is installed, AniList shows as not installed where it
   was chosen; the choice and every waiting episode are kept, and nothing is sent.
2. Install and turn on this chip, and sign in once (Settings, Extensions, AniList).
3. AniList says who the token belongs to. This chip then asks Accounts & Services (`cinema.accounts.continuity` 1) which opaque
   binding that user had there. The same user gets the same binding, so the sync setting, the title choices and the queue
   go on. Another user gets another one: what waits stays for its owner, and nothing is reported until the user says so.
4. The title language chosen in Accounts & Services is taken over once, unless one is chosen here.
5. The earlier sign-in stays sealed in Accounts & Services, unused, until the user removes it there.

While Accounts & Services does not answer step 3, there is no binding and nothing is queued for a new one or sent.

## Not done

- No live account was used: every answer in the tests is synthetic. The first live sign-in and upgrade are unverified.
- Manga is listed but not tracked: nothing in Cinema plays it.

## Checklist

Fixtures (synthetic) run with core's `engine/chip_conformance.py`; core's `tests/test_anilist.py`,
`tests/test_progress_sync.py` and `tests/test_tracker_choice.py` cover sign-in, writes, lost answers, account changes and the
upgrade.

- [x] **Ids only.** Lists by type, status and page; progress by AniList's own media id. The account is AniList's answer.
- [x] **Every fact has a source.** Values are what AniList states, attributed to this provider by Accounts.
- [x] **`none` only for real absence.** A throttle, an error, an unreadable body or a redirect is a failure, never an empty list.
- [x] **Budget declared.** 10 s a request, inside the contract's budgets; `cancelled` is checked before each.
- [x] **Pace declared.** A 429 stops every request for the time AniList states (at most an hour).
- [x] **Nothing kept from a withdrawn activation.** A cancelled request and a stopped chip answer nothing.
- [x] **No presentation.** Results are the contract's shapes; refusals are fixed reasons, never AniList's text.
- [x] **Credentials sealed.** One bundle through `ctx.secrets`; never in a URL, log, answer or error.
