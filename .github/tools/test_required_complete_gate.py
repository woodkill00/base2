"""Contracts for required full-gate admission; kept outside render inputs."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import sys

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github/workflows/release-process-contract.yml"
OPTOUT = ROOT / ".github/workflows/ci-complete-gate.yml"
POLICY = ROOT / "scripts/config/complete-gate-v1.json"


def steps(path, job):
    return {s["id"]: s for s in yaml.safe_load(path.read_text())["jobs"][job]["steps"] if "id" in s}


def test_required_history_exports_only_verified_browser_source_identity():
    entry = (ROOT / ".github/tools/required_complete_gate_history.sh").read_text()
    binding = 'BASE2_REQUIRED_SOURCE_COMMIT="$head" BASE2_REQUIRED_SOURCE_TREE="$tree"'
    assert entry.count(binding) == 1
    assert entry.index('tree="$(git rev-parse HEAD^{tree})"') < entry.index(binding)
    assert entry.index(binding) < entry.index('bash --noprofile --norc')
    assert entry.index('git merge-base --is-ancestor "$base" "$head"') < entry.index(binding)


def test_new_workflow_has_eligible_unfiltered_verdict_and_keeps_native_execution():
    value = yaml.safe_load(WORKFLOW.read_text())
    events = value.get(True, value.get("on"))
    assert set(events) == {"pull_request", "merge_group", "push"}
    assert set(events["pull_request"]) == {"types", "branches"}
    assert events["pull_request"]["branches"] == ["main"]
    assert {"synchronize", "ready_for_review", "converted_to_draft"} <= set(events["pull_request"]["types"])
    assert events["merge_group"]["types"] == ["checks_requested"]
    assert value["permissions"] == {"contents": "read"}
    job = value["jobs"]["required-release-verdict"]
    assert job["name"] == "Base2 required full release verdict"
    assert job["if"] == "${{ always() && (github.event_name == 'pull_request' || github.event_name == 'merge_group') }}"
    assert job["needs"] == ["required-complete-execution"]
    assert " != success " in job["steps"][0]["run"]
    assert "paths" in events["push"]
    assert "github.event_name == 'pull_request'" in value["jobs"]["required-complete-execution"]["if"]
    assert len(job["steps"]) == 6
    assert "if" not in job["steps"][0] and "if" not in job["steps"][3]
    assert [step["name"] for step in job["steps"][-2:]] == [
        "Write job evidence receipt", "Retain job evidence receipt",
    ]
    assert "continue-on-error" not in WORKFLOW.read_text()
    assert "pull_request_target" not in WORKFLOW.read_text()
    native = steps(OPTOUT, "complete-gate")
    required = steps(WORKFLOW, "required-complete-execution")
    for key in ("python", "node", "dependencies", "browsers", "fonts", "images", "repetitions"):
        assert native[key] == required[key]
    assert required["gate"]["run"] == native["gate"]["run"] == "bash scripts/bash/complete-gate.sh"
    assert list(required).index("ancestry") < list(required).index("dependencies")
    assert list(required).index("media-approval") < list(required).index("visual-impact")
    assert list(required).index("visual-impact") < list(required).index("media-protected")
    assert list(required).index("media-protected") < list(required).index("dependencies")
    assert "visual_runner_coverage.py --head" in required["media-approval"]["run"]
    assert "steps.media-approval.outputs.ready" in required["visual-impact"]["env"]["ENFORCE_MEDIA_REFERENCES"]


@pytest.mark.parametrize("failure", [
    None, "wrong-head", "stale-base", "wrong-tree", "wrong-attempt", "wrong-run",
    "manifest-changed", "main-advanced", "remote-unavailable", "skipped", "receipt-missing", "missing-check", "duplicate",
    "required-false", "timed-out", "not-run", "bool-exit", "blocked", "gate-failed",
])
@pytest.mark.parametrize("event", ["pull_request", "merge_group"])
def test_actual_verdict_entrypoint_fails_closed(monkeypatch, tmp_path, failure, event):
    if event == "merge_group" and failure in {"main-advanced", "remote-unavailable"}:
        # GitHub supplies the frozen queue base; new live PR read is not the queue contract.
        failure = None
    value = yaml.safe_load(WORKFLOW.read_text())
    script = value["jobs"]["required-release-verdict"]["steps"][3]["run"].splitlines()
    assert script[0].endswith("<<'PY'") and script[-1] == "PY"
    source = "\n".join(script[1:-1])
    head, base, tree = "1" * 40, "2" * 40, "3" * 40
    raw = POLICY.read_bytes()
    rows = [{"id": row["id"], "required": True, "status": "passed", "exitCode": 0,
             "attempts": 1} for row in json.loads(raw)["checks"]]
    receipt = dict(schemaVersion=1, headCommit=head, baseCommit=base, sourceTree=tree,
                   githubRunId="12", githubRunAttempt=1, manifestSha256=hashlib.sha256(raw).hexdigest(),
                   gateStepOutcome="success", repetitionsStepOutcome="success", overallStatus="passed",
                   checks=rows, requiredChecks=134)
    changes = {
        "wrong-head": ("headCommit", base), "stale-base": ("baseCommit", head),
        "wrong-tree": ("sourceTree", base), "wrong-attempt": ("githubRunAttempt", 9),
        "wrong-run": ("githubRunId", "13"), "gate-failed": ("gateStepOutcome", "failure"),
    }
    if failure in changes:
        key, val = changes[failure]
        receipt[key] = val
    if failure == "missing-check":
        rows.pop()
    if failure == "duplicate":
        rows[-1] = rows[0]
    if failure in {"skipped", "timed-out", "not-run", "blocked"}:
        rows[0]["status"] = {"timed-out": "failed", "not-run": "not_run"}.get(failure, failure)
    if failure == "required-false":
        rows[0]["required"] = False
    if failure == "bool-exit":
        rows[0]["exitCode"] = False
    private = tmp_path / "required-release-verdict"
    private.mkdir()
    if failure != "receipt-missing":
        (private / "gate-summary.json").write_text(json.dumps(receipt))
    for k, v in dict(BASE_SHA=base, GITHUB_SHA=head, GITHUB_RUN_ID="12", GITHUB_RUN_ATTEMPT="1",
                     RUNNER_TEMP=str(tmp_path), GITHUB_EVENT_NAME=event).items():
        monkeypatch.setenv(k, v)

    # The inline verifier runs in a separate Python process. Only the fixed
    # Git commands listed here can return fixture data; no source is executed
    # in the test process and no actual remote is contacted.
    command_results = {
        ("ls-remote", "--exit-code", "origin", "refs/heads/main"):
            (2, "") if failure == "remote-unavailable"
            else (0, f"{head if failure == 'main-advanced' else base}\trefs/heads/main\n"),
        ("rev-parse", "HEAD"): (0, head),
        ("rev-parse", "HEAD^{tree}"): (0, tree),
        ("merge-base", "--is-ancestor", base, head): (0, ""),
        ("show", f"{base}:scripts/config/complete-gate-v1.json"): (0, raw.decode()),
        ("show", f"{head}:scripts/config/complete-gate-v1.json"):
            (0, raw.decode() if failure != "manifest-changed" else "{}"),
    }
    stub = tmp_path / "git"
    stub.write_text(
        f"#!{sys.executable}\n"
        "import sys\n"
        f"commands = {command_results!r}\n"
        "code, output = commands.get(tuple(sys.argv[1:]), (93, ''))\n"
        "sys.stdout.write(output)\n"
        "raise SystemExit(code)\n"
    )
    stub.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path), prepend=":")
    result = subprocess.run([sys.executable, "-"], input=source, text=True,
                            capture_output=True, cwd=tmp_path, check=False)
    if failure:
        assert result.returncode != 0
        assert "Required full release verdict failed" in result.stderr
    else:
        assert result.returncode == 0, result.stderr
        assert "Verified all 134 required checks passed" in result.stdout


@pytest.mark.parametrize("event", ["pull_request", "merge_group"])
def test_early_and_late_guards_check_real_git_history(monkeypatch, tmp_path, event):
    repo = tmp_path / "repo"
    repo.mkdir()
    def git(*args, cwd=repo):
        command = ["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.test",
                   "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", *args]
        return subprocess.check_output(command, cwd=cwd, text=True).strip()
    git("init", "-q", "-b", "main")
    approved = repo / "scripts/config/complete-gate-v1.json"
    approved.parent.mkdir(parents=True)
    raw = POLICY.read_bytes()
    approved.write_bytes(raw)
    git("add", "scripts/config/complete-gate-v1.json")
    git("commit", "-qm", "Base")
    base = git("rev-parse", "HEAD")
    git("switch", "-qc", "feature")
    git("commit", "-qm", "Feature", "--allow-empty")
    pr_head = git("rev-parse", "HEAD")
    git("switch", "-q", "main")
    git("merge", "-q", "--no-ff", "--no-edit", "feature")
    head = git("rev-parse", "HEAD")
    values = {
        "pull_request": {"pull_request": {"base": {"ref": "main", "sha": base},
                                        "head": {"sha": pr_head}, "title": "Fixture", "number": 1}},
        "merge_group": {"merge_group": {"base_ref": "refs/heads/main", "base_sha": base, "head_sha": head}},
    }
    event_path = tmp_path / "event.json"
    event_path.write_text(json.dumps(values[event]))
    for name, value in dict(BASE2_COVERAGE_BASE_SHA=base, GITHUB_SHA=head, GITHUB_EVENT_NAME=event,
                            GITHUB_EVENT_PATH=str(event_path), RUNNER_TEMP=str(tmp_path)).items():
        monkeypatch.setenv(name, value)
    helper = ROOT / ".github/tools/required_complete_gate_history.sh"
    succeed = subprocess.run(["bash", helper, "--preflight"], cwd=repo, capture_output=True, text=True)
    assert succeed.returncode == 0, succeed.stderr
    if event == "pull_request":
        remote = tmp_path / "remote.git"
        git("init", "-q", "--bare", str(remote))
        git("remote", "add", "origin", str(remote))
        git("push", "-q", "origin", f"{base}:refs/heads/main")
        parsed = yaml.safe_load(WORKFLOW.read_text())
        raw_step = parsed["jobs"]["required-release-verdict"]["steps"][3]["run"].splitlines()
        validator = "\n".join(raw_step[1:-1])
        receipt = tmp_path / "required-release-verdict/gate-summary.json"
        receipt.parent.mkdir()
        receipt.write_text(json.dumps(dict(
            schemaVersion=1, headCommit=head, baseCommit=base, sourceTree=git("rev-parse", "HEAD^{tree}"),
            githubRunId="12", githubRunAttempt=1, manifestSha256=hashlib.sha256(raw).hexdigest(),
            gateStepOutcome="success", repetitionsStepOutcome="success", overallStatus="passed",
            requiredChecks=134, checks=[dict(id=row["id"], required=True, status="passed", exitCode=0,
                                             attempts=1) for row in json.loads(raw)["checks"]],
        )))
        monkeypatch.setenv("GITHUB_RUN_ID", "12")
        monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "1")
        monkeypatch.setenv("BASE_SHA", base)
        good = subprocess.run([sys.executable, "-c", validator], cwd=repo, capture_output=True, text=True)
        assert good.returncode == 0, good.stderr
        git("push", "-q", "origin", f"{pr_head}:refs/heads/main")
        stale = subprocess.run([sys.executable, "-c", validator], cwd=repo, capture_output=True, text=True)
        assert stale.returncode != 0 and "main advanced" in stale.stderr
    step = tmp_path / "step.sh"
    step.write_text("exit 7\n")
    ran = subprocess.run(["bash", helper, step], cwd=repo, capture_output=True, text=True)
    assert ran.returncode == 7, ran.stderr
    step.write_text('printf "%s\\n" "$GITHUB_SHA" > .git/shallow\n')
    changed = subprocess.run(["bash", helper, step], cwd=repo, capture_output=True, text=True)
    assert changed.returncode != 0
    assert "history or source changed" in changed.stderr
    shallow = subprocess.run(["bash", helper, "--preflight"], cwd=repo, capture_output=True, text=True)
    assert shallow.returncode != 0
    assert "incomplete Git history" in shallow.stderr
