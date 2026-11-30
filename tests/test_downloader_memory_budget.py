"""Downloader 0.3.1: the per-stream memory budget as a Settings preference (2026-11-29), with the PRODUCTION Downloader
(loaded by path, its real manifest), core's preference rules (cinema_extensions.preferences) and core's cached-session
test stack (cinema-web tests/test_cached_streaming.py: core range IO, the real loopback connector). No network, no app,
no profile.

- the declared preference: 128 / 256 / 512 MiB, default 256 (0.3.0's fixed budget), valid for core's Settings;
- each choice reaches a NEW production CachedSession; a session already open keeps its budget;
- a stored value that is not a declared choice, or an unreadable store, gives the default;
- over budget at the smallest choice: retained plus in-flight bytes never exceed it, and every byte served is exact.

    SANDWICH_CORE=<core checkout> python -m unittest discover -s tests -p test_downloader_memory_budget.py

Python 3.8 compatible."""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
CHIPS = os.path.dirname(HERE)
CORE = os.environ.get('SANDWICH_CORE') or os.path.normpath(os.path.join(CHIPS, '..', '..', 'cinema-web'))
os.environ.setdefault('SANDWICH_CHIPS_SOURCE', CHIPS)          # core's helpers load THIS checkout's Downloader
for path in (os.path.join(CORE, 'tests'), CORE, os.path.join(CORE, 'engine')):
    if path not in sys.path:
        sys.path.insert(0, path)
import _sandwich_paths  # noqa: F401,E402
import json
import unittest

import cinema_extensions  # noqa: E402
from test_cached_streaming import CachedStack, KodiReader  # noqa: E402
from test_source_execution import ADDRESS, served  # noqa: E402
from test_cached_streaming_store import Media, session as plain_session, invariant, wait_for  # noqa: E402
import test_cached_streaming as tcs  # noqa: E402

MiB = 1 << 20


def manifest():
    import test_source_execution as tse
    return json.loads((tse.DOWNLOADER / 'manifest.json').read_text(encoding='utf-8'))


class Budget(unittest.TestCase):
    def stack(self):
        stack = CachedStack(self)
        self.addCleanup(stack.close)
        return stack

    def serve(self, stack):
        stack.capable.size = len(tcs.BIG)
        return served(stack.origin, ADDRESS, tcs.BIG)

    def test_the_declared_preference_is_valid_for_settings_with_the_old_budget_as_default(self):
        found = cinema_extensions.preferences(manifest(), invalid=lambda message: self.fail(message))
        self.assertEqual([p['key'] for p in found], ['stream_memory_mb', 'stream_disk_mb', 'stream_disk_writes_mb', 'node_saves', 'node_streams'])
        self.assertEqual((found[4]['choices'], found[4]['default']), ([0, 1], 0), '0.7.0: node streams are OFF by default')
        self.assertEqual((found[3]['choices'], found[3]['default']), ([0, 1], 0), '0.7.0: node saves are OFF by default')
        # 0.5.0: the disk reserve's two preferences are valid too, OFF by default, the daily write limit 8 GiB
        disk, writes = found[1], found[2]
        self.assertEqual((disk['choices'], disk['default']), ([0, 1024, 2048, 4096], 0))
        self.assertEqual((writes['choices'], writes['default']), ([2048, 8192, 32768], 8192))
        self.assertTrue(all(len(p['help']) < 400 for p in found), 'no help is cut short by Settings')
        pref = found[0]
        self.assertEqual((pref['key'], pref['kind'], pref['choices'], pref['default'], pref['unit']),
                         ('stream_memory_mb', 'choice', [128, 256, 512], 256, 'MiB'))
        self.assertIn('depends on', pref['help'], 'no duration is promised')
        self.assertNotIn('never written', pref['help'])
        self.assertIn('storage', manifest()['capabilities'], 'kept in its own storage, as every chip preference')

    def test_each_choice_reaches_a_new_production_session(self):
        for mib in (128, 256, 512, None):
            stack = self.stack()
            self.serve(stack)
            if mib is not None:
                stack.ctx.storage.set('stream_memory_mb', mib)
            action, where = stack.play()
            self.assertIsNotNone(where, 'a cached session')
            self.assertEqual(stack.live(action).memory_max, (mib or 256) * MiB, mib)
            self.assertEqual(stack.executor.describe({})['value']['intents']['stream']['memory_max'], (mib or 256) * MiB)

    def test_an_open_session_keeps_its_budget_and_the_next_one_takes_the_new_choice(self):
        stack = self.stack()
        self.serve(stack)
        first, (port, token) = stack.play('callid0001')
        stack.ctx.storage.set('stream_memory_mb', 128)          # changed in Settings while it plays
        self.assertEqual(KodiReader(port, token).read(0, MiB), tcs.BIG[:MiB], 'it still plays')
        self.assertEqual(stack.live(first).memory_max, 256 * MiB, 'the open stream is not changed')
        second, _ = stack.play('callid0002')
        self.assertEqual(stack.live(second).memory_max, 128 * MiB, 'the next stream takes the new choice')

    def test_a_stored_value_that_is_not_a_declared_choice_gives_the_default(self):
        for bad in ('512', 512.0, True, 1024, 0, -256, None, [512], {'mib': 512}):
            stack = self.stack()
            self.serve(stack)
            stack.ctx.storage.set('stream_memory_mb', bad)
            self.assertEqual(stack.module._executor.memory_budget(), 256 * MiB, repr(bad))
        stack = self.stack()

        class Broken(object):
            def get(self):
                raise OSError('unreadable')
        stack.module._executor.ctx.storage = Broken()
        self.assertEqual(stack.module._executor.memory_budget(), 256 * MiB, 'an unreadable store gives the default')


