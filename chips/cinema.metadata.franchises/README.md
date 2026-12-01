# Franchises (Wikidata) for Cinema

Optional, and off until you turn it on in Settings › Extensions › Cinema plugins. It gives Search one card for each
franchise or series that Wikidata states for what you typed. That card holds the films and series Wikidata states as
part of it, across studios, decades and continuities. Each film or series opens its own card, where Find in add-ons
looks for it.

Data from [Wikidata](https://www.wikidata.org/) (CC0). Cinema uses the Wikidata API but is not endorsed by Wikimedia.

## How it works: the same for every franchise (3.0.0)

No franchise, title, alias or member is written anywhere in this plugin. The only vocabulary it carries is a short list
of Wikidata classes (film, television series, episode, season, film series, media franchise and the like) and how they
relate; everything else is read from the data. The same steps run for any search:

1. **Seeds.** Wikidata's own entity search for your words gives up to five items.
2. **Anchor.** A card belongs to one ANCHOR. A seed that is a franchise or series of works is its own anchor. A film or
   series leads to the franchise it states (P8345), else to the series or set it states it is part of (P179, P361).
   Something that is not a screen work (a novel, a character) leads only to the franchise it states, never further. A
   stated franchise Wikidata cannot give is no anchor. A fictional universe opens a card of its own works (P1434).
   Search reads the seeds one by one within its request limit, offering each seed's anchor (once it has a screen work)
   before reading the next; a seed's class tree is climbed only as far as deciding where it leads needs. What the limit
   leaves unread is not offered, and the answer says it is partial.
   **When every seed was read and none leads anywhere (3.1.2).** Wikidata may rank the franchise itself past its first
   five items ("Predator": a game, the animal, spyware, a term and a person come first). Search then looks for your words
   once more, among groups of works only (items whose own class is a film series, series of works, franchise, canon or
   cycle), at most three, in Wikidata's order, within five more requests. Each is resolved exactly as a seed: a group is
   its own anchor, offered only with a screen work, never merged with another. It is not made when the seeds already
   offered a card, or could not all be read. It is also made when Wikidata's entity search finds nothing at all.
   **Not known is never "none".** An item whose classes are not read far enough to decide its role is not offered, but
   the answer then says it is partial (the cards found stay), or fails when it found none; so does a groups search that
   states more matching groups than the three it reads. Only a Search that read everything it found answers "no
   franchise", and only a complete answer is kept. Asking again reads on from what was kept, one more class round each.
   **The same for the probe bound (3.1.3):** Search checks at most six recognized franchises for a screen work; when it
   recognized more, the cards it checked stay and the answer says it is partial (or fails when none of them had one).
3. **Roles.** Every item's role comes from ALL its stated classes together, read up their class tree: an episode first
   (even when it is also called a film), then a season, a series, a film, a group, a setting. A class tree that cannot
   be read is said as unresolved, never guessed.
4. **Members.** A film or series is a member when it states the anchor (P8345), or a series or part-of (P179, P361) to a
   group already admitted, or a group admitted lists it (P527). Groups are admitted the same way. Episodes and pilots
   are listed under their series. An episode that states no series is listed apart as "series not stated by the
   source"; one that states it has NO series (an explicit "no value") is a standalone member.
5. **Kept apart.** A work that is only based on, a version of, set in or a spin-off of a member is a CONNECTION, one hop,
   shown only when you ask for connected works (at most 60; each is read, so one that opens as a title says so). A
   series a member is part of that states nothing about this anchor is
   named as "states no relation to this franchise", never counted. A work with no TMDB id that Cinema could open is
   listed by name as "not openable here", with why.

**Dates and status.** A member's date is what Wikidata states, at its stated precision (year, month or day): a film's
publication date (P577), a series' start time (P580, else P577). Deprecated dates are dropped; within one territory a
preferred date wins over a normal one; across territories the earliest. A work is "released" only when that date is in
the past. Otherwise it is unresolved and says why (a future or obsolete date, no date, an unfinished project); it is
never called cancelled. A film class or a TMDB movie id is what the source states about a work's kind, not proof of a
release.

**Relations.** Each member carries what it states, typed: franchise, series (with its number), part of, based on,
version of, setting, follows / followed by, spin-off of. A group's numbering is said as numeric, partial,
non-numeric, conflicting or none; Cinema's page offers numbered order only when it is valid.

**Reading in rounds (cinema.metadata/1 minor 3).** A large franchise is read in rounds. The first answer comes after at
most 3 requests (reusing what Search read) and carries a cursor; each later round makes at most 8 requests and
continues from where the last stopped (the remaining searches, pages beyond the first 50 hits, groups still to expand).
Cycles are read once. A whole franchise stops at 300 requests or 2,000 items and says so. A cursor belongs to this
activation, this card and this rule; it is forgotten after 10 minutes unused (at most 8 kept), and an unknown one
restarts the card and says it restarted. A plain ask (an older Cinema) makes at most 19 requests and says when it is
partial. Every answer carries `coverage`: what was read, admitted and still pending.

**Older keys.** A key from 2.x (one seed, or several joined by dots) opens the anchor it leads to; seeds that lead to
several anchors are answered as alternatives to choose from.

## Related works of one title (3.0.0)

On a film's or show's card, Cinema asks for its related works by its exact id (TMDB, else IMDb, else TheTVDB). The
plugin finds the one item with that id (an id two items state names neither, so the title's next id is asked; it never
guesses between them) and answers what Wikidata states, typed (`related`): what it is based on, the
works stating the same basis, the works based on it, remakes, cuts and adaptations (by their stated class or
qualifier), versions (P629, P747) and spin-offs. Each is listed with its year, country and original title. The older
`versions` list carries only stated versions (P629, P747): two works based on one novel are not called versions of each
other. A title that states none of these has no related works.

Since 3.1.0 (2026-11-30 review):
- **Each work opens as what it is.** Its role comes from its own classes (their superclasses read as a franchise's
  are), episode evidence first, and it opens only by a usable TMDB id of its own kind: a film by its movie id, a series
  by its TV id, an episode also classed as a film by its movie id only. Deprecated ids are never used. The asked title's
  kind decides nothing; the older `versions` list holds only works of the asked title's kind.
- **Shared works are kept.** Another edition of the same parent (both state P629 to it) is related through that parent
  (`via`), never called a version of this title. A work sharing a source names that source (`via`), one per source.
- **Only works that can open are classified (3.1.1).** A related work stating no usable TMDB id in either namespace cannot
  open, whatever its classes are, so its class chain is not climbed: it stays named with its relation and source, with
  no ref and no role claimed. Works with an id are still classified in full. (Measured on Andor: its 40 related works,
  many of them games, attractions and places with deep class graphs, needed 8 asks before; see the cinema-web delivery
  record.) Answers kept by 3.1.0 mean the same and are kept.
  **A franchise card's connections too (3.1.3):** each one-hop work outside the franchise is read (its name and ids), but
  its class chain is climbed only when it states a usable id; the rows are the same. (Measured on a cold Star Wars card:
  48 class reads were for 5 such works, none with an id.) Kept answers mean the same and are kept.
- **What was not read is said.** Each relation search reads one page of 40, a title's related works are at most 40;
  what the source states beyond that is counted (`coverage.unread`, the answer is partial). An answer cut short by its
  budget says so (`coverage.interrupted`): it is never kept, and asking again reads on from the facts already kept. Cut
  short before the title is even found, the call fails (timed out), never an empty list.

**Coverage is what Wikidata's editors stated.** A film or series that states no such relation is missing. That is a gap
in the data; it is fixed in Wikidata, never with a rule here.

## Requests (1.1.0; limits 3.0.0)

- **Where.** HTTPS to `www.wikidata.org` only, through Cinema's bounded fetch.
- **Identified.** The User-Agent is `Sandwich-Franchises/<version> (https://github.com/rocketburger)`. That is the
  packaged version and the maintainer's public profile, nothing about you. Cinema sends it as given (until 2026-11-18
  Cinema replaced it with "Cinema").
