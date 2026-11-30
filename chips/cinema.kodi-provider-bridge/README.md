# cinema.kodi-provider-bridge (Kodi Provider Bridge)

The Kodi add-ons installed in Cinema as a **listing source** for Cinema's Search. It offers search and browse through
`cinema.media-provider` (majors 1 and 2), as any source chip does, and Cinema's Search asks it the way it asks any
listing provider: by a descriptor rule (no `sources`/`resolve`), never by name, so a video provider is never asked twice.

Until 2026-11-24 this was core code (`kodi_media_provider.py`) with its own switch. Bridge slice 1 (2026-11-19) made it a
projection over Cinema's platform listing service; slice 2 moved that projection here, unchanged. Core keeps:
- the platform listing service `cinema.addon-listings/1`, always provided;
- "Use in search", the execution lock and its bounded wait;
- Kodi, the add-ons and their orchestration, playback, the window and the renderer.

The chip declares `consumes cinema.addon-listings/1`. That declaration is the permission: a module that does not
declare it is refused the service, and the plan shows it before the chip is installed or turned on.

**On/off is Kodi add-on access in Cinema (1.1.0; host 1.11.0).** The chip declares the capability `kodi-addons`: it IS the
Kodi add-on access provider. Cinema opens its Kodi add-ons ONLY while an ON chip declaring it is running (consuming the
listings alone is no such authority; a stopped or failed provider closes them). While this chip is off, Cinema refuses every add-on operation at its host boundary:
search, browsing add-ons and Home shelves of add-on folders, add-on settings, running and playing from add-ons, saved or
queued add-on items and any action that was loaded before. Nothing in Kodi is changed: add-on files, their settings,
sign-ins and history stay as they are, so turning this chip on again brings them back without reinstalling or signing in.
Cinema's own playback of chip sources is not an add-on and keeps working.

A profile that had the built-in bridge is offered an explicit choice in Chips (core `cinema_bridge_migration`):
- **Resume:** where it was on.
- **Keep off:** where it was off.

Nothing is turned on or trusted silently.

Developer documentation: this README and `fixtures/` are not part of the package.

Conformance (from a Sandwich core checkout):

```
python engine/chip_conformance.py <path>/chips/cinema.kodi-provider-bridge
```

Its roles are `source` (a listing provider) and `backend`. The fixtures stand in for the platform listing service with
its rules: cancel, the consumer's lifetime and expired locators. The run checks that:
- search works, including one source by name;
- a failing add-on is a note, never the whole answer;
- an add-on without search is refused;
- a folder browses, and an unknown locator is expired;
- a cancelled search is cancelled;
- after it is turned off, nothing of it is registered and a held provider answers nothing.

Core's `tests/test_addon_listings.py` compares its answers with a recording of the built-in bridge, made before slice 1.

## Checklist

- [x] **Ids only.** An item's identity is only what its listing states, per action token: there is no identity call
      per row, and nothing is matched by title.
- [x] **Every fact has a source.** Each item names its add-on (`source`, `source_label`); notes name the add-on that
      failed.
- [x] **`none` only for real absence.** An add-on that fails is a `provider_failed` note, not "no results"; "No …
      results." is said only for an add-on that listed nothing.
- [x] **Budget declared.** The platform service bounds every listing: one add-on call at a time, a bounded wait for
      the lock, cancellation. This chip adds no waiting of its own.
- [x] **Pace declared.** It reaches no service itself; Kodi runs the add-ons one at a time.
- [x] **Nothing kept from a withdrawn activation.** It keeps nothing. A listing still running when it is turned off is
      answered `provider_unavailable` (its lease, checked by the platform before and after the work) and commits
      nothing.
- [ ] **No presentation.** Not met: it carries each listing's own `presentation` (label, artwork handles, actions),
      as the built-in bridge did, because the page's Search draws add-on results as their listing shows them. Moving
      that drawing out of the data is page work for later.
