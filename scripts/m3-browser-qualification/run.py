#!/usr/bin/env python3
"""Single-use M3 qualification runner for reviewed, isolated hosted use only."""

from contextlib import ExitStack
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

from .backend_recipe import POSTGRES, REDIS, composition, fixture_secrets
from .profile_adapter import APP_COMMIT, APP_TREE, OFFICIAL_PARENT, compile_synthetic, assert_exact_worktree
from .runtime import LANES, INTERNAL_TLS_PORTS, PrivateEdgeRelay, audit_compose, browser_services
from .runtime import exact_host_endpoint, guard, nginx_config
from scripts.python.site_wizard_native_preload import _override_dockerfile, _read_lock

ROOT = Path(__file__).resolve().parents[2]
BRANCH = "refs/heads/experiment/base2-m3-browser-acceptance-lanes-20261209"
LOCK_BLOB = "2dfe35fac5f707edeb02442a38a89da91a3b7efa"
BROWSER_CHECKPOINTS = tuple(["fixture_precheck","contact_received","owner_lead_open","stale_draft_safe","tenant_b_isolated","off_route_denied","off_menu_and_api","responsive_1440","responsive_390","responsive_320","assignee_lookup","assigned_and_saved","admin_role_changed","colleague_access_revoked","unassigned_retained","delivery_quiet"])
STAGES = ("checkout", "engine", "pins", "profile", "npm", "chromium", "web-a-on", "web-b-on",
          "web-a-off", "api-build", "django-build", "topology", "schema", "seed", "seed-owner-identity",
          "guarded-tls-and-profile", "playwright", "compose-cleanup")
SAFE_HEX = re.compile("[0-9a-f]{64}")
IMAGE = re.compile("sha256:[0-9a-f]{64}")


def bounded(args, cwd=ROOT, env=None, data=None, timeout=45, output=False, allow_test_failure=False):
    with tempfile.TemporaryFile() as buffer:
        completed = subprocess.run(args, cwd=cwd, env=env, input=data,
            stdout=buffer if output else subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=timeout, check=False)
        if completed.returncode != 0 and not (allow_test_failure and completed.returncode == 1):
            # Never forward CLI, application, or Playwright output.
            raise RuntimeError("subprocess_failed")
        if not output:
            return b""
        guard(buffer.tell() <= 512 * 1024, "bounded_metadata_exceeded")
        buffer.seek(0)
        return buffer.read()


def read_json(raw):
    return json.loads(raw)


def make_tls(edge, env):
    def crypto(*args):
        return bounded(["openssl", *args], cwd=edge, env=env, output=True)
    crypto("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-sha256",
           "-subj", "/CN=Base2-private-M3-disposable", "-addext", "basicConstraints=critical,CA:TRUE",
           "-addext", "keyUsage=critical,keyCertSign,cRLSign", "-keyout", "ca.key", "-out", "ca.crt")
    (edge / "leaf.ext").write_text("subjectAltName=IP:127.0.0.1\nextendedKeyUsage=serverAuth\n")
    pins = {}
    for lane, _ in LANES:
        crypto("req", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=127.0.0.1",
               "-keyout", lane + ".key", "-out", lane + ".csr")
        crypto("x509", "-req", "-in", lane + ".csr", "-CA", "ca.crt", "-CAkey", "ca.key",
               "-CAcreateserial", "-days", "1", "-sha256", "-extfile", "leaf.ext", "-out", lane + ".crt")
        pem = crypto("x509", "-in", lane + ".crt", "-noout", "-pubkey")
        der = bounded(["openssl", "pkey", "-pubin", "-outform", "DER"],
                      cwd=edge, env=env, data=pem, output=True)
        import base64
        pins[lane] = base64.b64encode(hashlib.sha256(der).digest()).decode()
    # Never mount the temporary CA signing key into the edge.
    (edge / "ca.key").unlink()
    return pins


def seed_settings(env):
    settings = {"BASE2_M3_E2E_EXTENDED": "1", "BASE2_M3_E2E_SITE": LANES[0][1],
                "BASE2_M3_E2E_OTHER_SITE": LANES[1][1]}
    for who in ("OWNER", "OTHER_OWNER", "COLLEAGUE"):
        settings[f"BASE2_M3_E2E_{who}_EMAIL"] = who.lower().replace("_", "-") + "@example.invalid"
        settings[f"BASE2_M3_E2E_{who}_PASSWORD"] = secrets.token_hex(24)
    return settings