- **One at a time.** Every search, open and background refresh goes through one gate: one request in flight, and
  request starts at most every 0.4 s. That is 150 a minute; "Request pace: Gentle" in the plugin's settings makes it 60.
  Wikimedia publishes 200 a minute for an identified client without an account. That is a published tier, not a promise:
  its services may still limit any client.
- **Order.** A card you opened goes first, then a search, then a refresh. A search you replaced by another one stops
  waiting.
- **Limits per call.** A search makes at most 12 requests. A franchise card's first round at most 3, each later round at
  most 8, a plain ask at most 19, a whole franchise at most 300; a title's related works at most 40 (3.1.0: their
  classes are read too; 20 before). Facts are read
  five items at a time, labels fifty at a time.
- **Throttling.** After an HTTP 429 or 503, or Wikidata's JSON `maxlag`, `ratelimited` or (3.1.0)
  `cirrussearch-too-busy-error` (its search backend overloaded; measured on 2026-11-30, when it was a hard failure and a
  title card showed no related works for it), nothing is asked until the cooldown ends. This holds for every caller and across a restart.
  - A stated Retry-After, in seconds or as a date, is kept in full.
  - Without one, the cooldown is 5 s, doubled each time, at most 300 s.
  - A call that can wait within its own time limit waits and asks again, at most twice. Otherwise the card or Search
    says it could not be read just now, never that there is no franchise. A round that is throttled keeps its place:
    the next round continues from it.

