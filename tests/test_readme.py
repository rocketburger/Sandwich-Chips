"""The README lists every chip once and no chip that is gone, and states no version: a version lives in the manifest."""
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class Readme(unittest.TestCase):
    def test_lists_exactly_the_chips_here(self):
        listed = re.findall(r'^\| `(cinema\.[\w.-]+)` \|', (ROOT / 'README.md').read_text(encoding='utf-8'), re.M)
        self.assertEqual(sorted(listed), sorted(p.parent.name for p in (ROOT / 'chips').glob('*/manifest.json')))

    def test_states_no_version(self):
        self.assertEqual(re.findall(r'\b\d+\.\d+\.\d+\b', (ROOT / 'README.md').read_text(encoding='utf-8')), [])

    def test_the_nightly_release_carries_every_chip_as_it_is(self):
        listed = {c['id']: c['version'] for c in json.loads((ROOT / 'starter/nightly.json').read_text(encoding='utf-8'))['chips']}
        here = (json.loads(p.read_text(encoding='utf-8')) for p in (ROOT / 'chips').glob('*/manifest.json'))
        self.assertEqual(listed, {m['id']: m['version'] for m in here})


if __name__ == '__main__':
    unittest.main()
