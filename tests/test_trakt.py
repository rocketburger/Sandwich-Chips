"""Trakt (cinema.trakt), offline: sign-in, refresh, opt-in reads, and the whole path Trakt -> Accounts & Services -> Lists ->
Movies & TV through the chips' real code and core's contracts. Only the network is substituted; all values are invented.

    SANDWICH_CORE=<core checkout> python -m unittest discover -s tests -p test_trakt.py"""
import calendar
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
        self.raws, self.broken = {'trakt': json.dumps(value).encode('utf-8')} if value else {}, False

    @property
    def raw(self):
        return self.raws.get('trakt')

    @raw.setter
    def raw(self, value):
        self.raws['trakt'] = value

    def get(self, name):
        return self.raws.get(name)

    def set(self, name, raw):
        if self.broken:
            raise RuntimeError('synthetic')
        self.raws[name] = raw

    def delete(self, name):
        return self.raws.pop(name, None) is not None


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

    def test_reading_and_signing_in_reach_nothing_else(self):
        sent = []

        class Opener(object):
            def open(self, request, timeout=None):
                sent.append((request.get_method(), request.full_url, dict(request.header_items())))
                raise OSError('offline')
        net = TRANSPORT.Transport(Opener())
        for path in ('sync/history', 'sync/history/shows/1', 'sync/history/movies', 'scrobble/start', 'sync/watchlist', 'sync/ratings', 'users/me', 'sync/watched/movies/../../x'):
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

    def test_the_one_write_is_exactly_one_film_or_one_episode(self):
        sent = []

        class Opener(object):
            def open(self, request, timeout=None):
                sent.append((request.get_method(), request.full_url, json.loads(request.data.decode('utf-8'))))
                raise OSError('offline')
        net = TRANSPORT.Transport(Opener())
        for kind, ident, at in (('shows', 5, AT), ('seasons', 5, AT), ('movies', 0, AT), ('movies', '5', AT), ('movies', True, AT), ('movies', [5, 6], AT),
                                ('episodes', None, AT), ('episodes', 5, 'released'), ('episodes', 5, None), ('episodes', 5, '2026-12-21')):
            with self.assertRaises(TRANSPORT.TransportError) as caught:
                net.add_play(CLIENT, 'synthetic-access-one', kind, ident, at)
            self.assertEqual(caught.exception.code, 'bad_request', (kind, ident, at))
        self.assertEqual(sent, [], 'refused before anything was sent')
        with self.assertRaises(TRANSPORT.TransportError):
            net.add_play(CLIENT, 'synthetic-access-one', 'episodes', 5, AT)
        self.assertEqual(sent, [('POST', 'https://api.trakt.tv/sync/history', {'episodes': [{'ids': {'trakt': 5}, 'watched_at': AT}]})])


AT, UNIX = '2026-12-21T20:00:00.000Z', calendar.timegm((2026, 12, 21, 20, 0, 0))
EPISODE = dict(namespace='tmdb_episode', id='9900501')
ADDED = (201, dict(added=dict(movies=0, episodes=1), not_found=dict(movies=[], shows=[], seasons=[], episodes=[], ids=[])), NONE)


class Web(Net):
    """Net with answers by path, and the one write (a list, its last repeated)."""

    def __init__(self, writes=(ADDED,), user='synthetic-uuid-0001', found=((9900501, 71),), history=(), **signs):
        Net.__init__(self, **signs)
        self.writes, self.user, self.found, self.history, self.sent = list(writes), user, found, list(history), []

    def read(self, path, client_id, token, params=()):
        self.asked.append(path)
        if path == 'users/settings':
            return 200, dict(user=dict(username='synthetic', ids=dict(slug='synthetic', uuid=self.user))), NONE
        if path.startswith('search/'):
            return 200, [dict(type='episode', episode=dict(season=1, number=2, title='x', ids=dict(tmdb=tmdb, trakt=trakt))) for tmdb, trakt in self.found], NONE
        if path.startswith('sync/history/'):
            return 200, self.history, NONE
        return self.on_read(token)

    def add_play(self, client_id, token, kind, ident, watched_at):
        self.sent.append((token, kind, ident, watched_at))
        row = self.writes.pop(0) if len(self.writes) > 1 else self.writes[0]
        if isinstance(row, Exception):
            raise row
        return row


