"""Synthetic, provider-free configuration acceptance."""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock
from types import SimpleNamespace

from scripts.python import pi_preview as client

ROOT = Path(__file__).resolve().parents[2]
VALID = '\n'.join(['PI_PREVIEW_ENABLED=true', 'PI_PREVIEW_PROJECT=base2',
                   'PI_PREVIEW_SSH_ALIAS=pi-preview', 'PI_PREVIEW_PROFILE=development'])


class PreviewTests(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(client.parse_config(VALID)['PROJECT'], 'base2')

    def test_disabled(self):
        for value in ['', '# comment', 'DO_API_TOKEN=SECRET',
                      'export UNRELATED=SECRET',
                      'PI_PREVIEW_ENABLED=false\nPI_PREVIEW_PROJECT=$(bad)']:
            with self.subTest(value=value):
                self.assertIsNone(client.parse_config(value))

    def test_rejections(self):
        for value in [VALID + '\nPI_PREVIEW_PROJECT=other',
                      VALID + '\nPI_PREVIEW_UNKNOWN=x',
                      VALID.replace('true', 'True'), VALID.replace('true', '1'),
                      VALID.replace('true', '"true"'),
                      VALID.replace('base2', '$(touch /tmp/should-not-exist)'),
                      VALID.replace('base2', '${PROJECT_NAME}'),
                      VALID.replace('pi-preview', '-oProxyCommand=bad'),
                      VALID.replace('PI_PREVIEW_ENABLED', 'export PI_PREVIEW_ENABLED'),
                      VALID.replace('PI_PREVIEW_PROJECT=', 'PI_PREVIEW_PROJECT ='),
                      'PI_PREVIEW_ENABLED=true', 'PI_PREVIEW_ENABLED',
                      VALID.replace('development', '../other')]:
            with self.subTest(value=value), self.assertRaises(client.ConfigurationError):
                client.parse_config(value)

    def test_comments_crlf_unrelated_secrets(self):
        self.assertEqual(client.parse_config('# comment\r\n' + VALID.replace('\n', '\r\n')
                         + '\r\nTOKEN=hidden'), client.parse_config(VALID))

    @mock.patch.dict(os.environ, {'BASE2_STATUS_SSH_CONFIG': '', 'BASE2_STATUS_POLICY_REVISION': ''})
    def test_doctor_and_blocked_actions(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / '.env'
            path.write_text(VALID + '\nTOKEN=SECRET_CANARY')
            for action in ['doctor', 'plan', 'status', 'request-preview', 'request-teardown']:
                with self.subTest(action=action):
                    result, code = client.inspect(action, path)
                    self.assertEqual(code, 0 if action == 'doctor' else 2)
                    self.assertFalse(result['connectivity_verified'])
                    self.assertFalse(result['execution_authority'])
                    self.assertNotIn('SECRET_CANARY', json.dumps(result))

    def test_missing_file_disabled(self):
        with tempfile.TemporaryDirectory() as directory:
            result, code = client.inspect('doctor', Path(directory) / 'absent')
            self.assertEqual((result['status'], code), ('disabled', 0))

    def test_files(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'config'
            path.write_text(VALID)
            self.assertEqual(client.read_config(path), VALID)
            link = Path(directory) / 'link'
            link.symlink_to(path)
            with self.assertRaises(client.ConfigurationError):
                client.read_config(link)
            with self.assertRaises(client.ConfigurationError):
                client.read_config(Path(directory))
            path.write_bytes(b'\xff')
            with self.assertRaises(client.ConfigurationError):
                client.read_config(path)
            path.write_bytes(b'x' * (client.LIMIT + 1))
            with self.assertRaises(client.ConfigurationError):
                client.read_config(path)
            fifo = Path(directory) / 'fifo'
            os.mkfifo(fifo)
            with self.assertRaises(client.ConfigurationError):
                client.read_config(fifo)

    def test_unvalidated_platform_refuses(self):
        with mock.patch.object(client, 'hasattr', return_value=False, create=True):
            with self.assertRaisesRegex(client.ConfigurationError, 'PLATFORM_NOT_VALIDATED'):
                client.read_config(Path('/not-read'))

    def test_changing_file_refuses(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'config'
            path.write_text(VALID)
            original = path.stat()
            changed = SimpleNamespace(st_size=original.st_size, st_mtime_ns=original.st_mtime_ns + 1,
                                      st_ctime_ns=original.st_ctime_ns)
            with mock.patch.object(client.os, 'fstat', side_effect=[original, changed]):
                with self.assertRaisesRegex(client.ConfigurationError, 'CONFIG_CHANGED_OR_TOO_LARGE'):
                    client.read_config(path)

    def test_parent_symlink_refuses(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            real = root / 'real'
            real.mkdir()
            (real / '.env').write_text(VALID)
            (root / 'alias').symlink_to(real, target_is_directory=True)
            with self.assertRaisesRegex(client.ConfigurationError, 'CONFIG_PATH_UNSAFE'):
                client.read_config(root / 'alias' / '.env')

    def test_parent_swap_between_check_and_open_refuses(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            real = root / 'real'
            real.mkdir()
            (real / '.env').write_text(VALID)
            other = root / 'other'
            other.mkdir()
            (other / '.env').write_text('PI_PREVIEW_ENABLED=false')
            original_open = os.open

            def swap(path, flags, *args, **kwargs):
                if path == 'real':
                    real.rename(root / 'saved')
                    real.symlink_to(other, target_is_directory=True)
                return original_open(path, flags, *args, **kwargs)

            with mock.patch.object(client.os, 'open', side_effect=swap):
                with self.assertRaisesRegex(client.ConfigurationError, 'CONFIG_UNREADABLE'):
                    client.read_config(real / '.env')

    def test_cli_redacts_invalid_values(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / '.env'
            path.write_text(VALID.replace('base2', 'SECRET_CANARY!'))
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(client.main(['doctor', '--env-file', str(path)]), 2)
            self.assertNotIn('SECRET_CANARY', output.getvalue())
            self.assertEqual(json.loads(output.getvalue())['code'], 'CONFIG_INVALID_IDENTIFIER')

    def test_bash_fresh_paths_and_exit_codes(self):
        with tempfile.TemporaryDirectory(prefix='preview with spaces ') as directory:
            path = Path(directory) / '.env'
            path.write_text(VALID)
            for action, expected in [('doctor', 0), ('request-preview', 2)]:
                run = subprocess.run(['bash', str(ROOT / 'scripts/bash/pi-preview.sh'),
                                      action, '--env-file', str(path)], cwd=directory,
                                     capture_output=True, text=True, timeout=10)
                self.assertEqual(run.returncode, expected, run.stderr)
                self.assertFalse(json.loads(run.stdout)['connectivity_verified'])

    def test_no_implicit_network_or_process_code(self):
        import ast
        tree = ast.parse(Path(client.__file__).read_text())
        imported = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import)
                    for alias in node.names}
        self.assertFalse(imported & {'subprocess', 'socket', 'requests', 'urllib'})

    def test_example_disabled_and_build_context_excluded(self):
        self.assertIsNone(client.parse_config((ROOT / '.env.example').read_text()))
        for path in ['.dockerignore', 'react-app/.dockerignore']:
            self.assertIn('.env', (ROOT / path).read_text().splitlines())
        compose = (ROOT / 'development.docker.yml').read_text()
        self.assertNotIn('PI_PREVIEW_', compose)


if __name__ == '__main__':
    unittest.main()
