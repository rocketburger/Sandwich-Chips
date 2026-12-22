"""The Trakt connection: device sign-in, the sealed tokens, their refresh, authorized reads, and adding one play.

Sign-in is Trakt's device flow, which needs a client id and no secret: Cinema shows a code, the viewer enters it at
Trakt's own page, and Trakt gives Cinema a token. The client id is Cinema's own registration (trakt-app.json; none is
registered yet) or one the viewer made at Trakt and pastes in Settings. No client secret is ever asked for, kept or sent.

One sealed bundle (ctx.secrets "trakt"): {v, client_id, access_token, refresh_token, expires_at, redirect_uri, viewer}. Tokens
are never logged, returned, put in a URL or shown. The device code stays here; only the short user code is shown.

Refresh tokens are single-use, so: one refresh at a time; the new pair is kept in memory at once and sealed before it is
used; if sealing fails, it is tried again at the next use. A refresh already sent is always taken, even when the read
that needed it was cancelled, since dropping its answer would lose the account.

Whose account (0.3.0): `viewer` is the uuid Trakt itself states for the signed-in user (users/settings), read once and kept in
the bundle; Trakt documents it as unique. It never leaves this chip: a consumer gets binding(), a keyed hash of it under a
random key of this installation (secret "trakt-binding")."""
import hashlib
import hmac
import json
import os
import re
import threading
import time

SECRET_NAME, LABEL = 'trakt', 'Trakt'
CLIENT = re.compile(r'[A-Za-z0-9_-]{16,128}')
TOKEN = re.compile(r'[\x21-\x7e]{16,4096}')
USER_CODE = re.compile(r'[A-Za-z0-9-]{4,16}')
VERIFY = re.compile(r'https://(?:[a-z]+\.)?trakt\.tv/[A-Za-z0-9/_-]{1,60}')
REDIRECT = re.compile(r'[a-z][a-z0-9+.-]{1,30}:[A-Za-z0-9:/._-]{1,200}')
KEYS = {'v', 'client_id', 'access_token', 'refresh_token', 'expires_at', 'redirect_uri', 'viewer'}      # v 2; v 1 (0.2.0) had no viewer
BINDING_NAME = 'trakt-binding'
VIEWER = re.compile(r'[A-Za-z0-9-]{8,64}')
APART = 1.1                          # seconds between two writes (Trakt: one a second)
EARLY = 3600.0                       # refreshed this long before it ends (Trakt's tokens last 7 days)
MAX_WAIT = 900.0                     # the longest a sign-in is waited for
COOLDOWN, MAX_COOLDOWN = 60.0, 300.0
PENDING = ('verifying', 'saving', 'awaiting_token')


class Refused(Exception):
    """not_connected | needs_attention | permission_denied | rate_limited | network | service_error | bad_response |
    too_large | redirect | changed | cancelled | stopped; a write also: account_changed | not_found | rejected |
    write_unconfirmed (Trakt may or may not have it)"""

    def __init__(self, code):
        Exception.__init__(self, code)
        self.code = code


def registered(folder=None):
    """{client_id, redirect_uri} of Cinema's own Trakt app (trakt-app.json), or None when there is none."""
    try:
        with open(os.path.join(folder or os.path.dirname(os.path.abspath(__file__)), 'trakt-app.json'), 'rb') as handle:
            value = json.loads(handle.read(4096).decode('utf-8'))
    except (OSError, ValueError):
        return None
    client, redirect = (value.get('client_id'), value.get('redirect_uri')) if isinstance(value, dict) else (None, None)
    if not isinstance(client, str) or not CLIENT.fullmatch(client):
        return None
    return dict(client_id=client, redirect_uri=redirect if isinstance(redirect, str) and REDIRECT.fullmatch(redirect) else None)


def granted(value, app, now):
    """A token answer as this connection's bundle, or None when it is not one."""
    if not isinstance(value, dict):
        return None
    access, refresh, lasts = value.get('access_token'), value.get('refresh_token'), value.get('expires_in')
    if not all(isinstance(t, str) and TOKEN.fullmatch(t) for t in (access, refresh)) or type(lasts) is not int or not 0 < lasts < 10 ** 9:
        return None
    return dict(v=2, client_id=app['client_id'], access_token=access, refresh_token=refresh, expires_at=int(now) + lasts, redirect_uri=app.get('redirect_uri'),
                viewer=app.get('viewer'))         # a refresh keeps the user; a sign-in does not know them yet


