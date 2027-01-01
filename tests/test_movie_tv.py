"""Movies & TV (cinema.movie-tv), run offline through core's own media-provider client and media-context rules. Only the
network is substituted, by the chip's synthetic fixtures; every title, id and file is invented.

    SANDWICH_CORE=<core checkout> python -m unittest discover -s tests -p test_movie_tv.py"""
import importlib.util
import json
import os
import pathlib
import shutil
import sys
import tempfile
import threading
import time
import unittest
from urllib.error import HTTPError
from urllib.parse import parse_qsl

HERE = pathlib.Path(__file__).resolve().parent
CHIP = HERE.parent / 'chips' / 'cinema.movie-tv'
CORE = os.environ.get('SANDWICH_CORE') or str(HERE.parent.parent.parent / 'cinema-web')
for path in (CORE, os.path.join(CORE, 'engine')):
    if path not in sys.path:
        sys.path.insert(0, path)

import chip_conformance as cc  # noqa: E402
import cinema_episode_files as selector  # noqa: E402
import cinema_media_context as context  # noqa: E402
import cinema_media_providers as mp  # noqa: E402
import cinema_metadata  # noqa: E402
import cinema_metadata_catalog as mc  # noqa: E402

MANIFEST = json.loads((CHIP / 'manifest.json').read_text(encoding='utf-8'))
TOKEN = 'synthetic-header.synthetic-payload.synthetic-signature'


def modules():
    spec = importlib.util.spec_from_file_location('movie_tv_backend_under_test', str(CHIP / 'backend.py'))
    backend = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(backend)
    return backend.load()


class Case(unittest.TestCase):
    def setUp(self):
        self.run_, self.peers = cc.Run(CHIP, MANIFEST), []
        stand_ins = cc._peers
        cc._peers = lambda *a: self.peers.extend(stand_ins(*a))
        try:
            self.assertTrue(self.run_.start(), self.run_.problems)
        finally:
            cc._peers = stand_ins
        self.addCleanup(self.run_.stop)
        self.client = mp.Client(self.run_.ctx.registry.view('test'))

    def ok(self, answer):
        self.assertEqual(answer.get('status'), 'ok', answer)
        return answer

    def asked(self, part):
        return [u for _, u in self.run_.network.asked if part in u]


class Titles(Case):
    def test_controls_are_the_manifest_preferences(self):
        controls = modules()['controls']
        want = [{k: c[k] for k in ('key', 'label', 'kind', 'choices', 'default', 'help', 'labels') if k in c} for c in controls.PERSISTENT]
        self.assertEqual(MANIFEST['preferences'], want)

    def test_search_lists_films_and_shows_never_people_and_pages(self):
        found = self.ok(self.client.search('movie-tv', 'Lanternfield'))
        self.assertEqual([(i['title'], i['media_type'], i['locator']['browse']) for i in found['items']],
                         [('Lanternfield Express', 'tvshow', 'tv:9900101'), ('Lanternfield Crossing', 'movie', 'mv:9900001'), ('Lanternfield Return', 'movie', 'mv:9900002')])
        self.assertTrue(found['next'])
        more = self.ok(self.client.browse('movie-tv', found['next']))
        self.assertEqual([i['title'] for i in more['items']], ['Lanternfield Crossing (short)'])
        self.assertIsNone(more['next'])

    def test_every_declared_section_answers(self):
        for section in self.client.describe('movie-tv')['browse']['sections']:
            for kind in ('movie', 'tv'):
                got = self.ok(self.client.browse_section('movie-tv', section['id'], dict(type=kind)))
                self.assertTrue(all(i['media_type'] == ('movie' if kind == 'movie' else 'tvshow') for i in got['items']))

    def test_lookup_by_kind_and_a_conflict_is_no_match(self):
        look = lambda **ids: [i['locator']['browse'] for i in self.ok(self.client.lookup('movie-tv', {k.replace('__', '.'): v for k, v in ids.items()}))['items']]
        self.assertEqual(look(tmdb_movie='9900001'), ['mv:9900001'])
        self.assertEqual(look(tmdb_tv='9900101'), ['tv:9900101'])
        self.assertEqual(look(tmdb__tv='9900101'), ['tv:9900101'])
        self.assertEqual(look(imdb='tt9900001'), ['mv:9900001'])
        self.assertEqual(look(tvdb='9900191'), ['tv:9900101'])
        self.assertEqual(look(tmdb_tv='9900101', imdb='tt0000001'), [])
        self.assertNotIn('tmdb', self.client.describe('movie-tv')['identities'])          # the number alone does not say film or show

    def test_a_film_has_its_collection_and_no_episode_list(self):
        film = self.ok(self.client.detail('movie-tv', 'mv:9900001'))
        self.assertIsNone(film['episodes'])
        self.assertEqual([p['locator'] for p in film['parts']], ['mv:9900002'])
        self.assertEqual(film['media']['ids'], dict(tmdb='9900001', tmdb_movie='9900001', imdb='tt9900001'))


