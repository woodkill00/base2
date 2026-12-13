"""Inactive Base2 deployment integration. Only prebound local capabilities."""
from contextlib import contextmanager
import fcntl
import os
import stat

from .pi_preview_registration import Rejected


@contextmanager
def deployment_lock(lock_path, marker):
    """Use the bootstrap lock as well as the separate source manager lock."""
    fd = os.open(lock_path, os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_mode & 0o022:
            raise Rejected('DEPLOYMENT_LOCK_INVALID')
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        flag = marker.lstat()
        if not stat.S_ISREG(flag.st_mode) or flag.st_nlink != 1 or flag.st_mode & 0o022:
            raise Rejected('MANAGED_MARKER_INVALID')
        yield
    finally:
        os.close(fd)


class ManagedDeployment:
    """Fixed operations only. Only reconciliation confirms completion."""
    def __init__(self, manager_type, connect, scope, authorize, verify, executor,
                 manager_lock, deployment_lock_path, marker):
        self.lock_path = deployment_lock_path
        self.marker = marker
        actions = {name:getattr(executor,name) for name in ('deploy','reload','restart','teardown')}
        self.manager = manager_type(connect, scope, authorize, verify, actions, manager_lock)

    def change(self, action, expected_generation, approval):
        with deployment_lock(self.lock_path, self.marker):
            return self.manager.change(action, expected_generation, approval)

    def reconcile(self, ticket, generation, proof):
        with deployment_lock(self.lock_path, self.marker):
            self.manager.reconcile(ticket, generation, proof)


def fixed_recipes(handlers, pins, release, inspect_package):
    """Bind four reviewed capabilities. Recheck protected package measurements at use."""
    from types import SimpleNamespace
    from .pi_preview_release import hex_value

    if (type(pins) is not dict or set(pins) != {'deploy','reload','restart','teardown'}
            or not all(hex_value(pin,64) for pin in pins.values())
            or len(set(pins.values())) != 4):
        raise Rejected('RECIPE_INVALID')

    def bind(name, handler):
        expected = pins[name]
        if not callable(handler) or not hex_value(expected, 64) or not hex_value(release, 64):
            raise Rejected('RECIPE_INVALID')

        def execute():
            if inspect_package(name) != (release, expected):
                raise Rejected('RECIPE_CHANGED')
            return handler()
        return execute

    return SimpleNamespace(**{name: bind(name, getattr(handlers, name))
                              for name in ('deploy', 'reload', 'restart', 'teardown')})


def bind_dispatch(manager_type, executor_type, actions, completion_check, *, scope, authority,
                  manager_db, dispatch_db, authorize, bootstrap, pending, recipes, pins,
                  manager_uid, executor_uid, channel, confirmed, manager_lock, executor_lock,
                  deployment_lock_path, marker):
    """Compose trusted fixed capabilities. A manager ticket means reservation only."""
    from types import SimpleNamespace
    if authority.scope != scope:
        raise Rejected('SCOPE_INVALID')
    fixed = dict(deploy=recipes.deploy, reload=recipes.reload,
                 restart=recipes.restart, teardown=recipes.teardown)
    worker = executor_type(dispatch_db, manager_uid, authority, pending, fixed, dict(pins), executor_lock)
    dispatch = SimpleNamespace(**actions(channel, executor_uid))
    manager = ManagedDeployment(manager_type, manager_db, scope, authorize,
        completion_check(authority, confirmed, bootstrap), dispatch, manager_lock,
        deployment_lock_path, marker)
    return manager, worker


class CompletionMirror:
    """Owner-local signed receipts. Read only committed, matching dispatch entries."""
    def __init__(self, db):
        self.db = db

    @staticmethod
    def install(db):
        db.execute('CREATE TABLE completion_receipts (ticket TEXT PRIMARY KEY, permit TEXT NOT NULL, '
                   'generation TEXT UNIQUE NOT NULL, receipt TEXT UNIQUE NOT NULL, proof BLOB NOT NULL)')

    def record(self, confirmed, ticket, generation, receipt):
        from .pi_preview_status import canonical
        # Only a locally prepared fetch_mirror callback. No executor SQL or RPC.
        permit, proof = confirmed(ticket, generation, receipt)
        value = (ticket,permit,generation,receipt,canonical(proof))
        with self.db:
            self.db.execute('INSERT INTO completion_receipts VALUES(?,?,?,?,?) ON CONFLICT(ticket) DO NOTHING',value)
            if self.db.execute('SELECT * FROM completion_receipts WHERE ticket=?',(ticket,)).fetchone() != value:
                raise Rejected('COMPLETION_CONFLICT')

    def confirmed(self, ticket, generation, receipt):
        import json
        row = self.db.execute('SELECT permit,proof FROM completion_receipts '
                              'WHERE ticket=? AND generation=? AND receipt=?',
                              (ticket,generation,receipt)).fetchone()
        if not row:
            raise Rejected('COMPLETION_MISSING')
        return row[0], json.loads(row[1])


def pending_reader(connect, scope, release, load_permit):
    """Manager-side projection. Expose only this operation to the executor."""
    from contextlib import closing
    from hashlib import sha256
    from .pi_preview_status import canonical

    def current():
        with closing(connect()) as db:
            db.execute('PRAGMA query_only=ON')
            db.execute('BEGIN')
            rows = db.execute('SELECT seq,ticket,kind,previous FROM mutation_log '
                              'WHERE proof IS NULL LIMIT 2').fetchall()
            if len(rows) != 1 or rows[0][0] != db.execute('SELECT max(seq) FROM mutation_log').fetchone()[0]:
                raise Rejected('NO_CURRENT_DISPATCH')
            _, ticket, kind, previous = rows[0]
            permit, signature = load_permit(ticket)
            if (kind not in ('deploy', 'reload', 'restart', 'teardown')
                    or type(permit) is not dict or permit.get('kind') != kind
                    or permit.get('previous') != previous or permit.get('release') != release
                    or sha256(canonical([scope, kind, previous, permit.get('approval')])).hexdigest() != ticket):
                raise Rejected('DISPATCH_BINDING')
            return permit, signature
    return current
