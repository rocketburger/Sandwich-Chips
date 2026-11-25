# AniBridge 0.2.0, frozen (test input only)

The api 1 AniBridge, copied byte for byte from git (chips/cinema.identity.anibridge at 0.2.0; unchanged up to Sandwich-Chips
d7d8392) before 0.3.0 moved it to metadata api 2. Never edited. Used:
- by tests/test_downloader_anibridge.py, to compare every query of 0.2.0 (api 1, core's Dataset) and 0.3.0 (api 2, the
  Downloader, core's transfer) over the same recorded mappings, and to prove the api 1 copy is adopted and a rollback works;
- by Sandwich core's tests/test_identity_mapping.py, for core's api 1 identity path (still supported for installed older
  and third-party chips).
Not a chip of this repository: it is not under chips/, and nothing builds or publishes it.
