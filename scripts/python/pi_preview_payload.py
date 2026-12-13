"""Offline POSIX staging of an externally authenticated release payload."""
import hashlib
import os
from pathlib import Path
import re
import secrets


MAX_PAYLOAD_BYTES = 1 << 30
_CHUNK = 1 << 20


def _copy_exact(stream, output, size):
    digest = hashlib.sha256()
    remaining = size
    while remaining:
        limit = min(_CHUNK, remaining)
        chunk = stream.read(limit)
        if type(chunk) is not bytes or not 0 < len(chunk) <= limit:
            raise ValueError('invalid payload stream or length')
        output.write(chunk)
        digest.update(chunk)
        remaining -= len(chunk)
    tail = stream.read(1)
    if type(tail) is not bytes or tail:
        raise ValueError('missing payload EOF')
    return digest.hexdigest()


def verify_payload(stream, *, expected_size, expected_sha256, destination):
    """Publish a new private file only after checking exact length and digest.

    The caller supplies trusted metadata, a blocking binary stream with its own
    deadline, and a trusted private destination directory. The stream stays open.
    Return lowercase SHA-256. Never unpack, execute, fetch or replace a file.
    """
    if (type(expected_size) is not int or not 0 < expected_size <= MAX_PAYLOAD_BYTES
            or type(expected_sha256) is not str
            or not re.fullmatch('[0-9a-f]{64}', expected_sha256)):
        raise ValueError('invalid payload metadata')
    target = Path(destination)
    parent = os.open(target.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(parent)
        if info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise ValueError('private payload directory required')
        temporary = '.payload-' + secrets.token_hex(16)
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=parent)
        try:
            with os.fdopen(fd, 'wb') as output:
                actual = _copy_exact(stream, output, expected_size)
                if actual != expected_sha256:
                    raise ValueError('payload digest mismatch')
                output.flush()
                os.fsync(output.fileno())
            # link fails atomically if the destination appears during verification.
            os.link(temporary, target.name, src_dir_fd=parent, dst_dir_fd=parent,
                    follow_symlinks=False)
            return actual
        finally:
            os.unlink(temporary, dir_fd=parent)
    finally:
        os.close(parent)
