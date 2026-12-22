"""Trakt's watched history as cinema.accounts.provider history.read and history.write (0.3.0; developer.trakt.tv and Trakt's
published contract, read 2026-12-21).

Identity. A film or an episode is named by the TMDB id the media extension stated for exactly it (tmdb_movie, tmdb_episode).
Trakt's own search by TMDB id turns it into the one Trakt id whose stated TMDB id is that very number; none or several:
not_found. Nothing is ever matched by title, by show, season and number, or by another catalogue's id.

Plays. Trakt keeps one play per viewing and does not state that it refuses the same play twice. So this chip never repeats a
write whose answer was lost: it says write_unconfirmed, and history.read tells later whether the play is there. Trakt states
that its reads may be cached, so an empty answer soon after a write is not proof."""
import calendar
import threading
import time
from collections import OrderedDict

SCOPES = OrderedDict((('tv', dict(kind='episodes', one='episode', namespace='tmdb_episode')), ('movie', dict(kind='movies', one='movie', namespace='tmdb_movie'))))
MAX_KNOWN, LIMIT, DAY = 500, 100, 86400


def when(text):
    """Trakt's time as unix seconds, or None."""
    try:
        return calendar.timegm(time.strptime(text[:19], '%Y-%m-%dT%H:%M:%S'))
    except (TypeError, ValueError):
        return None


class History(object):
    def __init__(self, connection_):
        self.connection, self.lock, self.known = connection_, threading.Lock(), OrderedDict()

    def _item(self, scope, item):
        facts = SCOPES.get(scope)
        ident = item.get('id') if isinstance(item, dict) else None
        if facts is None or not isinstance(item, dict) or item.get('namespace') != facts['namespace'] or not isinstance(ident, str) or not ident.isdigit() or not 0 < int(ident) < 2 ** 31:
            raise connection.Refused('rejected')
        return facts, int(ident)

    def resolve(self, facts, tmdb, cancelled=None):
        """The Trakt id of exactly this film or episode. Raises connection.Refused."""
        key = (facts['one'], tmdb)
        with self.lock:
            if key in self.known:
                return self.known[key]
        rows, _ = self.connection.read('search/tmdb/%d' % tmdb, [('type', facts['one'])], cancelled)
        if not isinstance(rows, list):
            raise connection.Refused('bad_response')
        found = set()
        for row in rows:
            one = row.get(facts['one']) if isinstance(row, dict) and row.get('type') == facts['one'] else None
            ids = one.get('ids') if isinstance(one, dict) and isinstance(one.get('ids'), dict) else {}
            if ids.get('tmdb') == tmdb and type(ids.get('trakt')) is int and 0 < ids['trakt'] < 10 ** 12:
                found.add(ids['trakt'])
        if len(found) != 1:
            raise connection.Refused('not_found')
        with self.lock:
            self.known[key] = found.pop()
            while len(self.known) > MAX_KNOWN:
                self.known.popitem(last=False)
            return self.known[key]

    def plays(self, scope, item, since, until, cancelled=None):
        """{account, plays}: when it was played between two times. No item: the account alone."""
        account = self.connection.binding(cancelled)
        if item is None:
            return dict(account=account, plays=[])
        facts, tmdb = self._item(scope, item)
        ident, day = self.resolve(facts, tmdb, cancelled), lambda at: time.strftime('%Y-%m-%d', time.gmtime(at))
        rows, _ = self.connection.read('sync/history/%s/%d' % (facts['kind'], ident),
                                       [('start_at', day(since)), ('end_at', day(until + DAY)), ('page', 1), ('limit', LIMIT)], cancelled)
        if not isinstance(rows, list) or len(rows) > LIMIT:
            raise connection.Refused('bad_response')
        found = []
        for row in rows:
            at = when(row.get('watched_at')) if isinstance(row, dict) else None
            if at is None:
                raise connection.Refused('bad_response')      # an unreadable play is never "not there"
            if since <= at <= until:
                found.append(at)
        if self.connection.binding(cancelled) != account:
            raise connection.Refused('account_changed')
        return dict(account=account, plays=sorted(found))

    def add(self, account, scope, item, at, cancelled=None):
        """{account, outcome: written}. Raises connection.Refused."""
        facts, tmdb = self._item(scope, item)
        if self.connection.binding(cancelled) != account:
            raise connection.Refused('account_changed')
        ident = self.resolve(facts, tmdb, cancelled)
        said = self.connection.add_play(account, facts['kind'], ident, time.strftime('%Y-%m-%dT%H:%M:%S.000Z', time.gmtime(at)), cancelled)
        added = (said.get('added') or {}).get(facts['kind']) if isinstance(said.get('added'), dict) else None
        missing = said['not_found'].get(facts['kind']) if isinstance(said.get('not_found'), dict) else None
        if added == 1:
            return dict(account=account, outcome='written')
        raise connection.Refused('not_found' if added == 0 and missing else 'write_unconfirmed')      # neither: a read decides
