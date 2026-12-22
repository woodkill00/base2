from __future__ import annotations

import hashlib
import json
import re
import subprocess
from pathlib import Path

from scripts.python.media_reference_paths import expected_media_frame_name
from scripts.python.media_review_release_receipt import protected_receipt, reviewed_profile_files

ROOT = Path(__file__).resolve().parents[2]
FEATURE = ROOT / "specs/105-universal-media-library"
SNAPSHOTS = ROOT / "react-app/e2e/media/media-release.spec.ts-snapshots"


def reviewed_sequences(directory):
    """The continuous-media capture contract is separate from legacy page stills."""
    sequence_images = set()
    for path in sorted(directory.glob("sequence-*.json")):
        if path.name.endswith(".review.json"):
            continue
        manifest = json.loads(path.read_text())
        assert manifest["schemaVersion"] == 1
        scope = manifest["binding"]
        assert re.fullmatch(r"[a-z0-9-]{1,60}", scope["project"])
        assert re.fullmatch(r"media-(?:detail-(?:ready|pending|deleted|restored)|picker|library)", scope["state"])
        assert path.name.endswith(f"-{scope['project']}-linux.json")
        approval_path = path.with_suffix(".review.json")
        proof = approval_path.read_bytes()
        assert hashlib.sha256(proof).hexdigest() == manifest["review"]["recordSha256"]
        approval = json.loads(proof)
        assert approval["decision"] == "approved-sequence"
        assert (approval["sourceCommit"], approval["sourceTree"]) == (
            manifest["review"]["sourceCommit"], manifest["review"]["sourceTree"]
        )
        encoded = json.dumps(manifest["images"], sort_keys=True, separators=(",", ":")).encode()
        assert hashlib.sha256(encoded).hexdigest() == approval["imagesSha256"]
        assert 1 <= len(manifest["images"]) <= 64
        for entry in manifest["images"]:
            name = entry["name"]
            assert re.fullmatch(rf"sequence-{scope['state']}-(?:overview|[0-9]{{3}})\.png", name)
            assert re.fullmatch(r"[0-9a-f]{64}", entry["sha256"])
            file = directory / expected_media_frame_name(path, scope, name, entry["sha256"])
            assert not file.is_symlink() and file.is_file()
            assert hashlib.sha256(file.read_bytes()).hexdigest() == entry["sha256"]
            sequence_images.add(file.name)
    return sequence_images


def verify_sequence_metadata_changes(source, paths):
    """A legacy still approval does not prohibit separately approved metadata."""
    prefix = SNAPSHOTS.relative_to(ROOT).as_posix() + "/"
    allowed = re.compile(re.escape(prefix) + r"sequence-[a-z0-9-]+-linux(?:[.]review)?[.]json")
    pairs = set()
    for path in paths:
        assert allowed.fullmatch(path), f"visual review predates a media UI or proof change: {path}"
        pairs.add(path.removesuffix(".review.json") + ".json" if path.endswith(".review.json") else path)
    for name in pairs:
        sibling = name.removesuffix(".json") + ".review.json"
        assert name in paths and sibling in paths, "sequence metadata must change as an exact pair"
        historical = json.loads(subprocess.check_output(
            ["git", "show", f"{source}:{name}"], cwd=ROOT, timeout=10,
        ))
        manifest = json.loads((ROOT / name).read_text())
        # All original image hashes, pixel thresholds and geometry are fixed.
        binding = dict(manifest["binding"])
        digest = binding.pop("dependencyHash")
        assert re.fullmatch(r"[0-9a-f]{64}", digest)
        assert digest != historical["binding"]["dependencyHash"]
        assert binding == {key: value for key, value in historical["binding"].items() if key != "dependencyHash"}
        assert manifest["images"] == historical["images"]
        assert set(manifest) == set(historical)
        assert manifest["schemaVersion"] == historical["schemaVersion"]
        proof = json.loads((ROOT / sibling).read_text())
        encoded = json.dumps(manifest["binding"], sort_keys=True, separators=(",", ":")).encode()
        assert hashlib.sha256(encoded).hexdigest() == proof["bindingSha256"]
        commit, tree = proof["sourceCommit"], proof["sourceTree"]
        assert re.fullmatch(r"[0-9a-f]{40}", commit)
        assert re.fullmatch(r"[0-9a-f]{40}", tree)
        assert subprocess.check_output(
            ["git", "rev-parse", f"{commit}^{{tree}}"], cwd=ROOT, text=True, timeout=10,
        ).strip() == tree
        subprocess.run(["git", "merge-base", "--is-ancestor", commit, "HEAD"], cwd=ROOT, check=True, timeout=10)


