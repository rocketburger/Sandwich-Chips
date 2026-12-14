"""Trakt (cinema.trakt), offline: sign-in, refresh, opt-in reads, and the whole path Trakt -> Accounts & Services -> Lists ->
Movies & TV through the chips' real code and core's contracts. Only the network is substituted; all values are invented.

    SANDWICH_CORE=<core checkout> python -m unittest discover -s tests -p test_trakt.py"""
import json
import os
import pathlib
import sys
import threading
import time
import unittest

HERE = pathlib.Path(__file__).resolve().parent
CHIPS = HERE.parent / 'chips'
CORE = os.environ.get('SANDWICH_CORE') or str(HERE.parent.parent.parent / 'cinema-web')
for path in (CORE, os.path.join(CORE, 'engine')):
    if path not in sys.path:
        sys.path.insert(0, path)

import chip_conformance as cc  # noqa: E402
import cinema_media_providers as mp  # noqa: E402
import cinema_settings_actions as actions  # noqa: E402

PARTS = cc._load(CHIPS / 'cinema.trakt' / 'backend.py', 'trakt_backend_under_test').load()
CONNECTION, LISTS, TRANSPORT = PARTS['connection'], PARTS['lists'], PARTS['transport']
CLIENT = 'synthetic-client-id-0001'
BUNDLE = dict(v=1, client_id=CLIENT, access_token='synthetic-access-one', refresh_token='synthetic-refresh-one', expires_at=10 ** 6, redirect_uri=None)
NONE = dict(pages=None, retry=None)


def tokens(which, lasts=604800):
    return dict(access_token='synthetic-access-' + which, refresh_token='synthetic-refresh-' + which, expires_in=lasts, token_type='bearer', scope='public', created_at=1)


def manifest(chip):
    return json.loads((CHIPS / chip / 'manifest.json').read_text(encoding='utf-8'))


class Store(object):
    def __init__(self, value=None):
        self.raw, self.broken = json.dumps(value).encode('utf-8') if value else None, False

    def get(self, name):
        return self.raw

    def set(self, name, raw):
        if self.broken:
            raise RuntimeError('synthetic')
        self.raw = raw

    def delete(self, name):
        had, self.raw = self.raw is not None, None
        return had


class Ctx(object):
    def __init__(self, value=None):
        self.secrets, self.threads = Store(value), []

    def spawn(self, fn, *args):
        thread = threading.Thread(target=fn, args=args, daemon=True)
        self.threads.append(thread)
        thread.start()


class Net(object):
    """Scripted answers: sign_in by path (a list, its last repeated), read by a function."""

    def __init__(self, read=None, **signs):
        self.on_read, self.signs, self.asked, self.bodies = read or (lambda token: (200, {}, NONE)), {k.replace('_', '/', 1).replace('device_', 'device/'): v for k, v in signs.items()}, [], []

    def sign_in(self, path, body):
        self.asked.append(path)
        self.bodies.append(body)
        rows = self.signs[path]
        row = rows.pop(0) if len(rows) > 1 else rows[0]
        if isinstance(row, Exception):
            raise row
        return row() if callable(row) else row

    def read(self, path, client_id, token, params=()):
        self.asked.append(path)
        return self.on_read(token)


def connection(net, value=None, now=0.0, **more):
    ctx = Ctx(value)
    more.setdefault('app', lambda: None)
    return CONNECTION.Connection(ctx, net, clock=lambda: now, browse=more.pop('browse', lambda url: None), **more), ctx


DEVICE = (200, dict(device_code='synthetic-device-code-01', user_code='ABCD1234', verification_url='https://auth.trakt.tv/activate', expires_in=600, interval=1), NONE)