def verify_seed_owner_identity(compose, settings, lanes):
    # Existing disposable schema owner from the seed stage. Never exported to Playwright.
    marker = {row["lane"]: row["site"] for row in lanes}
    sql = b"""BEGIN TRANSACTION READ ONLY;
        SELECT json_build_object(
          'a', (SELECT count(*) FROM api_identity_organizations o
             WHERE o.tenant_id=:'site_a' AND o.name='Synthetic Lead Pilot'),
          'b', (SELECT count(*) FROM api_identity_organizations o
             WHERE o.tenant_id=:'site_b' AND o.name='Synthetic Lead Pilot')
        );
        COMMIT;
    """
    raw = compose("exec","-T","postgres","psql","-X","-A","-t","-q","-v","ON_ERROR_STOP=1",
                  "-U",settings["POSTGRES_USER"],"-d",settings["POSTGRES_DB"],
                  "-v","site_a="+marker["a-on"],"-v","site_b="+marker["b-on"],
                  "-f","-",data=sql, output=True)
    # Seed itself already verifies exact active membership roles before commit.
    guard(read_json(raw)=={"a":1,"b":1} and marker["a-on"]==marker["a-off"],
          "m3_fixture_owner_identity_unverified")


def psql_wrapper(path, compose_line, roles):
    # Browser never receives the administrative DSN. psql stays within the owned
    # PG container; its only credentials are passed over explicit exec environment.
    text = f"""#!/usr/bin/python3
import os, sys
allowed={roles!r}
if os.environ.get('PGUSER') not in allowed or os.environ.get('PGDATABASE') != 'base2_e2e_leads_compose':
    raise SystemExit(2)
if os.environ.get('PGHOST') != '127.0.0.1' or os.environ.get('PGPORT') != '5432':
    raise SystemExit(2)
keys = ('PGPASSWORD', 'PGUSER', 'PGDATABASE', 'PGHOST', 'PGPORT', 'PGOPTIONS', 'PGCONNECT_TIMEOUT')
for key in keys:
    if key not in os.environ: raise SystemExit(2)
argv = {compose_line!r} + ['exec', '-T']
for key in keys: argv += ['-e', key]
argv += ['postgres', 'psql'] + sys.argv[1:]
os.execv(argv[0], argv)
"""
    path.write_text(text)
    path.chmod(0o700)


def guarded_checks(origins, pins, edge, lanes, app, env):
    node_env = {**env, "NODE_EXTRA_CA_CERTS": str(edge / "ca.crt")}
    tls_module = app / "react-app/e2e/lifecycle/lead-inbox-local-tls.mjs"
    script = """
import {verifyLocalTls,pinnedOrigins} from %s;
const entries = pinnedOrigins(%s);
for (const [origin,pin] of entries) await verifyLocalTls(origin,pin);
try { await verifyLocalTls(entries[0][0], entries[1][1]); process.exitCode=2; }
catch { /* strict wrong-pin refusal required */ }
""" % (json.dumps(tls_module.as_uri()), json.dumps([[origin, pins[lane]] for lane, origin in origins.items()]))
    bounded(["node", "--input-type=module", "-"], env=node_env, data=script.encode(), timeout=12)
    ctx = ssl.create_default_context(cafile=str(edge / "ca.crt"))
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=ctx))
    for row in lanes:
        origin = origins[row["lane"]]
        for route in ("/site-profile.json", "/api/site"):
            with opener.open(origin + route, timeout=3) as response:
                value = json.loads(response.read(32768))
                guard(value["siteId"] == row["site"], "m3_runtime_profile_mismatch")
    return node_env


