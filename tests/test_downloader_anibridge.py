"""The production Downloader (cinema.downloader 0.1.0) and AniBridge 0.3.0 together, through Sandwich core's REAL seams:
the extension host (cinema_backends.BackendHost) runs the Downloader, the metadata registry runs AniBridge, core's
transfer platform (cinema_transfer) downloads and publishes, the service registry joins them. Only the network is
substituted: a recorded answer per URL, every request recorded. No live service, no app, no native UI.

Also: AniBridge 0.2.0, FROZEN (tests/frozen/cinema.identity.anibridge-0.2.0, copied from git at 0.2.0, never edited),
runs on core's api 1 path over the SAME recorded mappings, and every query is answered identically by both.

    SANDWICH_CORE=<core checkout> python -m unittest discover -s tests -p test_downloader_anibridge.py

Python 3.8 (Kodi's) compatible: it uses only what core's run38 unittest stand-in offers."""
import hashlib
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
CHIPS = os.path.dirname(HERE)
CORE = os.environ.get('SANDWICH_CORE') or os.path.normpath(os.path.join(CHIPS, '..', '..', 'cinema-web'))
for path in (CORE, os.path.join(CORE, 'engine')):
    if path not in sys.path:
        sys.path.insert(0, path)

import cinema_backends  # noqa: E402
import cinema_extensions  # noqa: E402
import cinema_identity  # noqa: E402
import cinema_metadata  # noqa: E402
import cinema_services  # noqa: E402
import cinema_settings_model  # noqa: E402
import cinema_transfer  # noqa: E402

ANIBRIDGE, DOWNLOADER = 'cinema.identity.anibridge', 'cinema.downloader'
FROZEN = os.path.join(HERE, 'frozen', 'cinema.identity.anibridge-0.2.0')
MANIFEST = json.load(open(os.path.join(CHIPS, 'chips', ANIBRIDGE, 'manifest.json'), encoding='utf-8'))
URL = MANIFEST['fetches']['mappings']['url']
RECORDED = json.dumps(json.load(open(os.path.join(CHIPS, 'chips', ANIBRIDGE, 'fixtures', 'responses.json'), encoding='utf-8'))[URL]['body']).encode('utf-8')
SYNTHETIC = json.dumps({           # core's own synthetic v3 rows (tests/test_identity_mapping.py), small: MIN_SOURCES lowered
    '$meta': {'schema_version': '3.0.0'}, '$includes': ['https://example.invalid/never-followed.json'],
    'anilist:1': {'tmdb_show:228059:s1': {'1-12': '1-12'}, 'tvdb_show:400:s1': {'1-12': '1-12'}},
    'anilist:2': {'tmdb_show:228059:s2': {'1-12': '1-12'}, 'tvdb_show:400:s2': {'1-12': '1-12'}},
    'anilist:3': {'tvdb_show:400:s0': {'1': '3'}},
    'anilist:4': {'tmdb_show:1:s1': {'1-12': '1-12'}, 'tmdb_show:2:s1': {'1-12': '1-12'}},
    'anilist:5': {'tmdb_movie:777': {'1': '1'}, 'imdb_movie:tt0000777': {'1': '1'}},
    'anilist:6': {'tmdb_show:228059:s1': {'1-12': None}},
    'anilist:7': {'tmdb_show:9:s1': {'1-12': '1-12'}, 'tmdb_show:9:s2': {'13-24': '1-12'}},
    'tmdb_show:228059:s1': {'anilist:99': {'1-12': '1-12'}},
    'mal:50': {'tmdb_show:228059:s1': {'1-12': '1-12'}}}).encode('utf-8')


