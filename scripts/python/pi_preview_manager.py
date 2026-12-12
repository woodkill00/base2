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
    """Fixed operations only. The executor must wait for actual completion."""
    def __init__(self, manager_type, connect, scope, authorize, verify, executor,
                 manager_lock, deployment_lock_path, marker):
        self.lock_path = deployment_lock_path
        self.marker = marker
        actions = dict(deploy=executor.deploy, reload=executor.reload,
                       restart=executor.restart, teardown=executor.teardown)
        self.manager = manager_type(connect, scope, authorize, verify, actions, manager_lock)

    def change(self, action, expected_generation, approval):
        with deployment_lock(self.lock_path, self.marker):
            return self.manager.change(action, expected_generation, approval)

    def reconcile(self, ticket, generation, proof):
        with deployment_lock(self.lock_path, self.marker):
            self.manager.reconcile(ticket, generation, proof)