class Seasons(Case):
    def test_show_and_season_entries(self):
        show = self.ok(self.client.detail('movie-tv', 'tv:9900101'))
        self.assertEqual([(s['id'], [i['locator'] for i in s['items']]) for s in show['franchise']['sections']],
                         [('seasons', ['se:9900101:1', 'se:9900101:2']), ('specials', ['se:9900101:0'])])
        season = self.ok(self.client.detail('movie-tv', 'se:9900101:2'))
        self.assertEqual(season['episodes'], 'se:9900101:2')
        self.assertEqual(season['media']['kind'], 'installment')

    def test_only_aired_episodes_are_listed_and_the_rest_counted(self):
        listed = self.ok(self.client.episodes('movie-tv', 'se:9900101:2'))
        self.assertEqual([e['number'] for e in listed['items']], [1, 2])
        self.assertTrue(any('1 more are announced' in n['message'] for n in listed['notes']), listed['notes'])
        special = self.ok(self.client.episodes('movie-tv', 'se:9900101:0'))['items'][0]
        self.assertTrue(special['special'])

    def test_the_same_number_in_two_seasons_is_never_one_episode(self):
        first = self.ok(self.client.episodes('movie-tv', 'se:9900101:1'))['items'][0]['media']
        second = self.ok(self.client.episodes('movie-tv', 'se:9900101:2'))['items'][0]['media']
        self.assertEqual(first['episode']['number'], second['episode']['number'])
        a, b = first['installment']['ids'], second['installment']['ids']
        self.assertFalse(set(a.items()) & set(b.items()), 'an id shared by two seasons would merge their progress')
        self.assertEqual(context.work_key(first), context.work_key(second))       # one show followed, two seasons
        self.assertEqual(first['ids']['tvshow.tmdb'], '9900101')

    def test_next_episode_crosses_the_season_and_stops_at_the_unaired_one(self):
        work = context.clean_work(self.ok(self.client.detail('movie-tv', 'tv:9900101'))['work'])
        one, two = [context.key(i['ids']) for i in work['installments']]
        at = lambda watched: {k: v for k, v in context.next_eligible(work, watched).items() if k in ('state', 'installment', 'episode')}
        self.assertEqual(at({}), dict(state='next_aired', installment='se:9900101:1', episode=1))
        self.assertEqual(at({one: 2}), dict(state='next_aired', installment='se:9900101:2', episode=1))
        self.assertEqual(at({one: 2, two: 2}), dict(state='upcoming', installment='se:9900101:2', episode=3))

    def test_a_season_not_numbered_from_one_claims_no_order(self):
        catalog = modules()['catalog']

        class Net(object):
            def get(self, *args, **kwargs):
                return dict(id=5, name='Continuous', status='Returning Series', seasons=[dict(season_number=2, id=52, episode_count=3, air_date='2001-01-01')],
                            last_episode_to_air=dict(season_number=2, episode_number=15))

        class Connected(object):
            token, answered = staticmethod(lambda: ('t', 1)), staticmethod(lambda *a: None)
        show = catalog.Catalog(Net(), Connected(), lambda: 'en-US', today=lambda: '2026-01-01').show(5, 5)
        provider = modules()['provider']
        work = provider.MovieTvProvider(None, None, dict)._work(show, show['seasons'])
        self.assertEqual(work['identity'], 'unestablished')
        self.assertEqual(context.next_eligible(context.clean_work(work), {})['state'], 'uncertain')


OPEN = dict(source_library='off')          # the Internet Archive alone