def opened(raw):
    """The sealed bytes as a bundle. Raises ValueError."""
    value = json.loads(raw.decode('utf-8'))
    if isinstance(value, dict) and value.get('v') == 1 and 'viewer' not in value:
        value.update(v=2, viewer=None)
    if not (isinstance(value, dict) and set(value) == KEYS and value['v'] == 2 and (value['viewer'] is None or isinstance(value['viewer'], str)
            and VIEWER.fullmatch(value['viewer'])) and type(value['expires_at']) is int
            and isinstance(value['client_id'], str) and CLIENT.fullmatch(value['client_id'])
            and all(isinstance(value[k], str) and TOKEN.fullmatch(value[k]) for k in ('access_token', 'refresh_token'))
            and (value['redirect_uri'] is None or isinstance(value['redirect_uri'], str) and REDIRECT.fullmatch(value['redirect_uri']))):
        raise ValueError('not this chip\'s bundle')
    return value


def browser(url):
    import webbrowser
    webbrowser.open(url)


class _Attempt(object):
    def __init__(self):
        self.ended, self.state, self.code = threading.Event(), 'verifying', None      # ended: cancelled, or this chip stopped
        self.user_code = self.url = self.until = None


class Connection(object):
    def __init__(self, ctx, transport_, clock=time.time, monotonic=time.monotonic, app=registered, browse=None):
        self.ctx, self.net, self.clock, self.monotonic, self.app = ctx, transport_, clock, monotonic, app
        self.browse = browse or browser
        self.lock, self.refreshing = threading.Lock(), threading.Lock()
        self.bundle, self.problem, self.loaded, self.unsaved, self.version = None, None, False, False, 0
        self.verified = 'unknown'            # unknown after a start until Trakt answered once
        self.attempt, self.checks, self.cooldown, self.stopped = None, 0, 0.0, False
        self.key, self.writing, self.wrote, self.denied = None, threading.Lock(), None, None      # denied: the version Trakt refused a write of

    # ---- the sealed bundle ------------------------------------------------------------------------------------------
    def _load(self):
        """Holds self.lock."""
        if self.loaded:
            return
        try:
            raw = self.ctx.secrets.get(SECRET_NAME)
            self.bundle, self.problem = opened(raw) if raw is not None else None, None
        except ValueError:
            self.bundle, self.problem = None, 'needs_attention'
        except Exception as exc:
            self.bundle, self.problem = None, 'needs_attention' if getattr(exc, 'code', None) in ('corrupt', 'undecryptable') else 'unknown'
            if self.problem == 'unknown':
                return                       # the store did not answer: nothing claimed, asked again next time
        self.loaded = True

    def _seal(self, bundle):
        """Holds self.lock."""
        self.ctx.secrets.set(SECRET_NAME, json.dumps(bundle, separators=(',', ':'), sort_keys=True).encode('utf-8'))

    def state(self):
        with self.lock:
            self._load()
            return self.problem or ('not_connected' if self.bundle is None else self.verified)

    def _record(self, version, connection):
        with self.lock:
            if self.version == version and not self.stopped:
                self.verified = connection

    # ---- reads --------------------------------------------------------------------------------------------------------
    def admit(self, cancelled):
        """The bundle and its version for a request about to be sent. Raises Refused."""
        with self.lock:
            if self.stopped:
                raise Refused('stopped')
            if cancelled is not None and cancelled.is_set():
                raise Refused('cancelled')
            self._load()
            if self.problem:
                raise Refused('needs_attention' if self.problem == 'needs_attention' else 'service_error')
            if self.bundle is None:
                raise Refused('not_connected')
            if self.verified == 'needs_attention':
                raise Refused('needs_attention')
            if self.monotonic() < self.cooldown:
                raise Refused('rate_limited')            # nothing is sent while Trakt asked to wait
            if self.unsaved:
                self._resave()
            return self.bundle, self.version

    def _resave(self):
        """Holds self.lock: seal a refreshed pair whose sealing failed before."""
        try:
            self._seal(self.bundle)
            self.unsaved = False
        except Exception:
            pass                                         # still usable in memory; tried again at the next use

    def _limited(self, retry):
        with self.lock:
            self.cooldown = max(self.cooldown, self.monotonic() + min(retry if retry is not None else COOLDOWN, MAX_COOLDOWN))

    def _refresh(self, used, cancelled):
        """Replace the pair of `used` (a bundle). Returns the (bundle, version) to use now. Raises Refused."""
        with self.refreshing:
            bundle, version = self.admit(cancelled)
            if bundle['access_token'] != used['access_token']:
                return bundle, version                   # another read refreshed it meanwhile
            body = dict(client_id=bundle['client_id'], refresh_token=bundle['refresh_token'], grant_type='refresh_token')
            if bundle['redirect_uri']:
                body['redirect_uri'] = bundle['redirect_uri']
            try:
                status, value, more = self.net.sign_in('oauth/token', body)
            except transport.TransportError as exc:
                raise Refused(exc.code if exc.code in ('network', 'redirect', 'bad_response', 'too_large') else 'service_error')
            if status == 429:
                self._limited(more['retry'])
                raise Refused('rate_limited')
            if status in (400, 401):
                # Only invalid_grant says the sign-in itself is over; another 400 is about how it was asked.
                if status == 401 or (isinstance(value, dict) and value.get('error') == 'invalid_grant'):
                    self._record(version, 'needs_attention')
                    raise Refused('needs_attention')
                raise Refused('service_error')
            fresh = granted(value, bundle, self.clock()) if status == 200 else None
            if fresh is None:
                raise Refused('bad_response' if status == 200 else 'service_error')
            with self.lock:
                if self.version != version:
                    raise Refused('changed')             # disconnected or replaced meanwhile: never sealed over that
                self.bundle, self.unsaved = fresh, True
                self._resave()
                return fresh, version

    def read(self, path, params=(), cancelled=None):
        """(JSON value, page count or None) of one read with the stored connection. Raises Refused."""
        bundle, version = self.admit(cancelled)
        if bundle['expires_at'] - self.clock() < EARLY:
            bundle, version = self._refresh(bundle, cancelled)
        for again in (False, True):
            self.admit(cancelled)
            try:
                status, value, more = self.net.read(path, bundle['client_id'], bundle['access_token'], params)
            except transport.TransportError as exc:
                raise Refused(exc.code if exc.code != 'bad_request' else 'service_error')
            if status != 401 or again:
                break
            bundle, version = self._refresh(bundle, cancelled)       # once: the token may have been ended early
        with self.lock:
            if self.stopped or self.version != version:
                raise Refused('stopped' if self.stopped else 'changed')
        if cancelled is not None and cancelled.is_set():
            raise Refused('cancelled')
        if status == 200:
            self._record(version, 'connected')
            return value, more['pages']
        if status == 429:
            self._limited(more['retry'])
            raise Refused('rate_limited')
        if status == 401:
            self._record(version, 'needs_attention')
            raise Refused('needs_attention')
        raise Refused('permission_denied' if status in (403, 423) else 'service_error')      # 423: the account is locked

    def binding(self, cancelled=None):
        """The opaque account binding of the signed-in user: "a-" and a keyed hash. Trakt is asked who that is once per
        sign-in. Raises Refused: without a sure answer there is no binding."""
        bundle, version = self.admit(cancelled)
        viewer = bundle['viewer']
        if viewer is None:
            value, _ = self.read('users/settings', cancelled=cancelled)
            user = value.get('user') if isinstance(value, dict) else None
            ids = user.get('ids') if isinstance(user, dict) else None
            viewer = ids.get('uuid') if isinstance(ids, dict) else None
            if not isinstance(viewer, str) or not VIEWER.fullmatch(viewer):
                raise Refused('bad_response')
            with self.lock:
                if self.version != version or self.bundle is None:
                    raise Refused('changed')
                self.bundle, self.unsaved = dict(self.bundle, viewer=viewer), True
                self._resave()
        if self.key is None:
            try:
                key = self.ctx.secrets.get(BINDING_NAME)
                if key is None:
                    self.ctx.secrets.set(BINDING_NAME, os.urandom(32))
                    key = self.ctx.secrets.get(BINDING_NAME)
            except Exception:
                key = None
            if not isinstance(key, bytes) or len(key) != 32:
                raise Refused('needs_attention')         # nothing is written for an account not recognisable again
            self.key = key
        return 'a-' + hmac.new(self.key, ('trakt:' + viewer).encode('ascii'), hashlib.sha256).hexdigest()[:32]

    def may_write(self):
        """False once Trakt refused this sign-in a write (an app or account allowed to read only), until signed in again."""
        with self.lock:
            return self.denied is None or self.denied != self.version

    def add_play(self, account, kind, ident, watched_at, cancelled=None):
        """Add one play for `account`. Trakt's answer (a dict). Raises Refused; "write_unconfirmed" whenever the request went out
        and no plain answer came back: it is never sent a second time here."""
        with self.writing:
            if self.wrote is not None:
                left = APART - (self.monotonic() - self.wrote)
                if left > 0 and cancelled is not None and cancelled.wait(left):
                    raise Refused('cancelled')
            if self.binding(cancelled) != account:
                raise Refused('account_changed')
            bundle, version = self.admit(cancelled)
            if bundle['expires_at'] - self.clock() < EARLY:
                bundle, version = self._refresh(bundle, cancelled)
            for again in (False, True):
                now, at = self.admit(cancelled)
                if at != version or now['viewer'] != bundle['viewer']:
                    raise Refused('changed')
                self.wrote = self.monotonic()
                try:
                    status, value, more = self.net.add_play(bundle['client_id'], bundle['access_token'], kind, ident, watched_at)
                except transport.TransportError as exc:
                    raise Refused('rejected' if exc.code == 'bad_request' else 'write_unconfirmed')
                if status != 401 or again:
                    break
                bundle, version = self._refresh(bundle, cancelled)      # 401: Trakt took nothing; once more with a new token
        if status in (200, 201) and isinstance(value, dict):
            self._record(version, 'connected')
            return value
        if status == 429:
            self._limited(more['retry'])
            raise Refused('rate_limited')
        if status == 401:
            self._record(version, 'needs_attention')
            raise Refused('needs_attention')
        if status in (403, 423):
            with self.lock:
                self.denied = version
            raise Refused('permission_denied')
        if status == 404:
            raise Refused('not_found')
        raise Refused('rejected' if status in (400, 409, 412, 420, 422, 426) else 'write_unconfirmed')

    def check(self, cancelled=None):
        """connected | not_connected | needs_attention | unknown, asked of Trakt now (its activity times; nothing is kept).
        Raises Refused for a request already cancelled or a stopped chip."""
        try:
            self.read('sync/last_activities', cancelled=cancelled)
        except Refused as exc:
            if exc.code in ('cancelled', 'stopped'):
                raise
            return exc.code if exc.code in ('not_connected', 'needs_attention') else 'unknown'
        return 'connected'

    def begin_check(self):
        with self.lock:
            self._load()
            if self.stopped or self.checks or (self.bundle is None and not self.problem):
                return 'stopped' if self.stopped else 'already_checking' if self.checks else 'not_connected'
            self.checks += 1

        def run():
            try:
                self.check()
            except Refused:
                pass
            finally:
                with self.lock:
                    self.checks -= 1
        try:
            self.ctx.spawn(run)
        except Exception:
            with self.lock:
                self.checks -= 1
            return 'stopped'
        return 'started'

    # ---- sign-in (Settings; an explicit action) ------------------------------------------------------------------------
    def begin(self, client_id=None):
        """Start a device sign-in with the viewer's own client id, or Cinema's (None)."""
        if client_id is None:
            app = self.app()
            if app is None:
                return 'not_registered'
        elif not isinstance(client_id, str) or not CLIENT.fullmatch(client_id):
            return 'invalid_key'
        else:
            app = dict(client_id=client_id, redirect_uri=None)
        with self.lock:
            if self.stopped:
                return 'stopped'
            if self.attempt is not None and self.attempt.state in PENDING:
                return 'already_pending'
            attempt = self.attempt = _Attempt()
        try:
            self.ctx.spawn(self._sign_in, attempt, app)
        except Exception:
            self._end(attempt, 'failed', 'stopped')
            return 'stopped'
        return 'started'

    def _end(self, attempt, state, code=None):
        with self.lock:
            if attempt.state in PENDING:
                attempt.state, attempt.code = state, code
            attempt.user_code = attempt.url = None

    def _sign_in(self, attempt, app):
        try:
            state, code = self._device(attempt, app)
        except transport.TransportError as exc:
            state, code = 'failed', exc.code if exc.code in ('network', 'bad_response') else 'service_error'
        except Exception:
            state, code = 'failed', 'internal'
        if attempt.ended.is_set() and state != 'connected':
            state, code = 'cancelled', None
        self._end(attempt, state, code)

    def _device(self, attempt, app):
        """(the attempt's end state, its code)."""
        status, value, _ = self.net.sign_in('oauth/device/code', dict(client_id=app['client_id']))
        if status != 200:
            return ('failed', 'rate_limited') if status == 429 else ('rejected', 'authentication_failed') if status in (400, 401, 403) else ('failed', 'service_error')
        value = value if isinstance(value, dict) else {}
        device, user, url, lasts, pause = (value.get(k) for k in ('device_code', 'user_code', 'verification_url', 'expires_in', 'interval'))
        if not (isinstance(device, str) and TOKEN.fullmatch(device) and isinstance(user, str) and USER_CODE.fullmatch(user) and isinstance(url, str)
                and VERIFY.fullmatch(url) and type(lasts) is int and lasts > 0 and type(pause) is int and 0 < pause <= 60):
            return 'failed', 'bad_response'              # a code to be typed anywhere but at trakt.tv is never shown
        with self.lock:
            attempt.user_code, attempt.url, attempt.until = user, url, self.monotonic() + min(lasts, MAX_WAIT)
            attempt.state = 'awaiting_token'
        try:
            self.browse(url)                             # Trakt's own page; the code and the address are also shown in Settings
        except Exception:
            pass
        while not attempt.ended.wait(pause):
            if self.monotonic() >= attempt.until:
                return 'cancelled', 'timed_out'
            try:
                status, value, more = self.net.sign_in('oauth/device/token', dict(code=device, client_id=app['client_id']))
            except transport.TransportError as exc:
                if exc.code == 'network':
                    continue                             # one missed question: asked again until the code ends
                raise
            if status == 200:
                return self._commit(attempt, granted(value, app, self.clock()))
            if status == 429:
                pause = min(pause + (more['retry'] or 5), 60)
            elif status == 418:
                return 'rejected', 'permission_denied'   # the viewer said no at Trakt
            elif status == 410:
                return 'cancelled', 'timed_out'
            elif status != 400 and status < 500:         # 400: not approved yet
                return 'failed', 'service_error'
        return 'cancelled', None

    def _commit(self, attempt, bundle):
        if bundle is None:
            return 'failed', 'bad_response'
        with self.lock:
            if attempt.ended.is_set() or self.stopped or attempt is not self.attempt:
                return 'cancelled', None
            attempt.state = 'saving'
            self.version += 1
            try:
                self._seal(bundle)
            except Exception:
                self.loaded, self.verified = False, 'unknown'      # the store is asked what it holds at the next use
                return 'failed', 'save_failed'
            self.bundle, self.problem, self.loaded, self.unsaved = bundle, None, True, False
            self.verified, self.cooldown = 'connected', 0.0
        return 'connected', None

    def waiting(self):
        """What the viewer needs to approve Cinema: {state, user_code, verification_url, expires_in_s}."""
        with self.lock:
            a = self.attempt
            if a is None or a.state != 'awaiting_token' or not a.user_code:
                return dict(state='none', user_code=None, verification_url=None, expires_in_s=None)
            return dict(state='waiting', user_code=a.user_code, verification_url=a.url, expires_in_s=max(0, int(a.until - self.monotonic())))

    def progress(self):
        with self.lock:
            a = self.attempt
            return dict(state=a.state, code=a.code) if a is not None else dict(state='idle', code=None)

    def cancel(self):
        with self.lock:
            if self.attempt is None or self.attempt.state not in PENDING:
                return 'nothing_pending'
            self.attempt.ended.set()
        return 'cancelled'

    def disconnect(self):
        """Remove Cinema's copy, then ask Trakt to end the token (not waited for: the local removal is what counts)."""
        with self.lock:
            if self.stopped:
                return 'stopped'
            if self.attempt is not None:
                self.attempt.ended.set()
            self._load()
            gone = self.bundle
            self.version += 1
            try:
                removed = self.ctx.secrets.delete(SECRET_NAME)
            except Exception:
                self.loaded, self.verified = False, 'unknown'
                return 'failed'
            self.bundle, self.problem, self.loaded, self.unsaved, self.verified = None, None, True, False, 'unknown'
        if gone is not None:
            def revoke():
                try:
                    self.net.sign_in('oauth/revoke', dict(token=gone['access_token'], client_id=gone['client_id']))
                except Exception:
                    pass                                 # it ends by itself within 7 days
            try:
                self.ctx.spawn(revoke)
            except Exception:
                pass
        return 'disconnected' if removed else 'not_connected'

    def stop(self):
        with self.lock:
            self.stopped = True
            if self.attempt is not None:
                self.attempt.ended.set()
