"""CI diagnostic only; outside application and every image build context."""
import contextlib
import fcntl
import hashlib
import os
import re
import subprocess
import tempfile
from typing import Callable

from api.services.media_inspector_service import (
    CLAM_VERSION, MAX_RUNNER_OUTPUT, SANDBOX_PREFIX, SCANNER_ADDRESS_SPACE_BYTES,
    MediaInspectorServiceError, _limits, _scanner_health, _scanner_limits, parsedate_to_datetime,
)

# Only the two fixed synthetic inputs admitted by the readonly probe.
MAX_INPUT_BYTES = 26214400


def _fixed_run(
    argv: list[str],
    *,
    content: bytes | None = None,
    timeout: int = 25,
    maximum_output: int = 64 * 1024,
    scanner_memory: bool = False,
    pass_fds: tuple[int, ...] = (),
    compare_as=False,
) -> subprocess.CompletedProcess[bytes]:
    def scanner_preexec():
        if compare_as:
            _limits(1280 * 1024 * 1024, cpu_seconds=45)
        else:
            _scanner_limits()
        import resource
        target = (1280 if compare_as else 1024) * 1024 * 1024
        if resource.getrlimit(resource.RLIMIT_AS) != (target, target):
            raise OSError("scanner AS not enforced")
    if compare_as and (not scanner_memory or not pass_fds):
        raise ValueError("comparison only for sealed scanner input")
    command = [*SANDBOX_PREFIX, *argv]
    with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as errors:
        try:
            completed = subprocess.run(
                command,
                input=content,
                stdout=output,
                stderr=errors,
                timeout=timeout,
                check=False,
                shell=False,
                close_fds=True,
                pass_fds=pass_fds,
                cwd='/tmp',
                env={
                    'PATH': '/usr/bin:/bin',
                    'LC_ALL': 'C',
                    'TZ': 'UTC',
                    'HOME': '/nonexistent',
                    'LD_LIBRARY_PATH': '/usr/local/lib',
                    'PYTHONPATH': '/app/vendor:/app',
                },
                preexec_fn=scanner_preexec if scanner_memory else _limits,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise MediaInspectorServiceError('media_inspector_dependency_unavailable') from exc
        output.seek(0)
        errors.seek(0)
        stdout = output.read(maximum_output + 1)
        stderr = errors.read(4097)
    if len(stdout) > maximum_output or len(stderr) > 4096:
        raise MediaInspectorServiceError('media_inspector_output_invalid')
    return subprocess.CompletedProcess(command, completed.returncode, stdout, stderr)


@contextlib.contextmanager
def _scanner_input(content: bytes):
    # ClamAV's stdin reader copies input to a writable file. Do not raise the
    # subprocess file/output limit; give it exactly one bounded immutable file.
    if not isinstance(content, bytes) or not 1 <= len(content) <= MAX_INPUT_BYTES:
        raise MediaInspectorServiceError('media_integrity_failed')
    fd = None
    try:
        fd = os.memfd_create('base2-media', os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
        remaining = memoryview(content)
        while remaining:
            count = os.write(fd, remaining)
            if count <= 0:
                raise OSError('scanner input write did not complete')
            remaining = remaining[count:]
        os.lseek(fd, 0, os.SEEK_SET)
        # The dropped scanner UID can reopen its inherited descriptor; no
        # pathname is published and the file cannot be modified or resized.
        os.fchmod(fd, 0o444)
        seals = fcntl.F_SEAL_WRITE | fcntl.F_SEAL_SHRINK | fcntl.F_SEAL_GROW | fcntl.F_SEAL_SEAL
        fcntl.fcntl(fd, fcntl.F_ADD_SEALS, seals)
        if os.fstat(fd).st_size != len(content) or fcntl.fcntl(fd, fcntl.F_GET_SEALS) != seals:
            raise OSError('scanner input sealing did not complete')
    except (AttributeError, OSError) as exc:
        if fd is not None:
            os.close(fd)
        raise MediaInspectorServiceError('media_inspector_dependency_unavailable') from exc
    try:
        yield fd
    finally:
        os.close(fd)


def _scan(
    content: bytes, run: Callable[..., subprocess.CompletedProcess[bytes]] = _fixed_run
) -> str:
    with _scanner_input(content) as fd:
        path = f'/proc/self/fd/{fd}'
        completed = run(
            [
                '/usr/bin/clamscan',
                '--database=/var/lib/clamav',
                '--stdout',
                '--no-summary',
                '--alert-exceeds-max',
                '--log-hash',
                '--hash-alg=sha2-256',
                path,
            ],
            pass_fds=(fd,),
            # Loading the signed ClamAV database is deliberately bounded but
            # can take around 40 seconds on the fixed low-cost preview profile.
            timeout=50,
            maximum_output=4096,
            scanner_memory=True,
        )
    prefix = path.encode('ascii')
    digest = hashlib.sha256(content).hexdigest().encode('ascii')
    # Ignore scanner warning lines that aren't records for this fixed path,
    # but require exactly one matching verdict and exact whole-input hash.
    records = [line for line in completed.stdout.splitlines(keepends=True)
               if line.startswith((prefix + b':', prefix + b' '))]
    if completed.returncode == 0 and set(records) == {
        prefix + b': OK\n',
        prefix + b' FileHash: ' + digest + b' (sha2-256)\n',
    } and len(records) == 2:
        return 'clean'
    if completed.returncode == 1:
        outcomes = [line for line in records if line.startswith(prefix + b':')]
        found = re.fullmatch(re.escape(prefix) + rb': ([^\r\n]{1,256}) FOUND\n',
                             outcomes[0]) if len(outcomes) == 1 else None
        if found and not found[1].startswith(b'Heuristics.Limits.Exceeded'):
            return 'infected'
    raise MediaInspectorServiceError('media_scanner_response_invalid')
