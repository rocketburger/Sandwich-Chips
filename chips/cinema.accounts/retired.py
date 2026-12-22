"""Sign-ins this module kept for a provider that is now a chip of its own (0.17.0, 2026-12-21). retired.json names them.

Secrets belong to the module that sealed them: nothing here hands a token or a key to another chip. The old sign-in stays
sealed where it is, unused, until the user removes it (Settings), and the new chip asks the user to sign in again.

What continues is WHO: cinema.accounts.continuity/1, alias(provider, subject), answers the opaque account binding this module
gave that service user before, so the user's choices and what waits to be sent are recognised as the same account's. Asked
only by the chip that provides that account provider now, which states a user the service itself just named to it.

    {state: found, account, <the settings kept with it>}   the binding this user has had here
    {state: none, <settings>}                               this module never made bindings for that service
Anything unreadable raises: the asker then has no binding, never a new one."""
import hashlib
import hmac
import json
import os
import re

CONTRACT, MAJOR = 'cinema.accounts.continuity', 1
SUBJECT = re.compile(r'[A-Za-z0-9_-]{1,64}')


def table():
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'retired.json'), encoding='utf-8') as handle:
        return json.load(handle)


class Continuity(object):
    CONTRACT_OPERATIONS = ('alias',)

    def __init__(self, ctx, provider_contract, caller):
        self._ctx, self._contract, self._caller, self._table = ctx, provider_contract, caller, table()

    def alias(self, provider, subject):
        kept = self._table.get(provider) if isinstance(provider, str) else None
        if not isinstance(subject, str) or not SUBJECT.fullmatch(subject):
            raise ValueError('invalid_request')
        asking = self._caller()
        if asking is not None and not any(e['name'] == provider and e['owner'] == asking[0] for e in self._ctx.services.list(*self._contract)):
            raise ValueError('not_the_provider')
        if kept is None:
            return dict(state='none')
        stored = self._ctx.storage.get() or {}
        settings = {k: stored[k] for k in kept['settings'] if isinstance(stored.get(k), str)}
        key = self._ctx.secrets.get(kept['key'])                     # raises when it cannot be read
        if key is None:
            return dict(settings, state='none')
        if not isinstance(key, bytes) or len(key) != 32:
            raise ValueError('unreadable')
        digest = hmac.new(key, (kept['subject'] % subject).encode('ascii'), hashlib.sha256).hexdigest()[:32]
        return dict(settings, state='found', account='a-' + digest)


class Earlier(object):
    """One old sign-in in Settings: only there while it is kept, and all it can do is go. Its binding key stays (it is of no
    account, and without it what waits for this user could not be recognised)."""

    def __init__(self, ctx, kept):
        self.ctx, self.secret, self.LABEL = ctx, kept['secret'], '%s (earlier sign-in)' % kept['label']

    def present(self):
        try:
            return self.ctx.secrets.get(self.secret) is not None
        except Exception as exc:
            return getattr(exc, 'code', None) in ('corrupt', 'undecryptable')     # damaged, but there to be removed

    def connection_state(self):
        return dict(connection='needs_attention' if self.present() else 'not_connected', entitlement='unknown')

    def connect_state(self):
        return dict(state='idle')

    def checking(self):
        return False

    def begin_check(self):
        return 'not_connected'

    def begin_connect(self, key):
        raise ValueError('unsupported')

    def cancel_connect(self):
        return False

    def describe(self):
        return dict(operations=[])

    def disconnect(self):
        try:
            return 'disconnected' if self.ctx.secrets.delete(self.secret) else 'not_connected'
        except Exception:
            return 'failed'


def earlier(ctx):
    """{settings name: Earlier} of the old sign-ins still kept."""
    found = {name + '-earlier': Earlier(ctx, kept) for name, kept in table().items()}
    return {name: e for name, e in found.items() if e.present()}
