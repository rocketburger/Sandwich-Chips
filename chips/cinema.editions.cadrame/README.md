# Cadrame (cinema.editions.cadrame)

An account provider for Accounts & Services: it registers `cadrame` under `cinema.accounts.provider` 1 and offers the
two public-catalogue reads, `records.find` (by an exact IMDb id) and `records.read` (one record by its ref), against
Cadrame's keyless public read API. No account, no key, no stored data.

Conformance, offline (from the core folder):

```
python engine/chip_conformance.py <this folder>
```

| Fixture | What it holds |
|---|---|
| `fixtures/accounts.json` | each case and the envelope Accounts passes on for it |
| `fixtures/responses.json` | Cadrame's answers by URL; ids (`tt9999999xx`) and refs are synthetic |

Cases: `records.find` ok (two records; an entry with an invalid id left out), ok empty (404), failed `rate_limited`
(429), failed `service_error` (503), failed `bad_response` (not JSON), failed `redirect` (302); `records.read` ok,
none `not_found` (404), failed `service_error` (500). The kit also asks an ok case already cancelled and every case
after `stop()`: nothing is sent, nothing answers ok.

## Checklist

- [x] **Ids only.** `records.find` takes only an exact IMDb id (`tt` + 7-9 digits) in the declared scheme `imdb`;
      `records.read` only a UUID ref. Nothing is searched by name.
- [x] **Every fact has a source.** A record is passed on as Cadrame publishes it; Accounts names `cadrame` as the
      source.
- [x] **`none` only for real absence.** Only a 404 on `records.read` is `none`/`not_found`; 429, 5xx, a body that is
      not JSON and a redirect all fail (fixtures cases 3-6, 9). A 404 on `records.find` is an empty list, a value.
- [x] **Budget declared.** Each request is bounded at 8 s and 256 KiB, under the contract's 10 s budget; `cancelled`
      is checked before the request (only then: an answer arriving after a cancel is still returned to Accounts, which
      drops it).
- [ ] **Pace declared.** Not met: there is no spacing or gate. Answers are cached for a day, but a 429 is only
      reported (`rate_limited`); its Retry-After is not honoured and the next call asks again at once.
- [x] **Nothing kept from a withdrawn activation.** After `stop()` and on an already-cancelled request it raises before
      any request (the kit's checks pass). It stores nothing and returns no key, token or account id. (A cancel is
      reported with the reason `network`, backend.py:111-112, not as a cancellation.)
- [x] **No presentation.** Results are the contract's shapes and the published record; refusals carry a fixed reason,
      never Cadrame's text.
