from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
import warnings
import zipfile

from visual_evidence_summary import FIELDS, classify, report, sha

SOURCE = "1" * 40
TREE = "2" * 40
SCOPE = "e2e/media/media-release.spec.ts-snapshots/sequence-media-ready-chromium-linux.json"


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.path = self.root / "react-app" / SCOPE
        self.path.parent.mkdir(parents=True)
        self.binding = {k: "a" * 64 if k.endswith("Hash") else 1 for k in FIELDS}
        raw = json.dumps({"binding": self.binding}).encode()
        self.path.write_bytes(raw)
        self.receipt = dict(
            schemaVersion=1, kind="sequence-comparison", complete=True,
            sourceCommit=SOURCE, sourceTree=TREE, runId="13", attempt="1",
            manifestError="invalid-reference-set", referenceManifest=SCOPE,
            referenceManifestSha256=sha(raw), binding=deepcopy(self.binding),
        )

    def reason(self):
        return classify(self.root, self.receipt)[1]

    def test_dependency_and_environment_distinct(self):
        for field, desired in (("dependencyHash", "dependency-fingerprint-changed"),
                               ("environmentHash", "runner-fingerprint-changed")):
            self.receipt["binding"] = {**self.binding, field: "b" * 64}
            self.assertEqual(classify(self.root, self.receipt), (SCOPE, desired, [field]))

    def test_multiple_fields_no_raw_output(self):
        self.receipt["binding"]["state"] = "raw-private-marker"
        self.receipt["binding"]["schedule"] = [{"note": "raw-private-marker"}]
        row = classify(self.root, self.receipt)
        self.assertEqual(row, (SCOPE, "binding-fields-changed", ["schedule", "state"]))
        self.assertNotIn("raw-private-marker", str(row))

    def test_missing_malformed_digest_and_incomplete_distinct(self):
        self.receipt["complete"] = False
        self.assertEqual(self.reason(), "comparison-incomplete")
        self.receipt["complete"] = True
        self.path.write_bytes(b"{")
        self.assertEqual(self.reason(), "reference-digest-mismatch")
        self.receipt["referenceManifestSha256"] = sha(b"{")
        self.assertEqual(self.reason(), "reference-invalid")
        self.path.unlink()
        self.assertEqual(self.reason(), "reference-missing")

    def test_paths_are_bounded_and_symlinks_rejected(self):
        self.path.unlink()
        self.path.symlink_to(self.root / "unrelated")
        self.assertEqual(self.reason(), "scope-invalid")
        self.receipt["referenceManifest"] = "../raw-private-marker"
        self.assertEqual(classify(self.root, self.receipt), (None, "scope-invalid", []))

    def test_unclassified_is_not_success(self):
        self.assertEqual(self.reason(), "reference-refused-unclassified")
        self.receipt["manifestError"] = None
        self.assertEqual(self.reason(), "no-reference-error")

    def test_exact_identity_checksum_and_duplicate_members(self):
        path = self.root / "case.zip"
        member = "output/sequence-ready.json"
        with zipfile.ZipFile(path, "w") as z:
            z.writestr(member, json.dumps(self.receipt))
        digest = sha(path.read_bytes())
        self.assertEqual(report(path, digest, self.root, SOURCE, TREE, "13", "1")["attempt"], "1")
        with self.assertRaisesRegex(ValueError, "identity"):
            report(path, digest, self.root, SOURCE, TREE, "13", "2")
        with self.assertRaisesRegex(ValueError, "checksum"):
            report(path, "0" * 64, self.root, SOURCE, TREE, "13", "1")
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            with zipfile.ZipFile(path, "a") as z:
                z.writestr(member, json.dumps(self.receipt))
        with self.assertRaisesRegex(ValueError, "inventory"):
            report(path, sha(path.read_bytes()), self.root, SOURCE, TREE, "13", "1")


if __name__ == "__main__":
    unittest.main()
