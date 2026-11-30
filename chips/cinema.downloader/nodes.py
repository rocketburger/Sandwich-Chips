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
import threading
import time

NODES = ('cinema.paired-nodes', 1, 'cinema')
NODE_PREFERENCE, NODE_CHOICES, NODE_DEFAULT = 'node_saves', (0, 1), 0
STREAM_PREFERENCE = 'node_streams'          # 0.7.0: streams through a paired node, OFF by default
READ_PIECE = 256 * 1024                      # one node range read (= Cinema's range IO piece and core's node read bound)
# How a node stream ENDED (core's codes): passed on as such, so the session ends with it instead of retrying.
ENDS = ('expired', 'not_paired', 'invalid_stream', 'withdrawn', 'wrong_lease', 'pin_mismatch', 'pin_expired', 'revoke_pending')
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
        self.node_streams = {}          # session -> node (this instance's node-backed stream sessions)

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


    # ---- remote streams (0.7.0, Step 5 batch 4) ---------------------------------------------------------------------------
    def streams_enabled(self):
        return self.x._choice(STREAM_PREFERENCE, NODE_CHOICES, NODE_DEFAULT) == 1

    def stream_ready(self):
        """Whether a node stream could be offered now: node streams on, Cinema's player can own a session, a node is paired."""
        if not self.streams_enabled() or not self.x._capture():
            return False
        service = self._service()
        described = _value(service.describe({})) if service is not None else None
        return bool(described and described.get('streams') and any(n.get('state') == 'paired' for n in described.get('nodes') or []))

    def open_stream(self, request, handler):
        """A stream the user chose to run through a paired node, as ONE of this module's cached sessions (the same
        scheduler, memory budget, cache, disk policy, Cinema's player connector and frame readers), whose range bytes the
        node reads. Refused, never played another way: no fallback to this PC or another source."""
        ok, refused, none, failed, pinned_frames = self.ok, self.refused, self.none, self.failed, self.pinned_frames
        choice = request['core'].get('node') or {}
        if not self.streams_enabled():
            return refused('node_streams_off', 'Node streams are off in the Downloader\'s settings.')
        service = self._service()
        if service is None:
            return none('unsupported', 'paired_nodes')
        if request['stated'].get('headers') or request['stated'].get('secret_refs'):
            return refused('credentials_not_granted', 'A source that needs information sent with its link is never streamed through a node.')
        if not self.x._capture():
            return none('unsupported', 'session_capture')
        facts = _value(handler.probe({'request': request})) or {'outcome': 'network'}
        if facts.get('outcome') != 'ok':
            return failed('link_refused' if facts.get('outcome') == 'link_refused' else 'network')
        size, validator = facts.get('size'), facts.get('validator') or {}
        if not facts.get('range') or type(size) is not int or size < 1 or not pinned_frames(validator):
            return refused('needs_pinned_representation', 'A node streams only a file with ranges, a known size and a strong ETag.')
        if not self.x.sr.same_content(request, size=size):
            return refused('content_changed')
        opened = service.stream_open({'node': choice['node'], 'request': request, 'size': size, 'validators': {'etag': validator['etag']},
                                      'ticket': choice['ticket']})
        value = _value(opened)
        if value is None:
            return opened if isinstance(opened, dict) and opened.get('state') in ('refused', 'failed', 'none') else failed('node_error')
        ranges = NodeRanges(service, value['stream'], size, {'etag': validator['etag']})
        session = 's-' + secrets.token_hex(12)
        answer = self.x._open_cached(session, request, dict(facts, validator={'etag': validator['etag']}), ranges=ranges,
                                     reacquire=lambda current: None)   # the node never refreshes a link
        if answer is None:
            ranges.end()
            return none('unsupported', 'session_capture')
        with self.x.lock:
            self.node_streams[session] = choice['node']
        return answer

    @staticmethod
    def restarted(record):
        """At load: an unfinished node job of an earlier Downloader instance. Cinema owes the node a cancel for it; it is
        shown "cancelling" until the node acknowledges an end or its grant expires (never "cancelled" on its own)."""
        if record.get('where') == 'node' and record.get('state') in LIVE + ('cancelling',):
            record.update(state='cancelling', note='Cinema restarted: stopping this save on the node (pending until the node confirms).')


