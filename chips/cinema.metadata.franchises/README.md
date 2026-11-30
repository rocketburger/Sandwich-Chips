# Franchises (Wikidata) for Cinema

Optional, and off until you turn it on in Settings › Extensions › Cinema plugins. It gives Search one card for each
cross-media franchise that Wikidata's relations connect to what you typed. That card holds the franchise's films and
series across studios, decades and continuities. Each film or series opens its own card, where Find in add-ons looks
for it.

Data from [Wikidata](https://www.wikidata.org/) (CC0). Cinema uses the Wikidata API but is not endorsed by Wikimedia.

## How it works: the same for every franchise

No franchise, title, alias or member is written anywhere in this plugin. The same steps run for any search:

1. **Seeds.** Wikidata's own entity search for your words gives up to five items. Only works count: an item that states
   a publication date, a start time (a series), an author or a director, or that is an identified film or series. A
   media franchise or series of works counts too. A character, a place or a concept is never followed.
2. **Roots.** Each seed, plus what it states:
   - its media franchise (P8345);
   - the series it is part of (P179);
   - what it is based on (P144);
   - the works it follows or is followed by (P155, P156).
3. **Series.** Film series, novel series, series of works and franchise items that relate to a root become roots too.
4. **Members.** Films and series with a TMDB id (P4947 or P4983) that state based on, part of the series, media
   franchise, or part of (P361: a spin-off) with any root, and any root that is itself an identified film or series (the
   original format the others are based on). Seasons and episodes are never members. The TMDB plugin opens them.

**Opening a card sooner (2.2.0).** When Cinema can show a card in two parts (it asks progressively, cinema.metadata/1
minor 2), the card lists its first members after one more read, reusing what Search already read (the seeds, the roots
and the member search). It says it is still being read, and then the whole card follows, exactly as it would be
without this, with no request made twice. Nothing is dropped, cut or reordered to be fast: the first part is the whole
card's first members, as the whole card lists them. A first part is never kept as the card's answer. If the rest cannot
be read just now, the members already shown stay and the card says so.

**Seeds that belong together.** Seeds whose roots meet, or whose identified titles meet, are one card. A seed that shares
nothing with the others is its own card: your words may also name an unrelated work, and its adaptations are another
franchise.

The card is named as the data names it: a seed that is a franchise, else the media franchise, else the source work, else
the seed. Each member is labelled with its film series, or else what it is based on, with its form (animated, television
film, miniseries), and with its **country of origin** (P495) and **original title** (P1476). A format made in many
countries has many editions with one name; the country is what tells them apart.

## Other editions of one title (1.2.0)

On a film's or show's card, Cinema asks for its other editions by its exact id (TMDB, else IMDb, else TheTVDB). The
plugin finds the one item with that id, then every identified work of the same kind based on (P144) the same original,
and the original itself. Each is listed with its year, country and original title, the original first. The card links
to the whole franchise too. A title based on nothing, that nothing is based on, has no other editions.
Members are sorted by release date, which is a sorting, not a viewing order.

**Coverage is what Wikidata's editors linked.** The card says how many works Wikidata links in all, and how many open as
titles here. A film or series that states no such relation, or relates only to a work your words did not reach, is
missing. That is a gap in the data; it is fixed in Wikidata, never with a rule here.

## Requests (1.1.0; limits 1.2.0)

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
- **Limits per call.** A search makes at most 8 requests. Opening a franchise makes at most 18, a title's other editions
  at most 14: at most 40 titles each, their facts read five at a time.
- **Throttling.** After an HTTP 429 or 503, or Wikidata's JSON `maxlag` or `ratelimited`, nothing is asked until the
  cooldown ends. This holds for every caller and across a restart.
  - A stated Retry-After, in seconds or as a date, is kept in full.
  - Without one, the cooldown is 5 s, doubled each time, at most 300 s.
  - A call that can wait within its own time limit waits and asks again, at most twice. Otherwise the card or Search
    says it could not be read just now, never that there is no franchise.

**Since 2.0.0 (metadata api 2).** The gate, the cooldown and turning the plugin on and off are Cinema's own, the same for
every chip: the manifest's `pace` declares one request in flight and at most 150 a minute, and the setting can only make
it slower. The plugin keeps its own limits, facts and answers. It needs a Sandwich with metadata api 2. A cooldown that
was running when you updated from 1.x is not carried over.

## Kept on this computer

The data is in Cinema's own folder for this plugin (`metadata-data/cinema.metadata.franchises/data`, at most 8 MiB).

**What is kept:**
- of each item read, only the facts used here: label, the relations above, dates, TMDB, IMDb and TheTVDB ids, country
  of origin, original title, Wikidata's revision, and when it was read (1.2.0 keeps more of each item, so facts kept by
  an older version are read again);
- the answers to its searches;
- its last good answers.

**How long:**
- Item facts are reused for a week.
- Searches are reused for an hour, search answers for a day, and a franchise card for six hours.
- After that, the last good answer (at most 30 days old) is shown at once, marked "As read on ...", while it is read
  again in the background.

**Never kept:** a throttled, failed or partial read is never kept as an answer, and "no franchise" is kept only when
Wikidata's data says so.

## Checklist

The metadata starter's checklist, marked for this chip. `fixtures/` holds a synthetic Wikidata graph (no real
franchise) answering groups, group and versions; run it offline from Cinema's folder with
`python engine/chip_conformance.py <this folder>`. Every request is to the one API address with different parameters,
so `fixtures/responses.json` is keyed by the full request URL (address and query string, as Cinema's fetch forms it).

- [x] **Ids only.** `versions` looks a title up by the exact TMDB, IMDb or TheTVDB id it is given (the `ids` it
      declares) and is not asked without one; `groups` takes a search's words, as that operation of the contract says,
      and `group` only a key its own `groups` gave.
- [ ] **Every fact has a source.** Not met: Cinema names this chip as the source and each member names its Wikidata
      item, but answers carry no `retrieved_at` (only a stale card's `as_of`).
- [x] **`none` only for real absence.** `none` is answered only for a seed item Wikidata states is missing;
      failures, throttling, error answers and a search hit that states another id than the one asked fail. (A search
      that finds nothing is answered as an empty list.)
- [x] **Budget declared.** groups and group 40 s, versions 30 s, within the contract; every request goes through
      `host.fetch`, and the chip adds its own request limits (8, 18 and 14).
- [x] **Pace declared.** `pace`: one request in flight, at most 150 a minute; the "Gentle" setting makes it slower.
- [ ] **Nothing kept from a withdrawn activation.** Not met: facts and answers are per activation (`host.local`,
      `host.store`) and a withdrawn one writes nothing, but module globals still hold the latest search's key, the
      in-flight and refreshing calls, and request counters across activations.
- [ ] **No presentation.** Not met: values are plain (no markup), but a card or edition list that the data names no
      title for is titled with the English word "Franchise".
