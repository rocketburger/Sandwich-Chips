"""Downloader 0.3.2: adaptive parallel ranges (at most two fetches per stream), against the PRODUCTION streaming.py
(loaded by path). The origin is an in-memory cinema.media-transfer/1 stand-in that can limit each connection's rate,
limit the aggregate rate, gate reads, refuse links, push back with busy / Retry-After, and records every open and
close. No network, no app, no profile.

    python -m unittest discover -s tests -p test_downloader_parallel_ranges.py

Rates are real time (sleeps proportional to bytes) with wide margins; the cooldown uses a fake clock. Python 3.8."""
import importlib.util
import os
import threading
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.join(os.path.dirname(HERE), 'chips', 'cinema.downloader', 'streaming.py')
KiB, MiB = 1 << 10, 1 << 20
PATTERN = bytes(range(251))                   # a period no MiB-aligned offset error can hide


def load():
    spec = importlib.util.spec_from_file_location('downloader_streaming_par_%x' % id(object()), PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def body(size):
    return (PATTERN * (size // len(PATTERN) + 1))[:size]


def wait_for(check, seconds=10.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.005)
    return check()


class Origin(object):
    def __init__(self, data, per_conn=None, aggregate=None, interrupt_on_close=True):
        self.data, self.per_conn, self.aggregate, self.interrupt = data, per_conn, aggregate, interrupt_on_close
        self.lock, self.agg_lock = threading.Lock(), threading.Lock()
        self.gate = threading.Event()
        self.gate.set()
        self.fetches, self.opens, self.closes = {}, [], []
        self.active, self.max_active, self.n = 0, 0, 0
        self.script = None                    # (index, args) -> an answer instead of opening, or None
        self.validators = {'etag': '"v"'}

    def range_open(self, args):
        with self.lock:
            self.n += 1
            index = self.n
            self.opens.append((args['start'], args['end'], args['request'].get('rev', 0)))
        answer = self.script(index, args) if self.script else None
        if answer is not None:
            return answer
        if args.get('validators') and args['validators'].get('etag') != self.validators.get('etag'):
            return {'state': 'ok', 'value': {'outcome': 'validator_changed'}}
        with self.lock:
            fetch = 'r-%032x' % index
            self.fetches[fetch] = dict(position=args['start'], stop=args['end'] + 1, closed=False)
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        return {'state': 'ok', 'value': {'outcome': 'ok', 'fetch': fetch, 'total': len(self.data), 'validators': dict(self.validators)}}

    def range_read(self, args):
        f = self.fetches.get(args['fetch'])
        if f is None:
            return {'state': 'ok', 'value': {'outcome': 'network', 'data': b'', 'done': False}}
        while not self.gate.wait(0.01):
            if self.interrupt and f['closed']:
                return {'state': 'ok', 'value': {'outcome': 'network', 'data': b'', 'done': False}}
        if self.interrupt and f['closed']:
            return {'state': 'ok', 'value': {'outcome': 'network', 'data': b'', 'done': False}}
        n = min(args.get('max', 256 * KiB), f['stop'] - f['position'])
        if self.per_conn:
            time.sleep(n / float(self.per_conn))
        if self.aggregate:
            with self.agg_lock:
                time.sleep(n / float(self.aggregate))
        data = self.data[f['position']:f['position'] + n]
        f['position'] += n
        return {'state': 'ok', 'value': {'outcome': 'ok', 'data': data, 'done': f['position'] >= f['stop']}}

    def range_close(self, args):
        with self.lock:
            f = self.fetches.pop(args['fetch'], None)
            if f is not None:
                f['closed'] = True
                self.active -= 1
                self.closes.append(args['fetch'])
        return {'state': 'ok', 'value': {}}


class Clock(object):
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class Base(unittest.TestCase):
    def setUp(self):
        self.m = load()

    def tune(self, **values):
        for name, value in values.items():
            old = getattr(self.m, name)
            setattr(self.m, name, value)
            self.addCleanup(setattr, self.m, name, old)

    def session(self, origin, size, slots=None, clock=None, memory_max=None, reacquire=None, request=None):
        live = self.m.CachedSession('s-' + '0' * 24, request or {'stated': {}, 'core': {}, 'rev': 0}, origin, size, dict(origin.validators),
                                    reacquire or (lambda r: None), memory_max=memory_max, clock=clock or time.monotonic, slots=slots)
        self.addCleanup(live.release)
        return live

    def disjoint(self, live):
        with live.cond:
            spans = sorted((c['position'], c['end']) for c in live.claims.values() if not c['cancelled'])
        return all(a[1] < b[0] for a, b in zip(spans, spans[1:]))

    def drain(self, live, data, seconds, start=0, reader=1, checks=None):
        """Reads as fast as the session serves, for `seconds`; returns (bytes served, seconds waited)."""
        position, waited, end = start, 0.0, time.monotonic() + seconds
        while time.monotonic() < end and position < len(data):
            t0 = time.monotonic()
            got = live.read(position, MiB, 10.0, reader)
            waited += time.monotonic() - t0
            self.assertEqual(got, data[position:position + len(got)], 'exact bytes at %d' % position)
            if checks:
                checks(live)
            position += len(got)
        return position - start, waited


class Performance(Base):
    def setUp(self):
        Base.setUp(self)
        self.tune(ADAPT_WINDOW=0.25, HOLD_MIN=2.0)        # production: 1 s windows, holds from 4 s (the same ratio)

    def test_a_per_connection_limited_origin_delivers_more_with_a_second_fetch(self):
        data = body(160 * MiB)
        results = {}
        for mode in ('serial', 'adaptive'):
            origin = Origin(data, per_conn=8 * MiB)
            live = self.session(origin, len(data))
            if mode == 'serial':
                live.hold_until = float('inf')            # adaptation never starts a second fetch
            def checks(s):
                with s.cond:
                    self.assertLessEqual(s.store.bytes + s.inflight, s.memory_max)
                self.assertTrue(self.disjoint(s))
            served, _ = self.drain(live, data, 3.0, checks=checks)
            t0 = time.monotonic()                         # then: how long the player waits for the next 24 MiB
            position, end = served, served + 24 * MiB
            while position < end:
                got = live.read(position, MiB, 10.0, 1)
                self.assertEqual(got, data[position:position + len(got)])
                position += len(got)
            results[mode] = dict(served=served, next_24_mib_s=round(time.monotonic() - t0, 3), max_active=origin.max_active,
                                 escalations=live.stats['escalations'], max_parallel=live.stats['max_parallel'])
            live.release()
        serial, adaptive = results['serial'], results['adaptive']
        self.assertEqual((serial['max_active'], serial['escalations']), (1, 0), serial)
        self.assertEqual(adaptive['max_active'], 2, adaptive)
        self.assertGreaterEqual(adaptive['escalations'], 1, adaptive)
        self.assertGreater(adaptive['served'], 1.4 * serial['served'], results)      # a real increase in delivered, ready bytes
        self.assertLess(adaptive['next_24_mib_s'], 0.75 * serial['next_24_mib_s'], results)   # and the player waits less for the same bytes
        self.__class__.measured_per_connection = results

    def test_an_aggregate_limited_origin_goes_back_to_one_and_does_not_endlessly_escalate(self):
        data = body(160 * MiB)
        baseline = self.session(Origin(data, aggregate=8 * MiB), len(data))
        baseline.hold_until = float('inf')                # one fetch only: the same origin, the same run
        serial, _ = self.drain(baseline, data, 4.0)
        baseline.release()
        origin = Origin(data, aggregate=8 * MiB)
        live = self.session(origin, len(data))
        served, _ = self.drain(live, data, 4.0)
        stats = dict(live.stats)
        self.assertGreaterEqual(stats['downshifts'], 1, stats)           # a second fetch that does not help is dropped
        self.assertLessEqual(stats['escalations'], 2, stats)             # holds of 2, 4 s ...: bounded trials in 4 s
        self.assertGreater(live.hold, self.m.HOLD_MIN, 'the hold grew after a useless trial')
        self.assertGreater(served, 0.85 * serial, 'no harm: as much as one fetch delivers on the same origin (%d vs %d)' % (served, serial))
        self.__class__.measured_aggregate = dict(served=served, serial=serial, **{k: stats[k] for k in ('escalations', 'downshifts')})


class Correctness(Base):
    def force_two(self, live):
        self.tune(ADAPT_WINDOW=1e9)                       # no adaptation decisions: the test sets the level
        with live.cond:
            live.parallel = 2
            live.cond.notify_all()

    def test_two_fetches_never_overlap_and_the_combined_reservation_stays_within_the_budget(self):
        data = body(120 * MiB)
        origin = Origin(data, per_conn=32 * MiB)
        live = self.session(origin, len(data), memory_max=56 * MiB)
        self.force_two(live)
        peak = []

        def checks(s):
            with s.cond:
                held = s.store.bytes + s.inflight
                peak.append(held)
                self.assertLessEqual(held, s.memory_max)
            self.assertTrue(self.disjoint(s))
        served, _ = self.drain(live, data, 30.0, checks=checks)
        self.assertEqual(served, len(data))
        self.assertEqual(origin.max_active, 2)
        self.assertGreater(max(peak), live.forward, 'filled past the forward window, then evicted (120 MiB through 56 MiB)')
        self.assertLessEqual(live.stats['peak'], live.memory_max)

    def test_two_sessions_share_the_pool_without_starving_and_busy_is_backpressure(self):
        data = body(64 * MiB)
        origin = Origin(data, per_conn=16 * MiB)
        slots = self.m.StreamSlots(spare=1)
        a, b = self.session(origin, len(data), slots=slots), self.session(origin, len(data), slots=slots)
        self.force_two(a)
        with b.cond:
            b.parallel = 2
        served = {}

        def run(name, live):
            served[name] = self.drain(live, data, 2.0, reader=7)[0]
        threads = [threading.Thread(target=run, args=('a', a)), threading.Thread(target=run, args=('b', b))]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        self.assertLessEqual(origin.max_active, 3, 'Cinema\'s 3 per module: two first fetches and ONE spare')
        self.assertGreater(min(served.values()), 0.25 * max(served.values()), served)
        # core answers busy (its pool full): backpressure, never a session failure
        origin2 = Origin(body(8 * MiB))
        origin2.script = lambda index, args: {'state': 'refused', 'code': 'busy'} if index <= 20 else None
        live = self.session(origin2, 8 * MiB)
        got = live.read(0, MiB, 30.0, 1)
        self.assertEqual(got, origin2.data[:len(got)])
        self.assertEqual((live.state, live.stats['busy'] >= 20), ('ready', True))

    def test_a_seek_cancels_and_closes_both_fetches_and_late_completions_are_never_committed(self):
        data = body(96 * MiB)
        origin = Origin(data, interrupt_on_close=False)
        live = self.session(origin, len(data))
        self.force_two(live)
        self.assertEqual(live.read(0, 256 * KiB, 10.0, 1), data[:256 * KiB])
        origin.gate.clear()                               # both fetches now block inside a read
        self.assertTrue(wait_for(lambda: len([c for c in live.claims.values() if c['fetch']]) == 2))
        old = [(c['start'], c['end']) for c in live.claims.values()]
        before = len(origin.closes)
        far = 60 * MiB                                    # outside the tail zone: a seek, not a metadata read
        with self.assertRaises(self.m.Unavailable):
            live.read(far, MiB, 0.0, 2)                   # a seek: a new reader far away
        self.assertEqual(len(origin.closes) - before, 2, 'both obsolete fetches closed at once')
        origin.gate.set()                                 # their reads now complete late, with data
        self.assertEqual(live.read(far, MiB, 10.0, 2), data[far:far + MiB])
        self.assertTrue(wait_for(lambda: live.stats['discarded'] > 0))
        for start, end in old:
            self.assertEqual(live.store.available(start + 256 * KiB), 0, 'late bytes of an obsolete range were not committed')
        self.assertTrue(self.disjoint(live))

    def test_a_tail_metadata_read_during_parallel_prefetch_does_not_move_the_cursor(self):
        data = body(96 * MiB)
        origin = Origin(data, per_conn=64 * MiB)
        live = self.session(origin, len(data))
        self.force_two(live)
        self.drain(live, data, 0.5)
        cursor, generation = live.cursor, live.generation
        tail = len(data) - 64 * KiB
        self.assertEqual(live.read(tail, 64 * KiB, 10.0, 99), data[tail:])
        self.assertEqual((live.cursor, live.generation), (cursor, generation))

    def test_an_index_read_then_a_target_seek_during_a_hold_preempt_speculation_within_the_caps(self):
        """2026-11-29 (Cinema research/FAR-SEEK-CAUSE-2026-11-29.md): a player's seek in an indexed file first reads the
        index at the file's end, then the target. Both arrive while the origin is silent and both workers are blocked in
        speculative ranges; each must preempt one, be served exactly once bytes flow, and never exceed two fetches or the
        memory budget. The index read is metadata (the cursor stays); the target read is the seek (a new generation)."""
        data = body(96 * MiB)
        origin = Origin(data, per_conn=64 * MiB)
        live = self.session(origin, len(data))
        self.force_two(live)
        self.drain(live, data, 0.3)
        origin.gate.clear()                               # the hold: every fetch now blocks inside a read
        self.assertTrue(wait_for(lambda: len([c for c in live.claims.values() if c['fetch'] and not c['cancelled']]) == 2))
        cursor, generation = live.cursor, live.generation
        results = {}

        def read(name, offset, most, reader):
            results[name] = live.read(offset, most, 20.0, reader)
        index = len(data) - 4688                          # the Cues of the native fixture: the last 4688 bytes
        closes = len(origin.closes)
        t = threading.Thread(target=read, args=('index', index, 4688, 10))
        t.start()
        self.assertTrue(wait_for(lambda: len(origin.closes) > closes, 5.0), 'the index read preempted a speculative fetch')
        self.assertTrue(wait_for(lambda: live._claimed(index) is not None, 5.0), 'a fetch now covers the index')
        self.assertLessEqual(origin.max_active, 2)
        origin.gate.set()                                 # the hold lifts
        t.join(20)
        self.assertEqual(results.get('index'), data[index:], 'exact index bytes')
        self.assertEqual((live.cursor, live.generation), (cursor, generation), 'an index read is metadata: the cursor stays')
        origin.gate.clear()                               # silent again for the target
        self.assertTrue(wait_for(lambda: len([c for c in live.claims.values() if c['fetch'] and not c['cancelled']]) >= 1))
        target = 46 * MiB + 12345                         # far from the cursor, outside the tail zone: the seek
        t = threading.Thread(target=read, args=('target', target, MiB, 11))
        t.start()
        self.assertTrue(wait_for(lambda: live.generation == generation + 1, 5.0), 'the target read is the seek')
        self.assertTrue(wait_for(lambda: live._claimed(target) is not None, 5.0), 'a fetch now covers the target')
        origin.gate.set()
        t.join(20)
        got = results.get('target')
        self.assertTrue(got and got == data[target:target + len(got)], 'exact target bytes')
        self.assertLessEqual(origin.max_active, 2, 'never more than two fetches')
        self.assertLessEqual(live.stats['peak'], live.memory_max, 'within the memory budget')
        self.assertTrue(self.disjoint(live))

    def test_concurrent_expiry_reacquires_once_and_a_changed_validator_is_never_spliced(self):
        for changed in (False, True):
            data = body(48 * MiB)
            origin = Origin(data, per_conn=64 * MiB)
            calls = []
            expired = threading.Event()
            origin.script = lambda index, args: ({'state': 'ok', 'value': {'outcome': 'link_refused', 'http': 403}}
                                                 if expired.is_set() and args['request'].get('rev') == 0 else None)

            def reacquire(request):
                calls.append(request.get('rev'))
                time.sleep(0.05)                          # the other worker arrives while this one refreshes
                if changed:
                    origin.validators = {'etag': '"other"'}
                return dict(request, rev=1)
            live = self.session(origin, len(data), reacquire=reacquire)
            self.force_two(live)
            self.drain(live, data, 0.3)
            expired.set()
            position = live.cursor
            if changed:
                self.assertTrue(wait_for(lambda: live.state == 'failed', 10.0))
                self.assertEqual((live.code, calls), ('content_changed', [0]))
                self.assertEqual(live.store.bytes, 0, 'nothing kept, nothing spliced')
            else:
                served, _ = self.drain(live, data, 1.0, start=position)
                self.assertGreater(served, 0)
                self.assertEqual(calls, [0], 'ONE reacquisition for both workers')
                self.assertEqual((live.revision, live.request.get('rev')), (1, 1), 'the fresh link is kept (no stale refusal replaces it)')
                served_after, _ = self.drain(live, data, 0.5, start=position + served)
                self.assertEqual(live.request.get('rev'), 1)
            live.release()

    def test_retry_after_is_one_barrier_for_both_workers_that_a_success_or_a_notification_cannot_shorten(self):
        clock = Clock()
        data = body(64 * MiB)
        origin = Origin(data)
        live = self.session(origin, len(data), clock=clock)
        self.force_two(live)
        self.assertEqual(live.read(0, 256 * KiB, 10.0, 1), data[:256 * KiB])
        limited = threading.Event()
        origin.script = lambda index, args: ({'state': 'ok', 'value': {'outcome': 'rate_limited', 'retry_after': 30}}
                                             if not limited.is_set() and limited.set() is None else None)
        self.assertTrue(wait_for(lambda: live.not_before > clock.now, 10.0))
        barrier, count = live.not_before, len(origin.opens)
        for _ in range(30):                               # the other worker's success, reads, notifications
            with live.cond:
                live.cond.notify_all()
            time.sleep(0.005)
        self.assertTrue(wait_for(lambda: not live.claims, 10.0), 'in-flight work may finish')
        time.sleep(0.3)
        self.assertEqual((len(origin.opens), live.not_before), (count, barrier), 'no new range before the barrier, and it was not reset')
        clock.now = barrier + 0.01
        with live.cond:
            live.cond.notify_all()
        self.assertTrue(wait_for(lambda: len(origin.opens) > count))

    def test_release_while_both_fetches_are_blocked_closes_both_and_frees_everything(self):
        data = body(64 * MiB)
        origin = Origin(data)
        slots = self.m.StreamSlots(spare=1)
        live = self.session(origin, len(data), slots=slots)
        self.force_two(live)
        self.assertEqual(live.read(0, 256 * KiB, 10.0, 1), data[:256 * KiB])
        origin.gate.clear()
        self.assertTrue(wait_for(lambda: len([c for c in live.claims.values() if c['fetch']]) == 2))
        before = len(origin.closes)
        live.release()
        for thread in live.threads:
            thread.join(2.0)
            self.assertFalse(thread.is_alive(), 'every worker ended')
        self.assertEqual((len(origin.closes) - before, origin.active, live.claims, live.store.bytes, slots.spare), (2, 0, {}, 0, 1))
        origin.gate.set()


if __name__ == '__main__':
    unittest.main()
