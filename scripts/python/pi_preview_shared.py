"""Inactive owner-side SQLite registration and SharedEvidence callbacks."""
from contextlib import contextmanager
from copy import copy, deepcopy
import sqlite3

from .pi_preview_inspection import validate_registration
from .pi_preview_registration import Registration, Rejected, checked, digest
from .pi_preview_release import hex_value


def connect_existing(path):
    """Only the owning service supplies the fixed, protected database path."""
    db = sqlite3.connect(path.as_uri() + '?mode=rw', uri=True, timeout=2, isolation_level=None)
    try:
        db.execute('PRAGMA synchronous=FULL')
        return db
    except Exception:
        db.close()
        raise


def install_scope(db, genesis, install_evidence, install_inventory):
    """Explicit new-scope migration. Never called during open or recovery."""
    if db.in_transaction:
        raise Rejected('TRANSACTION_ACTIVE')
    with db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('CREATE TABLE records (id TEXT PRIMARY KEY, body BLOB NOT NULL)')
        db.execute('CREATE TABLE registration (singleton INTEGER PRIMARY KEY CHECK(singleton=1), '
                   'scope TEXT NOT NULL, policy TEXT NOT NULL, head TEXT NOT NULL)')
        db.execute('INSERT INTO registration VALUES(1,?,?,?)',
                   (genesis['scope_digest'], genesis['policy_digest'], digest(genesis)))
        install_evidence(db)
        install_inventory(db)


class ScopeHead:
    def __init__(self, db, policy, witness):
        self.db = db
        self.scope = policy['scope_digest']
        self.policy = policy['policy_digest']
        self.witness = witness

    def head(self):
        row = self.db.execute('SELECT head FROM registration WHERE singleton=1 AND scope=? AND policy=?',
                              (self.scope, self.policy)).fetchone()
        # The independent witness is a veto only. Never restore a head from it.
        if not row or row[0] != self.witness.head():
            raise Rejected('HEAD_RECONCILIATION_REQUIRED')
        return row[0]


class SharedRegistration(Registration):
    """Dedicated writer connection. Witness reads and verifiers must be local and nonblocking."""
    def with_connection(self, db):
        view = copy(self)
        view.db = db
        view.anchor = ScopeHead(db, self.policy, self.anchor.witness)
        return view

    @contextmanager
    def _write_transaction(self):
        if self.db.in_transaction:
            raise Rejected('TRANSACTION_ACTIVE')
        with self.db:
            self.db.execute('BEGIN IMMEDIATE')
            head = self.anchor.head()
            yield
            key = self.db.execute('SELECT head FROM registration WHERE singleton=1').fetchone()[0]
        # A lost acknowledgment leaves a mismatch until independent reconciliation.
        checked(self.anchor.witness.compare_and_swap(head, key))

    def _persist(self, head, key, blob):
        self._insert(key, blob)
        changed = self.db.execute('UPDATE registration SET head=? WHERE singleton=1 AND head=?',
                                  (key, head))
        if changed.rowcount != 1:
            raise Rejected('CAS_CONFLICT')


class DeploymentProjection:
    """Resolve approved and independently observed deployment records in the owner transaction."""
    def __init__(self, approved, observed):
        self.approved = approved
        self.observed = observed

    def __call__(self, db, plan):
        if not db.in_transaction:
            raise Rejected('TRANSACTION_REQUIRED')
        environment = plan['environment']
        ref = environment['verification_receipt_digest']
        expected = self.approved(db, ref)
        actual = self.observed(db, plan['scope_digest'])
        binding = {key:environment[key] for key in (
            'scope_digest', 'release_digest', 'schema_digest', 'configuration_digest', 'authority_identity')}
        binding.update(epoch=plan['epoch'], policy_digest=plan['policy_digest'])
        if (not isinstance(expected, dict) or expected.keys() != {'binding','generation','roles'}
                or expected['binding'] != binding or digest(expected) != digest(actual)):
            raise Rejected('DEPLOYMENT_DRIFT')
        validate_registration(expected['roles'])
        return deepcopy(expected['roles']), expected['generation']


