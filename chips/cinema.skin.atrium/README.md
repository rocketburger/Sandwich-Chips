# cinema.skin.atrium (Atrium skin)

A second, light skin chip (`type: "skin"`, api 1): its tokens in `skin.css` and a complete renderer (`render.mjs`) for
`cinema.surface/1` surfaces and title cards (through the host's `kit.card()` when offered, a plain button otherwise).
Developer documentation: this file is not part of the installed package.

Conformance (from a Sandwich core checkout):

```
python engine/chip_conformance.py <path>/chips/cinema.skin.atrium
```

It checks the installer's validation, the tokens against the page's and the Cinema skin's, and 4.5:1 contrast for
text on surfaces, focused controls and selections. The renderer's drawing is checked by eye and by the page tests.

## Checklist

- [x] **Ids only.** It styles the page's semantic markup and data attributes, never a page id, a module's classes or
      its wording.
- [x] **Every fact has a source.** It adds no information; it draws what the page and modules state.
- [ ] **`none` only for real absence.** Partly: a surface's status is drawn with its state (`data-state`) and an error
      is marked apart (a red edge), and a list's `empty` text is drawn; `pending` has no look of its own (it reads as
      plain status text, where the Cinema skin also sets `aria-busy`).
- [x] **Budget declared.** The renderer draws synchronously.
- [x] **Pace declared.** It makes no requests and loads nothing from outside its folder.
- [x] **Nothing kept from a withdrawn activation.** No state is kept between draws. It has no shelf `motion`, so Home's
      reshelving is the page's plain redraw under Atrium.
- [x] **No presentation in data.** It is all presentation and no policy: no feature depends on this skin.
