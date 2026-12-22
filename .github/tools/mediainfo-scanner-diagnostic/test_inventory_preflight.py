from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
import subprocess
import sys

from probe import database_digest, DefinitionError, STARTUP_FAILURES

HERE = Path(__file__).parent


class InventoryTests(TestCase):
    def test_real_producer_and_checker(self):
        with TemporaryDirectory() as t:
            root = Path(t) / 'db'
            root.mkdir()
            m = Path(t) / 'manifest'
            files = ('main.cvd', 'daily.cld', 'bytecode.cvd')
            for name in files:
                (root / name).write_bytes(name.encode())
            receipt = ''.join(f'{sha256(n.encode()).hexdigest()}  {n}\n' for n in files).encode()
            m.write_bytes(receipt)

            def check(expected, code):
                with subprocess.Popen(['sh', HERE / 'inventory_producer.sh', root], stdout=subprocess.PIPE) as proc:
                    result = subprocess.run([sys.executable, '-B', HERE / 'inventory_preflight.py', m],
                                            stdin=proc.stdout, capture_output=True, text=True, check=False)
                self.assertEqual((result.returncode, result.stdout.strip()), (code, expected))
                self.assertNotIn('private-name', result.stdout + result.stderr)

            check('definitions_inventory_ok', 0)
            (root / 'private-name\nx').write_bytes(b'benign extra')
            check('definitions_unexpected_entry', 1)
            (root / 'private-name\nx').unlink()
            (root / '.private-name').symlink_to(root / files[0])
            check('definitions_entry_not_regular', 1)
            (root / '.private-name').unlink()
            m.write_bytes(receipt + b'bad')
            check('definitions_manifest_format', 1)
            m.write_bytes(receipt)
            (root / files[0]).write_bytes(b'wrong')
            with self.assertRaisesRegex(DefinitionError, '^definitions_digest_mismatch$'):
                database_digest(receipt, root)
            self.assertIn('definitions_digest_mismatch', STARTUP_FAILURES)