**Since 2.0.0 (metadata api 2).** The gate, the cooldown and turning the plugin on and off are Cinema's own, the same for
every chip: the manifest's `pace` declares one request in flight and at most 150 a minute, and the setting can only make
it slower. The plugin keeps its own limits, facts and answers. It needs a Sandwich with metadata api 2. A cooldown that
was running when you updated from 1.x is not carried over.

## Kept on this computer

The data is in Cinema's own folder for this plugin (`metadata-data/cinema.metadata.franchises/data`, at most 8 MiB).

**What is kept:**
- of each item read, only the facts used here, each statement with its rank, its qualifiers used here and its date
  precision: label, classes, the relations above, dates, TMDB, IMDb and TheTVDB ids, country of origin, original title,
  Wikidata's revision, and when it was read (3.0.0 keeps ranks and precision, so facts kept by an older version are
  read again);
- the answers to its searches;
- its last good (complete) answers.

**How long:**
- Item facts are reused for a week.
- Searches are reused for an hour, search answers for a day, and a franchise card for six hours.
- After that, the last good answer (at most 30 days old) is shown at once, marked "As read on ...", while it is read
  again in the background.

**Never kept:** a throttled, failed, partial or first-round read is never kept as an answer, and "no franchise" is kept
only when Wikidata's data says so. Answers kept by 2.x are never shown (3.0.0 keys its answers anew). 3.1.0 keys them anew
again (answer model 4: related works by their own kind, a franchise kept whole and paged per answer, distinct counts):
an answer kept by 3.0.0 is never shown, fresh or stale; the facts it was built from are reused.

## Checklist

The metadata starter's checklist, marked for this chip. `fixtures/` holds a synthetic Wikidata graph (no real
franchise) answering groups, group and versions; run it offline from Cinema's folder with
`python engine/chip_conformance.py <this folder>`. Every request is to the one API address with different parameters,
so `fixtures/responses.json` is keyed by the full request URL (address and query string, as Cinema's fetch forms it).
3.0.0 asks other requests than 2.x, so the answers were regenerated from one synthetic graph by Cinema's
`research/franchise-model-impl-2026-11-30/make_conformance_fixtures.py`.

- [x] **Ids only.** `versions` looks a title up by the exact TMDB, IMDb or TheTVDB id it is given (the `ids` it
      declares) and is not asked without one; `groups` takes a search's words, as that operation of the contract says,
      and `group` only a key its own `groups` gave.
- [ ] **Every fact has a source.** Partly met: each member, part, connection and related work names its Wikidata item
      and the properties stating it, but answers carry no `retrieved_at` (only a stale card's `as_of`).
- [x] **`none` only for real absence.** `none` is answered only for an item Wikidata states is missing; failures,
      throttling, error answers and a search hit that states another id than the one asked fail. (A search that finds
      nothing is answered as an empty list.)
- [x] **Budget declared.** groups and group 40 s, versions 30 s, within the contract; every request goes through
      `host.fetch`, and the chip adds its own request limits (above).
- [x] **Pace declared.** `pace`: one request in flight, at most 150 a minute; the "Gentle" setting makes it slower.
- [ ] **Nothing kept from a withdrawn activation.** Not met: facts and answers are per activation (`host.local`,
      `host.store`) and a withdrawn one writes nothing, and its cursors are refused; but module globals still hold the
      latest search's key, the in-flight and refreshing calls, the cursors' table and request counters across
      activations.
- [ ] **No presentation.** Not met: values are plain (no markup), but a card or edition list that the data names no
      title for is titled with the English word "Franchise", and reasons carry an English text beside their code.
