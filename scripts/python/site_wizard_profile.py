"""Translate one generated portfolio child into its canonical local runtime profile."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from scripts.python.module_registry import ModuleRegistry
from scripts.python.site_manifest import validate_manifest

CATALOG_FILE = Path("shared/config/module-catalog.json")
BRANDS = {"obsidian": "/base2-mark.svg", "volcanic": "/assets/ember-mark.svg"}
RUNTIME_TARGETS = (
    Path("api/site_profiles"),
    Path("django/site_profiles"),
    Path("react-app/src/config/generated"),
)
# Only these already-selected built-in modules differ from the historic runtime catalog.
CATALOG_EXTENSIONS = {
    "media": ("2.1.0", ["content-workspace"]),
    "gallery": ("1.0.0", ["media"]),
}


class WizardProfileError(ValueError):
    """Invalid generated profile or inconsistent build output."""


def _read(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _write(path: Path, value: Any, *, replace: bool = False) -> None:
    with path.open("w" if replace else "x", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False) + "\n")


def _runtime_inventory(child: Path, selected: list[str]) -> list[dict[str, Any]]:
    catalogue = _read(child / CATALOG_FILE)
    installed = {
        module_id: _read(child / "modules" / module_id / "module.json")
        for module_id in selected
    }
    plan = ModuleRegistry(list(installed.values())).install_plan()
    if [item["id"] for item in plan] != selected:
        raise WizardProfileError("inconsistent_child_inventory")

    catalog_modules = catalogue["modules"]
    changed = False
    for module_id, manifest in installed.items():
        version = manifest["version"]
        entry = catalog_modules.get(module_id)
        if entry is not None and version in entry["versions"]:
            continue
        if CATALOG_EXTENSIONS.get(module_id) != (version, manifest["dependencies"]):
            raise WizardProfileError("runtime_module_unavailable")
        if entry is None:
            catalog_modules[module_id] = {
                "versions": [version], "requires": list(manifest["dependencies"]),
            }
        else:
            if entry["requires"] != manifest["dependencies"]:
                raise WizardProfileError("inconsistent_runtime_dependencies")
            entry["versions"].append(version)
        changed = True
    if changed:
        _write(child / CATALOG_FILE, catalogue, replace=True)
    return [{"id": module_id, "version": installed[module_id]["version"], "enabled": True}
            for module_id in selected]


def _run_compiler(child: Path, *args: str) -> dict[str, Any]:
    # Run only the compiler from the trusted, exact commit selected by the local
    # operator. Neither the job payload nor a site profile can specify a command.
    env = {"PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1"}
    if "SYSTEMROOT" in os.environ:
        env["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
    completed = subprocess.run(
        [sys.executable, str(child / "scripts/python/generate_site_profiles.py"), *args],
        cwd=child, capture_output=True, check=True, timeout=30, env=env,
    )
    return json.loads(completed.stdout)["profiles"]


def materialize_runtime_profile(
    child: Path, *, job: dict[str, Any], provenance: dict[str, Any]
) -> None:
    """Compile the new child profile using the child's exact compiler and catalog.

    The caller owns a private child directory and must remove partial output on failure.
    Other profiles are read to preserve the existing registry but are not edited.
    """
    profile_id = job["profile_id"]
    profile_path = child / "site_profiles" / f"{profile_id}.json"
    if profile_path.exists() or profile_path.is_symlink():
        raise WizardProfileError("runtime_profile_conflict")
    gallery, contact = "gallery" in job["modules"], "forms" in job["modules"]
    name, description = job["name"], job["description"]
    logo = BRANDS[job["theme"]]
    if not (child / "react-app/public" / logo[1:]).is_file():
        raise WizardProfileError("runtime_brand_unavailable")
    selected = provenance["moduleInventory"]
    runtime = {
        "schemaVersion": 1,
        "siteId": profile_id, "slug": profile_id, "name": name,
        "domains": [{"host": f"{profile_id}.test", "kind": "canonical"}],
        "brand": {"theme": job["theme"], "logo": logo, "voice": description},
        "navigation": [
            {"label": "Home", "path": "/"},
            {"label": "Portfolio", "path": "/portfolio", "module": "portfolio"},
            *([{"label": "Gallery", "path": "/gallery", "module": "gallery"}] if gallery else []),
            *([{"label": "Contact", "path": "/contact", "module": "forms"}] if contact else []),
        ],
        "seo": {
            "titleTemplate": "%s · " + name.replace("%s", "％s"),
            "description": description[:320],
            "indexing": "deny",
        },
        "legal": {"privacyPath": "/privacy", "termsPath": "/terms", "accessibilityPath": "/accessibility"},
        "locales": ["en"], "defaultLocale": "en", "consent": {"mode": "essential-only"},
        "analytics": {"enabled": False, "provider": "none"},
        "contact": {"enabled": contact, "retentionDays": 30},
        "media": {"maxBytes": 10485760, "allowedTypes": ["image/jpeg", "image/png", "image/webp"]},
        "search": {"enabled": False},
        "modules": _runtime_inventory(child, selected),
        "operationsProfile": "local",
        "previewPolicy": {"ttlMinutes": 60, "idleAction": "destroy"},
    }
    validated = validate_manifest(runtime, catalog_path=child / CATALOG_FILE)
    _write(profile_path, validated)
    expected = hashlib.sha256(
        json.dumps(validated, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    ).hexdigest()
    compiled = _run_compiler(child)
    if compiled.get(profile_id) != expected or compiled != _run_compiler(child, "--check"):
        raise WizardProfileError("runtime_profile_digest_mismatch")
    for target in RUNTIME_TARGETS:
        if _read(child / target / f"{profile_id}.json") != validated:
            raise WizardProfileError("runtime_profile_output_mismatch")
        if _read(child / target / "index.json")["profiles"].get(profile_id) != expected:
            raise WizardProfileError("runtime_profile_index_mismatch")
    _write(child / "site-wizard-brand.json", {
        "schema_version": 1, "theme": job["theme"],
        "runtime_profile": profile_id, "runtime_profile_digest": expected,
    })
    provenance["transformations"].append("compile-wizard-runtime-profile")
    _write(child / ".base2-provenance.json", provenance, replace=True)
