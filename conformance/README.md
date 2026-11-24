# Chip conformance

Every chip in `chips/` must pass these checks before its version is listed in a catalogue.
- **Static checks:** `tools/check_chips.py [--core <Sandwich core checkout>]` covers the manifest and artifact checks below, plus source-only content.
- **Contract checks** (2026-11-23): `tools/check_chips.py --core <Sandwich core checkout> --contracts` also runs core's
  contract kit against this checkout: the answer envelope and schema checks (`tests/test_contracts.py`), and every
  metadata chip's answers, recorded while its own offline tests run, read against `contracts/cinema.metadata/1.json`
  (`tests/test_metadata_contract.py`). A field the contract does not describe, or an answer it cannot read, fails.
- **Type checks** (2026-11-23, chip standards step 7b): a new chip starts from core's starter for its type
  (`templates/`: metadata, source, feature, account provider, skin), and core's `engine/chip_conformance.py <folder>`
  runs that type's checks offline against its own fixtures. Since 2026-11-24 it checks EVERY role a chip plays
  (metadata, metadata-legacy for api 1, account, source, service:<contract>, backend, page, signals, skin), and every
  shipped chip carries its own `fixtures/` (synthetic, offline) and a README `## Checklist`: run it over `chips/*`.
  Metadata api 1 chips are reported `legacy` (read through core's cinema_compat, pending migration), never as api 2
  conformant. A rule a chip does not meet on purpose is excused only in the kit's own EXCEPTIONS table, and printed.
- **Runtime boundary** (2026-11-24): a chip folder's root `README.md`, `fixtures/` and `tests/` are developer-only
  (`tools/build_catalogue.py` DEVELOPER_ONLY): never packaged. An artifact holds exactly the runtime files; a change to
  developer files leaves its bytes, a runtime change needs a new version.
- **Behaviour checks:** install, update, remove and lifetime run in core's test suite (`tests/test_chips.py`, `tests/test_chips_routes.py`) and its local-catalogue validation (`research/provider-extraction-2026-11-18/lifecycle.py` in the Sandwich repository).

**Manifest and artifact**
- The manifest validates for its kind (`metadata` api 1 or `extension` api 2).
- It has a valid `chip` section (format 1): type, publisher, category, requires, conflicts and network.
- The artifact rebuilds byte for byte (`tools/build_catalogue.py` is deterministic).
- A published version is never rebuilt with other bytes.

**Install, update and remove**
- It installs OFF, and none of its code runs before it is turned on.
- It updates by being staged, and the update is applied at the next start, keeping its data and settings.
- A failing update rolls back to the previous version and is rejected.
- Removing it keeps its data. Deleting the data is a separate step and deletes only what the chip owns.

**Lifetime**
- Turned off, on again or removed while working, it makes no further request, applies nothing and keeps nothing.
- Sandwich still works with the chip absent.

**Dependencies**
- Each required dependency is planned visibly and never turned on by itself.
- An optional dependency that is missing degrades the chip with a stated reason.

**Appearance** (from the skin milestone on)
- Its settings and surfaces are readable in both skins at 1280×800 and 960×540, and in safe mode.
