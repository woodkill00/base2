"""Run immutable-image SSL checks with test-only scratch and the production UID drop."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile


WORKER_UID = 65534
SET_PRIV = (
    "/usr/bin/setpriv", "--reuid=65534", "--regid=65534", "--clear-groups",
    "--no-new-privs", "--inh-caps=-all", "--ambient-caps=-all", "--bounding-set=-all",
)
CHILD = """
import os, sys, tempfile
from pathlib import Path
scratch = Path(os.environ['TMPDIR'])
assert os.geteuid() == os.getegid() == 65534, 'SSL tests did not drop privileges'
assert not os.getgroups(), 'SSL tests retained supplementary groups'
status = dict(line.split(':', 1) for line in Path('/proc/self/status').read_text().splitlines())
assert status['NoNewPrivs'].strip() == '1', 'SSL tests allowed privilege gain'
assert all(int(status[k].strip(), 16) == 0 for k in ('CapInh', 'CapPrm', 'CapEff', 'CapBnd', 'CapAmb'))
assert scratch.stat().st_mode & 0o777 == 0o700 and scratch.stat().st_uid == 65534
assert Path(tempfile.gettempdir()) == scratch, 'SSL test scratch is not usable'
sys.path.insert(0, '/tmp')
from runtime_acceptance import verify_ssl
verify_ssl('/tmp/cpython-tests')
"""


def run() -> None:
    # The stripped runtime does not give its worker a writable /tmp at build
    # time. The generated directory exists only inside this checked RUN layer;
    # no production directory permissions or runtime mount settings change.
    with tempfile.TemporaryDirectory(prefix=".base2-ssl-check-", dir="/") as scratch:
        os.chown(scratch, WORKER_UID, WORKER_UID)
        subprocess.run((*SET_PRIV, sys.executable, "-c", CHILD),
                       check=True, timeout=90, env={**os.environ, "TMPDIR": scratch})
    assert not Path(scratch).exists(), "SSL test scratch was not removed"
    print("BASE2_SSL_REGRESSION passed; private scratch removed", flush=True)


if __name__ == "__main__":
    run()
