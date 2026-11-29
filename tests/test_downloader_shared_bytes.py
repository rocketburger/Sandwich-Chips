"""Downloader 0.4.0 (2026-11-29; Cinema research/SHARED-BYTES-2026-11-29.md): the save consumer of a cached stream session,
against the PRODUCTION streaming.py scheduler (claims, workers, slots, memory budget). The origin is the in-memory
cinema.media-transfer/1 stand-in of test_downloader_parallel_ranges (it can gate reads and records every open and close).
The executor and core's partial files are exercised end to end in Cinema's tests/test_shared_bytes.py.

    python -m unittest discover -s tests -p test_downloader_shared_bytes.py

Python 3.8."""
import os
import sys
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_downloader_parallel_ranges import KiB, MiB, Base, Origin, body, wait_for  # noqa: E402


class SaveConsumer(Base):
    def force_two(self, live):
        self.tune(ADAPT_WINDOW=1e9)
        with live.cond:
            live.parallel = 2
            live.cond.notify_all()

    def covered(self, origin, offset):
        return [o for o in origin.opens if o[0] <= offset <= o[1]]

    def test_simultaneous_holes_of_the_player_and_a_save_are_fetched_once(self):
        data = body(64 * MiB)
        origin = Origin(data, per_conn=64 * MiB)
        live = self.session(origin, len(data))
        self.force_two(live)
        self.assertEqual(live.read(0, 256 * KiB, 10.0, 1), data[:256 * KiB])
        live.attach_save('job-a', 40 * MiB)
        origin.gate.clear()                                  # silent: both will wait on the same hole
        hole, got = 40 * MiB, {}
        player = threading.Thread(target=lambda: got.__setitem__('player', live.read(hole, MiB, 20.0, 2)))   # a seek there
        saver = threading.Thread(target=lambda: got.__setitem__('save', live.save_take('job-a', hole, MiB, 20.0)))
        player.start()
        saver.start()
        self.assertTrue(wait_for(lambda: self.covered(origin, hole), 5.0))
        time.sleep(0.3)
        origin.gate.set()
        player.join(20)
        saver.join(20)
        self.assertEqual(len(self.covered(origin, hole)), 1, 'one fetch for the hole both waited on (single-flight)')
        self.assertEqual(got['player'], data[hole:hole + len(got['player'])])
        self.assertEqual(got['save'], data[hole:hole + len(got['save'])])
        self.assertLessEqual(origin.max_active, 2)

    def test_a_save_never_moves_the_playback_cursor_and_playback_demand_comes_first(self):
        data = body(96 * MiB)
        origin = Origin(data, per_conn=32 * MiB)
        live = self.session(origin, len(data))
        self.force_two(live)
        self.drain(live, data, 0.3)
        cursor = live.cursor
        live.attach_save('job-a', 0)
        position, served = 0, 0
        while served < 6 * MiB:                              # the save consumes from the start, linearly
            got = live.save_take('job-a', position, MiB, 10.0)
            self.assertEqual(got, data[position:position + len(got)])
            position += len(got)
            served += len(got)
        self.assertEqual(live.cursor, cursor, 'the save never moved the playback cursor')
        far = 70 * MiB
        origin.gate.clear()
        with live.cond:
            busy_before = [c for c in live.claims.values() if not c['cancelled']]
        closes = len(origin.closes)
        t = threading.Thread(target=lambda: live.read(far, MiB, 20.0, 9))    # a seek while the save works
        t.start()
        self.assertTrue(wait_for(lambda: live.cursor == far, 5.0), 'the seek moved the PLAYER\'s cursor only')
        self.assertTrue(wait_for(lambda: live._claimed(far) is not None, 5.0), 'the seek target is fetched first')
        with live.cond:
            self.assertEqual(live.saves['job-a']['position'], position, 'the save keeps its own position')
        origin.gate.set()
        t.join(20)
        got = live.save_take('job-a', position, MiB, 20.0)
        self.assertEqual(got, data[position:position + len(got)], 'the save goes on from where it was')
        self.assertLessEqual(origin.max_active, 2, 'never more than two fetches')
        self.assertLessEqual(live.stats['peak'], live.memory_max, 'one budget for both consumers, in flight included')
        self.assertTrue(len(origin.closes) >= closes and busy_before is not None)

    def test_a_save_never_preempts_the_player_but_the_player_preempts_a_save_fetch(self):
        self.tune(SAVE_YIELD=0)
        data = body(96 * MiB)
        origin = Origin(data, per_conn=64 * MiB)
        live = self.session(origin, len(data), memory_max=48 * MiB)   # a 16 MiB forward window: 40/60/80 MiB are holes
        self.force_two(live)
        self.assertEqual(live.read(0, 256 * KiB, 10.0, 1), data[:256 * KiB])
        self.assertTrue(wait_for(lambda: not live.claims, 10.0))   # the player's read-ahead settles (its window is full)
        origin.gate.clear()
        live.attach_save('job-a', 40 * MiB)
        live.attach_save('job-b', 60 * MiB)
        for job, at in (('job-a', 40 * MiB), ('job-b', 60 * MiB)):  # two saves wait on two holes: both workers on save work
            threading.Thread(target=lambda j=job, a=at: self._quiet(live.save_take, j, a, MiB, 5.0), daemon=True).start()
        self.assertTrue(wait_for(lambda: len([c for c in live.claims.values() if c.get('for_save') and c['fetch']]) == 2, 5.0))
        closes = len(origin.closes)
        t = threading.Thread(target=lambda: live.read(80 * MiB, MiB, 20.0, 5))   # the player's demand arrives
        t.start()
        self.assertTrue(wait_for(lambda: len(origin.closes) == closes + 1, 5.0), 'exactly one save fetch was preempted')
        self.assertTrue(wait_for(lambda: live._claimed(80 * MiB) is not None, 5.0), 'the player\'s demand is fetched')
        origin.gate.set()
        t.join(20)
        # the reverse: with both workers on the player's work (its demand and its read-ahead), a save's hole cancels nothing
        self.assertTrue(wait_for(lambda: not [c for c in live.claims.values() if c['fetch']], 10.0))
        origin.gate.clear()
        threading.Thread(target=lambda: self._quiet(live.read, 30 * MiB, MiB, 5.0, 77), daemon=True).start()
        self.assertTrue(wait_for(lambda: len([c for c in live.claims.values() if not c.get('for_save') and c['fetch']]) == 2, 5.0))
        closes = len(origin.closes)
        live.attach_save('job-c', 50 * MiB)
        self._quiet(live.save_take, 'job-c', 50 * MiB, MiB, 1.0)
        self.assertEqual(len(origin.closes), closes, 'a save never preempts the player')
        origin.gate.set()
        self.assertLessEqual(origin.max_active, 2)

    @staticmethod
    def _quiet(call, *args):
        try:
            return call(*args)
        except Exception:
            return None

    def test_a_save_keeps_a_bounded_window_and_a_refetch_after_eviction_is_counted(self):
        self.tune(SAVE_KEEP=2 * MiB, SAVE_YIELD=0)
        data = body(80 * MiB)
        origin = Origin(data, per_conn=64 * MiB)
        live = self.session(origin, len(data), memory_max=48 * MiB)
        position = 0
        while position < 8 * MiB:                            # the player reads the first 8 MiB (deterministic, not timed)
            got = live.read(position, MiB, 10.0, 1)
            self.assertEqual(got, data[position:position + len(got)])
            position += len(got)
        live.attach_save('job-a', 0)
        got = live.save_take('job-a', 0, MiB, 10.0)
        self.assertEqual(got, data[:len(got)])
        far = 60 * MiB                                       # the player seeks far: the start falls out of its window
        self.assertEqual(live.read(far, MiB, 10.0, 7)[:16], data[far:far + 16])
        with live.cond:
            live._evict()
            held_start = live.store.available(0)
        self.assertEqual(held_start, 0, 'not pinned: only the save\'s own bounded window is kept')
        position = len(got) + 3 * MiB                        # beyond what its window kept, inside what was fetched before
        with live.cond:
            self.assertGreater(live._seen_overlap(position, position + MiB), 0, 'these bytes were committed once')
            self.assertEqual(live.store.available(position), 0, 'and evicted since')
        refetched = live.stats['save_refetched']
        got = live.save_take('job-a', position, MiB, 10.0)
        self.assertEqual(got, data[position:position + len(got)])
        with live.cond:
            self.assertLessEqual(live.store.bytes + live.inflight, live.memory_max)
        self.assertGreater(live.stats['save_refetched'], refetched, 'a refetch after eviction is counted, never silent')

    def test_stopping_playback_leaves_the_save_its_session_and_the_last_consumer_ends_it(self):
        data = body(32 * MiB)
        origin = Origin(data, per_conn=64 * MiB)
        live = self.session(origin, len(data))
        self.assertEqual(live.read(0, 256 * KiB, 10.0, 1), data[:256 * KiB])
        live.attach_save('job-a', 0)
        self.assertTrue(live.release_playback(), 'a save is attached: the session lives on for it')
        self.assertEqual((live.playback, live.cursor, live.state), (False, None, 'ready'))
        position = 0
        while position < len(data):
            got = live.save_take('job-a', position, MiB, 10.0)
            self.assertEqual(got, data[position:position + len(got)])
            position += len(got)
        self.assertLessEqual(origin.max_active, 2)
        live.detach_save('job-a')
        self.assertEqual(live.state, 'released', 'the last consumer ends it')

    def test_late_bytes_of_an_obsolete_generation_never_reach_a_save(self):
        data = body(96 * MiB)
        origin = Origin(data, per_conn=64 * MiB, interrupt_on_close=False)
        live = self.session(origin, len(data))
        self.force_two(live)
        self.assertEqual(live.read(0, 256 * KiB, 10.0, 1), data[:256 * KiB])
        origin.gate.clear()
        self.assertTrue(wait_for(lambda: len([c for c in live.claims.values() if c['fetch']]) >= 1))
        old = [(c['start'], c['end']) for c in live.claims.values()]
        with self.assertRaises(self.m.Unavailable):
            live.read(60 * MiB, MiB, 0.0, 2)                 # a seek: the old ranges are obsolete
        live.attach_save('job-a', 70 * MiB)                  # a save elsewhere
        origin.gate.set()
        got = live.save_take('job-a', 70 * MiB, MiB, 20.0)
        self.assertEqual(got, data[70 * MiB:70 * MiB + len(got)])
        for start, end in old:
            if not 70 * MiB <= start < 70 * MiB + self.m.SAVE_KEEP:
                self.assertEqual(live.store.available(start + 256 * KiB), 0, 'late bytes of an obsolete range were not committed')