class OverBudget(unittest.TestCase):
    def test_at_the_smallest_choice_retained_plus_in_flight_never_exceed_it_and_bytes_are_exact(self):
        size = 200 * MiB
        pattern = bytes(range(251))                          # a period that no MiB offset error hides
        data = (pattern * (size // len(pattern) + 1))[:size]
        media = Media(data)
        live = plain_session(media, size, memory_max=128 * MiB)
        self.addCleanup(live.release)
        self.assertEqual(live.memory_max, 128 * MiB)
        first = live.read(0, MiB, 10.0, 1)
        self.assertEqual(first, data[:MiB])
        # Let the fetcher fill ahead as far as the budget allows (no reads meanwhile), then look at the cap itself.
        filled = wait_for(lambda: live.store.first_missing(live.cursor) - live.cursor >= live.forward - 2 * MiB, 30.0)
        self.assertTrue(filled, 'the buffer filled ahead to its forward target')
        with live.cond:
            held = live.store.bytes + live.inflight
        self.assertLessEqual(held, live.memory_max)
        self.assertGreater(held, 96 * MiB, 'filled near the 128 MiB budget')
        position, reads, peak = MiB, 1, held
        while position < 150 * MiB:
            got = live.read(position, MiB, 10.0, 1)
            self.assertEqual(got, data[position:position + len(got)])
            with live.cond:
                self.assertTrue(invariant(live.store))
                held = live.store.bytes + live.inflight
                self.assertLessEqual(held, live.memory_max)
                peak = max(peak, held)
            position += len(got)
            reads += 1
        got = live.read(size - 64 * 1024, 64 * 1024, 10.0, 2)  # an index read at the end
        self.assertEqual(got, data[size - 64 * 1024:])
        got = live.read(10 * MiB, MiB, 10.0, 3)                # a seek back
        self.assertEqual(got, data[10 * MiB:11 * MiB])
        with live.cond:
            self.assertLessEqual(live.store.bytes + live.inflight, live.memory_max)
        self.assertGreater(150 * MiB, live.memory_max, 'more was played than the budget holds: eviction had to happen')
        self.assertLessEqual(live.stats['peak'], live.memory_max)


if __name__ == '__main__':
    unittest.main()
