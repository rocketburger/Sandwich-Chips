# Advanced Playlist (cinema.advanced-playlist)

Chapters and interval points for the video playing, curated information and supplied chapters from Advanced Media
(matched by stated ids or exact bytes only), a queue, and Next Up from what another module says comes next (it listens
for `cinema.next-episode` 1 and answers it through its read `next_episode`).

## Conformance

```
python engine/chip_conformance.py <this folder>
```

Roles: `backend`, `page`, `signals`. Fixtures (synthetic values only):

| File | What it holds |
|---|---|
| `fixtures/signals.json` | one `cinema.next-episode` 1 value for request `cf-req-1`, delivered before the reads run |
| `fixtures/reads.json` | every read with nothing playing (`next_episode`, `information`, `assets`, `supplied_chapters`, `preview`: stale) and with bad arguments (state `invalid`) |

The stand-in host plays nothing (`ctx.playback.current()` is None), so `next_episode` for `cf-req-1` answers `stale`:
the value heard cannot be read back through the kit. Its reads answer bad arguments with `{state: invalid}` rather than
raising, so no case is marked `"refused"`.

## Checklist

- [x] **Ids only.** Curated information matches by stated (scheme, value) ids and position only; supplied assets and
      chapters by the observation's full-file identity; the playing request comes from `ctx.playback.current()`, never
      from the page.
- [x] **Every fact has a source.** Information carries its publisher's `source_label` and provider labels; assets and
      chapters their `provenance` and supplier; Next Up passes on the signal's `basis` (not who emitted it).
- [x] **`none` only for real absence.** `next_episode` is `none` only when nothing was heard for the request playing;
      an incomplete scan is `unavailable`, never `no_match`; a moved-on video is `stale`.
- [ ] **Budget declared.** Not met in full: `information` rebuilds a publisher's index inside the read (up to `SCAN` =
      500 manifest calls, backend.py `Information._index`), not in `ctx.spawn`; only the host's read bound limits it.
- [x] **Pace declared.** It reaches no network service: only Cinema's local contracts (curated manifests, source
      assets, chapter sets) and the next-episode signal.
- [x] **Nothing kept from a withdrawn activation.** The backend spawns nothing and writes no storage; its listener and
      watches go at stop (the conformance run checks). The page part's `unmount` is not covered by the kit.
- [x] **No presentation.** `styles` is empty; the page part draws through `cinema.surfaces` descriptors only.