class Sources(Case):
    def test_only_licensed_files_of_this_film(self):
        got = self.ok(self.client.sources('movie-tv', 'ms:9900001', controls=OPEN))
        self.assertEqual(sorted((s['quality'], s['identity']['state']) for s in got['sources']),
                         [('1080p', 'named'), ('480p', 'named'), ('720p', 'unverified')])
        text = json.dumps(got)
        for absent in ('remake', '1999', 'unlicensed', 'trailer'):
            self.assertNotIn(absent, text)
        self.assertEqual(got['sources'][-1]['identity']['state'], 'unverified')     # after every named one
        self.assertTrue(any('cannot verify' in n['message'] for n in got['notes']))
        self.assertFalse(self.asked('synthetic-crossing-remake') or self.asked('synthetic-crossing-unlicensed'))

    def test_resolve_gives_one_https_stream_and_the_list_gives_no_address(self):
        got = self.ok(self.client.sources('movie-tv', 'ms:9900001', controls=OPEN))
        self.assertNotIn('archive.org/download', json.dumps(got))
        stream = self.ok(self.client.resolve('movie-tv', got['sources'][0]['locator']))['stream']
        self.assertEqual(stream['url'], 'https://archive.org/download/synthetic-lanternfield-crossing/Lanternfield%20Crossing.mkv')

    def test_an_episode_takes_only_its_own_files(self):
        streams = lambda locator: [self.ok(self.client.resolve('movie-tv', s['locator']))['stream']['url'].rsplit('/', 1)[-1]
                                   for s in self.ok(self.client.sources('movie-tv', locator, controls=OPEN))['sources']]
        self.assertEqual(sorted(streams('ep:9900101:1:1')), ['Lanternfield%20Express%20S01E01.mp4', 'first%20stop.mpeg'])
        self.assertEqual(streams('ep:9900101:2:1'), ['Lanternfield%20Express%202x01.mp4'])

    def test_filters_that_leave_nothing_show_what_was_found_without_asking_again(self):
        self.ok(self.client.sources('movie-tv', 'ms:9900001'))
        before = len(self.run_.network.asked)
        got = self.ok(self.client.sources('movie-tv', 'ms:9900001', controls=dict(quality_min='2160p')))
        self.assertTrue(got['fallback']['active'])
        self.assertTrue(all(s['mismatch'] for s in got['sources']))
        self.assertEqual(len(self.run_.network.asked), before)

    def test_licences_names_and_years(self):
        archive = modules()['archive']
        mark = 'http://creativecommons.org/publicdomain/mark/1.0/'
        self.assertEqual(archive.licence(mark, 1955), 'Public domain')
        self.assertIsNone(archive.licence(mark, 2019))
        self.assertIsNone(archive.licence(mark, None))
        self.assertEqual(archive.licence('https://creativecommons.org/licenses/by-nc-sa/4.0/', 2019), 'CC BY-NC-SA 4.0')
        for other in (None, '', 'https://example.com/licenses/by/4.0/', 'https://creativecommons.org.example.com/licenses/by/4.0/', 'All rights reserved'):
            self.assertIsNone(archive.licence(other, 1955), other)
        fits = lambda name, **w: archive.Archive._fits(dict(title=name), dict(dict(names=['Night Train'], year=1950), **w))
        self.assertEqual(fits('Night Train (1951)'), 'named')
        self.assertIsNone(fits('Night Train (1960)'))
        self.assertIsNone(fits('Night Train to Nowhere (1950)'))
        self.assertEqual(fits('Night Train'), 'unverified')
        show = dict(season=1, episode=3, title='The Bridge')
        self.assertEqual(fits('Night Train 1x03', **show), 'named')
        self.assertIsNone(fits('Night Train S02E03', **show))
        self.assertEqual(fits('Night Train - The Bridge', **show), 'named')
        self.assertIsNone(fits('Night Train - The Tunnel', **show))