# Runner retains only fixed enumerated stages; no selectors, pixels, or axe raw output.
FORCED_AUDIT_PASSED = (
    ("default_320_clear", "forced_original_clean", "forced_measurement_focus_restored",
     "forced_negative_detected"),
    ("default_320_clear", "forced_discrepancy_matched", "forced_pixels_identical",
     "forced_reaudit_clear", "forced_styles_restored", "forced_measurement_focus_restored",
     "forced_negative_detected"),
)
FORCED_AUDIT_CODES = frozenset(code for sequence in FORCED_AUDIT_PASSED for code in sequence)
# Pending failures can emit a real cleanup success from a finally block,
# but the only success cases are the two complete exact sequences above.
_forced_failed_prefix = {FORCED_AUDIT_PASSED[1][:size] for size in range(2, 5)}
_forced_styles_cleanup = {prefix + ("forced_styles_restored",) for prefix in _forced_failed_prefix}
FORCED_AUDIT_VALID = frozenset(
    {sequence[:size] for sequence in FORCED_AUDIT_PASSED for size in range(len(sequence) + 1)}
    | _forced_styles_cleanup
    | {prefix + ("forced_measurement_focus_restored",) for prefix in _forced_failed_prefix | _forced_styles_cleanup | {
         ("default_320_clear",),
       }}
)

LANE_NAMES = ("visual", "downstream", "delivery")
PIXEL_PHASES = ("passive", "adjusted", "restored")
PIXEL_STATES = frozenset(("equal", "encoder_only", "changed_inside", "changed_outside", "changed_mixed", "dimensions", "unavailable"))


def browser_checkpoints(results):
    # Test and worker output must never be exposed. Only these exact marker
    # families for the one established named fixture cross the reporter.
    guard(len(results) <= 1, "browser_fixture_multiple_attempts")
    if not results:
        return [], [], {}, []
    selected = []
    for part in results[0].get("stdout", []):
        if isinstance(part.get("text"), str):
            chunk = part["text"].encode()
        elif isinstance(part.get("buffer"), str):
            chunk = base64.b64decode(part["buffer"], validate=True)
        else:
            continue
        selected.append(chunk)
    guard(sum(len(chunk) for chunk in selected) <= 16384, "browser_checkpoint_input_bound")
    prefix = b"base2-m3-checkpoint:"
    forced_prefix = b"base2-m3-forced-audit:"
    lane_prefix = b"base2-m3-lane:"
    pixel_prefix = b"base2-m3-visual-pixel:"
    common, responsive = BROWSER_CHECKPOINTS[:7], BROWSER_CHECKPOINTS[7:10]
    dependent, delivery = BROWSER_CHECKPOINTS[10:15], BROWSER_CHECKPOINTS[15]
    codes, forced_audit, lanes, pixels = [], [], {}, []
    for line in b"".join(selected).splitlines():
        if line.startswith(prefix):
            value = line[len(prefix):].decode("ascii")
            guard(value in BROWSER_CHECKPOINTS and value not in codes, "browser_checkpoint_unknown")
            if value in common:
                guard(not lanes and not pixels and not forced_audit, "browser_common_phase_late")
            elif value in responsive:
                guard("visual" not in lanes, "browser_visual_marker_late")
            elif value in dependent:
                guard("visual" in lanes and "downstream" not in lanes, "browser_downstream_marker_order")
            else:
                guard(value == delivery and "downstream" in lanes and "delivery" not in lanes, "browser_delivery_marker_order")
            codes.append(value)
        if line.startswith(forced_prefix):
            value = line[len(forced_prefix):].decode("ascii")
            guard(value in FORCED_AUDIT_CODES and value not in forced_audit and "visual" not in lanes,
                  "browser_forced_audit_unknown")
            forced_audit.append(value)
        if line.startswith(lane_prefix):
            fields = line[len(lane_prefix):].decode("ascii").split(":")
            guard(len(fields) == 3 and len(lanes) < len(LANE_NAMES), "browser_lane_malformed")
            lane, state, failed_line = fields
            guard(lane == LANE_NAMES[len(lanes)] and state in ("passed", "failed")
                  and re.fullmatch(r"[0-9]{1,4}", failed_line) is not None
                  and 0 <= int(failed_line) <= 1200 and (state != "passed" or int(failed_line) == 0),
                  "browser_lane_invalid")
            lanes[lane] = {"status": state, "failure_line": int(failed_line)}
        if line.startswith(pixel_prefix):
            fields = line[len(pixel_prefix):].decode("ascii").split(":")
            guard(len(fields) == 3 and "visual" not in lanes, "browser_pixel_malformed")
            phase, state, count = fields
            previous = [p["phase"] for p in pixels]
            guard(phase in PIXEL_PHASES and phase not in previous and state in PIXEL_STATES
                  and (not previous or PIXEL_PHASES.index(phase) > PIXEL_PHASES.index(previous[-1]))
                  and re.fullmatch(r"[0-9]{1,7}", count) is not None and 0 <= int(count) <= 8_000_000
                  and (state.startswith("changed_") == (int(count) > 0)), "browser_pixel_invalid")
            pixels.append({"phase": phase, "status": state, "changed_pixels": int(count)})
    guard(list(codes) == sorted(codes,key=BROWSER_CHECKPOINTS.index), "browser_checkpoint_order")
    for block in (common, responsive, dependent):
        found = [v for v in codes if v in block]
        guard(tuple(found) == block[:len(found)], "browser_checkpoint_lane_prefix")
    if lanes or pixels or forced_audit or any(c not in common for c in codes):
        guard(tuple(codes[:len(common)]) == common, "browser_lanes_without_verified_setup")
    guard(tuple(forced_audit) in FORCED_AUDIT_VALID, "browser_forced_audit_order")
    visual = lanes.get("visual",{}).get("status")
    if visual == "passed":
        guard(all(c in codes for c in responsive) and tuple(forced_audit) in FORCED_AUDIT_PASSED,
              "browser_visual_false_pass")
        expected = list(PIXEL_PHASES) if "forced_discrepancy_matched" in forced_audit else ["passive"]
        guard([p["phase"] for p in pixels] == expected and all(p["status"] == "equal" for p in pixels),
              "browser_visual_pixel_false_pass")
    if lanes.get("downstream",{}).get("status") == "passed":
        guard(all(c in codes for c in dependent), "browser_downstream_false_pass")
    if lanes.get("delivery",{}).get("status") == "passed":
        guard(delivery in codes, "browser_delivery_false_pass")
    return codes, forced_audit, lanes, pixels

