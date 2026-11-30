"""Downloader 0.7.0 (2026-11-29, Step 5 SOURCE for review): saves on a node the USER paired, through Cinema's
cinema.paired-nodes/1. OFF by default (the preference node_saves); with it off, nothing here contacts anything.

The policy (the Downloader's; core only signs and carries):
- A save goes to a node only when its request names the USER's per-job choice (core.node: the node, one of the node's own
  destinations, and the host's single-use ticket for sending this job's link there) AND node saves are on. Otherwise the
  save is local, exactly as before, and no node is contacted.
- No fallback, either way: a node job that cannot be submitted or reached is refused or shown as unreachable, never
  saved locally instead; a local save is never moved to a node.
- Before submitting, the link is checked ONCE with Cinema's probe (no reacquisition: the user authorized THIS link): it
  must answer with a size and a strong ETag (the node is granted only a pinned representation).
- The job record keeps the same public states and the same operations (status, list, pause, resume, cancel) as a local
  save; its status mirrors the node's. It keeps no address, header value or ticket.
- No retry is automatic: a link that expires on the node fails the job (the node never gets a way to refresh it).
- After Cinema restarts, an unfinished node job is shown cancelled: core tells the node to stop it (its module instance
  ended), and the grant ends by its own expiry anyway.
- Streams from a node are not built: a stream request naming a node is refused unsupported."""
import secrets
import time

NODES = ('cinema.paired-nodes', 1, 'cinema')
NODE_PREFERENCE, NODE_CHOICES, NODE_DEFAULT = 'node_saves', (0, 1), 0
REFRESH_S = 2.0
LIVE = ('submitting', 'queued', 'running', 'paused', 'verifying', 'cancelling')
MESSAGES = {
    'node_unreachable': 'The node cannot be reached now.',
    'not_authorized': 'Sending this link to the node was not confirmed.',
    'pin_mismatch': 'The node presented another certificate: pair it again.',
    'pin_expired': 'The node\'s pairing has expired: pair it again.',
    'revoke_pending': 'This node is being unpaired.',
    'not_paired': 'This node is no longer paired.',
}


def _value(answer):
    return answer.get('value') if isinstance(answer, dict) and answer.get('state') == 'ok' else None


