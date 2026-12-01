import concurrent.futures
import json
import os
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from scripts.python.create_base2_site import FactoryError
from scripts.python.site_wizard_runner import ROOT, WizardError, execute_generation
from scripts.python.validate_generated_site import validate


class SiteWizardRunnerTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name).resolve()
        self.commit = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
        ).strip()

    def job(self, profile="example-workshop"):
        return {
            "attempt_id": str(uuid.uuid4()),
            "profile_id": profile,
            "name": "Example Workshop",
            "description": "An example studio and design practice.",
            "theme": "volcanic",
            "modules": ["gallery", "forms"],
        }

    def run_job(self, job):
        return execute_generation(job, source_commit=self.commit, state_root=self.root)

    def site(self, job):
        return self.root / job["attempt_id"] / "site"

    def test_generation_exact_provenance_and_optional_module_closure(self):
        job = self.job()
        result = self.run_job(job)
        self.assertEqual(result["status"], "generated")
        self.assertEqual(result["source_commit"], self.commit)
        self.assertEqual(len(result["source_tree"]), 40)
        self.assertEqual(result["child_id"], "base2-child-example-workshop")
        self.assertNotIn(job["name"], str(result))
        site = self.site(job)
        provenance = json.loads((site / ".base2-provenance.json").read_text())
        self.assertTrue({"portfolio", "gallery", "forms", "media"} <= set(provenance["moduleInventory"]))
        self.assertEqual(provenance["childId"], result["child_id"])
        self.assertEqual(json.loads((site / "site-wizard-brand.json").read_text())["theme"], "volcanic")
        self.assertEqual(validate(site)["status"], "passed")
        self.assertFalse((site.parent / "profile.json").exists())

    def test_site_profile_is_selected_by_native_runtime_loaders(self):
        job = self.job("workshop-pilot")
        result = self.run_job(job)
        self.assertEqual(result["status"], "generated")
        site = self.site(job)
        profile = json.loads((site / "site_profiles/workshop-pilot.json").read_text())
        brand = json.loads((site / "site-wizard-brand.json").read_text())
        self.assertEqual(profile["name"], job["name"])
        self.assertEqual(profile["seo"]["indexing"], "deny")
        self.assertEqual(profile["domains"], [{"host": "workshop-pilot.test", "kind": "canonical"}])
        self.assertFalse(profile["analytics"]["enabled"])
        self.assertTrue(profile["contact"]["enabled"])
        self.assertEqual({nav["path"] for nav in profile["navigation"]}, {
            "/", "/portfolio", "/contact", "/gallery",
        })
        expected = {item["id"]: item["version"] for item in profile["modules"]}
        self.assertEqual(expected["media"], "2.1.0")
        self.assertEqual(expected["gallery"], "1.0.0")
        self.assertEqual(brand["runtime_profile"], job["profile_id"])
        env = {**os.environ, "SITE_PROFILE": job["profile_id"], "PYTHONDONTWRITEBYTECODE": "1"}
        runtime = subprocess.run(
            [sys.executable, "-c",
             "import json; from api.site_manifest import load_runtime_manifest as api;"
             "import runpy; django = runpy.run_path('django/project/site_manifest.py')['load_runtime_manifest'];"
             "print(json.dumps([api(), django()]))"],
            check=True, capture_output=True, text=True, cwd=site, env=env,
        )
        self.assertEqual(json.loads(runtime.stdout), [[profile, brand["runtime_profile_digest"]]] * 2)
        registry = (site / "react-app/src/config/generated/siteRegistry.ts").read_text()
        self.assertIn("from './workshop-pilot.json'", registry)
        for base in (ROOT / "site_profiles").glob("*.json"):
            committed = subprocess.check_output(
                ["git", "show", f"{self.commit}:site_profiles/{base.name}"], cwd=ROOT
            )
            self.assertEqual(committed, (site / "site_profiles" / base.name).read_bytes())

    def test_unselected_options_do_not_materialize_contact_or_gallery(self):
        job = {**self.job("base-portfolio"), "modules": []}
        self.assertEqual(self.run_job(job)["status"], "generated")
        profile = json.loads((self.site(job) / "site_profiles/base-portfolio.json").read_text())
        self.assertFalse(profile["contact"]["enabled"])
        self.assertFalse({"forms", "gallery"} & {item["id"] for item in profile["modules"]})
        self.assertFalse({"/contact", "/gallery"} & {nav["path"] for nav in profile["navigation"]})

    def test_existing_runtime_profile_cannot_be_overwritten(self):
        job = self.job("base2-obsidian")
        receipt = self.run_job(job)
        self.assertEqual(receipt["error_code"], "runtime_profile_failed")
        self.assertFalse(self.site(job).exists())
        self.assertEqual(self.run_job(job), receipt)

    def test_ignores_mutable_runner_catalog_and_seed(self):
        job = self.job()
        for target in (ROOT / "modules/gallery/module.json", ROOT / "factory_profiles/blog-portfolio.json"):
            data = target.read_bytes()
            self.addCleanup(target.write_bytes, data)
            target.write_text("{}")
        self.assertEqual(self.run_job(job)["status"], "generated")
        self.assertTrue((self.site(job) / "modules/gallery/module.json").is_file())
        self.assertEqual(validate(self.site(job))["status"], "passed")

    def test_simultaneous_distinct_children_and_canonical_replay(self):
        jobs = (self.job("example-one"), self.job("example-two"))
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            receipts = list(pool.map(self.run_job, jobs))
        self.assertEqual({item["status"] for item in receipts}, {"generated"})
        self.assertNotEqual(receipts[0]["child_id"], receipts[1]["child_id"])
        for job, receipt in zip(jobs, receipts):
            with patch("scripts.python.site_wizard_runner.generate", side_effect=AssertionError("replay regenerated")):
                self.assertEqual(self.run_job({**job, "modules": ["forms", "gallery"]}), receipt)
            self.assertTrue(self.site(job).is_dir())
        with self.assertRaisesRegex(WizardError, "^attempt_conflict$"):
            self.run_job({**jobs[0], "name": "Changed Workshop"})

    def test_distinct_attempt_cannot_reuse_same_child_identity(self):
        first, second = self.job(), self.job()
        self.assertEqual(self.run_job(first)["status"], "generated")
        conflict = self.run_job(second)
        self.assertEqual(conflict["error_code"], "child_identity_reserved")
        self.assertEqual(self.run_job(second), conflict)
        self.assertFalse(self.site(second).exists())
        self.assertTrue(self.site(first).is_dir())

    def test_redacted_failure_does_not_clean_other_attempt(self):
        first, second = self.job("example-existing"), self.job("example-second")
        self.assertEqual(self.run_job(first)["status"], "generated")
        with patch("scripts.python.site_wizard_runner.generate", side_effect=FactoryError("private transient text")):
            receipt = self.run_job(second)
        self.assertEqual(receipt["error_code"], "generation_failed")
        self.assertNotIn("private transient text", str(receipt))
        self.assertFalse(self.site(second).exists())
        self.assertTrue(self.site(first).exists())
        self.assertEqual(self.run_job(second), receipt)

    def test_invalid_job_fields_do_not_create_attempt(self):
        for mutation in [
            {"extra": "not allowed"}, {"profile_id": "../unrelated"},
            {"modules": ["booking"]}, {"modules": [None]}, {"theme": []},
            {"description": "contains\na newline"},
        ]:
            with self.subTest(mutation=mutation), self.assertRaises(WizardError):
                self.run_job({**self.job(), **mutation})
        self.assertEqual(list(self.root.iterdir()), [])

    @unittest.skipUnless(os.name == "posix", "checks Unix directory modes")
    def test_rejects_shared_root_and_linked_attempt(self):
        job = self.job()
        self.root.chmod(0o755)
        with self.assertRaisesRegex(WizardError, "unsafe_state_permissions"):
            self.run_job(job)
        self.root.chmod(0o700)
        sibling = self.root / "sibling"
        sibling.mkdir()
        (self.root / job["attempt_id"]).symlink_to(sibling, target_is_directory=True)
        with self.assertRaisesRegex(WizardError, "unsafe_state_directory"):
            self.run_job(job)
        self.assertTrue(sibling.is_dir())

    def test_cli_equal_to_callable_uses_local_config_and_redacts_invalid(self):
        job = self.job()
        command = [sys.executable, "scripts/python/site_wizard_runner.py"]
        env = {**os.environ, "BASE2_WIZARD_SOURCE_COMMIT": self.commit,
               "BASE2_WIZARD_STATE_ROOT": str(self.root)}
        result = subprocess.run(command, input=json.dumps(job), text=True, capture_output=True,
                                cwd=ROOT, env=env, check=True)
        self.assertEqual(json.loads(result.stdout), self.run_job(job))
        bad = subprocess.run(command, input='{"a":"private","a":"duplicate"}', text=True,
                             capture_output=True, cwd=ROOT, env=env, check=False)
        self.assertEqual(bad.returncode, 2)
        self.assertEqual(json.loads(bad.stdout), {"error_code": "invalid_request"})
        self.assertEqual(bad.stderr, "")


if __name__ == "__main__":
    unittest.main()
