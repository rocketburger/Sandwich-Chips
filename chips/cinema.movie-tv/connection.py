"""This extension's own TMDB connection: one API Read Access Token the viewer pastes in Settings.

It is this extension's alone, and optional: without one, titles come through Cinema's TMDB metadata extension (shared.py), which
keeps its own key and is never asked for it. Nothing here reads another chip's storage. The token is checked with TMDB (GET /3/authentication) before it is kept, then sealed
through ctx.secrets ("tmdb"); it is never logged, returned, put in a URL or shown again.

Settings drives it through the declared action read (format cinema.accounts.connect/1): the answers are enums and
booleans only. Every commit is one step under the lock: still the current attempt, not cancelled, not stopped."""
import json
import re
import threading

SECRET_NAME = 'tmdb'
PROVIDER, LABEL = 'tmdb', 'TMDB'
# TMDB's "API Read Access Token": a JWT. The older v3 API key is not taken: it could only travel in the URL.
TOKEN = re.compile(r'[A-Za-z0-9_-]{8,700}\.[A-Za-z0-9_-]{8,1200}\.[A-Za-z0-9_-]{8,700}')
MAX_TOKEN = 2048
CHECK_TIMEOUT = 10.0
# A transport code -> (attempt state, fixed code) when a pasted token is checked.
FAILED = {'http_401': ('rejected', 'authentication_failed'), 'http_403': ('rejected', 'permission_denied'),
          'http_429': ('failed', 'rate_limited'), 'network': ('failed', 'network'), 'redirect': ('failed', 'network')}


class NotConnected(Exception):
    """not_connected | needs_attention | unknown (the sealed store did not answer)"""

    def __init__(self, code):
        Exception.__init__(self, code)
        self.code = code


def _bundle(raw):
    value = json.loads(raw.decode('utf-8'))
    if isinstance(value, dict) and set(value) == {'v', 'token'} and value['v'] == 1 and isinstance(value['token'], str) \
            and len(value['token']) <= MAX_TOKEN and TOKEN.fullmatch(value['token']):
        return value
    raise ValueError('not this extension\'s bundle')


class _Attempt(object):
    def __init__(self):
        self.cancelled, self.state, self.code = threading.Event(), 'verifying', None