class NodeSaves(object):
    def __init__(self, executor, answers):
        self.x = executor
        for name in ('ok', 'refused', 'none', 'failed', 'pinned_frames'):
            setattr(self, name, answers[name])

    def enabled(self):
        return self.x._choice(NODE_PREFERENCE, NODE_CHOICES, NODE_DEFAULT) == 1

    def _service(self):
        try:
            return self.x.ctx.services.get(*NODES)
        except Exception:
            return None

    def open(self, request, handler):
        """A save the user chose to run on a paired node: submitted now, or refused (never saved locally instead)."""
        ok, refused, none, failed, pinned_frames = self.ok, self.refused, self.none, self.failed, self.pinned_frames
        choice = request['core'].get('node') or {}
        if request['core'].get('intent') != 'save':
            return none('unsupported', 'node_stream')
        if not self.enabled():
            return refused('node_saves_off', 'Node saves are off in the Downloader\'s settings.')
        service = self._service()
        if service is None:
            return none('unsupported', 'paired_nodes')
        facts = _value(handler.probe({'request': request})) or {'outcome': 'network'}
        if facts.get('outcome') != 'ok':
            return failed('link_refused' if facts.get('outcome') == 'link_refused' else 'network')
        size, validator = facts.get('size'), facts.get('validator') or {}
        if type(size) is not int or size < 1 or not pinned_frames(validator):
            return refused('needs_pinned_representation', 'A node saves only a file with a known size and a strong ETag.')
        if not self.x.sr.same_content(request, size=size):
            return refused('content_changed')
        job = 'j-' + secrets.token_hex(12)
        label = self.x._label(request)
        answer = service.submit({'node': choice['node'], 'job': job, 'request': request, 'size': size,
                                 'validators': {'etag': validator['etag']}, 'destination': choice['destination'],
                                 'ticket': choice['ticket'], 'name': label})
        value = _value(answer)
        if value is None:
            return answer if isinstance(answer, dict) and answer.get('state') in ('refused', 'failed', 'none') else failed('node_error')
        first = value.get('state')
        record = dict(job=job, state=first if first in ('paused', 'done', 'failed', 'cancelled') else 'running',
                      label=label, request=self.x.sr.durable(request), where='node', node=choice['node'],
                      destination=choice['destination'], file=None, bytes=0, total=size, failures=0, retry_at=0,
                      note='Saving on the paired node.', created=int(time.time()), checked=time.monotonic())
        with self.x.lock:
            self.x.jobs[job] = record
        self.x._keep()
        return ok({'job': job, 'state': record['state']})

    def refresh_all(self):
        """The runner's idle tick: every unfinished node job is asked about at most every REFRESH_S, so its state is
        known while no page is open (and before an unpairing ends what Cinema can learn)."""
        with self.x.lock:
            live = [r for r in self.x.jobs.values() if r.get('where') == 'node' and r['state'] in LIVE]
        for record in live:
            try:
                self.refresh(record)
            except Exception:
                pass

    def refresh(self, record, force=False):
        if record['state'] not in LIVE or (not force and time.monotonic() - record.get('checked', 0) < REFRESH_S):
            return
        self._command(record, 'status')

    def _command(self, record, cmd):
        """One command through Cinema; the record mirrors only what is ACKNOWLEDGED. A cancel the node has not confirmed
        stays "cancelling" (Cinema keeps it owed and retries) until the node ends the job or its grant expires."""
        service = self._service()
        record['checked'] = time.monotonic()
        answer = service.command({'node': record['node'], 'job': record['job'], 'cmd': cmd}) if service is not None else None
        value = _value(answer)
        if value is None:
            code = answer.get('code') if isinstance(answer, dict) else 'node_unreachable'
            if code == 'invalid_job' and record['state'] == 'cancelling':
                record.update(state='cancelled', note='Stopped on the node.')     # Cinema holds no such job any more
            elif code in ('not_paired', 'invalid_job'):
                # The pairing (or Cinema's record of this job) is gone: how it ended on the node is not known here. Said so;
                # never shown as still running, never as saved.
                record.update(state='failed' if record['state'] != 'cancelling' else 'cancelled',
                              note='This node is no longer paired, so Cinema cannot tell how this save ended. Look in the node\'s folder.')
            else:
                record['note'] = MESSAGES.get(code, 'The node did not answer (%s).' % code)
            self.x._keep()
            return answer
        state = value.get('state')
        if type(value.get('grant_expires')) is int:
            record['grant_expires'] = value['grant_expires']
        if state in ('done', 'failed', 'cancelled', 'expired', 'revoked', 'released'):
            asked = record['state'] == 'cancelling'          # the user's cancel: any end but done is that cancel, done
            record['state'] = 'done' if state == 'done' else 'cancelled' if (asked or state in ('cancelled', 'released', 'revoked')) else 'failed'
            record['note'] = {'done': 'Saved on the paired node.', 'expired': 'Its grant expired on the node.',
                              'cancelled': 'Stopped on the node.'}.get(state, value.get('reason') or '')
        elif value.get('pending'):
            record['state'] = 'cancelling'
            record['note'] = ('Stopping: the node has not confirmed yet%s. Cinema keeps asking; its grant ends by itself at %s (UTC).'
                              % (' (it cannot be reached now)' if value.get('reason') == 'node_unreachable' else '',
                                 time.strftime('%Y-%m-%d %H:%M', time.gmtime(record.get('grant_expires') or 0))))
        elif state in LIVE or state in ('pausing', 'stopping'):
            record['state'] = 'paused' if state == 'paused' else 'running'
            record['note'] = 'Pausing on the paired node.' if state == 'pausing' else 'Saving on the paired node.'
        if type(value.get('bytes')) is int:
            record['bytes'] = value['bytes']
        if isinstance(value.get('label'), str):
            record['label'] = value['label']
        self.x._keep()
        return answer

    def pause(self, record):
        if record['state'] == 'running':
            self._command(record, 'pause')
        return self.ok({'state': record['state']})

    def resume(self, record):
        if record['state'] == 'paused':
            self._command(record, 'resume')
        return self.ok({'state': record['state']})

    def cancel(self, record):
        if record['state'] in ('done', 'cancelled', 'failed'):
            return self.ok({'state': record['state']})
        self._command(record, 'cancel')
        return self.ok({'state': record['state']})

    @staticmethod
    def restarted(record):
        """At load: an unfinished node job of an earlier Downloader instance. Cinema owes the node a cancel for it; it is
        shown "cancelling" until the node acknowledges an end or its grant expires (never "cancelled" on its own)."""
        if record.get('where') == 'node' and record.get('state') in LIVE + ('cancelling',):
            record.update(state='cancelling', note='Cinema restarted: stopping this save on the node (pending until the node confirms).')