class Plays(unittest.TestCase):
    """Adding one play (history.py, connection.py)."""

    def ready(self, net, value=BUNDLE, **more):
        c, ctx = connection(net, value, **more)
        return PARTS['history'].History(c), c, ctx

    def refused(self, code, fn, *args):
        with self.assertRaises(CONNECTION.Refused) as caught:
            fn(*args)
        self.assertEqual(caught.exception.code, code)

    def test_one_finished_episode_is_one_play_of_that_episode_alone(self):
        net = Web()
        h, c, ctx = self.ready(net)
        account = h.plays('tv', None, 0, 0)['account']
        self.assertEqual(h.add(account, 'tv', EPISODE, UNIX), dict(account=account, outcome='written'))
        self.assertEqual(net.sent, [('synthetic-access-one', 'episodes', 71, AT)])
        self.assertEqual(net.asked.count('users/settings'), 1)

    def test_the_account_is_an_opaque_binding_that_outlives_a_new_sign_in(self):
        net = Web()
        h, c, ctx = self.ready(net)
        first = c.binding()
        self.assertRegex(first, r'^a-[0-9a-f]{32}$')
        self.assertNotIn('synthetic-uuid', first)
        self.assertEqual(json.loads(ctx.secrets.raws['trakt'])['viewer'], 'synthetic-uuid-0001', 'a 0.2.0 sign-in learns whose it is, sealed')
        for user, same in (('synthetic-uuid-0001', True), ('synthetic-uuid-0002', False)):
            other = Web(user=user)
            again, _ = connection(other, BUNDLE)
            again.ctx.secrets.raws['trakt-binding'] = ctx.secrets.raws['trakt-binding']
            self.assertEqual(again.binding() == first, same)

    def test_another_account_gets_nothing(self):
        net = Web()
        h, c, _ = self.ready(net)
        self.refused('account_changed', h.add, 'a-' + '0' * 32, 'tv', EPISODE, UNIX)
        self.assertEqual(net.sent, [])

    def test_a_lost_answer_is_said_and_never_sent_again(self):
        for lost in (TRANSPORT.TransportError('network'), TRANSPORT.TransportError('bad_response'), (502, None, NONE), (201, dict(), NONE)):
            net = Web(writes=[lost, ADDED])
            h, c, _ = self.ready(net)
            self.refused('write_unconfirmed', h.add, c.binding(), 'tv', EPISODE, UNIX)
            self.assertEqual(len(net.sent), 1)

    def test_an_ended_token_is_refreshed_once(self):
        net = Web(writes=[(401, None, NONE), ADDED], oauth_token=[(200, tokens('two'), NONE)])
        h, c, _ = self.ready(net)
        self.assertEqual(h.add(c.binding(), 'tv', EPISODE, UNIX)['outcome'], 'written')
        self.assertEqual([t for t, _, _, _ in net.sent], ['synthetic-access-one', 'synthetic-access-two'])
        net = Web(writes=[(401, None, NONE)], oauth_token=[(200, tokens('two'), NONE)])
        h, c, _ = self.ready(net)
        self.refused('needs_attention', h.add, c.binding(), 'tv', EPISODE, UNIX)
        self.assertEqual(len(net.sent), 2)

    def test_an_app_or_account_that_may_only_read_says_so_from_then_on(self):
        for status in (403, 423):
            net = Web(writes=[(status, None, NONE)])
            h, c, _ = self.ready(net)
            provider = backend().Provider('tv', PARTS, c, None, h, dict)
            self.assertEqual(provider.describe()['tracker'], dict(id='trakt', scopes=dict(tv=dict(model='history', ids=['tmdb_episode'], writes=True, reason=None))))
            self.refused('permission_denied', h.add, c.binding(), 'tv', EPISODE, UNIX)
            stated = provider.describe()['tracker']['scopes']['tv']
            self.assertEqual((stated['writes'], stated['reason']), (False, 'permission_denied'))
            args = dict(account=c.binding(), scope='tv', item=EPISODE, at=UNIX)
            self.refused('permission_denied', provider.perform, 'history.write', args, threading.Event())
            self.assertEqual(len(net.sent), 1)

    def test_read_only_by_preference_writes_nothing(self):
        for kept in (dict(accept_reports='Read-only'), dict(accept_reports='something else')):
            net = Web()
            h, c, _ = self.ready(net)
            provider = backend().Provider('tv', PARTS, c, None, h, lambda: kept)
            self.assertEqual(provider.describe()['tracker']['scopes']['tv']['reason'], 'read_only')
            self.refused('permission_denied', provider.perform, 'history.write', dict(account=c.binding(), scope='tv', item=EPISODE, at=UNIX), threading.Event())
            self.assertEqual(net.sent, [])

    def test_asked_to_wait_nothing_more_is_sent(self):
        net = Web(writes=[(429, None, dict(pages=None, retry=30.0))])
        h, c, _ = self.ready(net)
        account = c.binding()
        for _ in range(2):
            self.refused('rate_limited', h.add, account, 'tv', EPISODE, UNIX)
        self.assertEqual(len(net.sent), 1)

    def test_only_the_very_id_is_an_answer(self):
        for found in ((), ((9900501, 71), (9900501, 72)), ((9900502, 71),), ((None, 71),), ((9900501, None),)):
            net = Web(found=found)
            h, c, _ = self.ready(net)
            self.refused('not_found', h.add, c.binding(), 'tv', EPISODE, UNIX)
            self.assertEqual(net.sent, [], found)
        net = Web()
        h, c, _ = self.ready(net)
        for item in (dict(namespace='anilist', id='9900501'), dict(namespace='tmdb_tv', id='9900501'), dict(namespace='tmdb_episode', id='S01E02'), None):
            self.refused('rejected', h.add, c.binding(), 'tv', item, UNIX)
        self.assertEqual((net.sent, [a for a in net.asked if a.startswith('search/')]), ([], []))

    def test_an_unreadable_play_is_never_read_as_not_there(self):
        net = Web(history=[dict(id=1, watched_at='2026-12-21T20:00:05.000Z'), dict(id=2, watched_at='2026-12-20T20:00:00.000Z')])
        h, c, _ = self.ready(net)
        self.assertEqual(h.plays('tv', EPISODE, UNIX - 60, UNIX + 60)['plays'], [UNIX + 5])
        net.history.append(dict(id=3, watched_at='a while ago'))
        self.refused('bad_response', h.plays, 'tv', EPISODE, UNIX - 60, UNIX + 60)