def run():
    report = {"scope": "private-three-origin-m3", "app_commit": APP_COMMIT, "app_tree": APP_TREE,
              "actual_400_percent": False, "css_reflow_width": 320,
              "stages": {step: "not_run" for step in STAGES}, "browser_test_cases": 0}
    destination = Path(os.environ["RUNNER_TEMP"]) / "m3-browser-safe-verdict.json"
    current = "checkout"
    reason = "invalid_run_context"
    project = "m3browser" + secrets.token_hex(5)
    cleaned = True

    def advance(step):
        nonlocal current, reason
        report["stages"][current] = "passed"
        current, reason = step, step.replace("-", "_") + "_failed"

    try:
        guard(os.environ.get("GITHUB_REPOSITORY") == "woodkill00/base2"
              and os.environ.get("GITHUB_REF") == BRANCH and os.environ.get("GITHUB_EVENT_NAME") == "push"
              and os.environ.get("GITHUB_RUN_ATTEMPT") == "1", "context")
        report["run_id"] = int(os.environ["GITHUB_RUN_ID"])
        guard(bounded(["git", "rev-parse", "HEAD^"], output=True).decode().strip() == APP_COMMIT
              and bounded(["git", "rev-parse", f"{APP_COMMIT}^"], output=True).decode().strip() == OFFICIAL_PARENT,
              "source")
        with tempfile.TemporaryDirectory(prefix="base2-m3-browser-", dir="/tmp") as tmp, ExitStack() as owned:
            fixture = Path(tmp)
            os.umask(0o077)
            app, edge = fixture / "app", fixture / "edge"
            (fixture / ".docker").mkdir()
            edge.mkdir()
            env = {"PATH": os.environ["PATH"], "HOME": tmp, "CI": "true",
                   "DOCKER_CONFIG": str(fixture / ".docker"), "PLAYWRIGHT_BROWSERS_PATH": str(fixture / "chromium")}
            docker_cmd = [shutil.which("docker"), "--host", "unix:///var/run/docker.sock",
                          "--config", str(fixture / ".docker")]
            guard(docker_cmd[0] is not None, "docker_tool")
            def docker(*args, **kwargs):
                return bounded([*docker_cmd, *args], env=env, **kwargs)
            advance("engine")
            engine = docker("version", "--format", "{{.Server.Version}}", output=True).decode().strip()
            cli = docker("compose", "version", "--short", output=True).decode().strip()
            guard(engine.split(".")[0].isdigit() and int(engine.split(".")[0]) >= 28
                  and re.fullmatch(r"v?\d+\.\d+\.\d+(?:[-+][\w.-]+)?", cli), "min_engine")
            guard(tuple(map(int, re.findall(r"\d+", cli)[:3])) >= (2,24,4), "min_compose")
            report.update(engine=engine, compose=cli)
            advance("pins")
            pins = _read_lock(read_json((ROOT / "scripts/config/site-wizard-native-images.json").read_bytes()))
            image_refs = {POSTGRES, REDIS, pins["edge"], pins["python_api"], pins["python_django"]}
            for ref in sorted(image_refs):
                docker("pull", "--platform", "linux/amd64", ref, timeout=180)
                row, = read_json(docker("image", "inspect", ref, output=True))
                guard((row["Os"],row["Architecture"]) == ("linux","amd64") and IMAGE.fullmatch(row["Id"])
                      and ref.split("@")[1] in [d.split("@")[1] for d in row.get("RepoDigests", [])], "pin")
            advance("profile")
            bounded(["git", "worktree", "add", "--detach", str(app), APP_COMMIT])
            owned.callback(bounded, ["git", "worktree", "remove", "--force", str(app)])
            # Temp ancestor is private; make app itself private prior to profile changes.
            app.chmod(0o700)
            assert_exact_worktree(app)
            guard(bounded(["git", "rev-parse", f"{APP_COMMIT}:react-app/package-lock.json"], output=True).decode().strip()
                  == LOCK_BLOB, "lockfile")
            profiles = compile_synthetic(app)
            lanes = profiles["lanes"]
            report["profile_digests"] = profiles["profile_digests"]
            advance("npm")
            web = app / "react-app"
            bounded(["npm", "ci", "--legacy-peer-deps", "--no-audit", "--no-fund"],
                    cwd=web, env=env, timeout=300)
            shutil.copyfile(web / "node_modules/axe-core/axe.min.js", edge / "axe.min.js")
            advance("chromium")
            bounded(["node", "node_modules/playwright/cli.js", "install", "--with-deps", "chromium"], cwd=web, env=env, timeout=220)
            for lane in lanes:
                advance("web-" + lane["lane"])
                build = edge / ("web-" + lane["lane"])
                bounded(["npm", "run", "build", "--", "--outDir", str(build)],
                        cwd=web, env={**env, **lane["web"], "VITE_LAYOUT109_PREVIEW": "true",
                                      "VITE_VOLCANO110_PREVIEW": "true"}, timeout=180)
                guard(read_json((build / "site-profile.json").read_bytes())["siteId"] == lane["site"], "web_profile")
            fixture_root = ROOT / "scripts/m3-browser-qualification"
            for name, destination_path in (
                ("seed.py", fixture / "seed.py"),
                ("lead-inbox-native.spec.ts", web / "e2e/lifecycle/lead-inbox-native.spec.ts"),
                ("lead-inbox-local-tls.mjs", web / "e2e/lifecycle/lead-inbox-local-tls.mjs"),
            ):
                shutil.copyfile(fixture_root / name, destination_path)
            tags, ids = {}, {}
            for role in ("api", "django"):
                advance(role + "-build")
                context = app / role
                recipe = fixture / (role + ".Dockerfile")
                recipe.write_text(_override_dockerfile((context / "Dockerfile").read_text(), role, pins))
                tag = project + "-" + role + ":isolated"
                docker("build", "--platform", "linux/amd64", "--pull=false", "--file", str(recipe),
                       "--tag", tag, "--label", "org.opencontainers.image.revision=" + APP_COMMIT,
                       str(context), timeout=520)
                tags[role] = tag
                owned.callback(docker, "image", "rm", tag)
                identity = docker("image", "inspect", "--format", "{{.Id}}", tag, output=True).decode().strip()
                guard(IMAGE.fullmatch(identity) is not None, "built_image")
                ids[role] = identity
            report["image_ids"] = ids
            advance("topology")
            secrets_env = fixture_secrets()
            redis = fixture / "redis.conf"
            redis.write_text("bind 0.0.0.0\nprotected-mode yes\nrequirepass " + secrets_env["REDISCLI_AUTH"] + "\n")
            redis.chmod(0o644)  # Redis service's own uid reads this bind; parent directory is private.
            (fixture / "seed.py").chmod(0o644)
            seed = seed_settings(secrets_env)
            dsn = "postgresql://{}:{}@127.0.0.1:5432/" + secrets_env["POSTGRES_DB"]
            seed_env = {**seed, "PYTHONPATH": "/app", "BASE2_M3_E2E_SEED": "1",
                        "BASE2_M3_E2E_DATABASE_URL": dsn.format(secrets_env["POSTGRES_USER"], secrets_env["POSTGRES_PASSWORD"])}
            edge_pins = make_tls(edge,env)
            (edge / "nginx.conf").write_text(nginx_config(lanes, (web / "nginx/default.conf").read_text()))
            config = browser_services(composition(api=tags["api"], django=tags["django"],
                                      environment=secrets_env, redis_conf=redis), lanes, pins["edge"], fixture, seed_env)
            health = config["services"]["postgres"]["healthcheck"]["test"]
            guard(health[:2] == ["CMD", "pg_isready"], "m3_postgres_health_shape")
            config["services"]["postgres"]["healthcheck"]["test"] = health[:2] + ["-h", "127.0.0.1"] + health[2:]
            file = fixture / "compose.json"
            file.write_text(json.dumps(config))
            compose_line = [*docker_cmd, "compose", "-f", str(file), "--project-name", project]
            def compose(*args, **kwargs):
                return bounded([*compose_line, *args], env=env, **kwargs)
            parsed = read_json(compose("config", "--format", "json", output=True))
            audit_compose(parsed, fixture, lanes)
            guard(parsed["services"]["postgres"]["healthcheck"]["test"][:4] ==
                  ["CMD", "pg_isready", "-h", "127.0.0.1"], "m3_postgres_non_tcp_readiness")
            advance("schema")
            try:
                cleaned = False
                compose("up", "-d", "--no-build", "--pull", "never", "--wait", "--wait-timeout", "70",
                        "postgres", "redis", timeout=110)
                for task, *arguments in [("roles",), ("api-migrate",), ("django","manage.py","migrate","--noinput")]:
                    compose("run", "-T", "--rm", "--no-deps", task, *arguments, timeout=160)
                advance("seed")
                compose("run", "-T", "--rm", "--no-deps", "seed", timeout=90)
                advance("seed-owner-identity")
                verify_seed_owner_identity(compose, secrets_env, lanes)
                proof_roles = {"m3_preview_ro": secrets.token_hex(24)}
                sql = (fixture_root / "fixture-grants.sql").read_text()
                sql = sql.replace("__READ_PASS__", proof_roles["m3_preview_ro"])
                compose("exec", "-T", "postgres", "psql", "-X", "-v", "ON_ERROR_STOP=1", "-U",
                        secrets_env["POSTGRES_USER"], "-d", secrets_env["POSTGRES_DB"], data=sql.encode())
                advance("guarded-tls-and-profile")
                compose("up", "-d", "--no-build", "--pull", "never", "--wait", "--wait-timeout", "70",
                        *("api-" + lane for lane, _ in LANES), timeout=110)
                compose("up", "-d", "--no-build", "--pull", "never", "edge", timeout=45)
                network = project + "_isolated"
                bridge, = read_json(docker("network", "inspect", network, output=True))
                guard(bridge["Internal"] is True and bridge["Driver"] == "bridge"
                      and bridge["Labels"].get("com.docker.compose.project") == project, "internal_bridge")
                edge_id = compose("ps", "-q", "edge", output=True).decode().strip()
                row, = read_json(docker("inspect", edge_id, output=True))
                edge_image = docker("image", "inspect", "--format", "{{.Id}}", pins["edge"], output=True).decode().strip()
                address = exact_host_endpoint(row, network, edge_id, edge_image, bridge["IPAM"]["Config"][0]["Subnet"])
                for lane, _ in LANES:
                    api_id = compose("ps", "-q", "api-" + lane, output=True).decode().strip()
                    seen = docker("inspect", "--format", "{{.Image}}", api_id, output=True).decode().strip()
                    guard(seen == ids["api"], "runtime_image_drift")
                origins = {}
                for (lane, _), target in zip(LANES, INTERNAL_TLS_PORTS, strict=True):
                    relay = PrivateEdgeRelay(address, target)
                    thread = threading.Thread(target=relay.serve_forever, daemon=True)
                    thread.start()
                    owned.callback(relay.server_close)
                    owned.callback(relay.shutdown)
                    origins[lane] = "https://127.0.0.1:" + str(relay.server_address[1])
                node_env = guarded_checks(origins, edge_pins, edge, lanes, app, env)
                advance("playwright")
                wrap = fixture / "m3-psql"
                psql_wrapper(wrap, compose_line, sorted(proof_roles))
                browser = {**seed, **node_env, "BASE2_M3_E2E":"1",
                           "BASE2_M3_E2E_PSQL":str(wrap), "BASE2_M3_E2E_ORIGIN":origins["a-on"],
                           "BASE2_M3_E2E_OTHER_ORIGIN":origins["b-on"], "BASE2_M3_E2E_OFF_ORIGIN":origins["a-off"],
                           "BASE2_M3_E2E_TLS_ORIGIN_PINS":json.dumps([[value,edge_pins[key]] for key,value in origins.items()]),
                           "BASE2_M3_E2E_DATABASE_URL":dsn.format("m3_preview_ro", proof_roles["m3_preview_ro"])}
                raw = bounded(["node", "node_modules/playwright/cli.js", "test", "--workers=1",
                               "--reporter=json", "e2e/lifecycle/lead-inbox-native.spec.ts"], env=browser,
                               cwd=web, timeout=210, output=True, allow_test_failure=True)
                data = read_json(raw)
                events = data.get("suites", [])
                pending = list(events)
                safe_lines = set()
                named = 0
                results = []
                while pending:
                    item = pending.pop()
                    pending.extend(item.get("suites", []))
                    for spec in item.get("specs", []):
                        if spec.get("title") != "native contact intake, private owner triage, stale review and no outbound delivery":
                            continue
                        named += 1
                        for case in spec.get("tests", []):
                            for result in case.get("results", []):
                                results.append(result)
                                for error in result.get("errors", []):
                                    line = (error.get("location") or {}).get("line")
                                    if isinstance(line, int) and 1 <= line <= 1200:
                                        safe_lines.add(line)
                if safe_lines:
                    report["browser_fixture_failure_lines"] = sorted(safe_lines)[:8]
                completed, forced_audit, lanes, pixels = browser_checkpoints(results)
                report["browser_checkpoints"] = completed
                report["forced_audit_checkpoints"] = forced_audit
                report["browser_acceptance_lanes"] = lanes
                report["visual_pixel_witnesses"] = pixels
                guard(named == 1 and tuple(completed) == BROWSER_CHECKPOINTS
                      and tuple(lanes) == LANE_NAMES and all(item["status"] == "passed" for item in lanes.values())
                      and tuple(forced_audit) in FORCED_AUDIT_PASSED
                      and data["stats"]["expected"] == 1 and data["stats"]["skipped"] == 0
                      and data["stats"]["unexpected"] == 0 and data["stats"]["flaky"] == 0, "case_not_verified")
                report["browser_test_cases"] = 1
                report["stages"]["playwright"] = "passed"
            finally:
                try:
                    compose("down", "--volumes", "--timeout", "6", timeout=70)
                    for resource in (("ps","--all"), ("network","ls"), ("volume","ls")):
                        tail = docker(*resource, "--quiet", "--filter", f"label=com.docker.compose.project={project}", output=True)
                        guard(not tail.strip(), "owned_cleanup_remaining")
                    cleaned = True
                    report["stages"]["compose-cleanup"] = "passed"
                except Exception:
                    report["stages"]["compose-cleanup"] = "failed"
    except Exception:
        report["stages"][current] = "failed"
        report["first_failure"] = reason
    report["status"] = "passed" if cleaned and all(v == "passed" for v in report["stages"].values()) else "failed"
    destination.write_text(json.dumps(report, sort_keys=True) + "\n")
    print(json.dumps(report, sort_keys=True))
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(run())