class Response(object):
    def __init__(self, body, gate):
        self.body, self.pos, self.gate = body, 0, gate

    def read(self, n=-1):
        if self.gate is not None:
            self.gate.wait(10)
        chunk = self.body[self.pos:] if n is None or n < 0 else self.body[self.pos:self.pos + n]
        self.pos += len(chunk)
        return chunk

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class Network(object):
    """The substituted network: a body (or an exception) for the one declared URL; every request is recorded, and any
    other URL is a failure of the test (no undeclared IO)."""
    def __init__(self, body=RECORDED):
        self.body, self.gate, self.asked, self.lock = body, None, [], threading.Lock()

    def opener(self, hosts=None):
        network = self

        class Opener(object):
            def open(self, request, timeout=None):
                with network.lock:
                    network.asked.append(request.full_url)
                if request.full_url != URL:
                    raise AssertionError('undeclared request: %s' % request.full_url)
                if isinstance(network.body, Exception):
                    raise network.body
                return Response(network.body, network.gate)
        return Opener()

    def count(self):
        with self.lock:
            return len(self.asked)


class Contract(object):
    """What the extension host needs of the playback contract here: the service registry and owner lifetimes."""
    def __init__(self, services):
        self.services, self.lifetimes = services, services.lifetimes

    def owner_gone(self, owner, reason=None):
        self.services.owner_gone(owner)

    def stop_events(self):
        pass


def eventually(test, seconds=10.0):
    end = time.time() + seconds
    while time.time() < end:
        value = test()
        if value:
            return value
        time.sleep(0.02)
    return test()


def runtime_copy(source, target):
    """A chip's runtime files only (never README.md, fixtures/ or tests/), as its package holds them."""
    os.makedirs(target)
    for name in os.listdir(source):
        if name in ('README.md', 'fixtures', 'tests', '__pycache__'):
            continue
        path = os.path.join(source, name)
        if os.path.isfile(path):
            shutil.copyfile(path, os.path.join(target, name))


class World(object):
    """One Sandwich profile: the extension host with the Downloader, the metadata registry with AniBridge, core's transfer
    platform, one service registry."""

    def __init__(self, root, network, anibridge=os.path.join(CHIPS, 'chips', ANIBRIDGE), min_sources=None):
        self.root, self.network = root, network
        cinema = os.path.join(root, 'profile', 'userdata', 'cinema')
        self.cinema = cinema
        self.services = cinema_services.ServiceRegistry()
        self.extensions = cinema_extensions.Registry(os.path.join(cinema, 'extensions'), os.path.join(cinema, 'extension-settings.json'),
                                                     os.path.join(cinema, 'extension-data'))
        self.platform = cinema_transfer.Platform(
            self.services.lifetimes, opener=network.opener,
            may_transfer=lambda owner: 'transfer' in ((self.extensions.extensions.get(owner) or {}).get('manifest') or {}).get('capabilities', []))
        self.services.provide('cinema.platform', 'cinema.transfer', 1, 'cinema', self.platform.service())
        self.services.gone_listeners.append(self.platform.owner_gone)
        if not os.path.isdir(os.path.join(cinema, 'extensions', DOWNLOADER)):
            runtime_copy(os.path.join(CHIPS, 'chips', DOWNLOADER), os.path.join(cinema, 'extensions', DOWNLOADER))
            self.extensions = cinema_extensions.Registry(os.path.join(cinema, 'extensions'), os.path.join(cinema, 'extension-settings.json'),
                                                         os.path.join(cinema, 'extension-data'))
        self.backends = cinema_backends.BackendHost(self.extensions, Contract(self.services))
        self.backends.STOP_LIMIT, self.backends.JOIN_LIMIT = 1.0, 1.0
        self.backends.sync_all()
        if not os.path.isdir(os.path.join(cinema, 'metadata', ANIBRIDGE)):
            runtime_copy(anibridge, os.path.join(cinema, 'metadata', ANIBRIDGE))
        self.metadata = cinema_metadata.Registry(os.path.join(cinema, 'metadata'), os.path.join(cinema, 'metadata-settings.json'),
                                                 fetch=lambda *a, **k: None)
        self.metadata.services, self.metadata.transfers = self.services, self.platform
        self.min_sources = min_sources

    # the two chips
    def downloader(self, on=True):
        self.extensions.update(DOWNLOADER, on)
        if on:
            assert eventually(lambda: self.backends.status()['running'].get(DOWNLOADER, {}).get('state') == 'running'), self.backends.last
            return self.backends.records[DOWNLOADER].module
        assert eventually(lambda: DOWNLOADER not in self.backends.status()['running'])

    def anibridge(self, on=True):
        self.metadata.update(ANIBRIDGE, enabled=on)
        if on and self.min_sources is not None:
            self.metadata.plugins[ANIBRIDGE].module.MIN_SOURCES = self.min_sources

    def store(self):
        return cinema_transfer.Published(cinema_metadata.fetched_folder(self.metadata, self.metadata.plugins[ANIBRIDGE], 'mappings'))

    def ask(self, ids, media_type='tvshow', fresh=True):
        if fresh:
            self.metadata.cache.clear()
        return self.metadata.call('identity', {'media_type': media_type, 'ids': ids}, strict=True)

    def identity(self, ids, media_type='tvshow'):
        self.metadata.cache.clear()
        return self.metadata.identity(media_type, ids)

    def published(self):
        return eventually(lambda: self.store().current())

    def close(self):
        self.backends.close() if hasattr(self.backends, 'close') else None
        for ident in list(self.backends.records):
            self.extensions.update(ident, False)


