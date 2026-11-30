# Advanced Media (cinema.advanced-media)

Curated media information for Cinema: partial manifests of the titles you keep (`cinema.curated-manifest` 1), chapter
sets you import for one exact file (`cinema.chapter-sets` 1), per-playback chapter thumbnails (`cinema.source-assets` 1),
a Library with Find sources and Link, and trailers inside a title's thumbnail through the core's trailer service.

**Franchise cards (0.16.0).** With a franchise answer of `cinema.metadata/1` minor 3, it composes the card's shelves
from what the answer states and nothing else: one shelf per series in release order (numbered order when the page asks
and the series' numbering is valid); shelves of spin-offs, remakes, cuts, adaptations and versions only from typed
relations; then films, other films and series; "Episodes of" each series; "Series not stated by the source"; "Not
openable here" as information rows; episodes the source names with no title to open, one row per series; the
franchise's groups; connected works only when the viewer shows them, one per work, each relation naming the member it
connects through; and the answer's coverage note (a paused card says what is not read yet, never that it could not be
read). Shelves are bounded (12 series, 6 derived, 8 episode shelves; the rest named) so these disclosures always fit.
On a title card it lists the related works by their stated kind ("Source work", "Spin-off of", "Also based on ...").
Since 0.16.1 each work sharing a source is named by its own shared work ("Also based on" that source, or "Other versions
of" a shared parent edition, never a version of the title itself); a work of another kind says so ("Film" on a series
card); and the card says what the related-works ask came to: looking, still being read, how many were found but not
read, or that they could not be read just now (asked again, or when the title is opened again). 0.16.2: an answer still
cut short after its retries says to open the title again to read more. An older Franchises
plugin's answer keeps its stated series shelves, "Linked through" and its count, never Editions or
Spin-offs shelves derived from its legacy fields.

## Conformance

```
python engine/chip_conformance.py <this folder>
```

Offline fixtures (synthetic values only):

| File | What it is |
|---|---|
| `fixtures/storage.json` | two kept titles (one with a valid link, one whose link went invalid when the title changed), one malformed kept record, library records, one stored chapter set |
| `fixtures/reads.json` | every backend read: its stated-absence answer, its refusals of bad arguments, and a successful path where one is observable |

Nothing plays and no peer service is registered in the run: trailers answer `absent` (no stated identity), Find sources
starts and its tracked work ends with `provider_unavailable`. The three services it provides have no contract file in
core, so the kit checks only that each declares `CONTRACT_OPERATIONS` and is withdrawn after stop (no `services.json`).

## Checklist

- [x] **Ids only.** Trailers and enrichment are asked by the opaque item token and stated ids only; a kept title is
      joined by media type and exact id, never by title. The one name-based step is the user's own Find sources: its
      results are candidates only, linked only when the user confirms one, and refused when an id or kind conflicts.
- [x] **Every fact has a source.** Manifest facts carry `provenance`/`confidence`; discovery candidates and links carry
      their provider and source labels; chapter sets carry producer, supplier "user" and accuracy "unverified".
- [x] **`none` only for real absence.** Reads distinguish `absent`, `unavailable` (with a reason), `invalid`, `stale` and
      `refused`; a missing provider is `unavailable`/`provider_unavailable`, never an empty result.
- [ ] **Budget declared.** Reads answer at once and long work runs in `ctx.spawn`, but the Enrichment-style and trailer
      workers wait on their own wake event (backend.py:361, backend.py:1983) rather than `ctx.stopping`, so they end up to
      about 1 s after stopping is set, not promptly; `stop()` (backend.py:2059) does not wake them.
- [x] **Pace declared.** It reaches no network itself; services are asked one lookup at a time on its own workers, an
      unavailable answer is retried only after 60 s, and trailer focus changes supersede unasked queries.
- [x] **Nothing kept from a withdrawn activation.** State is in `ctx.storage`; a build after stopping never publishes
      (Publisher.alive), late discovery and enrichment answers are discarded, and the run shows no write after stop.
- [ ] **No presentation.** `styles` is empty and surfaces are descriptors, but the trailer player builds its own
      `div`/`iframe`/`video` elements (ui/main.mjs:968, 991, 993) and sets inline geometry and opacity
      (ui/main.mjs:1152-1165), using the page's `.c-media` vocabulary under `page.media`.