class OwnFiles(Case):
    """The viewer's own folder (fixtures/library.json) through core's real media library."""

    def own(self, locator, **controls):
        got = self.ok(self.client.sources('movie-tv', locator, controls=dict(dict(source_archive='off'), **controls)))
        return got, [(s['release'].split(' (in ')[0], s['identity']['state']) for s in got['sources']]

    def test_a_film_by_number_and_never_a_trailer_another_year_or_another_number(self):
        got, rows = self.own('ms:9900001')
        self.assertEqual(rows, [('Lanternfield Crossing 1080p HEVC.mkv', 'named')])
        self.assertEqual((got['sources'][0]['quality'], got['sources'][0]['tags'], got['sources'][0]['origin']), ('1080p', ['hevc'], 'library'))

    def test_an_episode_by_season_and_number_of_this_show_only(self):
        self.assertEqual(self.own('ep:9900101:1:1')[1], [('Lanternfield Express S01E01.mkv', 'named')])
        self.assertEqual(self.own('ep:9900101:2:1')[1], [('S02E01 Departure 720p.mkv', 'named')])
        self.assertEqual(self.own('ep:9900101:2:2')[1], [('S02E02.mkv', 'named')])

    def test_the_viewers_own_file_comes_first_and_core_opens_it(self):
        got = self.ok(self.client.sources('movie-tv', 'ms:9900001'))
        self.assertEqual([s['origin'] for s in got['sources']], ['library', 'archive', 'archive', 'archive'])
        answer = self.ok(self.client.resolve('movie-tv', got['sources'][0]['locator']))
        self.assertIsNone(answer['stream'])
        self.assertEqual((answer['source']['transport'], answer['source']['address']), ('library', None))
        self.assertTrue(self.run_.library.opens(answer['source']['reference']))
        said = json.dumps([got, answer])
        self.assertNotIn(os.path.basename(self.run_.library.temp), said, 'never a path outside the folder')

    def test_a_name_asks_nothing_of_the_network(self):
        before = len(self.run_.network.asked)
        self.own('ms:9900001')
        self.assertFalse([u for _, u in self.run_.network.asked[before:] if not u.startswith('https://api.themoviedb.org/3/movie/9900001')])

    def test_what_is_missing_is_said(self):
        library = self.run_.library.platform
        library.disallow(library.folders()[0]['folder'])
        got, rows = self.own('ms:9900001')
        self.assertEqual(rows, [])
        self.assertTrue(any('Your video folders' in n['message'] for n in got['notes']), got['notes'])

    def test_names(self):
        library = modules()['library']
        film = dict(tmdb=10331, names=['Night Train'], year=1950)
        fits = lambda path, **more: library.fits(path, dict(film, **more))
        for path, want in (('Night Train (1950).mkv', 'named'), ('Night.Train.1950.1080p.BluRay.x264.mkv', 'named'), ('Night Train (1950)/movie.mkv', 'named'),
                           ('anything [tmdbid=10331].mkv', 'named'), ('x {tmdb-10331}/Night Train 1999.mkv', 'named'), ('Night Train.mkv', 'unverified'),
                           ('Night Train (1960).mkv', None), ('Night Train (1950) {tmdb-7}.mkv', None), ('Night Train to Nowhere (1950).mkv', None),
                           ('Night Train (1960)/Night Train.mkv', None), ('Night Train S01E01 {tmdb-10331}.mkv', None), ('Night Train (1950)/sample.mkv', None)):
            self.assertEqual(fits(path), want, path)
        episode = dict(season=2, episode=1)
        for path, want in (('Night Train (1950)/Season 2/Night Train S02E01.mkv', 'named'), ('Night Train/Night Train 2x01.mkv', 'unverified'),
                           ('{tmdb-10331}/S02E01.mkv', 'named'), ('Night Train (1950)/S02E10.mkv', None), ('Night Train (1950)/S01E01.mkv', None),
                           ('Night Train (1950)/Other Show S02E01.mkv', None), ('Night Train (1999)/S02E01.mkv', None), ('S02E01.mkv', None),
                           ('{tmdb-10331}/x {tmdb-8} S02E01.mkv', None), ('Night Train (1950).mkv', None)):
            self.assertEqual(fits(path, **episode), want, path)
        self.assertEqual(library.fits('2001 A Space Odyssey (1968).mkv', dict(tmdb=62, names=['2001: A Space Odyssey'], year=1968)), 'named')


