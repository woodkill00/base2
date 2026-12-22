"""Fail closed on unreviewed GitHub Actions runner selectors."""
import sys
from pathlib import Path

import yaml

# Ubuntu 26.04 preserves the proven stock security-builder OS family.
EXCEPTIONS = {("security.yml", "sbom-scan"): "ubuntu-26.04"}
DEFAULT = "ubuntu-24.04"


class UniqueLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        if any(key.value == "<<" for key, _ in node.value):
            raise ValueError("YAML merge keys are not accepted in workflows")
        result = super().construct_mapping(node, deep=deep)
        if len(result) != len(node.value):
            raise ValueError("duplicate YAML key")
        return result


def check(root):
    files = sorted(set(root.glob("*.yml")) | set(root.glob("*.yaml")))
    if not files:
        return ["no workflows found"]
    errors = []
    for file in files:
        try:
            doc = yaml.load(file.read_text(encoding="utf-8"), Loader=UniqueLoader)
            jobs = doc.get("jobs")
            if not isinstance(jobs, dict) or not jobs:
                raise ValueError("missing or invalid jobs mapping")
            for name, job in jobs.items():
                if not isinstance(job, dict):
                    raise ValueError("invalid job mapping")
                if "uses" in job:
                    errors.append(f"{file.name}:{name}: reusable workflow needs explicit policy review")
                    continue
                want = EXCEPTIONS.get((file.name, name), DEFAULT)
                if job.get("runs-on") != want:
                    errors.append(f"{file.name}:{name}: requires literal runs-on: {want}")
        except (AttributeError, OSError, TypeError, ValueError, yaml.YAMLError) as exc:
            errors.append(f"{file.name}: cannot validate workflow ({type(exc).__name__})")
    return errors


if __name__ == "__main__":
    failures = check(Path(".github/workflows"))
    for error in failures:
        print(error, file=sys.stderr)
    sys.exit(int(bool(failures)))
