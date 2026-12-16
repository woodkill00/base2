from contextlib import redirect_stderr, redirect_stdout
import io
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import required_visual_failure_details as details
from required_visual_failure_details import CHECKS, marker_counts, project, verified_read
from scripts.python.run_complete_gate import run_gate


class VisualFailureDetailsTests(unittest.TestCase):
    def test_exact_project_omits_raw_log_and_rejects_wrong_attempt(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            def git(*args):
                return subprocess.check_output(
                    ["git", *args], cwd=root, text=True, stderr=subprocess.PIPE).strip()
            git("init", "-q")
            git("-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                "commit", "--allow-empty", "-qm", "fixture")
            head, tree = git("rev-parse", "HEAD"), git("rev-parse", "HEAD^{tree}")
            out = root / ".artifacts" / "complete-gate" / "fixture"
            manifest = {"schemaVersion": 1, "checks": [
                {"id": key, "command": [sys.executable, "-c",
                    "print('invalid-reference-set confidential-fixture'); raise SystemExit(1)"],
                 "required": True, "timeoutSeconds": 10, "requiredTools": [],
                 "dependsOn": []} for key in CHECKS]}
            result = run_gate(manifest, root, out, source_commit=head)
            safe = root / "public"
            safe.mkdir()
            (safe / "gate-summary.json").write_text(json.dumps(
                {"headCommit": head, "sourceTree": tree, "githubRunId": "123",
                 "githubRunAttempt": 2, "checks": result["checks"]}))
            with patch.dict(os.environ, {"GITHUB_RUN_ID": "123", "GITHUB_RUN_ATTEMPT": "2"}):
                report = project(root, safe)
                self.assertEqual([r["markers"] for r in report["checks"]],
                                 [{"invalid-reference-set": 1}] * len(CHECKS))
                self.assertNotIn("confidential-fixture", json.dumps(report))
                self.assertEqual(report["githubRunAttempt"], 2)
            with patch.dict(os.environ, {"GITHUB_RUN_ID": "123", "GITHUB_RUN_ATTEMPT": "3"}):
                with self.assertRaises(ValueError):
                    project(root, safe)

    def test_fixed_markers_and_bounded_content(self):
        self.assertEqual(marker_counts(b"invalid-reference-set invalid-reference-set arbitrary"),
                         {"invalid-reference-set": 2})
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "log"
            path.write_bytes(b"fixed")
            self.assertEqual(verified_read(path, hashlib.sha256(b"fixed").hexdigest(), 5), b"fixed")
            with self.assertRaises(ValueError):
                verified_read(path, "0" * 64, 5)
            with self.assertRaises(ValueError):
                verified_read(path, None, 4)


class MediaReportTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = self.root = Path(temp.name).resolve()

        def git(*args):
            return subprocess.check_output(["git", *args], cwd=root, text=True).strip()

        git("init", "-q")
        git("-c", "user.name=Test", "-c", "user.email=test@example.invalid",
            "commit", "--allow-empty", "-qm", "fixture")
        head, tree = git("rev-parse", "HEAD"), git("rev-parse", "HEAD^{tree}")
        self.safe = root / "complete-gate-evidence"
        self.safe.mkdir()
        self.out = root / "react-app/test-results"
        self.out.mkdir(parents=True)
        text = "".join(
            f"invalid-reference-set\nSequence media-picker {frame % 12:03d} needs an independently approved reference\n"
            for frame in range(127)
        )
        text += ("Authorization: tenant-secret\nhttps://tenant.invalid/"
                 "\n137 pixels (ratio 0.03 of all image pixels) are different.")
        manifest = {"schemaVersion": 1, "checks": [
            {"id": key, "command": [sys.executable, "-c", f"print({text!r}); raise SystemExit(7)"],
             "required": True, "timeoutSeconds": 10, "requiredTools": [],
             "dependsOn": []} for key in details.CHECKS]}
        result = run_gate(manifest, root, root / ".artifacts/complete-gate/fixture", source_commit=head)
        (self.safe / "gate-summary.json").write_text(json.dumps(
            {"headCommit": head, "sourceTree": tree, "githubRunId": "123",
             "githubRunAttempt": 2, "checks": result["checks"]}))
        self.binding = dict(project="chromium-desktop", state="media-picker", test="tenant-secret",
                            route="https://tenant.invalid/", target="dialog", routeStateHash="a"*64,
                            environmentHash="b"*64, fixtureVersion="synthetic-v1", dependencyHash="c"*64,
                            geometryVersion=1, pixelPolicy={}, schedule=[])
        self.name = details.MEDIA_ROOT + "media-picker"
        self.suffix = "-chromium-desktop-linux.json"
        self.default = self.name + self.suffix
        self.alternate = self.name + "-env-" + "b"*64 + self.suffix
        self.row = dict(kind="sequence-comparison", schemaVersion=1, complete=True, sourceCommit=head,
                        sourceTree=tree, runId="123", attempt="2", binding=self.binding,
                        manifestError="invalid-reference-set", referenceManifest=self.alternate,
                        results=[], referenceManifestSha256=None)

    def write(self, number, **updates):
        (self.out / f"sequence-{number}.json").write_text(json.dumps(dict(self.row, **updates)))

    def report(self, markdown=True):
        summary = self.root / "summary.md"
        with patch.dict(os.environ, {"GITHUB_RUN_ID": "123", "GITHUB_RUN_ATTEMPT": "2",
                                     "RUNNER_TEMP": str(self.root), "GITHUB_STEP_SUMMARY": str(summary)}):
            with patch.object(Path, "cwd", return_value=self.root), redirect_stdout(io.StringIO()) as stdout:
                details.main()
        raw = (self.safe / "visual-failure-detail.json").read_text()
        for token in ("tenant-secret", "https://", "Authorization", str(self.root)):
            self.assertNotIn(token, raw + (summary.read_text() if markdown else "") + stdout.getvalue())
        report = json.loads(raw)
        media, = [r for r in report["checks"] if r["id"] == details.MEDIA]
        self.assertEqual(report["mediaReferenceEvidence"]["bindings"], media["mediaEvidence"]["referenceBindings"])
        self.assertEqual((media["status"], media["exitCode"]), ("failed", 7))
        self.assertIn("exit=7", stdout.getvalue())
        self.assertTrue(media["mediaEvidence"]["firstRejectionUnavailable"])
        return media

    def test_exact_alternate_stale_despite_current_default(self):
        for name, fingerprint in [(self.default, "c"*64), (self.alternate, "d"*64)]:
            path = self.root / "react-app" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"binding": dict(self.binding, dependencyHash=fingerprint)}))
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        self.write(1, referenceManifestSha256=sha)
        evidence = self.report()["mediaEvidence"]
        row, = evidence["observations"]
        self.assertEqual((row["signal"], row["basis"], row["reference"]),
                         ("dependency-fingerprint-changed", "exact-environment", sha))
        self.assertIn("dependency-fingerprint-changed", (self.root / "summary.md").read_text())

    def test_reference_binding_evidence_keeps_hashes_without_raw_binding(self):
        expected_path = self.root / "react-app" / self.default
        expected_path.parent.mkdir(parents=True)
        expected = dict(self.binding, environmentHash="f" * 64, dependencyHash="d" * 64)
        expected_path.write_text(json.dumps({"binding": expected}))
        digest = hashlib.sha256(expected_path.read_bytes()).hexdigest()
        frame = {"label": "003", "status": "invalid-reference-set",
                 "actual": {"file": "tenant-secret", "sha256": "2" * 64}}
        self.write(1, referenceManifest=self.default, referenceManifestSha256=digest, results=[frame])
        evidence = self.report()["mediaEvidence"]
        binding, = evidence["referenceBindings"]
        self.assertEqual(binding["differingFields"], ["dependencyHash", "environmentHash"])
        self.assertEqual(binding["referenceManifestSha256"], digest)
        self.assertEqual(binding["environmentHash"], "b" * 64)
        self.assertEqual(binding["frames"], [{"label": "003", "status": "invalid-reference-set", "actualSha256": "2" * 64}])
        self.assertNotIn("tenant-secret", json.dumps(binding))
        self.assertEqual(len(binding["actualBindingSha256"]), 64)

    def test_reference_binding_rejects_duplicate_frames_and_modified_reference(self):
        expected_path = self.root / "react-app" / self.default
        expected_path.parent.mkdir(parents=True)
        expected_path.write_text(json.dumps({"binding": dict(self.binding, environmentHash="f" * 64)}))
        digest = hashlib.sha256(expected_path.read_bytes()).hexdigest()
        frame = {"label": "003", "status": "invalid-reference-set", "actual": {"sha256": "2" * 64}}
        self.write(1, referenceManifest=self.default, referenceManifestSha256=digest, results=[frame, frame])
        self.write(2, referenceManifest=self.default, referenceManifestSha256="e" * 64, results=[frame])
        evidence = self.report()["mediaEvidence"]
        self.assertEqual(evidence["referenceBindings"], [])
        self.assertEqual(evidence["referenceBindingsUnavailable"], 2)

    def test_unrelated_or_invalid_receipts_do_not_explain_log(self):
        self.write(1, attempt="1")
        self.write(2, referenceManifest=details.MEDIA_ROOT+"tenant-secret-linux.json")
        self.write(3, binding=dict(self.binding, environmentHash="e"*64))
        self.write(4, manifestError=None, referenceManifestSha256="e"*64, results=[{"status": "matched"}])
        media = self.report()
        evidence = media["mediaEvidence"]
        self.assertEqual(evidence["invalidReceipts"], 2)
        self.assertEqual(evidence["logCaseHints"], ["media-picker"])
        self.assertTrue(evidence["failureReceiptUnavailable"])
        self.assertFalse(evidence["receiptTruncated"])
        self.assertEqual(media["markers"]["pixel-difference"], 1)

    def test_missing_and_comparison_distinct(self):
        self.write(1, manifestError="missing-reference-set", referenceManifest=self.default)
        self.write(2, manifestError=None, referenceManifest=self.default,
                   referenceManifestSha256="e"*64, results=[{"status": "mismatch"}])
        rows = self.report()["mediaEvidence"]["observations"]
        self.assertEqual([(r["stage"], r["signal"]) for r in rows],
                         [("selection", "missing-reference-set"), ("comparison", "snapshot-mismatch")])

    def test_truncation_is_independent_of_gate_exit(self):
        for i in range(65):
            self.write(i, manifestError="missing-reference-set", referenceManifest=self.default)
        evidence = self.report()["mediaEvidence"]
        self.assertTrue(evidence["receiptTruncated"])
        self.assertEqual(len(evidence["observations"]), 64)
        self.assertFalse(evidence["failureReceiptUnavailable"])

    def test_no_receipts(self):
        evidence = self.report()["mediaEvidence"]
        self.assertTrue(evidence["failureReceiptUnavailable"])
        self.assertFalse(evidence["logUnavailable"])
        self.assertIn("reference=unavailable", (self.root / "summary.md").read_text())

    def test_summary_failure_keeps_verified_json(self):
        with patch.object(details, "open", create=True, side_effect=OSError("tenant-secret")), redirect_stderr(io.StringIO()) as err:
            self.report(markdown=False)
        self.assertEqual(err.getvalue().strip(), "Media Markdown summary unavailable")

    def test_repeated_frames_and_shared_state_do_not_identify_a_reference(self):
        # Different projects can log the same sequence name. Neither passing
        # receipt identifies the failing frame, even when one used an alternate.
        for i, project in enumerate(("chromium-desktop", "chromium-compact")):
            name = self.alternate if i == 0 else self.name + "-chromium-compact-linux.json"
            self.write(i, binding=dict(self.binding, project=project), referenceManifest=name,
                       manifestError=None, referenceManifestSha256="e"*64, results=[{"status": "matched"}])
        media = self.report()
        self.assertEqual(media["markers"]["invalid-reference-set"], 127)
        evidence = media["mediaEvidence"]
        self.assertEqual(evidence["logCaseHints"], ["media-picker"])
        self.assertEqual(evidence["observations"], [])
        self.assertTrue(evidence["failureReceiptUnavailable"])
        summary = (self.root / "summary.md").read_text()
        self.assertNotIn("chromium-", summary)
        self.assertNotIn("basis=", summary)
        self.assertIn("reference=unavailable", summary)