class Connection(Case):
    def act(self, **args):
        return self.run_.module._connection.act(args)

    def settled(self):
        for _ in range(200):
            view = self.act(action='state', provider='tmdb')
            if view['attempt']['state'] not in ('verifying', 'saving') and not view['checking']:
                return view
            time.sleep(0.01)
        self.fail('the check never ended')

    def test_disconnected_says_so_and_asks_nothing(self):
        self.assertEqual(self.act(action='disconnect', provider='tmdb')['outcome'], 'disconnected')
        before = len(self.run_.network.asked)
        got = self.client.search('movie-tv', 'Lanternfield')
        self.assertEqual((got['status'], got['code']), ('error', 'needs_connection'))
        self.assertIn('TMDB token', got['message'])
        self.assertEqual(len(self.run_.network.asked), before)

    def test_connect_checks_then_seals_and_never_answers_the_token(self):
        self.act(action='disconnect', provider='tmdb')
        self.assertEqual(self.act(action='connect', provider='tmdb', key=TOKEN)['outcome'], 'started')
        view = self.settled()
        self.assertEqual((view['connection'], view['attempt']['state']), ('connected', 'connected'))
        self.assertNotIn('synthetic-payload', json.dumps(view))
        self.assertFalse(self.asked('synthetic-payload'))                 # never in an address
        self.assertIn(b'synthetic-payload', self.run_.ctx.secrets.get('tmdb'))

    def test_a_refused_token_needs_attention_and_is_not_sent_again(self):
        url = 'GET https://api.themoviedb.org/3/trending/movie/week?language=en-US&page=1'
        self.run_.network.responses = dict(self.run_.network.responses, **{url: dict(status=401, body={})})
        impl = self.run_.provided(mp.CONTRACT)[0][3]
        ask = lambda: impl.browse(dict(section='trending', filters={}), lambda: False)
        self.assertEqual((ask()['code'], ask()['reason']), ('needs_connection', 'tmdb_needs_attention'))
        self.assertEqual(len(self.asked('trending/movie')), 1)

    def test_the_token_goes_to_tmdb_only(self):
        transport = modules()['transport']
        seen = []

        class Opener(object):
            def open(self, request, timeout=None):
                seen.append((request.full_url, request.get_header('Authorization')))
                raise OSError('offline')
        net = transport.Transport(opener=Opener())
        with self.assertRaises(transport.TransportError) as caught:
            net.get('archive', 'metadata/x', bearer=TOKEN)
        self.assertEqual((caught.exception.code, seen), ('bad_request', []))
        for path in ('../x', 'account', 'movie/1/rating', 'search/multi?x=1'):
            with self.assertRaises(transport.TransportError):
                net.get('tmdb', path, bearer=TOKEN)
        self.assertEqual(seen, [])


class SharedConnection(Case):
    """No token here: the REAL TMDB metadata extension answers through core's REAL cinema.metadata-catalog/1. Only TMDB itself is
    substituted, by the same synthetic answers as this extension's own connection gets."""
    KEY = 'synthetic-shared-key-0123456789'

    def setUp(self):
        super().setUp()
        self.own = self.everything()                 # with this extension's own (synthetic) token
        self.run_.module._connection.act(dict(action='disconnect', provider='tmdb'))
        self.run_.module._provider.catalog.clear()
        self.sent, self.status = [], None
        temp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, temp, True)
        shutil.copytree(str(CHIP.parent / 'cinema.metadata.tmdb'), os.path.join(temp, 'cinema.metadata.tmdb'))
        self.registry = cinema_metadata.Registry(fetch=self.fetch)
        self.registry.folder = temp
        self.registry.values['cinema.metadata.tmdb'] = dict(enabled=True, values=dict(api_key=self.KEY))
        self.registry.register('cinema.metadata.tmdb')
        self.run_.ctx.registry.provide('cinema.platform', mc.CONTRACT, mc.MAJOR, mc.NAME, mc.CatalogService(self.registry))

    def fetch(self, url, params=None, headers=None, same_origin=False):
        params = {k: str(v) for k, v in (params or {}).items()}
        self.assertEqual(params.pop('api_key'), self.KEY)
        self.sent.append((url, params))
        if self.status:
            raise HTTPError(url, self.status, 'synthetic', {}, None)
        for key, row in self.run_.network.responses.items():
            method, _, address = key.partition(' ')
            base, _, query = address.partition('?')
            if method == 'GET' and base == url and dict(parse_qsl(query)) == params:
                if row.get('status', 200) != 200:
                    raise HTTPError(url, row['status'], 'synthetic', {}, None)
                return json.loads(json.dumps(row['body']))
        self.fail('no synthetic answer for %s %s' % (url, params))

    def everything(self):
        """What every way into the catalogue shows (a search's next page is a fresh token each time)."""
        client = self.client
        found = client.search('movie-tv', 'Lanternfield')
        out = [found['items'], client.browse('movie-tv', found['next'])['items']]
        out += [client.browse_section('movie-tv', s['id'], dict(type=kind)) for s in client.describe('movie-tv')['browse']['sections'] for kind in ('movie', 'tv')]
        out += [client.lookup('movie-tv', ids) for ids in (dict(imdb='tt9900001'), dict(tvdb='9900191'), dict(tmdb_tv='9900101'))]
        out += [client.detail('movie-tv', at) for at in ('mv:9900001', 'tv:9900101', 'se:9900101:2', 'mv:9900404')]
        return out + [client.episodes('movie-tv', 'se:9900101:%d' % n) for n in (0, 1, 2)]

    def test_everything_is_the_same_as_with_a_token_here(self):
        before = len(self.asked('api.themoviedb.org'))
        self.assertEqual(self.everything(), self.own)
        self.assertEqual(len(self.asked('api.themoviedb.org')), before, 'this extension asked TMDB nothing itself')
        self.assertTrue(self.sent)
        self.assertNotIn(self.KEY, json.dumps([self.everything(), self.run_.module._connection.view()]))
        self.assertEqual(self.run_.module._shared.state(), 'ready')

    def test_a_token_here_comes_first_and_a_refused_one_never_switches(self):
        self.run_.ctx.secrets.set('tmdb', json.dumps(dict(v=1, token=TOKEN)).encode())
        self.run_.module._connection.loaded = False
        self.ok(self.client.search('movie-tv', 'Lanternfield'))
        self.assertEqual(self.sent, [])
        self.run_.module._connection.answered(self.run_.module._connection.version, False)
        got = self.client.detail('movie-tv', 'tv:9900101')
        self.assertIn('no longer accepts the saved token', got['message'])
        self.assertEqual(self.sent, [])

    def test_each_failure_has_its_own_words(self):
        for status, code, words in ((401, 'needs_connection', 'key saved in the TMDB extension'), (500, 'provider_unavailable', 'could not be reached'),
                                    (404, 'provider_failed', 'no such title')):
            self.status = status
            got = self.client.detail('movie-tv', 'mv:%d' % (9900001 + status))
            self.assertEqual(got['code'], code, got)
            self.assertIn(words, got['message'])
        self.registry.values['cinema.metadata.tmdb'] = dict(enabled=False, values=dict(api_key=self.KEY))
        asked = len(self.sent)
        got = self.client.search('movie-tv', 'Lanternfield')
        self.assertEqual(got['code'], 'needs_connection')
        self.assertIn('TMDB extension', got['message'])
        self.assertEqual((self.run_.module._shared.state(), len(self.sent)), ('disabled', asked))