class SignIn(unittest.TestCase):
    def finish(self, ctx):
        for thread in ctx.threads:
            thread.join(10)
            self.assertFalse(thread.is_alive())

    def test_a_code_is_shown_then_the_approved_sign_in_is_sealed(self):
        seen = []
        net = Net(oauth_device_code=[DEVICE], oauth_device_token=[(400, None, NONE), (200, tokens('new'), NONE)])
        c, ctx = connection(net, browse=seen.append)
        self.assertEqual(c.begin(CLIENT), 'started')
        for _ in range(100):
            if c.waiting()['state'] == 'waiting':
                break
            time.sleep(0.01)
        shown = c.waiting()
        self.assertEqual((shown['user_code'], shown['verification_url']), ('ABCD1234', 'https://auth.trakt.tv/activate'))
        self.assertNotIn('synthetic-device-code', json.dumps(shown))
        self.assertEqual(c.begin(CLIENT), 'already_pending')
        self.finish(ctx)
        self.assertEqual((c.state(), c.progress()['state'], seen), ('connected', 'connected', ['https://auth.trakt.tv/activate']))
        self.assertEqual(CONNECTION.opened(ctx.secrets.raw)['access_token'], 'synthetic-access-new')
        self.assertFalse(any('client_secret' in body for body in net.bodies))

    def test_each_way_it_can_end_keeps_the_earlier_connection(self):
        elsewhere = (200, dict(DEVICE[1], verification_url='https://trakt.tv.example.com/activate'), NONE)
        for rows, want in ((dict(oauth_device_code=[(403, None, NONE)]), ('rejected', 'authentication_failed')),
                           (dict(oauth_device_code=[elsewhere]), ('failed', 'bad_response')),
                           (dict(oauth_device_code=[DEVICE], oauth_device_token=[(418, None, NONE)]), ('rejected', 'permission_denied')),
                           (dict(oauth_device_code=[DEVICE], oauth_device_token=[(410, None, NONE)]), ('cancelled', 'timed_out')),
                           (dict(oauth_device_code=[DEVICE], oauth_device_token=[(200, dict(access_token='x'), NONE)]), ('failed', 'bad_response'))):
            c, ctx = connection(Net(**rows), BUNDLE)
            c.begin(CLIENT)
            self.finish(ctx)
            got = c.progress()
            self.assertEqual((got['state'], got['code']), want)
            self.assertEqual(CONNECTION.opened(ctx.secrets.raw)['access_token'], 'synthetic-access-one')

    def test_cancel_and_stop_end_the_wait_at_once(self):
        for end in ('cancel', 'stop'):
            c, ctx = connection(Net(oauth_device_code=[DEVICE], oauth_device_token=[(400, None, NONE)]))
            c.begin(CLIENT)
            time.sleep(0.05)
            began = time.monotonic()
            getattr(c, end)()
            self.finish(ctx)
            self.assertLess(time.monotonic() - began, 0.9)
            self.assertEqual(c.progress()['state'], 'cancelled')
            self.assertIsNone(ctx.secrets.raw)

    def test_no_registered_app_and_a_bad_client_id_send_nothing(self):
        c, _ = connection(Net())
        self.assertEqual((c.begin(), c.begin('short'), c.net.asked), ('not_registered', 'invalid_key', []))
        self.assertIsNone(CONNECTION.registered())          # none ships with the chip


class Refresh(unittest.TestCase):
    def test_many_reads_at_once_refresh_once_and_the_new_pair_is_sealed(self):
        def slow():
            time.sleep(0.1)
            return 200, tokens('two'), NONE
        used = []
        c, ctx = connection(Net(read=lambda token: used.append(token) or (200, [], NONE), oauth_token=[slow]), dict(BUNDLE, expires_at=10))
        threads = [threading.Thread(target=c.read, args=('sync/last_activities',)) for _ in range(5)]
        [t.start() for t in threads]
        [t.join(5) for t in threads]
        self.assertEqual(c.net.asked.count('oauth/token'), 1)
        self.assertEqual(set(used), {'synthetic-access-two'})
        self.assertEqual(CONNECTION.opened(ctx.secrets.raw)['refresh_token'], 'synthetic-refresh-two')
        self.assertNotIn('redirect_uri', c.net.bodies[0])

    def test_a_refused_token_is_refreshed_once_then_needs_attention(self):
        c, _ = connection(Net(read=lambda token: (401, None, NONE), oauth_token=[(200, tokens('two'), NONE)]), BUNDLE)
        with self.assertRaises(CONNECTION.Refused) as caught:
            c.read('sync/last_activities')
        self.assertEqual((caught.exception.code, c.state(), c.net.asked.count('oauth/token')), ('needs_attention', 'needs_attention', 1))

    def test_only_invalid_grant_ends_the_sign_in(self):
        for value, code in ((dict(error='invalid_grant'), 'needs_attention'), (dict(error='invalid_request'), 'service_error')):
            c, ctx = connection(Net(oauth_token=[(400, value, NONE)]), dict(BUNDLE, expires_at=10))
            with self.assertRaises(CONNECTION.Refused) as caught:
                c.read('sync/last_activities')
            self.assertEqual(caught.exception.code, code)
            self.assertIsNotNone(ctx.secrets.raw)            # never removed by itself

    def test_a_pair_that_could_not_be_sealed_is_used_and_sealed_later(self):
        c, ctx = connection(Net(oauth_token=[(200, tokens('two'), NONE)]), dict(BUNDLE, expires_at=10))
        c.state()
        ctx.secrets.broken = True
        c.read('sync/last_activities')
        self.assertEqual(CONNECTION.opened(ctx.secrets.raw)['refresh_token'], 'synthetic-refresh-one')
        ctx.secrets.broken = False
        c.read('sync/last_activities')
        self.assertEqual(CONNECTION.opened(ctx.secrets.raw)['refresh_token'], 'synthetic-refresh-two')

    def test_disconnecting_during_a_refresh_is_not_undone(self):
        box = {}

        def during():
            box['c'].disconnect()
            return 200, tokens('two'), NONE
        c, ctx = connection(Net(oauth_token=[during], oauth_revoke=[(200, {}, NONE)]), dict(BUNDLE, expires_at=10))
        box['c'] = c
        with self.assertRaises(CONNECTION.Refused) as caught:
            c.read('sync/last_activities')
        self.assertEqual((caught.exception.code, ctx.secrets.raw, c.state()), ('changed', None, 'not_connected'))