class AdjacentFirstAttemptTest(unittest.TestCase):
    def test_bound_first_attempt_is_not_replaced_by_later_log(self):
        from required_visual_failure_details import adjacent_first_attempt
        header = ("1) [chromium-desktop] /e2e/workspace/workspace-release.spec.ts:91:2 "
                  + chr(0x203a) + " private title\n").encode()
        args = dict(source="a"*40, tree="b"*40, run="17", attempt=1)
        read = lambda raw: adjacent_first_attempt(raw, "workspace-visual-release", **args)
        first = b"=== attempt 1 exit 1 ===\n"
        later = b"=== attempt 2 exit 1 ===\n"
        row = read(first + header + b"invalid-reference-set\n" + later + header + b"toHaveScreenshot\n")
        self.assertEqual((row["cause"],row["wrapperExit"],row["case"]["line"]),("sequence-binding",1,91))
        self.assertEqual((row["sourceCommit"],row["runAttempt"]),("a"*40,1))
        self.assertNotIn("private title", str(row))
        self.assertNotIn("nativeExit", row)
        self.assertEqual(read(first + header + b"all 196 frames matched\ntoHaveScreenshot\n")["cause"],
                         "still-image-assertion")
        self.assertEqual(read(first + b"all 196 frames matched\n" + later + header + b"toHaveScreenshot\n")["cause"],
                         "first-native-cause-unavailable")
        self.assertEqual(read(b"=== attempt 1 timeout after 10 seconds ===\n")["cause"],"dispatcher-timeout")
        self.assertEqual(read(None)["cause"],"first-native-cause-unavailable")

if __name__ == "__main__":
    unittest.main()
