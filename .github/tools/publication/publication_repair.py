"""Opt-in evidence for the stock draft repair CLI in a trusted checkout."""
import sys
from pathlib import Path

HERE = Path(__file__).absolute().parent
TOOLS = HERE.parents[2] / "scripts/python"
for directory, name in ((HERE, "publication_supervisor"), (TOOLS, "pr_ci_repair"),
                        (TOOLS, "pr_ci_diagnostics")):
    path = directory / (name + ".py")
    if path.resolve() != path or not path.is_file():
        raise SystemExit("Repair module unavailable or indirect")
sys.path[:0] = [str(TOOLS), str(HERE)]
import pr_ci_repair as stock
import publication_supervisor as supervisor


def main():
    original = stock.run_git

    def observed(root, *args):
        if args[:1] != ("push",):
            return original(root, *args)
        argv = ("git", "-c", "core.hooksPath=/dev/null", *args)
        if not supervisor.m.observe_repair_push(root, argv):
            raise stock.StopRepair(
                "Push or receipt failed. Inspect the original attempt and remote head before any decision."
            )
        return ""

    stock.run_git = observed
    try:
        return stock.main()
    finally:
        stock.run_git = original


if __name__ == "__main__":
    raise SystemExit(main())