class GatedBacking(object):
    """A partial backing whose read is in flight until the gate opens; it then answers `answer` (wrong bytes on purpose:
    if they ever reached a reader, the test would see them)."""

    def __init__(self, answer, durable):
        self.answer, self.durable = answer, durable
        self.gate, self.entered = threading.Event(), threading.Event()

    def read(self, offset, most):
        self.entered.set()
        self.gate.wait(10)
        return self.answer[:most], self.durable


class LateBackingBytes(Base):
    """0.4.0 correction R3: bytes of a backing read that was in flight when the session ended, or when its backing was
    replaced or dropped, are discarded (as late network bytes are), never answered."""

    def test_a_backing_read_in_flight_when_the_session_is_released_answers_nothing(self):
        data = body(32 * MiB)
        live = self.session(Origin(data, per_conn=64 * MiB), len(data))
        gated = GatedBacking(b'\xee' * MiB, 8 * MiB)
        live.set_backing(gated, 8 * MiB)
        out = {}

        def player():
            try:
                out['data'] = live.read(0, MiB, 5.0, 1)
            except Exception as exc:
                out['error'] = type(exc).__name__
        t = threading.Thread(target=player)
        t.start()
        self.assertTrue(gated.entered.wait(5), 'the read is in its backing IO')
        live.release()                                       # the playback (and the session) ends meanwhile
        gated.gate.set()
        t.join(10)
        self.assertNotIn('data', out, 'nothing answered after the session ended')
        self.assertEqual(out.get('error'), 'Ended')
        self.assertEqual(live.stats['backing_discarded'], MiB, 'the late bytes were discarded')

    def test_a_backing_read_in_flight_when_the_backing_is_dropped_is_discarded_and_fetched_instead(self):
        data = body(32 * MiB)
        origin = Origin(data, per_conn=64 * MiB)
        live = self.session(origin, len(data))
        gated = GatedBacking(b'\xee' * MiB, 8 * MiB)         # its (late) answer would be the WRONG bytes
        live.set_backing(gated, 8 * MiB)
        out = {}
        t = threading.Thread(target=lambda: out.__setitem__('data', live.read(0, MiB, 10.0, 1)))
        t.start()
        self.assertTrue(gated.entered.wait(5))
        live.set_backing(None, 0)                            # the save's file is no longer that representation (restart)
        gated.gate.set()
        t.join(10)
        self.assertEqual(out['data'], data[:len(out['data'])], 'the reader got the representation\'s bytes, fetched (still authorized)')
        self.assertEqual(live.stats['backing_discarded'], MiB)
        self.assertTrue(any(o[0] == 0 for o in origin.opens), 'fetched from the origin instead')


if __name__ == '__main__':
    unittest.main()
