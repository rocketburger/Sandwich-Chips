"""Fixed-origin HTTPS transport to Trakt (developer.trakt.tv, read 2026-12-13).

Two hosts: api.trakt.tv for the list reads below, GET only; auth.trakt.tv for sign-in (device codes, tokens, revoke),
as Trakt's documentation requires for every OAuth request. Nothing here can write to a Trakt account: no writing path
and no writing method to the API exists. No redirect is followed; time and size are bounded; failures are fixed codes,
never a URL, header or response text. Tokens go only in the Authorization header or the sign-in host's JSON body."""
import http.client
import json
import re
import urllib.error
import urllib.parse
import urllib.request

API, AUTH = 'https://api.trakt.tv/', 'https://auth.trakt.tv/'
READS = re.compile(r'sync/(?:last_activities|watchlist/(?:movies|shows)/rank/asc|watched/movies|progress/watched|playback/movies)|users/hidden/dropped')
SIGN_IN = ('oauth/device/code', 'oauth/device/token', 'oauth/token', 'oauth/revoke')
USER_AGENT = 'Cinema-Trakt/0.1'
TIMEOUT = 5.0                           # one request; a list read is one, or two with a refresh: inside its 12 s budget
MAX_READ, MAX_SIGN_IN = 12 * 1024 * 1024, 65536      # the watched films come as one whole set


class TransportError(Exception):
    """network | redirect | too_large | bad_response | bad_request"""

    def __init__(self, code):
        Exception.__init__(self, code)
        self.code = code


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None       # a 3xx is answered as itself: a token is never sent anywhere else


def _number(headers, name):
    try:
        value = float(headers.get(name))
    except (AttributeError, TypeError, ValueError):
        return None
    return value if 0 <= value < 10 ** 9 else None


class Transport(object):
    def __init__(self, opener=None):
        self.opener = opener or urllib.request.build_opener(_NoRedirect())

    def read(self, path, client_id, token, params=()):
        """(status, JSON value or None, {pages, retry}) of one list read."""
        if not READS.fullmatch(path):
            raise TransportError('bad_request')
        url = API + path + ('?' + urllib.parse.urlencode(list(params)) if params else '')
        return self._send(urllib.request.Request(url, method='GET', headers={
            'Content-Type': 'application/json', 'Accept': 'application/json', 'User-Agent': USER_AGENT, 'trakt-api-version': '2',
            'trakt-api-key': client_id, 'Authorization': 'Bearer ' + token}), MAX_READ)

    def sign_in(self, path, body):
        """(status, JSON value or None, {pages, retry}) of one sign-in request."""
        if path not in SIGN_IN:
            raise TransportError('bad_request')
        return self._send(urllib.request.Request(AUTH + path, method='POST', data=json.dumps(body, sort_keys=True).encode('utf-8'), headers={
            'Content-Type': 'application/json', 'Accept': 'application/json', 'User-Agent': USER_AGENT}), MAX_SIGN_IN)

    def _send(self, request, limit):
        try:
            try:
                response = self.opener.open(request, timeout=TIMEOUT)
            except urllib.error.HTTPError as answered:
                response = answered
            with response:
                status = response.getcode() if hasattr(response, 'getcode') else response.status
                headers = getattr(response, 'headers', None)
                raw = response.read(limit + 1)
        except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError):
            raise TransportError('network')          # never the exception's own text
        if 300 <= status < 400:
            raise TransportError('redirect')
        if len(raw) > limit:
            raise TransportError('too_large')
        try:
            value = json.loads(raw.decode('utf-8')) if raw else None
        except (UnicodeDecodeError, ValueError):
            if status == 200:
                raise TransportError('bad_response')
            value = None                             # an error's status is what counts
        pages = _number(headers, 'X-Pagination-Page-Count')
        return status, value, dict(pages=int(pages) if pages is not None else None, retry=_number(headers, 'Retry-After'))