class OwnerCallbacks:
    """Injected protected resolvers operate exclusively within the supplied transaction.

    project authenticates the deployment policy, environment and role mapping.
    grants resolves independently authenticated current capture, measurement and
    continuity claims. Neither adapter may trust requester-supplied claims.
    """
    def __init__(self, registration, collector, scope, producer, project, grants):
        self.registration = registration
        self.collector = collector
        self.scope = deepcopy(scope)
        self.producer = producer
        self.project = project
        self.grants = grants

    def _view(self, db):
        if not db.in_transaction:
            raise Rejected('TRANSACTION_REQUIRED')
        view = self.registration.with_connection(db)
        checked(view.trust.authorize(self.collector, view.policy['collector']))
        head, plan = view._load_current()
        roles, generation = self.project(db, deepcopy(plan))
        validate_registration(roles)
        manifest = plan['manifest']
        if (not hex_value(generation, 64)
                or {k:v['artifact_digest'] for k,v in roles.items()} != manifest['components']
                or plan['environment']['release_digest'] != digest(manifest)):
            raise Rejected('PROJECTION_INVALID')
        binding = dict(self.scope, revision=manifest['revision'], artifact_digest=digest(manifest),
                       policy_revision=plan['policy_digest'])
        return head, digest(roles), binding, generation, plan['scope_digest']

    def current(self, db):
        try:
            return self._view(db)[:3]
        except Rejected as error:
            if error.args == ('NO_CURRENT_REGISTRATION',):
                return None
            raise

    def verify_pair(self, db, admission, observation):
        head, roles, binding, generation, scope = self._view(db)
        if (admission['registration_head'] != head or admission['registration_digest'] != roles
                or observation['producer'] != self.producer
                or any(observation[k] != v for k,v in binding.items())):
            raise Rejected('PAIR_BINDING_INVALID')
        capture, measured, guard = self.grants(db, admission['state_digest'], observation['evidence_digest'])
        common = dict(head=head, roles=roles, generation=generation, scope=scope,
                      policy=binding['policy_revision'], actor=self.producer)
        deadlines = [observation['expires_at']]
        for grant, expected in ((capture, digest(admission)), (measured, digest(observation)),
                                (guard, digest([admission, observation]))):
            if (grant['binding'] != common or grant['subject'] != expected
                    or type(grant['issued_at']) is not int
                    or not 0 <= grant['issued_at'] <= observation['observed_at']
                    or type(grant['expires_at']) is not int):
                raise Rejected('GRANT_INVALID')
            deadlines.append(grant['expires_at'])
        return min(deadlines)


def check_owner_startup(db, registration, verify_startup, *, recovery_sid=None):
    """Read-only supervisor gate inside an exclusive owner startup transaction.

    The injected verifier must check the independent event/registration witnesses,
    package and policy pins, clock, disk, identity and sole-writer controls.
    """
    if not db.in_transaction:
        raise Rejected('TRANSACTION_REQUIRED')
    pending = db.execute("SELECT sid,state FROM collector_flow WHERE state IS NULL OR "
                         "state NOT IN ('done','invalidated') LIMIT 2").fetchall()
    if pending and (len(pending) != 1 or recovery_sid is None or pending[0][0] != recovery_sid
                    or pending[0][1] not in ('capture','captured','PUBLISH-intent','PUBLISH-committed',
                                             'published','CONSUME-intent','CONSUME-committed')):
        raise Rejected('FLOW_RECOVERY_REQUIRED')
    if db.execute("SELECT 1 FROM collector_flow AS f LEFT JOIN preview_events AS e "
                  "ON f.owner_seq=e.seq WHERE f.state='done' AND "
                  "(e.code IS NULL OR e.code!='CONSUME') LIMIT 1").fetchone():
        raise Rejected('OWNER_HISTORY_INVALID')
    view = registration.with_connection(db)
    head = view.anchor.head()
    view._chain(head)
    gate = db.execute('SELECT serial FROM capture_gate WHERE id=1').fetchone()
    event = db.execute('SELECT seq,at FROM preview_events ORDER BY seq DESC LIMIT 1').fetchone()
    if not gate or not event:
        raise Rejected('OWNER_HISTORY_INVALID')
    checked(verify_startup(head, gate[0], event))


def supervised_evidence(supervisor, callbacks, evidence_type, clock, audit):
    """Bind one owner service to the admitted collector for this supervisor lifetime."""
    def bind(collector):
        if supervisor.role != 'collector' or collector.connect is not supervisor.connect:
            raise Rejected('COLLECTOR_REQUIRED')
        return collector_evidence(collector, callbacks, evidence_type, clock, audit)
    return supervisor.run(bind)


def collector_evidence(collector, callbacks, evidence_type, clock, audit):
    """Bind to the verified collector provided by the managed session."""
    view = copy(callbacks)
    view.grants = collector.grants
    return evidence_type(connect=collector.connect, current=view.current,
                         verify_pair=view.verify_pair, clock=clock, audit=audit,
                         inventory_check=collector.inventory_check, commit_fence=collector)
