import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
spec=importlib.util.spec_from_file_location("select_runner",Path(__file__).with_name("select-runner.py"))
r=importlib.util.module_from_spec(spec)
spec.loader.exec_module(r)

class Eligibility(unittest.TestCase):
    def setUp(self):
        self.azure=dict(os="ubuntu",osVersion="24.04",architecture="x86_64",
                        image="20261129.29.1",kernel="7.0.0-1020-azure")
        self.auth=dict(approvalRunId=1,approvalWorkflowId=2,approvalHeadSha="a"*40,
                       candidateCommit="b"*40,candidateTree="c"*40,evidenceRunId=3,
                       evidenceAttempt=1,evidenceJobId=10,evidenceHeadSha="f"*40,bundleSha256="d"*64)
        self.catalog=dict(schemaVersion=1,profiles=[dict(worker=self.azure,authorization=self.auth)])

    def test_reviewed_worker_selects_exact_matching_approval(self):
        self.assertEqual(r.inspect(self.catalog,self.azure),(self.auth,[self.azure]))

    def test_aws_on_same_image_does_not_use_azure_authorization(self):
        aws=dict(self.azure,kernel="7.0.0-1018-aws")
        self.assertEqual(r.inspect(self.catalog,aws),(None,[self.azure]))
        different=dict(self.auth,approvalRunId=4,bundleSha256="e"*64)
        self.catalog["profiles"].append(dict(worker=aws,authorization=different))
        self.assertEqual(r.inspect(self.catalog,aws)[0],different)
        self.assertEqual(r.inspect(self.catalog,self.azure)[0],self.auth)

    def test_changed_image_architecture_or_release_is_not_eligible(self):
        for delta in (dict(image="20261201.1"),dict(architecture="aarch64"),dict(osVersion="26.04")):
            self.assertIsNone(r.inspect(self.catalog,dict(self.azure,**delta))[0])

    def test_bad_duplicate_or_unbound_record_fails_closed(self):
        with self.assertRaisesRegex(r.Ineligible,"ambiguous"):
            r.inspect(dict(schemaVersion=1,profiles=self.catalog["profiles"]*2),self.azure)
        with self.assertRaisesRegex(r.Ineligible,"bundle-digest"):
            r.inspect(dict(schemaVersion=1,profiles=[dict(worker=self.azure,authorization=dict(self.auth,bundleSha256=""))]),self.azure)
        with self.assertRaisesRegex(r.Ineligible,"invalid-runner-fingerprint"):
            r.inspect(self.catalog,dict(self.azure,image="value\nforged=true"))

    def test_symlink_or_missing_catalog_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            with self.assertRaises(r.Ineligible):
                r.read_catalog(root)
            path=root/r.CATALOG
            path.parent.mkdir(parents=True)
            target=root/"fixture.json"
            target.write_text(json.dumps(self.catalog))
            path.symlink_to(target)
            with self.assertRaisesRegex(r.Ineligible,"catalog-file"):
                r.read_catalog(root)
            path.unlink()
            path.write_bytes(target.read_bytes())
            self.assertEqual(r.read_catalog(root),self.catalog)

if __name__ == "__main__":
    unittest.main()
