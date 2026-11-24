# cinema.skin.cinema (Cinema skin)

Sandwich's Cinema look as a skin chip (`type: "skin"`, api 1): the design tokens in `skin.css` and a renderer
(`render.mjs`) that draws `cinema.surface/1` surfaces, title cards (through the host's `kit.card()`), Home's shelf motion
(`motion.leave` / `motion.settle`) and an episode tile's show line. Developer documentation: this file is not part of the
installed package (the catalogue builder ships manifest, `skin.css` and `render.mjs` only).

Conformance (from a Sandwich core checkout):

```
python engine/chip_conformance.py <path>/chips/cinema.skin.cinema
```

It checks the installer's validation, that every token `skin.css` defines is one the page reads, that every Cinema
token is defined, and 4.5:1 contrast for text on surfaces, focused controls and selections. It does not look at the
renderer's drawing: that is checked by eye (Settings › Interface at 1280×800 and 960×540) and by the page tests.

## Checklist

- [x] **Ids only.** It styles the page's semantic markup and data attributes (`[data-card]`, `[data-card-art]`,
      `small[data-card-context]`), never a page id, a module's classes or its wording.
- [x] **Every fact has a source.** It adds no information; it draws what the page and modules state.
- [x] **`none` only for real absence.** Surfaces' `empty`, `error` and `pending` states are drawn by the renderer as
      distinct states.
- [x] **Budget declared.** The renderer draws synchronously; shelf motion holds nothing on a card after it settles,
      and the page waits at most 1.2 s for `leave()`.
- [x] **Pace declared.** It makes no requests and loads nothing from outside its folder (the only URL in `render.mjs` is
      the SVG namespace).
- [x] **Nothing kept from a withdrawn activation.** No state is kept between draws; swapping skins redraws every
      surface from its descriptor.
- [x] **No presentation in data.** It is all presentation and no policy: no feature depends on this skin.