class Integration(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.network = Network()
        self.world = World(self.root, self.network)

    def tearDown(self):
        self.world.close()
        shutil.rmtree(self.root, ignore_errors=True)

    def test_end_to_end_one_download_then_answers_from_the_published_copy(self):
        world = self.world
        world.anibridge()
        self.assertEqual(world.ask({'anilist': '940001'})['state'], 'failed', 'no copy and no provider: declined, never guessed')
        self.assertEqual(world.metadata.identity_state(), 'preparing')
        world.downloader()
        world.ask({'anilist': '940001'})                                   # its lookup asks the provider (non-blocking)
        meta = world.published()
        self.assertEqual((meta['generation'], self.network.asked), (1, [URL]))
        self.assertEqual(world.metadata.identity_state(), 'ready')
        found = world.identity({'anilist': '940001'})
        self.assertEqual([r['level'] for r in found['relations']], ['work', 'installment'])
        shown = next(p for p in world.metadata.public() if p['id'] == ANIBRIDGE)['dataset']
        self.assertEqual((shown['state'], shown['generation'], shown['source']), ('ready', 1, 'github.com'))
        self.assertNotIn('metadata-data', json.dumps(shown))

    def test_frequent_lookups_share_one_grant_one_job_and_one_transfer(self):
        world = self.world
        world.anibridge()
        self.network.gate = threading.Event()
        module = world.downloader()
        for i in range(30):                                               # far more than the 8-grant bound
            world.ask({'anilist': '940001'})
        self.assertEqual(len([g for g in world.platform.grants.values() if g.grantor[0] == ANIBRIDGE]), 1, 'one grant reused')
        running = [t for t in world.platform.transfers.values() if t.state not in cinema_transfer.TERMINAL]
        self.assertEqual(len(running), 1, 'one transfer, never cancelled or restarted')
        self.assertEqual(len(module._instance.jobs), 1, 'one job keyed on the consumer and its fetch')
        self.network.gate.set()
        self.assertEqual(world.published()['generation'], 1)
        for i in range(20):
            world.ask({'anilist': '940001'})
        time.sleep(0.3)
        self.assertEqual(self.network.count(), 1, 'fresh: never asked again')

    def test_a_restarted_downloader_and_fresh_data_do_not_download_again(self):
        world = self.world
        world.anibridge()
        world.downloader()
        world.ask({'anilist': '940001'})
        world.published()
        world.downloader(False)
        world.downloader()
        for i in range(10):
            world.ask({'anilist': '940001'})
        time.sleep(0.3)
        self.assertEqual(self.network.count(), 1, 'freshness is read from the published copy (describe), not a memory')

    def test_a_failure_backs_off_across_a_restart_and_a_rate_limit_is_honoured(self):
        from urllib.error import HTTPError
        world = self.world
        world.anibridge()
        self.network.body = HTTPError(URL, 503, 'Unavailable', {'Retry-After': '900'}, None)
        module = world.downloader()
        world.ask({'anilist': '940001'})
        handle = world.services.get('cinema.datasets', 1, 'downloader')
        grant = world.metadata.plugins[ANIBRIDGE].activation.host().grant('mappings', handle)
        facts = eventually(lambda: (lambda a: a['value'] if a['value']['state'] == 'failed' else None)(handle.status({'grant': grant})))
        self.assertGreaterEqual(facts['retry_at'] - time.time(), 890, 'the service\'s Retry-After, in full')
        world.downloader(False)
        world.downloader()
        for i in range(5):
            world.ask({'anilist': '940001'})
        time.sleep(0.3)
        self.assertEqual(self.network.count(), 1, 'the back-off is kept in its storage across a restart')

    def test_a_servers_wait_over_an_hour_or_as_a_date_is_kept_in_full_across_a_restart(self):
        # Downloader 0.1.1 / cinema.transfer/1 minor 2: the server's not-before minimum is never shortened; its own
        # back-off (at most an hour) is separate. Modeled clock: an hour and a minute later is still before the server's time.
        import email.utils
        from urllib.error import HTTPError
        for header, wait in (('7200', 7200), (email.utils.formatdate(time.time() + 3 * 3600, usegmt=True), 3 * 3600)):
            root = tempfile.mkdtemp()
            try:
                network = Network(HTTPError(URL, 503, 'Unavailable', {'Retry-After': header}, None))
                world = World(root, network)
                world.anibridge()
                module = world.downloader()
                world.ask({'anilist': '940001'})
                handle = world.services.get('cinema.datasets', 1, 'downloader')
                grant = world.metadata.plugins[ANIBRIDGE].activation.host().grant('mappings', handle)
                facts = eventually(lambda: (lambda a: a['value'] if a['value']['state'] == 'failed' else None)(handle.status({'grant': grant})))
                self.assertGreaterEqual(facts['retry_at'] - time.time(), wait - 5, 'in full: %s' % header)
                world.downloader(False)
                module = world.downloader()                               # restarted
                module._wall = lambda: time.time() + 3660                 # past its own one-hour back-off, before the server's time
                for i in range(5):
                    world.ask({'anilist': '940001'})
                time.sleep(0.3)
                self.assertEqual(network.count(), 1, 'never before the server\'s time, also after a restart')
                module._wall = lambda: time.time() + wait + 60             # after it
                world.ask({'anilist': '940001'})
                self.assertTrue(eventually(lambda: network.count() == 2), 'asked again once it has passed')
                world.close()
            finally:
                shutil.rmtree(root, ignore_errors=True)

    def test_without_a_provider_it_answers_from_what_it_has_and_says_so(self):
        world = self.world
        world.anibridge()
        world.downloader()
        world.ask({'anilist': '940001'})
        world.published()
        consumes = world.metadata.plugins[ANIBRIDGE].consumes
        adapter = type('A', (), {'services': world.services, 'extensions': world.extensions})()
        self.assertEqual(cinema_settings_model.service_states(adapter, ANIBRIDGE, consumes)[0]['state'], 'live')
        world.downloader(False)
        self.assertEqual(cinema_settings_model.service_states(adapter, ANIBRIDGE, consumes)[0]['state'], 'off')
        self.assertEqual([r['level'] for r in world.identity({'anilist': '940001'})['relations']], ['work', 'installment'],
                         'turned off: still answers from its last good copy')
        self.assertEqual(self.network.count(), 1, 'and nothing downloads it instead (no core fallback)')
        shutil.rmtree(os.path.join(world.cinema, 'extensions', DOWNLOADER))   # removed
        world.extensions.unregister(DOWNLOADER) if hasattr(world.extensions, 'unregister') else None
        self.assertEqual(world.identity({'mal': '940002'})['relations'][0]['level'], 'item')

    def test_reappearing_provider_takes_new_authority_and_refreshes_when_stale(self):
        world = self.world
        world.anibridge()
        world.downloader()
        world.ask({'anilist': '940001'})
        first = world.published()['generation']
        world.anibridge(False)
        world.anibridge()                                                 # a new activation: its old grants ended
        module = world.downloader()
        module._wall = lambda: time.time() + 2 * 86400                    # two days later: the copy is stale
        world.ask({'anilist': '940001'})
        self.assertEqual(eventually(lambda: (world.store().current() or {}).get('generation') == first + 1 and first + 1), first + 1)
        self.assertEqual(self.network.count(), 2)

    def test_a_refused_corrupted_or_cancelled_refresh_keeps_the_previous_copy(self):
        world = self.world
        world.anibridge()
        module = world.downloader()
        world.ask({'anilist': '940001'})
        world.published()
        before = world.identity({'anilist': '940001'})
        module._wall = lambda: time.time() + 2 * 86400
        self.network.body = b'{"not": "an AniBridge v3 dataset"}'          # its own check refuses this
        world.ask({'anilist': '940001'})
        eventually(lambda: self.network.count() == 2)
        time.sleep(0.5)
        self.assertEqual(world.store().current()['generation'], 1)
        self.assertEqual(world.identity({'anilist': '940001'}), before, 'the previous copy still answers')
        self.network.body, self.network.gate = RECORDED, threading.Event()
        module._instance.jobs.clear()
        storage_key = module._instance._slot('%s:mappings' % ANIBRIDGE)
        world.extensions.storage_set(DOWNLOADER, storage_key, None)       # its back-off ended
        world.ask({'anilist': '940001'})
        eventually(lambda: any(t.state == 'running' for t in world.platform.transfers.values()))
        world.anibridge(False)                                            # turned off mid-transfer
        self.network.gate.set()
        time.sleep(0.5)
        self.assertEqual(world.store().current()['generation'], 1, 'nothing half-done is published')

    def test_a_new_generation_is_never_answered_from_a_cached_older_one(self):
        world = self.world
        world.anibridge()
        module = world.downloader()
        world.ask({'anilist': '940001'})
        world.published()
        self.assertEqual(world.metadata.identity('tvshow', {'anilist': '940004'}), None, 'no record, cached a day')
        changed = json.loads(RECORDED.decode('utf-8'))
        changed['anilist:940004'] = {'tmdb_movie:424242': {'1': '1'}}
        self.network.body = json.dumps(changed).encode('utf-8')
        module._wall = lambda: time.time() + 2 * 86400
        world.ask({'anilist': '940001'})
        eventually(lambda: world.store().current()['generation'] == 2)
        found = world.metadata.identity('tvshow', {'anilist': '940004'})   # NO cache clearing: keyed on the generation
        self.assertEqual(found['relations'], [{'level': 'item', 'ids': {'tmdb.movie': '424242'}}])


class FromApi1(unittest.TestCase):
    """The api 1 copy is adopted without a download, the api 1 files stay, and a rollback to 0.2.0 answers again."""

    def setUp(self):
        self.root = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def api1(self, network):
        cinema = os.path.join(self.root, 'profile', 'userdata', 'cinema')
        folder = os.path.join(cinema, 'metadata', ANIBRIDGE)
        if os.path.isdir(folder):
            shutil.rmtree(folder)
        runtime_copy(FROZEN, folder)
        registry = cinema_metadata.Registry(os.path.join(cinema, 'metadata'), os.path.join(cinema, 'metadata-settings.json'))
        registry.dataset_opener = lambda: network.opener()
        registry.update(ANIBRIDGE, enabled=True)
        plugin = registry.plugins[ANIBRIDGE]
        self.assertEqual(plugin.api, 1)
        registry.identity('tvshow', {'anilist': '940001'})
        registry.identity_fetch(plugin)._dataset.path(wait=True)
        return registry, cinema

    def test_adopted_without_a_download_and_a_rollback_still_answers(self):
        network = Network()
        old, cinema = self.api1(network)
        expected = old.identity('tvshow', {'anilist': '940001'})
        old.update(ANIBRIDGE, enabled=False)
        legacy = sorted(os.listdir(os.path.join(cinema, 'metadata-data', ANIBRIDGE)))
        shutil.rmtree(os.path.join(cinema, 'metadata', ANIBRIDGE))
        world = World(self.root, network)                                 # 0.3.0 in the same profile
        world.anibridge()
        meta = world.published()
        self.assertEqual(network.count(), 1, 'adopted: no download')
        world.downloader()
        for i in range(10):
            world.ask({'anilist': '940001'})
        time.sleep(0.3)
        self.assertEqual(network.count(), 1, 'its adopted copy is fresh: the provider does not download it again')
        self.assertEqual(world.identity({'anilist': '940001'})['relations'], expected['relations'])
        self.assertEqual([n for n in legacy if not n.startswith('fetched')],
                         sorted(n for n in os.listdir(os.path.join(cinema, 'metadata-data', ANIBRIDGE)) if n not in ('fetched',)),
                         'the api 1 files stay as they were')
        world.anibridge(False)
        world.close()
        back, _ = self.api1(network)                                      # rolled back to 0.2.0
        self.assertEqual(back.identity('tvshow', {'anilist': '940001'})['relations'], expected['relations'])
        self.assertEqual(network.count(), 1, 'the rollback reads its own files again')
        self.assertEqual(meta['fetched'], json.load(open(os.path.join(cinema, 'metadata-data', ANIBRIDGE, 'meta.json')))['fetched'],
                         'adopted with its own fetch time (its age stays true)')


class SameAnswers(unittest.TestCase):
    """AniBridge 0.2.0 (frozen, api 1, core's Dataset) and 0.3.0 (api 2, the Downloader, core's transfer) answer every
    query identically over the same recorded mappings: each source the data names, unknown ids, and core's synthetic
    rows (anilist 1-7, the reverse edge 99, mal 50)."""

    def answers(self, body, queries, min_sources=None):
        out = {}
        for version in ('0.2.0', '0.3.0'):
            root = tempfile.mkdtemp()
            try:
                network = Network(body)
                if version == '0.2.0':
                    cinema = os.path.join(root, 'cinema')
                    runtime_copy(FROZEN, os.path.join(cinema, 'metadata', ANIBRIDGE))
                    registry = cinema_metadata.Registry(os.path.join(cinema, 'metadata'), os.path.join(cinema, 'settings.json'))
                    registry.dataset_opener = lambda: network.opener()
                    registry.update(ANIBRIDGE, enabled=True)
                    if min_sources is not None:
                        registry.plugins[ANIBRIDGE].module.MIN_SOURCES = min_sources
                    registry.identity_fetch(registry.plugins[ANIBRIDGE])._dataset.path(wait=True)
                else:
                    world = World(root, network, min_sources=min_sources)
                    world.anibridge()
                    world.downloader()
                    world.ask({'anilist': '1'})
                    world.published()
                    registry = world.metadata
                got = {}
                for media, ids in queries:
                    answer = registry.call('identity', {'media_type': media, 'ids': ids}, strict=True)
                    got[json.dumps([media, ids], sort_keys=True)] = (answer['state'], answer.get('code'),
                                                                    cinema_identity.normalize(answer.get('value')) if answer['state'] == 'ok' else None,
                                                                    (answer.get('value') or {}).get('revision'))
                if version == '0.3.0':
                    world.close()
                self.assertEqual(network.asked, [URL], version + ': only its declared URL, once')
                out[version] = got
            finally:
                shutil.rmtree(root, ignore_errors=True)
        return out

    def test_every_source_of_the_recorded_mappings(self):
        data = json.loads(RECORDED.decode('utf-8'))
        sources = [k for k in data if k.startswith(('anilist:', 'mal:'))]
        queries = [('tvshow' if i % 3 else 'movie', {k.split(':')[0]: k.split(':')[1]}) for i, k in enumerate(sources)]
        queries += [('tvshow', {'anilist': '940004'}), ('tvshow', {'anilist': '940009'}), ('movie', {'mal': '1'}),
                    ('tvshow', {'anilist': '940001', 'mal': '940002'}), ('tvshow', {'tmdb': '840001'})]
        out = self.answers(RECORDED, queries)
        self.assertEqual(len(out['0.2.0']), len(queries))
        differing = [k for k in out['0.2.0'] if out['0.2.0'][k] != out['0.3.0'][k]]
        self.assertEqual(differing, [], 'identical: state, code, typed relations with episode ranges, revision')
        states = sorted({v[0] for v in out['0.3.0'].values()})
        self.assertEqual(states, ['none', 'ok'])
        self.assertTrue(any(v[2] and any('episodes' in r for r in v[2]['relations']) for v in out['0.3.0'].values()),
                        'episode correspondence is among them')

    def test_cores_synthetic_rows(self):
        queries = [('tvshow', {'anilist': str(i)}) for i in range(1, 8)] + [('tvshow', {'anilist': '99'}), ('tvshow', {'mal': '50'}),
                                                                             ('movie', {'anilist': '5'})]
        out = self.answers(SYNTHETIC, queries, min_sources=1)
        self.assertEqual(out['0.2.0'], out['0.3.0'])
        self.assertEqual(out['0.3.0'][json.dumps(['tvshow', {'anilist': '1'}], sort_keys=True)][2]['relations'][1]['episodes'],
                         {'tmdb.tv.season': [[1, 12, 1]], 'tvdb.season': [[1, 12, 1]]})


class Declared(unittest.TestCase):
    def test_what_each_declares_and_never_a_name(self):
        downloader = json.load(open(os.path.join(CHIPS, 'chips', DOWNLOADER, 'manifest.json'), encoding='utf-8'))
        self.assertEqual((downloader['provides'], downloader['consumes'], sorted(downloader['capabilities'])),
                         ([{'contract': 'cinema.datasets', 'major': 1}], [{'contract': 'cinema.transfer', 'major': 1}], ['services', 'storage', 'transfer']))
        self.assertEqual((MANIFEST['consumes'], sorted(MANIFEST['fetches']), MANIFEST['chip']['network']),
                         ([{'contract': 'cinema.datasets', 'major': 1}], ['mappings'], MANIFEST['fetches']['mappings']['hosts']))
        for chip, other in ((DOWNLOADER, ANIBRIDGE), (ANIBRIDGE, DOWNLOADER)):
            code = open(os.path.join(CHIPS, 'chips', chip, 'backend.py' if chip == DOWNLOADER else 'provider.py'), encoding='utf-8').read()
            self.assertNotIn(other, code, '%s never names %s' % (chip, other))
        frozen = open(os.path.join(FROZEN, 'provider.py'), 'rb').read()
        self.assertEqual(json.load(open(os.path.join(FROZEN, 'manifest.json'), encoding='utf-8'))['version'], '0.2.0')
        self.assertIn(b'def lookup(identity, settings, fetch):', frozen, 'the frozen copy is the api 1 code')


if __name__ == '__main__':
    unittest.main()
