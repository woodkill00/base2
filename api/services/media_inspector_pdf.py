"""The inspector-only, networkless PDF preview implementation."""
from __future__ import annotations

import re
import subprocess

from api.services.content_workspace_derivative import (
    ACTIVE_PDF_TOKEN, MAX_DERIVATIVE_BYTES, DerivativeError, SafeDerivative,
)

HELPER = '/usr/bin/base2-qpdf-preview'
_ENVIRONMENT = {'PATH': '/usr/bin:/bin', 'LC_ALL': 'C', 'HOME': '/nonexistent'}


def _execute(arguments: list[str], data: bytes, timeout: int) -> bytes:
    try:
        result = subprocess.run(
            [HELPER, *arguments], input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env=_ENVIRONMENT, check=False, close_fds=True, timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise DerivativeError('content_media_derivative_invalid') from error
    if result.returncode != 0:
        raise DerivativeError('content_media_derivative_invalid')
    return result.stdout


def inspector_qpdf_version() -> str:
    version = _execute(['--version'], b'', 2)
    if re.fullmatch(rb'[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}\n', version) is None:
        raise DerivativeError('content_media_derivative_invalid')
    return version.decode('ascii').strip()


def generate_inspector_pdf_preview(*, content: bytes) -> SafeDerivative:
    if not isinstance(content, bytes) or not content or len(content) > MAX_DERIVATIVE_BYTES:
        raise DerivativeError('content_limit_exceeded')
    if ACTIVE_PDF_TOKEN.search(content):
        raise DerivativeError('content_media_active_document')
    result = _execute([], content, 10)
    if not result or len(result) > MAX_DERIVATIVE_BYTES or ACTIVE_PDF_TOKEN.search(result):
        raise DerivativeError('content_media_derivative_invalid')
    return SafeDerivative(result, 'application/pdf', None, None)
