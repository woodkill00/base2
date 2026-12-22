"""Verify the 25 MiB JSON declaration boundary through the real media-profile app."""
from datetime import UTC, datetime
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch
from uuid import UUID

ROOT = Path(__file__).resolve().parents[2]
ROUTE = '/api/media/v1/uploads'
MAXIMUM_BYTES = 25 * 1024 * 1024
TENANT = 'base2-obsidian'
USER = UUID(int=110)
HEADERS = {'X-Tenant-Id': TENANT, 'Idempotency-Key': 'boundary-contract-fixture'}


def test_media_upload_boundary_contract():
    # Site profile is resolved when api.main imports, so do not change it in
    # the pytest process or mount a different router than the deployed app.
    env = {**os.environ, 'ENV': 'test', 'SITE_PROFILE': TENANT, 'PYTHONPATH': str(ROOT)}
    child = subprocess.run(
        [sys.executable, '-B', str(Path(__file__).resolve())], cwd=ROOT, env=env,
        capture_output=True, text=True, timeout=20, check=False,
    )
    assert child.returncode == 0, child.stderr[-4000:]
    assert 'Ran 5 tests' in child.stderr


def _run_real_profile(stream=None):
    from fastapi import HTTPException
    from fastapi.exceptions import RequestValidationError
    from fastapi.testclient import TestClient

    from api.main import app
    from api.routes import media_library
    from api.security.request_auth import PublicPrincipal

    class MediaUploadBoundary(unittest.TestCase):
        def setUp(self):
            self.scope = Mock(return_value=(PublicPrincipal(USER, datetime.now(UTC), True), TENANT))
            self.limiter = Mock(return_value=(1, False, 0))
            self.create = Mock(return_value={'id': str(UUID(int=111)), 'uploadGrant': 'mock-grant-only'})
            self.enterContext(patch.object(media_library, '_authorized_scope', self.scope))
            self.enterContext(patch.object(media_library, 'incr_and_check_tenant_detailed', self.limiter))
            self.enterContext(patch.object(
                media_library.PostgresContentWorkspaceRepository, 'create_asset_upload', self.create,
            ))
            self.client = self.enterContext(TestClient(app, raise_server_exceptions=False))

        def declare(self, size):
            # Only JSON metadata is sent. No upload body, DB, broker, or scanner.
            return self.client.post(ROUTE, headers=HEADERS, json={
                'filename': 'boundary-fixture.mp4', 'media_type': 'video/mp4',
                'byte_size': size, 'sha256': 'a' * 64,
            })

        def assert_accepted_size(self, size):
            response = self.declare(size)
            self.assertEqual(response.status_code, 201)
            self.assertEqual(response.json()['uploadGrant'], 'mock-grant-only')
            self.assertEqual(self.scope.call_count, 1)
            self.assertEqual(self.scope.call_args.args[1], 'media.upload')
            self.limiter.assert_called_once_with(TENANT, str(USER), 'media_upload_create')
            self.create.assert_called_once()
            self.assertEqual(self.create.call_args.kwargs['payload']['byte_size'], size)

        def test_one_byte_below_reaches_unchanged_controls(self):
            self.assert_accepted_size(MAXIMUM_BYTES - 1)

        def test_at_limit_reaches_unchanged_controls(self):
            self.assert_accepted_size(MAXIMUM_BYTES)

        def test_first_disallowed_returns_safe_422_without_grant(self):
            self.assertEqual(app.exception_handlers[RequestValidationError].__module__, 'api.middleware.errors')
            response = self.declare(MAXIMUM_BYTES + 1)
            self.assertEqual(response.status_code, 422)
            self.assertTrue(response.json() == {'detail': 'media_quota_object_exceeded'})
            self.assertNotIn('upload-grant', response.headers)
            self.assertEqual(response.headers['cache-control'], 'private, no-store')
            self.scope.assert_not_called()
            self.limiter.assert_not_called()
            self.create.assert_not_called()

        def test_valid_declaration_does_not_skip_auth(self):
            self.scope.side_effect = HTTPException(status_code=403, detail='scope_forbidden')
            response = self.declare(MAXIMUM_BYTES)
            self.assertEqual(response.status_code, 403)
            self.assertEqual(response.json(), {'detail': 'scope_forbidden'})
            self.limiter.assert_not_called()
            self.create.assert_not_called()

        def test_valid_declaration_does_not_skip_rate_limit(self):
            self.limiter.return_value = (31, True, 60)
            response = self.declare(MAXIMUM_BYTES)
            self.assertEqual(response.status_code, 429)
            self.assertEqual(response.json(), {'detail': 'media_rate_limit_exceeded'})
            self.assertEqual(response.headers['retry-after'], '60')
            self.create.assert_not_called()

    suite = unittest.defaultTestLoader.loadTestsFromTestCase(MediaUploadBoundary)
    return unittest.TextTestRunner(stream=stream, verbosity=2).run(suite)


if __name__ == '__main__':
    raise SystemExit(0 if _run_real_profile().wasSuccessful() else 1)