class Mapping(unittest.TestCase):
    def test_ids_are_stated_or_the_entry_is_left_out(self):
        show = lambda **ids: dict(show=dict(title='Invented\x07 Show', year=2001, ids=ids), progress=dict(completed=14, aired=20, next_episode=dict(season=2, number=4)))
        got = LISTS.entries([show(trakt=1, tmdb=5), show(trakt=2), show(trakt=3, tmdb='5'), show(trakt=4, tmdb=True), show(trakt=5, tmdb=5), None, {}], 'tv', 'current')
        self.assertEqual([(e['media_id'], e['title'], e['progress']) for e in got], [(5, 'Invented Show', 14)])
        self.assertIsNone(got[0]['total'])
        self.assertFalse({'aired', 'airing', 'next_airing'} & set(got[0]), 'a whole-show count must never become a season\'s episode')

    def test_pages_end_where_trakt_or_the_contract_ends(self):
        row = lambda n: dict(type='show', show=dict(title='T', year=2001, ids=dict(tmdb=n)))
        full = [row(n) for n in range(1, 51)]
        for pages, page, want in ((2, 1, (True, False)), (1, 1, (False, False)), (40, 20, (False, True)), (None, 1, (True, False))):
            c, _ = connection(Net(read=lambda token: (200, full, dict(pages=pages, retry=None))), BUNDLE)
            got = LISTS.Lists(c).page('tv', 'planning', page)
            self.assertEqual((got['has_next'], got['truncated']), want)

    def test_nothing_can_be_written(self):
        sent = []

        class Opener(object):
            def open(self, request, timeout=None):
                sent.append((request.get_method(), request.full_url, dict(request.header_items())))
                raise OSError('offline')
        net = TRANSPORT.Transport(Opener())
        for path in ('sync/history', 'scrobble/start', 'sync/watchlist', 'sync/ratings', 'users/me', 'sync/watched/movies/../../x'):
            with self.assertRaises(TRANSPORT.TransportError) as caught:
                net.read(path, CLIENT, 'synthetic-access-one')
            self.assertEqual(caught.exception.code, 'bad_request')
        for path in ('sync/history', 'https://api.trakt.tv/sync/history'):
            with self.assertRaises(TRANSPORT.TransportError):
                net.sign_in(path, {})
        self.assertEqual(sent, [])
        with self.assertRaises(TRANSPORT.TransportError):
            net.read('sync/last_activities', CLIENT, 'synthetic-access-one')
        self.assertEqual(sent[0][:2], ('GET', 'https://api.trakt.tv/sync/last_activities'))
        self.assertEqual(sent[0][2]['Authorization'], 'Bearer synthetic-access-one')


