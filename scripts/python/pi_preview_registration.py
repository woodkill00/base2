"""Offline registration interfaces. No credentials, service, file opener or default adapters."""
from contextlib import closing
from copy import deepcopy
import hashlib
import json
from typing import Protocol

from .pi_preview_release import hex_value
from .pi_preview_status import canonical


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


class Rejected(ValueError):
    """Sanitized refusal suitable for the synthetic decision ledger."""


class Trust(Protocol):
    def authorize(self, peer, identity): ...
    def verify(self, reference, purpose, expected): ...
    # Both operations MUST raise on failure and return None only on success.
    # Verify must resolve an authenticated receipt using trusted policy, check
    # signature, exact binding, issuer, validity period and current revocation.


class Anchor(Protocol):
    def head(self): ...
    def compare_and_swap(self, old, new): ...
    # Durable, scope-specific, linearizable high water independent of the archive.
    # CAS raises on mismatch. Neither operation may initialize missing state.


def checked(result):
    if result is not None:
        raise Rejected('VERIFICATION_FAILED')


class Registration:
    """Exercise against an injected SQLite connection; caller supplies trusted bootstrap."""
    def __init__(self, db, policy, genesis, anchor: Anchor, trust: Trust, review_plan, role_inputs):
        self.db = db
        self.policy = deepcopy(policy)
        self.genesis = deepcopy(genesis)
        self.anchor = anchor
        self.trust = trust
        self.review = review_plan
        if set(role_inputs) != {'frontend','api'}:
            raise Rejected('BUILD_POLICY_INVALID')
        for value in role_inputs.values():
            if (set(value) != {'platform','inputs_digest'} or not hex_value(value['inputs_digest'],64)
                    or not isinstance(value['platform'],str) or not value['platform']):
                raise Rejected('BUILD_POLICY_INVALID')
        self.inputs = deepcopy(role_inputs)

    @staticmethod
    def initialize_fixture(db):
        # Explicit synthetic setup only. Opening a reader must never create tables.
        with db:
            db.execute('CREATE TABLE records (id TEXT PRIMARY KEY, body BLOB NOT NULL)')
            db.execute('CREATE TABLE failures (reason TEXT NOT NULL)')

    def _chain(self, head):
        states = []
        seen = set()
        while head != digest(self.genesis):
            if head in seen:
                raise Rejected('ARCHIVE_INVALID')
            seen.add(head)
            with closing(self.db.execute('SELECT body FROM records WHERE id=?', (head,))) as cursor:
                row = cursor.fetchone()
            if row is None:
                raise Rejected('ANCHOR_RECORD_UNAVAILABLE')
            record = json.loads(row[0])
            state, plan = record['state'], record['plan']
            if digest(state) != head or state['record_digest'] != digest(plan):
                raise Rejected('ARCHIVE_INVALID')
            states.append(record)
            head = plan['base_state_digest']
        return states

    def _verify(self, plan, recovery=False):
        # The approval signs the intent without its own receipt reference.
        intent = {k:v for k,v in plan.items() if k != 'owner_approval_digest'}
        checked(self.trust.verify(plan['owner_approval_digest'], 'owner', {'intent_digest':digest(intent)}))
        if plan['action'] == 'revoke':
            return
        common = {k:plan[k] for k in ('scope_digest','policy_digest','epoch')}
        common['release_digest'] = digest(plan['manifest'])
        for role in ('frontend','api'):
            claim = dict(plan['builds'][role])
            ref = claim.pop('verification_receipt_digest')
            checked(self.trust.verify(ref, 'build', common | claim | self.inputs[role]))
        env = dict(plan['environment'])
        ref = env.pop('verification_receipt_digest')
        checked(self.trust.verify(ref, 'environment', common | env))
        if recovery:
            checked(self.trust.verify(plan['owner_approval_digest'], 'reconciled', common |
                                      {'base_state_digest':plan['base_state_digest']}))

    @staticmethod
    def _refs(plan):
        refs = [plan['owner_approval_digest']]
        if plan['action'] != 'revoke':
            refs += [r['verification_receipt_digest'] for r in plan['builds'].values()]
            refs.append(plan['environment']['verification_receipt_digest'])
        return refs

    def write(self, peer, proposal):
        plan = deepcopy(proposal)
        action = plan.get('action')
        identity = self.policy['recovery_authority' if action == 'recover' else 'registration_writer']
        checked(self.trust.authorize(peer, identity))
        try:
            head = self.anchor.head()
            history = self._chain(head)
            state = history[0]['state'] if history else self.genesis
            self.review(self.policy, state, plan)  # Pure conformance only; rejects by raising.
            refs = self._refs(plan)
            used = {ref for record in history for ref in self._refs(record['plan'])}
            if len(set(refs)) != len(refs) or used.intersection(refs):
                raise Rejected('RECEIPT_REUSED')
            if action == 'recover' and plan['epoch'] in {self.genesis['epoch'], *(r['state']['epoch'] for r in history)}:
                raise Rejected('EPOCH_REUSED')
            self._verify(plan, recovery=action == 'recover')
            new = {k:plan[k] for k in ('scope_digest','policy_digest','epoch','sequence')}
            new.update(record_digest=digest(plan), revoked=action == 'revoke')
            key = digest(new)
            blob = canonical({'state':new,'plan':plan})
            # Commit complete immutable bytes BEFORE publishing; orphaned proposals
            # are never readable through the head and consume no approvals.
            with self.db:
                self.db.execute('INSERT INTO records VALUES (?,?) ON CONFLICT(id) DO NOTHING',(key,blob))
                if self.db.execute('SELECT body FROM records WHERE id=?',(key,)).fetchone() != (blob,):
                    raise Rejected('ARCHIVE_INVALID')
            checked(self.anchor.compare_and_swap(head,key))
            return new
        except Exception:
            with self.db:
                self.db.execute("INSERT INTO failures VALUES ('WRITE_REFUSED')")
            raise

    def load(self, peer):
        checked(self.trust.authorize(peer, self.policy['collector']))
        head = self.anchor.head()
        history = self._chain(head)
        if not history or history[0]['state']['revoked']:
            raise Rejected('NO_CURRENT_REGISTRATION')
        plan = history[0]['plan']
        parent = history[1]['state'] if len(history)>1 else self.genesis
        self.review(self.policy,parent,plan)
        self._verify(plan)
        if self.anchor.head() != head:
            raise Rejected('HEAD_CHANGED')
        return deepcopy(plan)  # registration only; never a healthy verdict
