"""One operator-owned acceptance check. No listener, deployment or transport selection."""
from contextlib import closing
from copy import deepcopy
from threading import Lock
from time import monotonic

from .pi_preview_registration import Rejected


class Trial:
    """The host supplies a fixed session and enforces its absolute cancellation deadline."""

    def __init__(self, connect, callbacks, expected_head, expected_binding, clock, *, timer=monotonic):
        self.connect = connect
        self.callbacks = callbacks
        self.head = expected_head
        self.binding = deepcopy(expected_binding)
        self.clock = clock
        self.timer = timer
        self.claim = Lock()

    def run(self, session, *, seconds=900):
        if type(seconds) is not int or not 1 <= seconds <= 900 or not self.claim.acquire(False):
            raise Rejected('TRIAL_LIMIT')
        from preview_health import observation
        end = self.timer() + seconds
        start = self.clock()
        with closing(self.connect()) as db:
            db.execute('PRAGMA query_only=ON')
            db.execute('BEGIN')
            before = self.callbacks._view(db)
            if before[0] != self.head or before[2] != self.binding:
                raise Rejected('TRIAL_SCOPE')
            base = db.execute('SELECT coalesce(max(seq),0) FROM preview_events').fetchone()[0]

        samples = []

        def capture(sample):
            if samples or self.timer() >= end:
                raise Rejected('TRIAL_LIMIT')
            samples.append(observation(sample))

        if self.timer() >= end:
            raise Rejected('TRIAL_LIMIT')
        result, sid = session(end, capture)
        if self.timer() >= end or len(samples) != 1:
            raise Rejected('TRIAL_LIMIT')
        sample = samples[0]
        if (sample['outcome'] != 'healthy' or sample['observed_at'] < start
                or any(sample[k] != v for k,v in self.binding.items())):
            raise Rejected('TRIAL_OBSERVATION')
        with closing(self.connect()) as db:
            db.execute('PRAGMA query_only=ON')
            db.execute('BEGIN')
            if self.callbacks._view(db) != before:
                raise Rejected('TRIAL_CHANGED')
            rows = db.execute('SELECT seq,code,head,evidence,deadline FROM preview_events '
                              'WHERE seq>? ORDER BY seq LIMIT 4',(base,)).fetchall()
            if [r[1] for r in rows] != ['RECOVER','PUBLISH','CONSUME']:
                raise Rejected('TRIAL_SEQUENCE')
            _, publication, consumption = rows
            sequence = consumption[0]
            flow = db.execute('SELECT state,owner_seq FROM collector_flow WHERE sid=?',(sid,)).fetchone()
            if (flow != ('done',sequence) or publication[2:4] != (self.head,sample['evidence_digest'])
                    or consumption[2] != self.head or type(result) is not dict
                    or type(result.get('sequence')) is not int or result['sequence'] != sequence
                    or result.get('execution_authorized') is not False
                    or result.get('fresh_observation_required') is not True):
                raise Rejected('TRIAL_RECEIPT')
            if not sample['observed_at'] <= self.clock() < publication[4] or self.timer() >= end:
                raise Rejected('TRIAL_EXPIRED')
        return dict(accepted=True, execution_authorized=False, fresh_observation_required=True)