def test_media_visual_review_is_schema_valid_exact_and_source_bound():
    schema = json.loads((ROOT / "shared/schemas/media-visual-review-v1.schema.json").read_text())
    review = json.loads((FEATURE / "visual-review.json").read_text())
    assert schema["additionalProperties"] is False
    assert set(review) == set(schema["required"])
    assert review["schemaVersion"] == schema["properties"]["schemaVersion"]["const"]
    assert re.fullmatch(schema["properties"]["sourceCommit"]["pattern"], review["sourceCommit"])
    expected_assertions = set(schema["properties"]["assertions"]["required"])
    assert set(review["assertions"]) == expected_assertions
    assert all(value == "pass" for value in review["assertions"].values())
    member_pattern = schema["properties"]["screenshots"]["items"]["pattern"]
    assert len(review["screenshots"]) == 24 == len(set(review["screenshots"]))
    assert all(re.fullmatch(member_pattern, member) for member in review["screenshots"])
    assert review["status"] == "accepted"
    assert review["screenshots"] == sorted(review["screenshots"])
    pngs = {path.name for path in SNAPSHOTS.glob("*.png")}
    static = {name for name in pngs if re.fullmatch(member_pattern, name)}
    assert static == set(review["screenshots"])
    assert pngs - static == reviewed_sequences(SNAPSHOTS), "unreviewed sequence reference inventory"
    subprocess.run(
        ["git", "cat-file", "-e", f'{review["sourceCommit"]}^{{commit}}'],
        cwd=ROOT,
        check=True,
    )
    subprocess.run(
        ["git", "merge-base", "--is-ancestor", review["sourceCommit"], "HEAD"],
        cwd=ROOT,
        check=True,
    )
    reviewed_surfaces = [
        "react-app/package-lock.json",
        "react-app/postcss.config.js",
        "react-app/tailwind.config.js",
        "react-app/src/index.css",
        "react-app/src/pages/MediaLibrary.jsx",
        "react-app/src/components/media/MediaPicker.jsx",
        "react-app/src/styles/media-library.css",
        "react-app/src/styles/experience.css",
        "react-app/src/App.css",
        "react-app/src/contexts/ThemeContext.js",
        "react-app/src/services/theme/persistence.ts",
        "react-app/src/components/glass/AppShell.tsx",
        "react-app/src/components/ReauthenticationNotice.jsx",
        "react-app/src/contexts/ReauthenticationNoticeContext.js",
        "react-app/src/contexts/AuthContext.js",
        "react-app/src/lib/apiClient.js",
        "react-app/src/lib/authSession.js",
        "react-app/src/components/glass/VolcanoLayout.jsx",
        "react-app/src/components/glass/volcano-layout.css",
        "react-app/src/components/home/HomeObsidianNavigation.jsx",
        "react-app/src/components/home/HomeFooter.jsx",
        "react-app/src/styles/home.css",
        "react-app/src/components/glass/unified-layout.css",
        "react-app/src/config/layoutPolicy.ts",
        "react-app/src/config/siteRuntime.ts",
        "react-app/src/config/generated/base2-obsidian.json",
        "react-app/src/components/glass/GlassButton.tsx",
        "react-app/src/components/glass/GlassCard.tsx",
        "react-app/src/components/glass/GlassHeader.tsx",
        "react-app/e2e/media/media-release.spec.ts",
        "react-app/playwright.media-release.config.mjs",
        "react-app/e2e/media/media-release.spec.ts-snapshots",
    ]
    changed = subprocess.check_output(
        ["git", "diff", "--name-only", "-z", review["sourceCommit"], "HEAD", "--", *reviewed_surfaces],
        cwd=ROOT,
        text=True,
        timeout=20,
    )
    changed_paths = set(filter(None, changed.split("\0")))
    seal = protected_receipt()
    if seal is not None:
        approved_paths = reviewed_profile_files(ROOT, seal)
        assert approved_paths <= changed_paths, "incomplete or stale Media proposal files"
        changed_paths -= approved_paths
    verify_sequence_metadata_changes(review["sourceCommit"], changed_paths)
    for diff_args in (["git", "diff", "--quiet"], ["git", "diff", "--cached", "--quiet"]):
        clean = subprocess.run(
            [*diff_args, "--", *reviewed_surfaces],
            cwd=ROOT,
            check=False,
        )
        assert clean.returncode == 0, "uncommitted media UI or proof change is not visually reviewed"
    for member in review["screenshots"]:
        committed = subprocess.run(
            ["git", "cat-file", "-e", f'{review["sourceCommit"]}:react-app/e2e/media/media-release.spec.ts-snapshots/{member}'],
            cwd=ROOT,
            check=False,
        )
        assert committed.returncode == 0, f"unbound screenshot: {member}"