class NodeRanges(object):
    """A cached session's range source over Cinema's cinema.paired-nodes/1 stream_read: the same three calls as Cinema's
    media range IO (range_open / range_read / range_close), so the session's scheduler, cache and budgets do not change.
    A range "fetch" here is a cursor over [start, end] held in this module; each read asks the node for at most one piece
    at exactly the cursor's offset. The first piece is read at range_open, so the node's outcome (a changed or refused
    representation, a rate limit) is the open's answer, as Cinema's range IO answers it."""
    MAX_OPEN = 8

    def __init__(self, service, stream, size, validators):
        self.service, self.stream, self.size, self.validators = service, stream, size, dict(validators)
        self.lock = threading.Lock()
        self.fetches = {}               # fetch -> {position, end, first}
        self.ended = False

    def _read(self, start, most):
        return self.service.stream_read({'stream': self.stream, 'start': start, 'max': most})

    def range_open(self, args):
        start, end = args['start'], args['end']
        if self.ended:
            return {'state': 'refused', 'code': 'invalid_stream'}
        answer = self._read(start, min(READ_PIECE, end - start + 1))
        value = _value(answer)
        if value is None:
            code = answer.get('code') if isinstance(answer, dict) else None
            if code in ('node_unreachable', 'node_error'):
                return {'state': 'failed'}               # transient: the session retries with its back-off (no fallback)
            return answer if isinstance(answer, dict) else {'state': 'failed'}
        if value.get('outcome') != 'ok':
            out = {'outcome': value['outcome']}
            if value.get('retry_after'):
                out['retry_after'] = value['retry_after']
            return {'state': 'ok', 'value': out}
        fetch = 'n-' + secrets.token_hex(12)
        with self.lock:
            if self.ended:                              # ended while its first piece was read: never kept, never handed out
                return {'state': 'refused', 'code': 'invalid_stream'}
            while len(self.fetches) >= self.MAX_OPEN:
                self.fetches.pop(next(iter(self.fetches)))
            self.fetches[fetch] = dict(position=start, end=end, first=value)
        return {'state': 'ok', 'value': {'outcome': 'ok', 'fetch': fetch, 'validators': dict(self.validators)}}

    def range_read(self, args):
        with self.lock:
            held = self.fetches.get(args.get('fetch'))
            first = held.pop('first', None) if held is not None else None
        if held is None:
            return {'state': 'refused', 'code': 'invalid_stream' if self.ended else 'invalid_fetch'}
        if first is None:
            want = min(args.get('max') or READ_PIECE, READ_PIECE, held['end'] - held['position'] + 1)
            if want <= 0:
                return {'state': 'ok', 'value': {'outcome': 'ok', 'data': b'', 'done': True}}
            answer = self._read(held['position'], want)
            first = _value(answer)
            if first is None:
                code = answer.get('code') if isinstance(answer, dict) else None
                if code in ENDS:
                    return {'state': 'refused', 'code': code}   # how it ended, never disguised as a retryable network fault
                return {'state': 'ok', 'value': {'outcome': 'network', 'data': b'', 'done': False}}
        if first.get('outcome') != 'ok' or not first.get('data'):
            outcome = first.get('outcome') if first.get('outcome') in ('validator_changed', 'size_changed', 'link_refused') else 'network'
            return {'state': 'ok', 'value': {'outcome': outcome, 'data': b'', 'done': False}}
        data = first['data']
        with self.lock:
            if self.ended or self.fetches.get(args.get('fetch')) is not held:
                return {'state': 'refused', 'code': 'invalid_stream' if self.ended else 'invalid_fetch'}   # a late piece: dropped
            held['position'] += len(data)
            done = held['position'] > held['end']
        return {'state': 'ok', 'value': {'outcome': 'ok', 'data': data, 'done': done}}

    def range_close(self, args):
        with self.lock:
            self.fetches.pop(args.get('fetch'), None)
        return {'state': 'ok', 'value': {}}

    def end(self):
        with self.lock:
            if self.ended:
                return
            self.ended = True
            self.fetches.clear()
        try:
            self.service.stream_close({'stream': self.stream})
        except Exception:
            pass