class Together(unittest.TestCase):
    """Four chips in one registry, as the app runs them."""

    def setUp(self):
        self.runs = {}
        registry = None
        for chip in ('cinema.trakt', 'cinema.movie-tv', 'cinema.accounts', 'cinema.watchlists'):
            run = self.runs[chip] = cc.Run(CHIPS / chip, manifest(chip))
            run.manifest = dict(run.manifest)
            context = cc.Context(run.manifest, {'read_lists': self.reads} if chip == 'cinema.trakt' else {}, registry or cc_registry(),
                                 cc._secrets(CHIPS / chip, []) if chip in ('cinema.trakt', 'cinema.movie-tv') else {})
            registry = context.registry
            run.ctx, run.module = context, cc._load(CHIPS / chip / 'backend.py', 'together_%s_%x' % (chip.replace('.', '_').replace('-', '_'), id(run)))
        answers = {}
        for chip in ('cinema.trakt', 'cinema.movie-tv'):
            answers.update(json.loads((CHIPS / chip / 'fixtures' / 'responses.json').read_text(encoding='utf-8')))
        self.network = cc.Network(answers, [])
        self.network.__enter__()
        self.addCleanup(self.network.__exit__)
        for run in self.runs.values():
            run.module.start(run.ctx)
            self.addCleanup(run.ctx.stop, run.module)
        self.registry = registry

    reads = 'On'

    def lists(self):
        return next(i for c, m, n, i in self.runs['cinema.watchlists'].ctx.services.provided if c == 'cinema.watchlists')

    def test_a_trakt_entry_opens_the_same_title_in_movies_and_tv(self):
        lists, client = self.lists(), mp.Client(self.registry.view('test'))
        services = {s['id']: s for s in lists.services()}
        self.assertEqual({k: (v['reads'], v['writes']) for k, v in services.items() if k.startswith('trakt')}, {'trakt': (True, False), 'trakt-movies': (True, False)})
        for service, kind, opened, title in (('trakt', 'tv', 'tv:9900101', 'Lanternfield Express'), ('trakt-movies', 'movie', 'mv:9900001', 'Lanternfield Crossing')):
            page = lists.lists(service, kind, 'planning', 1)
            self.assertEqual((page['state'], [e['title'] for e in page['entries']]), ('ok', [title]), page)
            found = client.lookup('movie-tv', page['entries'][0]['media']['ids'])
            self.assertEqual([(i['locator']['browse'], i['title']) for i in found['items']], [(opened, title)])

    def test_next_up_never_turns_a_whole_show_count_into_an_episode(self):
        lists, client = self.lists(), mp.Client(self.registry.view('test'))
        entry = lists.lists('trakt', 'tv', 'current', 1)['entries'][0]
        self.assertEqual(entry['progress'], 2)
        answer = client.detail('movie-tv', 'tv:9900101')
        self.assertEqual(lists.account_next(entry, answer, 'Trakt')['state'], 'uncertain')

    def test_core_accepts_every_settings_answer_of_both_chips(self):
        for chip, provider, act in (('cinema.trakt', 'trakt', self.runs['cinema.trakt'].module.settings), ('cinema.movie-tv', 'tmdb', self.runs['cinema.movie-tv'].module._connection.act)):
            for action in ('list', 'state', 'connect', 'cancel', 'authorize', 'refresh', 'disconnect'):
                args = {} if action == 'list' else dict(provider=provider, **(dict(key='x') if action == 'connect' else {}))
                self.assertIsNotNone(actions.accounts_arguments(action, args))
                self.assertIsNotNone(actions.accounts_view(action, args, act(dict(args, action=action))), (chip, action))

    def test_no_answer_holds_a_token(self):
        lists = self.lists()
        said = json.dumps([lists.services(), lists.lists('trakt', 'tv', 'planning', 1), lists.lists('trakt-movies', 'movie', 'current', 1)])
        self.assertNotIn('synthetic-access', said)
        self.assertFalse([u for _, u in self.network.asked if 'synthetic-' in u.split('/metadata/')[0] and 'trakt' in u])


class TogetherOff(Together):
    """The same with "Read my Trakt lists" at its default: connected, and still nothing is read."""
    reads = 'Off'
    test_a_trakt_entry_opens_the_same_title_in_movies_and_tv = test_next_up_never_turns_a_whole_show_count_into_an_episode = None
    test_no_answer_holds_a_token = test_core_accepts_every_settings_answer_of_both_chips = None

    def test_off_reads_nothing(self):
        lists = self.lists()
        self.assertFalse([s for s in lists.services() if s['id'].startswith('trakt') and s['reads']])
        self.assertEqual(lists.lists('trakt', 'tv', 'planning', 1)['state'], 'refused')
        provider = next(i for c, m, n, i in self.runs['cinema.trakt'].ctx.services.provided if n == 'trakt')
        with self.assertRaises(Exception) as caught:
            provider.perform('watchlist.read', dict(media_type='tv', status='planning', page=1), threading.Event())
        self.assertEqual(caught.exception.code, 'permission_denied')
        self.assertEqual([u for _, u in self.network.asked if 'trakt.tv' in u], [])


def cc_registry():
    from cinema_services import ServiceRegistry
    return ServiceRegistry()


if __name__ == '__main__':
    unittest.main()
