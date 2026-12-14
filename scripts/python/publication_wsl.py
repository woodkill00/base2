"""WSL default offline entry point. No authority or command arguments."""
import hashlib
import json
import os
from pathlib import Path
import stat
import sys
import uuid

HERE = Path(__file__).absolute().parent
PINS = {
    'publication_supervisor.py': 'c1dd5a5bf787be7b85e76adc487a109b1d6e67f96270ec05dfb5db061adb510c',
    'publication_launcher.py': 'c91deff8c93f9d83324fcdf3e1e6d8891f0c90e1013addd6a51aeca35872cb31',
    'publication_replay.py': '673a5b9612cf7a7262548d0b56d7b3bbfdca9a138bafb95cb76ad799e77b449c',
}


def owned(path, directory):
    info = path.lstat()
    if (path.resolve() != path or info.st_uid != os.geteuid() or info.st_mode & 0o022
            or not (stat.S_ISDIR if directory else stat.S_ISREG)(info.st_mode)):
        raise ValueError()


def blocked(stage, cause):
    print(json.dumps(dict(replayPassed=False, boundary='linux-child', stage=stage,
                          bridge='command-not-started', bridgeExit=None, cause=cause)),
          file=sys.stderr, flush=True)
    return 73


def run():
    if len(sys.argv) != 1 or not sys.platform.startswith('linux') or not os.geteuid():
        return 64
    os.umask(0o077)
    try:
        home = Path.home()
        owned(home, True)
        root = home / '.base2-replay'
        root.mkdir(mode=0o700, exist_ok=True)
        owned(root, True)
        if stat.S_IMODE(root.stat().st_mode) != 0o700 or (root / '.git').exists():
            raise ValueError()
    except (OSError, ValueError, RuntimeError):
        return blocked('ledger', 'Cannot verify a private owner-only Linux replay ledger.')
    try:
        owned(HERE, True)
        owned(Path(__file__).absolute(), False)
        for name, digest in PINS.items():
            path = HERE / name
            owned(path, False)
            if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
                raise ValueError()
    except (OSError, ValueError, RuntimeError):
        return blocked('source', 'Replay source ownership, path or SHA-256 check failed.')
    os.chdir(HERE)
    sys.path.insert(0, str(HERE))
    import publication_supervisor as supervisor

    def observe(case, command):
        token = 'AP-' + uuid.uuid4().hex
        folder = root / token
        folder.mkdir(mode=0o700)
        supervisor.m.sync_directory(root)
        rows = []

        def save(row):
            event = dict(row, boundary='linux-child', case=case,
                         argv=list(command))
            supervisor.m.write(folder / f'{len(rows)}.json', event)
            rows.append(event)
            print(json.dumps(event), flush=True)
            return True

        if case == 'rejection':
            command.extend(['linux', token])
        code = supervisor.host_bridge(command, token, None, save)
        if not rows:
            blocked('intent', 'Could not record launch intent. No child was started.')
            return False
        last = rows[-1]
        if rows[0]['bridge'] != 'command-not-started' or last.get('bridgeExit') != (None if case == 'launch' else 1):
            return False
        if case == 'launch':
            return code == 2 and last['bridge'] == 'launch-error' and last['issue']['id'] == 'launch-error'
        if code != 1 or last['bridge'] != 'exited' or not last.get('startReceipt'):
            return False
        if case == 'silent':
            return last.get('inner') == 'missing-or-invalid' and last['issue']['id'] == 'silent-exit'
        return (last.get('lookupExit') == 2 and last.get('firstStage') == 'push'
                and last.get('firstExit') == 1 and last['issue']['id'] == 'workflow-permission'
                and last['inner'] == 'recorded' and last['push'] == 'invoked')

    python = ['/usr/bin/python3', '-I', '-B']
    passed = (observe('rejection', python + ['publication_replay.py'])
              and observe('silent', python + ['-c', 'raise SystemExit(1)'])
              and observe('launch', ['']))
    print(json.dumps(dict(replayPassed=passed, mode='fixture', boundary='linux-child')), flush=True)
    return 0 if passed else 2


if __name__ == '__main__':
    try:
        sys.exit(run())
    except Exception:
        print('{"replayPassed":false,"boundary":"linux-child","cause":"Replay initialization, child evidence or ledger failed. Stop."}', file=sys.stderr)
        sys.exit(73)