class TmdbConnection(object):
    def __init__(self, ctx, transport):
        self.ctx, self.transport = ctx, transport
        self.lock = threading.Lock()
        self.token_value, self.problem, self.loaded, self.version = None, None, False, 0
        self.connection = 'unknown'          # last verified; unknown after a start until TMDB answered once
        self.attempt, self.checks, self.stopped = None, 0, False

    # ---- the stored token -------------------------------------------------------------------------------------------
    def _load(self):
        """Holds self.lock."""
        if self.loaded:
            return
        try:
            raw = self.ctx.secrets.get(SECRET_NAME)
            self.token_value = _bundle(raw)['token'] if raw is not None else None
            self.problem = None
        except ValueError:
            self.token_value, self.problem = None, 'needs_attention'
        except Exception as exc:             # the store did not answer, or this instance is ending: nothing claimed
            code = getattr(exc, 'code', None)
            self.token_value, self.problem = None, 'needs_attention' if code in ('corrupt', 'undecryptable') else 'unknown'
            if self.problem == 'unknown':
                return                       # asked again next time
        self.loaded = True

    def token(self):
        """(token, version) for one request. Raises NotConnected."""
        with self.lock:
            if self.stopped:
                raise NotConnected('unknown')
            self._load()
            if self.problem:
                raise NotConnected(self.problem)
            if self.token_value is None:
                raise NotConnected('not_connected')
            if self.connection == 'needs_attention':
                raise NotConnected('needs_attention')
            return self.token_value, self.version

    def answered(self, version, accepted):
        """What TMDB said about the token of `version`: accepted, or refused (HTTP 401)."""
        with self.lock:
            if self.version == version and not self.stopped:
                self.connection = 'connected' if accepted else 'needs_attention'

    def state(self):
        with self.lock:
            self._load()
            return self.problem or ('not_connected' if self.token_value is None else self.connection)

    # ---- Settings ---------------------------------------------------------------------------------------------------
    def view(self, outcome=None):
        connection = self.state()
        with self.lock:
            attempt = self.attempt
            shown = dict(state=attempt.state, code=attempt.code) if attempt is not None else dict(state='idle', code=None)
            return dict(provider=PROVIDER, label=LABEL, connection=connection, entitlement='unknown', checking=self.checks > 0,
                        attempt=shown, outcome=outcome)

    def act(self, args):
        """The declared Settings action read. Cinema checks the action and its exact arguments first and the answer after;
        a key arrives only with "connect" and is not kept here."""
        action = args.get('action')
        if action == 'list':
            return dict(providers=[dict(provider=PROVIDER, label=LABEL, sign_in=False)])
        if args.get('provider') != PROVIDER:
            raise ValueError('not this provider')
        if action == 'state':
            return self.view()
        if action == 'connect':
            return self.view(self.begin(args.get('key')))
        if action == 'cancel':
            return self.view(self.cancel())
        if action == 'disconnect':
            return self.view(self.disconnect())
        if action == 'refresh':
            return self.view(self.check())
        if action == 'authorize':
            return self.view('unsupported')
        raise ValueError('not an action')

    def begin(self, token):
        if not isinstance(token, str) or len(token) > MAX_TOKEN or not TOKEN.fullmatch(token):
            return 'invalid_key'
        with self.lock:
            if self.stopped:
                return 'stopped'
            if self.attempt is not None and self.attempt.state in ('verifying', 'saving'):
                return 'already_pending'
            attempt = self.attempt = _Attempt()
        try:
            self.ctx.spawn(self._verify, attempt, token)
        except Exception:
            self._end(attempt, 'failed', 'stopped')
            return 'stopped'
        return 'started'

    def _end(self, attempt, state, code=None):
        with self.lock:
            if attempt.state in ('verifying', 'saving'):
                attempt.state, attempt.code = state, code

    def _halted(self, attempt):
        return attempt.cancelled.is_set() or self.stopped or attempt is not self.attempt

    def _verify(self, attempt, token):
        with self.lock:
            halted = self._halted(attempt)
        if halted:
            return self._end(attempt, 'cancelled')
        try:
            answer = self.transport.get('tmdb', 'authentication', bearer=token, timeout=CHECK_TIMEOUT)
        except Exception as exc:
            state, code = FAILED.get(getattr(exc, 'code', None), ('failed', 'service_error'))
            return self._end(attempt, 'cancelled' if attempt.cancelled.is_set() else state, None if attempt.cancelled.is_set() else code)
        if answer.get('success') is not True:
            return self._end(attempt, 'failed', 'bad_response')
        with self.lock:
            if self._halted(attempt):
                attempt.state = 'cancelled'
                return
            attempt.state = 'saving'
            try:
                self.ctx.secrets.set(SECRET_NAME, json.dumps(dict(v=1, token=token), separators=(',', ':'), sort_keys=True).encode('utf-8'))
            except Exception:
                # Not known to be saved: the store is asked again at the next use, so nothing is claimed either way.
                self.loaded, self.connection = False, 'unknown'
                self.version += 1
                attempt.state, attempt.code = 'failed', 'save_failed'
                return
            self.token_value, self.problem, self.loaded = token, None, True
            self.version += 1
            self.connection = 'connected'
            attempt.state, attempt.code = 'connected', None

    def cancel(self):
        with self.lock:
            if self.attempt is None or self.attempt.state not in ('verifying', 'saving'):
                return 'nothing_pending'
            self.attempt.cancelled.set()
        return 'cancelled'

    def disconnect(self):
        with self.lock:
            if self.stopped:
                return 'stopped'
            if self.attempt is not None:
                self.attempt.cancelled.set()
            self.version += 1
            try:
                removed = self.ctx.secrets.delete(SECRET_NAME)
            except Exception:
                self.loaded, self.connection = False, 'unknown'
                return 'failed'
            self.token_value, self.problem, self.loaded, self.connection = None, None, True, 'unknown'
            return 'disconnected' if removed else 'not_connected'

    def check(self):
        with self.lock:
            if self.stopped:
                return 'stopped'
            self._load()
            if self.token_value is None:
                return 'not_connected'
            if self.checks:
                return 'already_checking'
            token, version = self.token_value, self.version
            self.checks += 1
        try:
            self.ctx.spawn(self._check, token, version)
        except Exception:
            with self.lock:
                self.checks -= 1
            return 'stopped'
        return 'started'

    def _check(self, token, version):
        try:
            answer = self.transport.get('tmdb', 'authentication', bearer=token, timeout=CHECK_TIMEOUT)
            if answer.get('success') is True:
                self.answered(version, True)
        except Exception as exc:
            if getattr(exc, 'code', None) == 'http_401':
                self.answered(version, False)        # anything else leaves the state as it was: nothing was learned
        finally:
            with self.lock:
                self.checks -= 1

    def stop(self):
        with self.lock:
            self.stopped = True
            if self.attempt is not None:
                self.attempt.cancelled.set()
