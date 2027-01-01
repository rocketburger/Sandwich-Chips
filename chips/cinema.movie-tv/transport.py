"""Fixed-origin HTTPS transport for the Movies & TV extension (no Kodi, no add-on code).

Only the origins below are ever contacted, only at the paths listed for each; no redirect is followed; time and size
are bounded; failures are fixed codes (never a URL, header or response text). The TMDB token goes only in TMDB's
Authorization header: never in a URL, never to another origin. Tests substitute `Transport` entirely, or its opener."""
import http.client
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

ORIGINS = {
    'tmdb': 'https://api.themoviedb.org/3/',      # catalogue: titles, seasons, episodes, pictures' paths
    'archive': 'https://archive.org/',            # the Internet Archive's public search and item metadata (no account)
}
_ID = r'[1-9][0-9]{0,9}'
PATHS = {
    'tmdb': re.compile(r'authentication|search/multi|trending/(?:movie|tv)/week|(?:movie|tv)/(?:popular|top_rated)|movie/now_playing'
                       r'|tv/on_the_air|discover/(?:movie|tv)|movie/%s|tv/%s|tv/%s/season/[0-9]{1,4}|collection/%s'
                       r'|find/(?:tt[0-9]{5,10}|%s)' % (_ID, _ID, _ID, _ID, _ID)),
    'archive': re.compile(r'advancedsearch\.php|metadata/[A-Za-z0-9][A-Za-z0-9._-]{0,99}'),
}
MAX_BYTES = 3 * 1024 * 1024
USER_AGENT = 'Cinema-MovieTV/0.1'
MAX_HOLD = 120.0


class TransportError(Exception):
    """network | redirect | too_large | bad_json | http_<status> | bad_request"""

    def __init__(self, code):
        Exception.__init__(self, code)
        self.code = code


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None       # a 3xx is answered as itself, so the token is never sent anywhere else


class Transport(object):
    def __init__(self, opener=None, clock=None):
        self.opener = opener or urllib.request.build_opener(_NoRedirect())
        self.clock = clock or time.monotonic
        self.lock = threading.Lock()
        self.hold = {}            # origin -> no request before this time (a 429's Retry-After)

    def get(self, origin, path, params=None, bearer=None, timeout=10.0):
        """The JSON object of one GET. Raises TransportError."""
        if origin not in ORIGINS or not PATHS[origin].fullmatch(path) or (bearer is not None and origin != 'tmdb'):
            raise TransportError('bad_request')
        with self.lock:
            if self.clock() < self.hold.get(origin, 0.0):
                raise TransportError('http_429')           # nothing is sent while the service asked us to wait
        url = ORIGINS[origin] + path + ('?' + urllib.parse.urlencode(params) if params else '')
        headers = {'User-Agent': USER_AGENT, 'Accept': 'application/json'}
        if bearer is not None:
            headers['Authorization'] = 'Bearer ' + bearer
        request = urllib.request.Request(url, headers=headers, method='GET')
        try:
            try:
                response = self.opener.open(request, timeout=timeout)
            except urllib.error.HTTPError as answered:
                response = answered
            with response:
                status = response.getcode() if hasattr(response, 'getcode') else response.status
                answer_headers = getattr(response, 'headers', None)
                raw = response.read(MAX_BYTES + 1)
        except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError):
            raise TransportError('network')                # never the exception's own text (it may hold the URL)
        if status == 429:
            self._limited(origin, answer_headers)
        if 300 <= status < 400:
            raise TransportError('redirect')
        if status != 200:
            raise TransportError('http_%d' % status)
        if len(raw) > MAX_BYTES:
            raise TransportError('too_large')
        try:
            value = json.loads(raw.decode('utf-8'))
        except (UnicodeDecodeError, ValueError):
            raise TransportError('bad_json')
        if not isinstance(value, dict):
            raise TransportError('bad_json')
        return value

    def _limited(self, origin, headers):
        try:
            wait = float(headers.get('Retry-After'))
        except (AttributeError, TypeError, ValueError):
            wait = 10.0
        with self.lock:
            self.hold[origin] = max(self.hold.get(origin, 0.0), self.clock() + min(max(wait, 1.0), MAX_HOLD))