class Ending(Case):
    def test_everything_switched_off_is_said(self):
        got = self.ok(self.client.sources('movie-tv', 'ms:9900001', controls=dict(source_library='off', source_archive='off')))
        self.assertEqual(got['sources'], [])
        self.assertTrue(any('switched off' in n['message'] for n in got['notes']), got['notes'])

    def test_only_its_two_origins_and_their_paths(self):
        transport, seen = modules()['transport'], []

        class Opener(object):
            def open(self, request, timeout=None):
                seen.append(request.full_url)
                raise OSError('offline')
        net = transport.Transport(opener=Opener())
        self.assertEqual(sorted(transport.ORIGINS), ['archive', 'tmdb'])
        for origin, path, bearer in (('archive', 'download/x', None), ('archive', 'metadata/../x', None), ('tmdb', 'account', None), ('archive', 'metadata/x', TOKEN)):
            with self.assertRaises(transport.TransportError):
                net.get(origin, path, bearer=bearer)
        self.assertEqual(seen, [])

    def test_a_withdrawn_call_gives_nothing(self):
        impl = self.run_.provided(mp.CONTRACT)[0][3]
        token = self.ok(self.client.sources('movie-tv', 'ms:9900001'))['sources'][0]['locator']
        asked = len(self.run_.network.asked)
        self.assertEqual(impl.resolve(dict(locator=token), lambda: True)['code'], 'cancelled')
        self.assertEqual(impl.sources(dict(locator='ep:9900101:2:1'), lambda: True)['code'], 'cancelled')
        self.assertEqual(len(self.run_.network.asked), asked)

    def test_a_slow_archive_ends_at_the_time_limit_with_what_came(self):
        provider, gate = modules()['provider'], threading.Event()
        self.addCleanup(gate.set)
        now = [0.0]
        p = provider.MovieTvProvider(None, None, dict, clock=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + 1))
        done = threading.Event()

        def quick(left):
            done.set()
            return ['x']
        p.spawn = lambda fn: (lambda t: (t.start(), t.join(0.2)))(threading.Thread(target=fn, daemon=True))
        answers, code = p._gather([quick, lambda left: gate.wait(5)], lambda: False, 10)
        self.assertEqual((answers, code), ([['x'], None], 'timed_out'))

    def test_stopped_answers_nothing(self):
        impl = self.run_.provided(mp.CONTRACT)[0][3]
        self.run_.module.stop()
        before = len(self.run_.network.asked)
        self.assertEqual(impl.search(dict(query='Lanternfield'), lambda: False)['code'], 'provider_unavailable')
        self.assertEqual(len(self.run_.network.asked), before)


if __name__ == '__main__':
    unittest.main()
