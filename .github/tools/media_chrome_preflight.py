"""Retain the exact historically authenticated Chrome package for synthetic Media CI."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import urllib.error
import urllib.request

VERSION = "159.0.8154.58-1"
SIZE = 151925020
SHA256 = "5ab9d93f3a84a2b1d9b5f40ef0561a5f67a242c073988054654f97ba2fa98e9a"
URL = (
    "https://dl.google.com/linux/chrome/deb/pool/main/g/google-chrome-stable/"
    f"google-chrome-stable_{VERSION}_amd64.deb"
)
# SHA and version were checked against Google's signed index in run 49623993346.


class PreflightError(Exception):
    def __init__(self, stage, reason, **fields):
        self.record = {"stage": stage, "reason": reason, **fields}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def verify_bytes(received, target, expected_size=SIZE, expected_sha=SHA256):
    size = 0
    digest = hashlib.sha256()
    for chunk in iter(lambda: received.read(1024 * 1024), b""):
        size += len(chunk)
        if size > expected_size:
            raise PreflightError("verify-bytes", "oversize", expectedSize=expected_size, observedSize=size)
        digest.update(chunk)
        target.write(chunk)
    actual = digest.hexdigest()
    if size != expected_size or actual != expected_sha:
        raise PreflightError("verify-bytes", "pin-mismatch", expectedSize=expected_size,
                             observedSize=size, expectedSha256=expected_sha, observedSha256=actual)
    return actual


def verify_identity(package):
    wanted = {"Package": "google-chrome-stable", "Version": VERSION, "Architecture": "amd64"}
    for field, value in wanted.items():
        try:
            observed = subprocess.check_output(
                ["/usr/bin/dpkg-deb", "--field", package, field],
                text=True, encoding="utf-8", stderr=subprocess.DEVNULL, timeout=5,
            ).strip()
        except (OSError, subprocess.SubprocessError, UnicodeError) as error:
            raise PreflightError("verify-identity", "unreadable-package-metadata", field=field) from error
        if observed != value:
            raise PreflightError("verify-identity", "identity-mismatch", field=field, expected=value)


def provision(root):
    if not root.is_absolute() or root.resolve() != root or not root.is_dir():
        raise PreflightError("setup", "invalid-runner-temp")
    stage = root / "base2-media-chrome"
    try:
        stage.mkdir(mode=0o700)
    except OSError as error:
        raise PreflightError("setup", "staging-directory-unavailable") from error
    partial, target = stage / "chrome.part", stage / "chrome.deb"
    try:
        try:
            with urllib.request.build_opener(NoRedirect()).open(URL, timeout=35) as response:
                if response.status != 200:
                    raise PreflightError("download", "unexpected-http-status", httpStatus=response.status)
                with partial.open("xb") as stream:
                    verify_bytes(response, stream)
        except urllib.error.HTTPError as error:
            raise PreflightError("download", "http-error", httpStatus=error.code) from error
        except (urllib.error.URLError, TimeoutError) as error:
            raise PreflightError("download", "transport-error") from error
        except OSError as error:
            raise PreflightError("download", "write-or-transport-error") from error
        verify_identity(partial)
        partial.chmod(0o400)
        partial.rename(target)
        return target
    finally:
        partial.unlink(missing_ok=True)


def main():
    print("media-chrome-preflight " + json.dumps(
        {"stage": "pin", "version": VERSION, "bytes": SIZE, "sha256": SHA256}
    ), flush=True)
    try:
        provision(Path(os.environ.get("RUNNER_TEMP", "")))
    except PreflightError as error:
        print("media-chrome-preflight " + json.dumps(error.record, sort_keys=True), flush=True)
        raise SystemExit(1)
    print('media-chrome-preflight {"stage":"ready","packageVerified":true}', flush=True)


if __name__ == "__main__":
    main()