def backend():
    return cc._load(CHIPS / 'cinema.trakt' / 'backend.py', 'trakt_backend_for_plays')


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

    def current(self):
        lists, client = self.lists(), mp.Client(self.registry.view('test'))
        entry = lists.lists('trakt', 'tv', 'current', 1)['entries'][0]
        opened = client.lookup('movie-tv', entry['media']['ids'])['items'][0]['locator']['browse']
        return lists, client, entry, client.detail('movie-tv', opened)

    def test_the_next_episode_trakt_states_is_found_across_the_season(self):
        lists, client, entry, answer = self.current()
        self.assertEqual((entry['progress'], entry['next_episode']), (2, dict(season=2, number=1, ids={'tmdb_episode': '9900123'})))
        self.assertEqual(lists.account_next(entry, None, 'Trakt')['state'], 'unavailable', 'the show is read first')
        row = lists.account_next(entry, answer, 'Trakt')
        self.assertEqual((row['state'], row['installment'], row['episode'], row.get('returning')), ('next_aired', 'se:9900101:2', 1, True), row)
        # The episode Movies & TV lists at that place is the very one Trakt named, and it can be asked for sources.
        listed = next(e for e in client.episodes('movie-tv', row['installment'])['items'] if e['number'] == row['episode'])
        self.assertEqual(listed['media']['ids']['tmdb_episode'], row['episode_ids']['tmdb_episode'])
        self.assertEqual(listed['media']['installment']['ids'], row['ids'])
        self.assertTrue(client.sources('movie-tv', listed['locator']['browse'])['sources'])

    def test_cinemas_own_next_up_route_gives_the_same_row(self):
        import cinema_video
        browser = cinema_video.VideoBrowser(self.registry, lambda kind, **payload: dict(id='a1', kind=kind))
        items = browser.request('accountnext', dict(service='trakt', call='callid0001'))['items']
        self.assertEqual([(i['state'], i['installment'], i['episode'], i.get('provider')) for i in items], [('next_aired', 'se:9900101:2', 1, 'movie-tv')])

    def test_a_stated_next_episode_is_never_stretched(self):
        lists, client, entry, answer = self.current()
        row = lambda answer=answer, **at: lists.account_next(dict(entry, next_episode=dict(dict(season=2, number=1), **at)), answer, 'Trakt')
        self.assertEqual(row(season=1, number=2)['installment'], 'se:9900101:1')
        self.assertEqual(row(number=3)['state'], 'upcoming', 'announced, not aired')
        self.assertEqual(row(season=7)['state'], 'uncertain')
        self.assertEqual(row(season=0)['state'], 'uncertain', 'a special is no part of the order')
        self.assertEqual(row(season=1, number=99)['state'], 'uncertain', 'TMDB has no such episode')
        self.assertEqual(row(answer=client.detail('movie-tv', 'mv:9900001'))['state'], 'unavailable')
        other = dict(answer, media=dict(answer['media'], ids=dict(answer['media']['ids'], tmdb_tv='9900999')))
        self.assertEqual(row(answer=other)['state'], 'uncertain', 'another show\'s answer')

    def test_without_a_stated_next_episode_the_count_is_never_turned_into_one(self):
        lists, client, entry, answer = self.current()
        self.assertEqual(lists.account_next(dict(entry, next_episode=None), answer, 'Trakt')['state'], 'uncertain')
        progress = lambda raw: LISTS.entry(dict(show=dict(title='X', ids=dict(tmdb=5)), progress=dict(completed=3, next_episode=raw)), 'tv', 'current')
        for raw in (None, {}, dict(season=1), dict(season='1', number=1), dict(season=1, number=0), dict(season=True, number=1)):
            self.assertNotIn('next_episode', progress(raw), raw)
        self.assertEqual(progress(dict(season=0, number=4, ids=dict(trakt=1)))['next_episode'], dict(season=0, number=4, ids={}))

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
    test_a_trakt_entry_opens_the_same_title_in_movies_and_tv = test_without_a_stated_next_episode_the_count_is_never_turned_into_one = None
    test_the_next_episode_trakt_states_is_found_across_the_season = test_cinemas_own_next_up_route_gives_the_same_row = None
    test_a_stated_next_episode_is_never_stretched = None
    test_no_answer_holds_a_token = test_core_accepts_every_settings_answer_of_both_chips = None

    def test_off_reads_nothing(self):
        lists = self.lists()
        self.assertFalse([s for s in lists.services() if s['id'].startswith('trakt') and s['reads']])
        with self.assertRaises(ValueError):                      # no list is offered, so there is none by that name
            lists.lists('trakt', 'tv', 'planning', 1)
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
