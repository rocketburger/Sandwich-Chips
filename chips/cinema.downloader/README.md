# Downloader for Sandwich

An optional chip that keeps the data other chips **declare** fresh, for them. It provides `cinema.datasets/1`; it is
off until you turn it on.

## What it does and does not do

- **When:** a chip that needs a dataset (AniBridge, for example) asks it to keep its copy at most so old. It refreshes
  only then: one refresh at a time for each chip's fetch, however often that chip asks. It never refreshes a fresh copy,
  including one Cinema adopted from an earlier version of that chip.
- **Retries:** a failure waits 60 seconds, doubled each time in a row, at most an hour. A service that asks it to slow
  down (429 or 503 with Retry-After, in seconds or as a date) is never asked again before the time it names, however
  long (since 0.1.1; 0.1.0 shortened a wait over an hour). The wait is kept across restarts.
- **At most two** refreshes run at once.
- **It never sees the data.** Cinema downloads, only from the addresses the asking chip declares (and lists in its plan),
  and publishes the copy only after that chip checks it. The copy is that chip's: removing the Downloader leaves it, and
  the chip keeps answering from it.
- **Off or removed:** refreshes stop at once and nothing half-downloaded is published.
- **Not in this version:** your own download jobs and other transports (torrents); those would be separate contracts.

## Conformance

From the Sandwich core folder:

```
python engine/chip_conformance.py <this folder>
```

The kit runs it against Cinema's real `cinema.transfer/1` (cinema_transfer), its network answered by
`fixtures/responses.json` only, with grants for the stand-in consumer of `fixtures/grantor.json`.
`fixtures/services.json` lists each call and the answer it must give. The kit then checks, through the real seam:
- many `ensure` calls, one transfer;
- the copy published into the consumer's store;
- a failure backed off with no new transfer while it lasts;
- a 429's Retry-After honoured;
- no answer carrying a path or a URL;
- nothing left running after `stop()`.

## Checklist

- [x] **Declared.** It provides `cinema.datasets` 1, consumes `cinema.transfer` 1, and uses the capabilities `services`,
      `storage` and `transfer`; it names no consumer.
- [x] **Never blocks.** `ensure`, `status`, `refresh` and `forget` answer at once.
- [x] **One job per consumer and fetch.** Keyed on `describe`'s grantor and fetch, never on a grant reference; a new
      grant of the same consumer (a new activation) takes over the same job.
- [x] **Freshness from the consumer's copy.** `describe` gives the published copy's fetch time and generation: no data,
      path or URL.
- [x] **Back-off kept.** In its own storage; nothing is written once it is stopping.
- [x] **Nothing kept from a withdrawn activation.** Its jobs live in the instance; its transfers end with it.
