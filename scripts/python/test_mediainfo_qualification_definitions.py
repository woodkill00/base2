"""Prep-only configuration and frozen-manifest regressions; no native/feed proof."""
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
from tempfile import TemporaryDirectory
import unittest

import mediainfo_qualification_definitions as qualification

ROOT = Path(__file__).resolve().parents[2]
STOCK = ROOT / "api/config/freshclam.conf"
SCRIPT = ROOT / "scripts/bash/e2e-mediainfo-definitions.sh"
DETACHED = ROOT / ".github/tools/mediainfo-scanner-diagnostic/prove_detached.sh"
DETACHED_SHA = "6e7f9a813f267a4d1e92e0f810e4a05443ed1dba1b1892ea7d02cf082b33b2cf"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def section(start, stop):
    value = SCRIPT.read_text().split(start, 1)[1].split(stop, 1)[0]
    return value.split('--entrypoint /bin/sh "$updater" -ec \'\n', 1)[1].rsplit("\n  '", 1)[0]


class Qualification(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(TemporaryDirectory(prefix="cvd-qualification-test-")))
        self.stock = self.work / "stock.conf"
        self.stock.write_bytes(STOCK.read_bytes())
        self.config = self.work / "scratch.conf"
        self.receipt = self.work / "qualification-config.json"
        self.snapshot = self.work / "snapshot.sha256"
        self.files = self.work / "files.sha256"
        self.sidecars = self.work / "sidecars.sha256"

    def test_stock_config_unchanged_exact_one_directive(self):
        original = self.stock.read_bytes()
        qualification.make_config(self.stock, self.config, self.receipt)
        self.assertEqual(self.stock.read_bytes(), original)
        self.assertEqual(self.config.read_bytes(), original.replace(b"ScriptedUpdates yes\n",b"ScriptedUpdates no\n",1))
        self.assertEqual(digest(self.config), qualification.QUALIFICATION_SHA256)
        self.assertEqual(stat.S_IMODE(self.config.stat().st_mode), 0o444)
        self.assertEqual(stat.S_IMODE(self.receipt.stat().st_mode), 0o600)
        value = json.loads(self.receipt.read_text())
        self.assertIs(value["scriptedUpdates"],False)
        self.assertEqual(value["proofKind"],"configuration_only")

    def test_changed_or_symlinked_stock_fails_without_config(self):
        self.stock.write_bytes(self.stock.read_bytes()+b"# change\n")
        with self.assertRaisesRegex(qualification.PreparationError, "qualification-stock-config-digest"):
            qualification.make_config(self.stock,self.config,self.receipt)
        self.assertFalse(self.config.exists())
        self.stock.unlink()
        self.stock.symlink_to(STOCK)
        with self.assertRaises(OSError):
            qualification.make_config(self.stock,self.config,self.receipt)
        self.assertFalse(self.config.exists())

    def test_existing_config_fails_closed(self):
        self.config.write_text("old")
        with self.assertRaises(FileExistsError):
            qualification.make_config(self.stock,self.config,self.receipt)
        self.assertEqual(self.config.read_text(),"old")
        self.assertFalse(self.receipt.exists())

    def fixture(self):
        root=self.work/"volume"
        root.mkdir()
        for n,stem in enumerate(qualification.STEMS,7):
            (root/(stem+".cvd")).write_bytes(f"ClamAV-VDB:date:{n}:synthetic\n".encode())
            (root/f"{stem}-{n}.cvd.sign").write_bytes(f"synthetic sidecar {stem}\n".encode())
        return root

    def expected_rows(self, volume):
        names=[stem+".cvd" for stem in qualification.STEMS]
        names += [f"{stem}-{n}.cvd.sign" for n,stem in enumerate(qualification.STEMS,7)]
        return "".join(f"{digest(volume/name)}  {name}\n" for name in names)

    def test_split_exact_three_primary_and_three_sidecar_rows(self):
        volume=self.fixture()
        rows=self.expected_rows(volume)
        self.snapshot.write_text(rows)
        qualification.split_snapshot(self.snapshot,self.files,self.sidecars)
        self.assertEqual(self.files.read_text(),"".join(rows.splitlines(True)[:3]))
        self.assertEqual(self.sidecars.read_text(),"".join(rows.splitlines(True)[3:]))

    def test_split_rejects_cld_missing_duplicate_extra_or_malformed(self):
        rows=self.expected_rows(self.fixture())
        variants=[
            rows.replace("main.cvd\n","main.cld\n",1),
            rows.replace("daily.cvd\n","main.cvd\n",1),
            "".join(rows.splitlines(True)[:-1]),
            rows+rows.splitlines(True)[0],
            rows.replace("bytecode-9.cvd.sign","bytecode-9.cld.sign"),
            rows.replace("main-7.cvd.sign","main-foo.cvd.sign"),
            rows.replace("  daily.cvd"," daily.cvd"),
            rows.replace("\n","\r\n"),
        ]
        for bad in variants:
            with self.subTest(bad=bad[-100:]):
                self.snapshot.write_bytes(bad.encode())
                with self.assertRaises(qualification.PreparationError):
                    qualification.split_snapshot(self.snapshot,self.files,self.sidecars)
                self.assertFalse(self.files.exists())
                self.assertFalse(self.sidecars.exists())

    def frozen(self, volume, *, bad_signature=False, helper_hash=DETACHED_SHA):
        # Execute actual qualification shell text on benign synthetic files.
        # Retain actual helper hash verification; substitute ONLY native signature
        # invocation with synthetic output/status. No ClamAV proof credit.
        self.assertEqual(digest(DETACHED),DETACHED_SHA)
        sigtool=self.work/"fake-sigtool"
        sigtool.write_text("#!/bin/sh\nexit 0\n")
        sigtool.chmod(0o700)
        fake=self.work/"synthetic-signature-result.sh"
        fake.write_text("""#!/bin/sh
set -eu
test "$#" = 2
test "$BASE2_SYNTHETIC_SIGNATURE_FAIL" = 0
while read -r digest file; do
  version="$(head -c 512 "$file" | cut -d: -f3)"
  stem="$(basename "$file" .cvd)"
  sha256sum "$stem-$version.cvd.sign"
done
""")
        body=section("stage=definitions_frozen_detached_proof\n","stage=definitions_frozen_receipt\n")
        body=body.replace("/bin/sh /qualification-detached.sh","/bin/sh "+str(fake))
        body=body.replace("/qualification-detached.sh", str(DETACHED))
        body=body.replace("/usr/bin/sigtool",str(sigtool)).replace("/var/lib/clamav",str(volume))
        return subprocess.run(["/bin/sh","-ec",body,"sh","12345","1797811200",helper_hash],
                              env=dict(os.environ,BASE2_SYNTHETIC_SIGNATURE_FAIL="1" if bad_signature else "0"),
                              capture_output=True,text=True,timeout=10)

    def test_frozen_wrapper_exact_output_and_native_failure_blocks_all_rows(self):
        volume=self.fixture()
        result=self.frozen(volume)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(result.stdout,self.expected_rows(volume))
        failure=self.frozen(volume,bad_signature=True)
        self.assertNotEqual(failure.returncode,0)
        self.assertEqual(failure.stdout,"")
        mismatch=self.frozen(volume,helper_hash="0"*64)
        self.assertNotEqual(mismatch.returncode,0)
        self.assertEqual(mismatch.stdout,"")

    def test_frozen_wrapper_refuses_cld_symlink_missing_or_bad_header(self):
        volume=self.fixture()
        cld=volume/"daily.cld"
        cld.write_bytes(b"synthetic alternative")
        self.assertNotEqual(self.frozen(volume).returncode,0)
        cld.unlink()
        side=volume/"daily-8.cvd.sign"
        original=side.read_bytes()
        side.unlink()
        self.assertNotEqual(self.frozen(volume).returncode,0)
        target=self.work/"outside-side"
        target.write_bytes(original)
        side.symlink_to(target)
        self.assertNotEqual(self.frozen(volume).returncode,0)
        side.unlink()
        side.write_bytes(original)
        primary=volume/"main.cvd"
        original=primary.read_bytes()
        primary.unlink()
        target=self.work/"outside-cvd"
        target.write_bytes(original)
        primary.symlink_to(target)
        self.assertNotEqual(self.frozen(volume).returncode,0)
        primary.unlink()
        primary.write_text("ClamAV-VDB:date:not-a-version:synthetic")
        self.assertNotEqual(self.frozen(volume).returncode,0)

    def test_mounted_config_wrapper_checks_hash_before_updater(self):
        qualification.make_config(self.stock,self.config,self.receipt)
        updater=self.work/"fake-updater"
        updater.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
        updater.chmod(0o700)
        text=SCRIPT.read_text().split('d run -d --name "$name"',1)[1].split("stage=definitions_signed_freshness",1)[0]
        body=text.split('--entrypoint /bin/sh "$updater" -ec \'\n',1)[1].rsplit("\n  ' sh",1)[0]
        body=body.replace("/etc/clamav/freshclam-base2.conf",str(self.config))
        body=body.replace("/usr/bin/freshclam",str(updater))
        def invoke(expected):
            return subprocess.run(["/bin/sh","-ec",body,"sh",expected,"--daemon","--foreground"],
                                  capture_output=True,text=True,timeout=10)
        valid=invoke(qualification.QUALIFICATION_SHA256)
        self.assertEqual(valid.returncode,0,valid.stderr)
        self.assertEqual(valid.stdout.splitlines(),["--daemon","--foreground"])
        invalid=invoke("0"*64)
        self.assertNotEqual(invalid.returncode,0)
        self.assertEqual(invalid.stdout,"")
        self.assertIn("qualification config digest mismatch",invalid.stderr)

    def test_readability_body_requires_six_regular_inputs(self):
        volume=self.fixture()
        body=section("stage=definitions_decoder_uid_readable\n",'printf \'BASE2_MEDIA_HTTP_DEFINITIONS_VOLUME=')
        body=body.replace("/var/lib/clamav",str(volume))
        rows=self.expected_rows(volume)
        def invoke(value):
            return subprocess.run(["/bin/sh","-ec",body],input=value,capture_output=True,text=True,timeout=10)
        self.assertEqual(invoke(rows).returncode,0)
        self.assertNotEqual(invoke("".join(rows.splitlines(True)[:3])).returncode,0)
        (volume/"main-7.cvd.sign").unlink()
        self.assertNotEqual(invoke(rows).returncode,0)


if __name__ == "__main__":
    unittest.main()
