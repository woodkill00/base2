"""Synthetic SBOM provenance regressions for the pinned Syft import boundary.

No scanner, container, external artifacts or private fixture data. The actual
supplemental bytes are hash-bound in each case, so source mutations must fail
the helper provenance check rather than just the file hash check.
"""
import contextlib
import copy
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest

from api.tests import media_inspector_alpine_inventory as inventory


PURL = "pkg:generic/base2-mediainfo-opus-batch@1"
NAME = "base2-mediainfo-opus-batch"
CATALOGER = "syft:package:foundBy"
LOCATION = "syft:location:0:path"


def helper(doc):
    return next(item for item in doc["components"] if item.get("purl") == PURL)


def prop(doc, name):
    return next(item for item in helper(doc)["properties"] if item["name"] == name)


def remove_helper(doc):
    doc["components"].remove(helper(doc))


def duplicate_helper(doc):
    doc["components"].append(copy.deepcopy(helper(doc)))


def alternate_helper(doc):
    row = copy.deepcopy(helper(doc))
    row["purl"] = "pkg:generic/alternate@1"
    doc["components"].append(row)


def file_row(doc):
    return next(item for item in doc["components"]
                if item.get("type") == "file" and item.get("name") == str(inventory.BOM))


class OpusBatchProvenanceTest(unittest.TestCase):
    def setUp(self):
        self.lock = {
            "apks": [{"name": "opusfile", "version": "0.12-r6"}],
            "mediaInfo": {"version": "26.10-r1"},
            "pythonVersion": "3.15.2",
            "opusBatch": {
                "name": NAME, "version": "1",
                "libraryPath": "/usr/lib/base2-mediainfo-opus-batch.so",
                "libraryBytes": 13560, "librarySha256": "a" * 64,
                "sourceSha256": "b" * 64,
                "toolchainElf": {
                    "/usr/bin/gcc": "c" * 64,
                    "/usr/libexec/gcc/x86_64-alpine-linux-musl/15.2.0/cc1": "d" * 64,
                    "/usr/bin/as": "e" * 64,
                    "/usr/bin/ld": "f" * 64,
                },
            },
        }
        self.raw = {"components": [
            {"name": "opusfile", "version": "0.12-r6", "type": "library",
             "purl": "pkg:apk/alpine/opusfile@0.12-r6"},
            {"name": "python3.15", "version": "3.15.2", "type": "application",
             "purl": "pkg:generic/python@3.15.2"},
        ]}
        self.supplemental = {"components": [
            inventory.component("mediainfo", "26.10", vendor="mediaarea"),
            inventory.component(NAME, "1",
                                properties=inventory.opus_batch_properties(self.lock["opusBatch"])),
        ]}
        # Model the pinned Syft export: identity and import provenance survive,
        # custom supplemental properties do not. Repeated CPE properties are
        # legitimate in Syft, unlike duplicate identity/location claims.
        self.enriched = {"components": copy.deepcopy(self.raw["components"]) + [
            copy.deepcopy(self.supplemental["components"][0]),
            {"name": NAME, "version": "1", "type": "library", "purl": PURL,
             "properties": [
                 {"name": CATALOGER, "value": "sbom-cataloger"},
                 {"name": "syft:cpe23", "value": "first"},
                 {"name": "syft:cpe23", "value": "second"},
                 {"name": LOCATION, "value": str(inventory.BOM)},
             ]},
            {"name": str(inventory.BOM), "type": "file", "hashes": []},
        ]}

    def _verify(self, *, mutate_source=None, mutate_enriched=None):
        source = copy.deepcopy(self.supplemental)
        enriched = copy.deepcopy(self.enriched)
        if mutate_source:
            mutate_source(source)
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            src = directory / "supplemental.json"
            src.write_text(json.dumps(source, sort_keys=True) + "\n")
            # Rebind every source mutation to its exact new file bytes.
            # This tests the property binder independently of the SHA guard.
            file_row(enriched)["hashes"] = [{
                "alg": "SHA-256",
                "content": hashlib.sha256(src.read_bytes()).hexdigest(),
            }]
            if mutate_enriched:
                mutate_enriched(enriched)
            raw, final, lock = (directory / f"{name}.json"
                                for name in ("raw", "enriched", "lock"))
            for path, value in ((raw, self.raw), (final, enriched), (lock, self.lock)):
                path.write_text(json.dumps(value, sort_keys=True) + "\n")
            with contextlib.redirect_stdout(io.StringIO()):
                inventory.verify(raw, final, src, lock)

    def test_syft_cataloged_identity_preserves_bound_source_evidence(self):
        self.assertNotIn("base2:source:sha256",
                         [p["name"] for p in helper(self.enriched)["properties"]])
        self._verify()

    def test_supplemental_requires_exact_unique_helper_identity_and_properties(self):
        cases = [
            ("missing", remove_helper, "supplemental Opus batch helper"),
            ("duplicate", duplicate_helper, "supplemental Opus batch helper"),
            ("alternate", alternate_helper, "supplemental Opus batch helper"),
            ("version", lambda d: helper(d).__setitem__("version", "2"), "supplemental Opus batch helper"),
            ("type", lambda d: helper(d).__setitem__("type", "application"), "supplemental Opus batch helper"),
            ("reference", lambda d: helper(d).__setitem__("bom-ref", "wrong"), "supplemental Opus batch reference"),
            ("wrong-hash", lambda d: helper(d)["properties"][0].__setitem__("value", "0" * 64), "helper provenance"),
            ("duplicate-extra", lambda d: helper(d)["properties"].append(copy.deepcopy(helper(d)["properties"][0])), "helper provenance"),
            ("duplicate-replacement", lambda d: helper(d)["properties"].__setitem__(1, copy.deepcopy(helper(d)["properties"][0])), "Duplicate or malformed"),
            ("missing-property", lambda d: helper(d)["properties"].pop(), "helper provenance"),
            ("extra-property", lambda d: helper(d)["properties"].append({"name": "extra", "value": "bad"}), "helper provenance"),
            ("malformed-property", lambda d: helper(d)["properties"][0].__setitem__("extra", "bad"), "Duplicate or malformed"),
        ]
        for label, change, expected in cases:
            with self.subTest(case=label), self.assertRaisesRegex(AssertionError, expected):
                self._verify(mutate_source=change)

    def test_enriched_requires_unique_import_identity_cataloger_and_location(self):
        cases = [
            ("missing", remove_helper, "source-identified Opus batch helper"),
            ("duplicate", duplicate_helper, "source-identified Opus batch helper"),
            ("alternate", alternate_helper, "source-identified Opus batch helper"),
            ("name", lambda d: helper(d).__setitem__("name", "wrong"), "source-identified Opus batch helper"),
            ("version", lambda d: helper(d).__setitem__("version", "2"), "source-identified Opus batch helper"),
            ("type", lambda d: helper(d).__setitem__("type", "application"), "source-identified Opus batch helper"),
            ("cataloger-wrong", lambda d: prop(d, CATALOGER).__setitem__("value", "other"), "batch cataloger"),
            ("cataloger-duplicate", lambda d: helper(d)["properties"].append(copy.deepcopy(prop(d, CATALOGER))), "batch cataloger"),
            ("cataloger-missing", lambda d: helper(d)["properties"].remove(prop(d, CATALOGER)), "batch cataloger"),
            ("location-wrong", lambda d: prop(d, LOCATION).__setitem__("value", "/wrong"), "batch SBOM location"),
            ("location-duplicate", lambda d: helper(d)["properties"].append(copy.deepcopy(prop(d, LOCATION))), "batch SBOM location"),
            ("location-alternate", lambda d: helper(d)["properties"].append({"name": "syft:location:1:path", "value": "/wrong"}), "batch SBOM location"),
            ("location-missing", lambda d: helper(d)["properties"].remove(prop(d, LOCATION)), "batch SBOM location"),
        ]
        for label, change, expected in cases:
            with self.subTest(case=label), self.assertRaisesRegex(AssertionError, expected):
                self._verify(mutate_enriched=change)

    def test_existing_supplemental_sha_binding_still_required(self):
        with self.assertRaisesRegex(AssertionError, "Supplemental provenance file is not bound"):
            self._verify(mutate_enriched=lambda d: file_row(d).__setitem__("hashes", []))


if __name__ == "__main__":
    unittest.main()
