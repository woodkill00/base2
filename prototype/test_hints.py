import hashlib
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from project_receipt import ReceiptRejected, safe_check_hints


class Hints(unittest.TestCase):
    def test_email_phase_is_matched_without_quoting_context(self):
        log = b"private text\nRuntimeError: email_container_check_failed_restart\n"
        with TemporaryDirectory() as tmp:
            p = Path(tmp, 'check.log')
            p.write_bytes(log)
            p.chmod(0o600)
            fd = os.open(tmp, os.O_DIRECTORY)
            try:
                item = dict(id='feature-115-email-container-acceptance', artifact='check.log',
                            artifactSize=len(log), artifactSha256=hashlib.sha256(log).hexdigest())
                self.assertEqual(safe_check_hints(fd, item), ['email_failed_restart'])
            finally:
                os.close(fd)

    def test_only_fixed_label_leaves_the_private_log(self):
        log = b"secret=literal-do-not-publish\nModuleNotFoundError: No module named 'yaml'\n"
        with TemporaryDirectory() as tmp:
            name = 'service-health-contract.log'
            p = Path(tmp, name)
            p.write_bytes(log)
            p.chmod(0o600)
            fd = os.open(tmp, os.O_DIRECTORY)
            try:
                item = dict(id='service-health-contract', artifact=name, artifactSize=len(log),
                            artifactSha256=hashlib.sha256(log).hexdigest())
                self.assertEqual(safe_check_hints(fd, item), ['locked_yaml_not_importable'])
                self.assertEqual(safe_check_hints(fd, {**item, 'id': 'unknown-check'}), [])
                self.assertEqual(safe_check_hints(fd, {**item, 'artifactSize': 262_145}), [])
                with self.assertRaisesRegex(ReceiptRejected, 'check_artifact_invalid'):
                    safe_check_hints(fd, {**item, 'artifactSha256': '0' * 64})
            finally:
                os.close(fd)


if __name__ == '__main__':
    unittest.main()
