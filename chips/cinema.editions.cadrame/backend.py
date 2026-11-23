"""Cadrame: access to Cadrame's public read API (CC0 data), as an Accounts & Services provider (2026-11-22).

This chip is ONLY the access to the API, like the services in Accounts: it registers one provider, "cadrame", under
cinema.accounts.provider/1, offering the two public-catalogue reads of that contract:
    records.find {scheme: "imdb", value: "tt..."} -> {records: [{ref, kind}], truncated}
        GET https://cadrame.org/api/v1/ids/imdb_title_id/<tt>   ({resultats: [{id, sorte, ...}]}; 404: none)
    records.read {ref: <uuid>}                     -> {record: <the entity as published>}
        GET https://cadrame.org/api/v1/entites/<uuid>             (404: not_found)
What a record means (works, versions, editions, timed points; which records establish a film) is Advanced Media's.
No account and no key: anonymous reads and caching are permitted (cadrame.org/data). HTTPS to the fixed origin only,
named paths only, bounded time and size, no redirects; answers are cached for a day (bounded). Errors carry a fixed code
only (network, redirect, too_large, bad_response, service_error, rate_limited, not_found), never a URL or response text.
"""
import json
import re
import threading
import time
import urllib.error
import urllib.request
from collections import OrderedDict

import cinema_accounts_contract as contract

ORIGIN = 'https://cadrame.org/api/v1'
IMDB = re.compile(r'tt[0-9]{7,9}')
UUID = re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}')
KIND = re.compile(r'[a-z][a-z0-9_]{0,23}')
TIMEOUT = 8.0
MAX_RESPONSE = 262144
CACHE_SECONDS = 86400
CACHE_ENTRIES = 512


class Refused(Exception):
    """A fixed code only (the Accounts contract passes it on as the refusal's detail)."""

    def __init__(self, code):
        Exception.__init__(self, code)
        self.code = code


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class Transport(object):
    """GET of one path under the fixed origin: (status, JSON object or None). Raises Refused."""

    def __init__(self, opener=None, timeout=TIMEOUT):
        self.opener = opener or urllib.request.build_opener(_NoRedirect())
        self.timeout = timeout

    def get(self, path):
        request = urllib.request.Request(ORIGIN + path, headers={'Accept': 'application/json', 'User-Agent': 'Cinema'})
        try:
            try:
                response = self.opener.open(request, timeout=self.timeout)
            except urllib.error.HTTPError as answered:
                response = answered
            with response:
                status = response.getcode() if hasattr(response, 'getcode') else response.status
                raw = response.read(MAX_RESPONSE + 1)
        except (urllib.error.URLError, OSError, ValueError):
            raise Refused('network')
        if 300 <= status < 400:
            raise Refused('redirect')
        if len(raw) > MAX_RESPONSE:
            raise Refused('too_large')
        try:
            value = json.loads(raw.decode('utf-8')) if raw else None
        except (UnicodeDecodeError, ValueError):
            value = None
        return status, value if isinstance(value, dict) else None


class CadrameProvider(object):
    LABEL = 'Cadrame'
    # What a consumer may call through its service handle (D4; chip standards step 7a): the contract's operations only.
    CONTRACT_OPERATIONS = ('describe', 'perform')

    def __init__(self, transport=None, clock=time.monotonic):
        self.transport, self.clock = transport or Transport(), clock
        self.lock = threading.Lock()
        self.cache = OrderedDict()   # path -> (when, status, value)
        self.stopped = False

    def describe(self):
        return dict(label=self.LABEL, connection='connected', operations=['records.find', 'records.read'], records=dict(schemes=['imdb']))

    def _get(self, path):
        now = self.clock()
        with self.lock:
            held = self.cache.get(path)
            if held and now - held[0] < CACHE_SECONDS:
                self.cache.move_to_end(path)
                return held[1], held[2]
        status, value = self.transport.get(path)
        if status == 429:
            raise Refused('rate_limited')
        if status >= 500:
            raise Refused('service_error')
        if status in (200, 404):
            with self.lock:
                self.cache[path] = (now, status, value)
                while len(self.cache) > CACHE_ENTRIES:
                    self.cache.popitem(last=False)
        return status, value

    def perform(self, operation, args, cancelled):
        if self.stopped or cancelled.is_set():
            raise Refused('network')
        if operation == 'records.find':
            if args.get('scheme') != 'imdb' or not IMDB.fullmatch(args.get('value') or ''):
                raise Refused('bad_response')
            status, value = self._get('/ids/imdb_title_id/' + args['value'])
            if status == 404:
                return dict(records=[], truncated=False)
            listed = value.get('resultats') if status == 200 and isinstance(value, dict) else None
            if not isinstance(listed, list):
                raise Refused('bad_response')
            records = [dict(ref=r['id'], kind=r['sorte']) for r in listed if isinstance(r, dict) and isinstance(r.get('id'), str)
                       and UUID.fullmatch(r['id']) and isinstance(r.get('sorte'), str) and KIND.fullmatch(r['sorte'])]
            return dict(records=records[:contract.MAX_RECORDS_FOUND], truncated=len(records) > contract.MAX_RECORDS_FOUND)
        if operation == 'records.read':
            if not UUID.fullmatch(args.get('ref') or ''):
                raise Refused('not_found')
            status, value = self._get('/entites/' + args['ref'])
            if status == 404:
                raise Refused('not_found')
            if status != 200 or not isinstance(value, dict):
                raise Refused('bad_response')
            return dict(record=value)
        raise Refused('bad_response')

    def stop(self):
        self.stopped = True


_provider = None


def start(ctx):
    global _provider
    _provider = CadrameProvider()
    ctx.services.provide(contract.PROVIDER_CONTRACT, contract.PROVIDER_MAJOR, 'cadrame', _provider)
    ctx.log('Cadrame access started (Accounts & Services provider "cadrame")')


def stop():
    if _provider is not None:
        _provider.stop()
