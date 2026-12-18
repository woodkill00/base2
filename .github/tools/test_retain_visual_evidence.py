import hashlib
import json
import pathlib
import subprocess
import tarfile
import tempfile
import unittest
from retain_visual_evidence import prepare_pairs, read_image, seal, validate_certificate, VALID_PNG


class RetainVisualEvidence(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=pathlib.Path(self.tmp.name).resolve()
        self.cert=self.root/"review.pem"
        self.key=self.root/"ephemeral-test-key.pem"
        self.pairs={"center":{"expected":"expected.png","actual":"actual.png"}}
        for f in ("expected.png","actual.png"):
            (self.root/f).write_bytes(VALID_PNG+f.encode())

    def certificate(self):
        subprocess.run(["openssl","req","-x509","-newkey","rsa:2048","-nodes","-days","2",
                        "-subj","/CN=synthetic-test","-keyout",self.key,"-out",self.cert],check=True,capture_output=True)
        der=subprocess.check_output(["openssl","x509","-in",self.cert,"-outform","DER"])
        return hashlib.sha256(der).hexdigest()

    def test_roundtrip_keeps_pairs_and_provenance_only_encrypted(self):
        pin=self.certificate()
        out=self.root/"review.cms"
        r=seal(self.root,self.cert,pin,out,self.pairs,"123","1","a"*40,"b"*40,"azure")
        self.assertEqual(r["imageCount"],2)
        self.assertNotIn(b"center-actual.png",out.read_bytes())
        self.assertFalse(list(self.root.glob("visual-retention-*")))
        tar=self.root/"decrypt-test.tar"
        subprocess.run(["openssl","cms","-decrypt","-binary","-inform","DER","-in",out,
                        "-recip",self.cert,"-inkey",self.key,"-out",tar],check=True)
        with tarfile.open(tar) as f:
            self.assertEqual(set(f.getnames()),{"center-actual.png","center-expected.png","manifest.json"})
            m=json.load(f.extractfile("manifest.json"))
            self.assertEqual((m["run"],m["profile"],m["commit"]),("123","azure","a"*40))

    def test_wrong_recipient_rejected(self):
        self.certificate()
        with self.assertRaisesRegex(ValueError,"fingerprint-mismatch"):validate_certificate(self.cert,"0"*64)

    def test_missing_recipient_rejected(self):
        with self.assertRaisesRegex(ValueError,"not-configured"):validate_certificate(self.cert,"0"*64)

    def test_missing_actual_rejected(self):
        (self.root/"actual.png").unlink()
        with self.assertRaises(FileNotFoundError):prepare_pairs(self.root,self.pairs)

    def test_partial_retention_keeps_completed_pair_and_names_missing_actual(self):
        (self.root/"dialog-approved.png").write_bytes(VALID_PNG+b"dialog")
        self.pairs["dialog"]={"expected":"dialog-approved.png","actual":"dialog-actual.png"}
        files, _, missing=prepare_pairs(self.root,self.pairs,allow_partial=True)
        self.assertIn("center-actual.png",files)
        self.assertIn("dialog-expected.png",files)
        self.assertEqual(missing,["dialog-actual.png"])

    def test_partial_retention_does_not_waive_missing_expected(self):
        (self.root/"expected.png").unlink()
        with self.assertRaises(FileNotFoundError):prepare_pairs(self.root,self.pairs,allow_partial=True)

    def test_symlink_rejected(self):
        (self.root/"alias.png").symlink_to(self.root/"actual.png")
        with self.assertRaisesRegex(ValueError,"linked"):read_image(self.root,"alias.png")

    def test_path_traversal_rejected(self):
        with self.assertRaisesRegex(ValueError,"invalid-evidence-path"):read_image(self.root,"../actual.png")

    def test_non_image_rejected(self):
        (self.root/"actual.png").write_text("private log allowed through nowhere")
        with self.assertRaisesRegex(ValueError,"invalid-png"):prepare_pairs(self.root,self.pairs)

    def test_duplicate_pair_input_rejected(self):
        self.pairs["center"]["expected"]="actual.png"
        with self.assertRaisesRegex(ValueError,"duplicate"):prepare_pairs(self.root,self.pairs)
