# Accounts & Services (cinema.accounts)

Cinema's place for shared accounts. It provides `cinema.accounts` majors 1 and 2 to other chips, registers two
providers of its own under `cinema.accounts.provider` 1 (`real-debrid`, `premiumize`), serves Settings'
`status` and `connect` reads, and has a page part (`ui/main.mjs`).

**AniList moved out (0.17.0)** to `cinema.anilist`. A sign-in made here before stays sealed here, unused, and Settings can only
remove it ("AniList (earlier sign-in)"). No token is handed to the new chip. `cinema.accounts.continuity` 1 (`retired.py`) answers
that chip, and no other, one thing: the opaque account binding a given AniList user had here, so the user's choices and
waiting episodes go on after signing in there. Removing the earlier sign-in keeps the key this needs.

Conformance, offline (from the core folder); every role is checked: account, service:cinema.accounts,
service:cinema.accounts.continuity, backend, page.

```
python engine/chip_conformance.py <this folder>
```

| Fixture | What it holds |
|---|---|
| `fixtures/accounts.json` | provider cases (by `provider`) and the envelope Accounts passes on, values included |
| `fixtures/services.json` | `cinema.accounts` 2 calls through a consumer's handle (positional `args`, `cancelled`) |
| `fixtures/reads.json` | the `status` and `connect` reads, including refused arguments |
| `fixtures/responses.json` | Premiumize answers |
| `fixtures/sealed-values.json` | synthetic sealed values only: a Premiumize key bundle and an earlier AniList sign-in; none for Real-Debrid |
| `fixtures/storage.json` | `title_language: romaji`, a preference kept with the earlier AniList sign-in |

What the cases show:
- Real-Debrid: `account.status` ok `not_connected` (it cannot sign in).
- Premiumize: `account.status` ok `connected`; `debrid.availability` ok, failed `rate_limited` (429), failed
  `service_error` (an error envelope), failed `bad_response` (not JSON), failed `network` (a redirect, not followed);
  `debrid.resolve` ok (files, deprecated fields dropped), none `not_found`.
- Continuity is checked for its declaration; its answers, and who may ask: core `tests/test_accounts_module.py` and
  `tests/test_tracker_choice.py`.
- Service major 2: `status` ok; `debrid_availability` ok; an unknown provider and an operation
  the provider does not offer refused `not_supported`; bad arguments refused `invalid_request`; a provider failure
  failed `rate_limited`; an already-cancelled call expected refused `cancelled`; `addon_grant` with its preference Off
  refused `not_supported`/`not_offered`. Major 1 has no contract file: only its declaration and withdrawal are checked.
- Reads: `status` keys; `connect` `list`, `state` for Premiumize (unknown until checked, idle) and for the earlier AniList sign-in, a list read
  for a provider without one (`not_supported`), and two refused (`erase_everything`, Real-Debrid).

Not expressible with one fixture set: a Premiumize `not_connected` refusal (the sealed values are the
same for every case of a run), and a true connection failure (the kit records a request no fixture answers as a
problem; a redirect stands in for `network`).

## Checklist

Account provider (templates/cinema.account-template):

- [x] **Ids only.** Debrid is asked by 40-hex hashes.
- [x] **Every fact has a source.** Values are what Premiumize states (booleans, files); each
      answer is attributed to its provider by Accounts.
- [x] **`none` only for real absence.** Only Premiumize's own `not_found` on resolve is `none`; throttles, errors,
      garbled bodies and redirects fail (accounts.json).
- [ ] **Budget declared.** Requests are bounded (10 s, under the contract's 12/15/30 s budgets) and the providers check
      `cancelled` before asking; but the major 2 service does not check its caller's `cancelled` before asking the
      provider (backend.py:159-169), so an already-cancelled call still sends its request.
- [ ] **Pace declared.** Premiumize has no spacing and no cool-down after a 429.
- [ ] **Nothing kept from a withdrawn activation.** Debrid reads refuse when cancelled or stopped, but
      `account.status` of both providers answers a value (`unknown`, or Real-Debrid's `not_connected`) to a
      request already cancelled and after `stop()`; and an already-cancelled major 2 call answers ok.
- [x] **No presentation.** Results are the contract's shapes; refusals carry fixed reasons, never a service's text.

Feature (templates/cinema.feature-template):

- [x] **Ids only.** Settings' reads take a provider name and fixed actions; nothing is found again by a title.
- [x] **Every fact has a source.** Settings shows each state under its provider's label.
- [x] **`none` only for real absence.** A failed list read reaches Settings as refused/cancelled with its code, never
      an empty page.
- [x] **Budget declared.** Connects and checks run in `ctx.spawn` and end on stop; the `status` read asks each
      provider's `describe()` with 0.5 s each (with many slow providers it could exceed the 2 s read limit).
- [ ] **Pace declared.** As above: Premiumize's requests are not spaced or cooled down after a 429.
- [x] **Nothing kept from a withdrawn activation.** The backend check passes: no task running after `stop()`, no write
      after it, no service left registered.
- [x] **No presentation.** The page part uses only declared members (page role passes) and builds no element, markup
      or style of its own.
