#!/usr/bin/env python3
"""Review-only isolated one-A synthetic driver. No workflow or remote mutation."""
from contextlib import ExitStack
import base64
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import ssl
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

from .backend_recipe import POSTGRES, REDIS, composition, fixture_secrets
from .profile_adapter import APP_COMMIT, APP_TREE, OFFICIAL_PARENT, SITE_A, compile_synthetic, assert_exact_worktree
from .runtime import PrivateEdgeRelay, exact_host_endpoint, guard
from .visual_scope import profile_plan, stage_report
from .one_a_topology import one_a_topology, audit
from .one_a_bindings import SEED_SQL, QUIET_SQL, seed_actors
from scripts.python.site_wizard_native_preload import _override_dockerfile, _read_lock

ROOT = Path(__file__).resolve().parents[2]
LOCK_BLOB = "2dfe35fac5f707edeb02442a38a89da91a3b7efa"
IMAGE = re.compile("sha256:[0-9a-f]{64}")
LANES = (("a-on", SITE_A),)
STAGES = ("source", "engine", "pins", "profile", "npm", "fixture-inputs", "typescript", "axe-pin", "chromium", "web", "launcher",
          "api-build", "django-build", "schema", "seed", "identity", "edge",
          "edge-readiness", "edge-profile", "browser", "compose-cleanup")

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



def await_edge_port(host):
    # Only a just-inspected owned private bridge address can reach this helper.
    address = ipaddress.IPv4Address(host)
    guard(address.is_private and not address.is_loopback, "one_a_edge_not_owned_bridge")
    end = time.monotonic() + 8.0
    while True:
        try:
            with socket.create_connection((str(address), 8441), timeout=0.9):
                return
        except ConnectionRefusedError:
            if time.monotonic() >= end:
                raise RuntimeError("one_a_edge_refused_deadline") from None
            time.sleep(0.2)
    # All other errors, and all later TLS/profile mismatches, fail immediately.


def edge_config(canonical):
    anchors = ("server {", "listen 8080;", "server_name _;", "/usr/share/nginx/html", "http://api:5001")
    guard(all(canonical.count(item) == 1 for item in anchors)
          and "Content-Security-Policy" in canonical and "script-src 'self'" in canonical,
          "one_a_edge_source")
    prefix, server = canonical.split("server {", 1)
    server = server.replace("listen 8080;", """listen 8441 ssl;
        ssl_certificate /m3/a-on.crt;
        ssl_certificate_key /m3/a-on.key;
        ssl_protocols TLSv1.2 TLSv1.3;
        location = /__m3_fixture__/axe.js {
            alias /m3/axe.min.js;
            default_type application/javascript;
        }""").replace("server_name _;", "server_name 127.0.0.1;")
    server = server.replace("/usr/share/nginx/html", "/m3/web-a-on").replace("http://api:5001", "http://api-a-on:5001")
    return ("pid /tmp/nginx.pid; error_log /dev/null; events { worker_connections 128; }"
            "http { include /etc/nginx/mime.types; access_log off; server_tokens off;"
            "client_body_temp_path /tmp/body; proxy_temp_path /tmp/proxy; fastcgi_temp_path /tmp/fastcgi;"
            "uwsgi_temp_path /tmp/uwsgi; scgi_temp_path /tmp/scgi;" + prefix + "server {" + server + "}")


VISUAL_ENTRY = "one-a-visual-entry.ts"
VISUAL_INPUTS = (VISUAL_ENTRY,"one-a-visual-journey.ts","visual-post-failure-discriminator.ts",
                 "lead-inbox-local-tls.mjs","visual-matched-fine-mirror.ts","visual-mirror-admission.ts")
VISUAL_BINARY = "one-a-visual-entry.cjs"
AXE_ASSET_SHA256 = "182a40dc5d8207e626c09861ad65027d45e85e3a56d01045d068e2e88ee432ea"


def exact_visual_input(folder, name):
    guard(name in VISUAL_INPUTS,"visual_input_unknown")
    path=folder/name
    guard(path.is_file() and not path.is_symlink(),"visual_input_missing")
    content=path.read_bytes()
    guard(0<len(content)<=32768,"visual_input_bound")
    return content


def stage_visual_inputs(folder, web, report):
    # Validate the complete same list used by preflight/compiler/bundler before
    # writing any file; never replace even an unexpected tracked path.
    inputs={}
    for name in VISUAL_INPUTS:
        try:
            inputs[name]=exact_visual_input(folder,name)
        except (OSError,RuntimeError) as exc:
            code=str(exc) if type(exc) is RuntimeError and str(exc) in (
                "visual_input_missing","visual_input_bound") else "visual_input_read"
            report["fixture_input_failure"]={"source":name,"code":code}
            raise RuntimeError(code) from None
    for name,content in inputs.items():
        try:
            with (web/name).open("xb") as target:
                target.write(content)
        except OSError:
            report["fixture_input_failure"]={"source":name,"code":"visual_input_stage"}
            raise RuntimeError("visual_input_stage") from None


def axe_preflight(web, report):
    try:
        locked=read_json((web/"package-lock.json").read_bytes())["packages"]["node_modules/axe-core"]["version"]
        actual=read_json((web/"node_modules/axe-core/package.json").read_bytes())["version"]
        guard(locked==actual=="4.9.1","visual_axe_package_pin")
        asset=web/"node_modules/axe-core/axe.min.js"
        guard(asset.is_file() and not asset.is_symlink() and
              hashlib.sha256(asset.read_bytes()).hexdigest()==AXE_ASSET_SHA256,"visual_axe_asset_pin")
    except (OSError,RuntimeError,ValueError,KeyError,TypeError) as exc:
        code=str(exc) if type(exc) is RuntimeError and str(exc) in (
            "visual_axe_package_pin","visual_axe_asset_pin") else "visual_axe_preflight_io"
        report["axe_failure"]={"phase":code}
        raise RuntimeError(code) from None
    return asset


def preflight_sources(folder):
    """No Docker, npm, build, credentials, external or browser contact."""
    for name in ("visual_scope.py","one_a_topology.py","one_a_bindings.py"):
        src=(folder/name).read_bytes()
        guard(len(src)<=32768,"visual_preflight_bound")
        compile(src,name,"exec")
    inputs={name:exact_visual_input(folder,name) for name in VISUAL_INPUTS}
    src=inputs["one-a-visual-journey.ts"].decode("utf-8")
    for required in ("m3_forced_render_changed","m3_forced_restore_pixels","m3_passive_neutral_raster_drift",
                     "m3_forced_genuine_negative_missed","await seriousAxe(page)",
                     "await pixelWitness(page, 'restored', baseline, restored);",
                     "expect(restored.equals(baseline), 'm3_forced_restore_pixels').toBe(true);",
                     "throw strictFailure;", "serviceWorkers: 'block'"):
        guard(required in src,"visual_strict_seam")
    before=src.index("const restored = await shot();")
    cmp=src.index("expect(restored.equals(baseline)",before)
    diag=src.index("await afterStrictVisualFailure(page,",cmp)
    mirror_entry=src.index("await diagnoseFineSeparate(scope,config,id,message,savedNote,witness.restore)")
    guard(before<cmp<diag<mirror_entry and len(src.encode("utf-8"))<=32768 and "Save role for" not in src and
          "authSession" not in src and "storageState" not in src,"visual_scope")
    return "passed"


def seed_env_for(settings):
    seed = {"BASE2_M3_E2E_EXTENDED":"1","BASE2_M3_E2E_SITE":SITE_A,"BASE2_M3_E2E_OTHER_SITE":"lead-e2e-m3-b",
            "BASE2_M3_E2E_SEED":"1","PYTHONPATH":"/app"}
    for role in ("OWNER","COLLEAGUE","OTHER_OWNER"):
        seed["BASE2_M3_E2E_" + role + "_EMAIL"] = role.lower().replace("_","-") + "@example.invalid"
        seed["BASE2_M3_E2E_" + role + "_PASSWORD"] = secrets.token_hex(24)
    seed["BASE2_M3_E2E_DATABASE_URL"] = "postgresql://{}:{}@127.0.0.1:5432/{}".format(
        settings["POSTGRES_USER"],settings["POSTGRES_PASSWORD"],settings["POSTGRES_DB"])
    return seed


TS_NAMES = frozenset(VISUAL_INPUTS)
TS_LINE = re.compile(rb"^([A-Za-z0-9.-]{1,40})\(([0-9]{1,4}),[0-9]{1,4}\): error TS([0-9]{4,5}):", re.ASCII)


def safe_ts_diagnostics(data):
    """Choose only source basename, bounded line and compiler code; discard messages."""
    guard(type(data) is bytes and len(data) <= 65536,"one_a_tsc_output_bound")
    seen = set()
    for raw in data.splitlines():
        match = TS_LINE.match(raw)
        if match is None:
            continue
        name,line,code = match.groups()
        name = name.decode("ascii")
        line, code = int(line),int(code)
        if name in TS_NAMES and 1 <= line <= 1000 and 1000 <= code <= 99999:
            seen.add((name,line,code))
        if len(seen) >= 8:
            break
    return [{"source":name,"line":line,"code":code} for name,line,code in sorted(seen)]


def typescript_check(web, env, report):
    args = ["node","node_modules/typescript/bin/tsc","--noEmit","--strict","--skipLibCheck",
            "--allowJs","--checkJs","false","--target","ES2022","--module","esnext",
            "--moduleResolution","bundler","--types","node","--pretty","false",*VISUAL_INPUTS]
    with tempfile.TemporaryFile() as output:
        try:
            result = subprocess.run(args,cwd=web,env=env,stdin=subprocess.DEVNULL,stdout=output,
                                    stderr=subprocess.STDOUT,timeout=30,check=False)
        except subprocess.TimeoutExpired:
            report["typescript_failure"] = {"phase":"compiler_timeout"}
            raise RuntimeError("one_a_tsc_timeout") from None
        except OSError:
            report["typescript_failure"] = {"phase":"compiler_launch"}
            raise RuntimeError("one_a_tsc_launch") from None
        if output.tell() > 65536:
            report["typescript_failure"] = {"phase":"compiler_output_bound"}
            raise RuntimeError("one_a_tsc_output_bound")
        if result.returncode != 0:
            output.seek(0)
            safe = safe_ts_diagnostics(output.read(65536))
            report["typescript_failure"] = {"phase":"semantic_error" if safe else "compiler_error",
                                             "diagnostics":safe}
            raise RuntimeError("one_a_tsc_failed")


def main():
    # No default execution path. Do not enable until the exact source-only tree
    # has been independently reviewed and designated by the trusted outer runner.
    if sys.argv[1:] == ["--preflight-sources"]:
        try:
            preflight_sources(Path(__file__).resolve().parent)
        except Exception:
            print('{"scope":"m3_one_a_visual_only","preflight_sources":"failed","runtime_executed":false}')
            return 1
        print('{"scope":"m3_one_a_visual_only","preflight_sources":"passed","runtime_executed":false}')
        return 0
    expected = os.environ.get("BASE2_M3_REVIEWED_VISUAL_TREE","")
    if os.environ.get("BASE2_M3_VISUAL_SOURCE_APPROVED") != "1" or not re.fullmatch(r"[0-9a-f]{40}",expected):
        print('{"scope":"m3_one_a_visual_only","status":"failed","stage":"source_not_reviewed"}')
        return 1
    fixture_root = Path(__file__).resolve().parent
    project = "m3visual" + secrets.token_hex(5)
    stage = "source"
    report = dict(scope="m3_one_a_visual_only",status="failed",app_tree=APP_TREE,visual_only=True,
                  actual_400_percent=False,stages=dict.fromkeys(STAGES,"not_run"),elapsed_ms={})
    stage_started = time.monotonic()
    cleaned = False
    browser_result = None

    def advance(label):
        nonlocal stage, stage_started
        guard(label in STAGES, "one_a_unknown_stage")
        report["stages"][stage] = "passed"
        now = time.monotonic()
        report["elapsed_ms"][stage] = min(900000, int((now-stage_started)*1000))
        stage_started = now
        stage = label

    try:
        preflight_sources(fixture_root)
        for args, want in ((["HEAD^{tree}"],expected),(["HEAD^"],APP_COMMIT),([APP_COMMIT+"^"],OFFICIAL_PARENT)):
            guard(bounded(["git","rev-parse",*args],output=True).decode().strip()==want,"one_a_git_source")
        guard(not bounded(["git","status","--porcelain","--untracked-files=all"], output=True).strip(),
              "one_a_dirty_checkout")
        with tempfile.TemporaryDirectory(prefix="base2-m3-visual-",dir="/tmp") as tmp, ExitStack() as owned:
            fixture = Path(tmp)
            os.umask(0o077)
            app, edge = fixture / "app", fixture / "edge"
            (fixture / ".docker").mkdir()
            edge.mkdir()
            env = {"PATH":os.environ["PATH"],"HOME":tmp,"CI":"true",
                   "DOCKER_CONFIG":str(fixture/".docker"),"PLAYWRIGHT_BROWSERS_PATH":str(fixture/"chromium")}
            docker_bin = shutil.which("docker")
            guard(docker_bin and Path(docker_bin).is_absolute(),"one_a_docker_tool")
            docker_cmd = [docker_bin,"--host","unix:///var/run/docker.sock","--config",str(fixture/".docker")]
            def docker(*args,**kwargs):
                return bounded([*docker_cmd,*args],env=env,**kwargs)
            advance("engine")
            engine = docker("version", "--format", "{{.Server.Version}}", output=True).decode().strip()
            cli = docker("compose", "version", "--short", output=True).decode().strip()
            version = re.compile(r"v?([0-9]{1,3})\.([0-9]{1,3})\.([0-9]{1,3})(?:[-+][A-Za-z0-9.-]{1,32})?",re.ASCII)
            engine_match, compose_match = version.fullmatch(engine), version.fullmatch(cli)
            guard(engine_match is not None and compose_match is not None,"one_a_engine_version_schema")
            engine_core = tuple(map(int,engine_match.groups()))
            compose_core = tuple(map(int,compose_match.groups()))
            guard(engine_core >= (28,0,0) and compose_core >= (2,24,4),"one_a_engine_minimum")
            report.update(engine=".".join(map(str,engine_core)),compose=".".join(map(str,compose_core)))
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
            lane = profile_plan(profiles)
            advance("npm")
            report["web_input_fingerprint"] = hashlib.sha256(json.dumps({
                "app_tree":APP_TREE,"lock_blob":LOCK_BLOB,"lane":lane,
                "VITE_LAYOUT109_PREVIEW":"true","VITE_VOLCANO110_PREVIEW":"true",
                "platform":"linux/amd64"},sort_keys=True).encode()).hexdigest()
            report["web_output_reused"] = False
            report["backend_output_reused"] = False
            web = app / "react-app"
            bounded(["npm","ci","--legacy-peer-deps","--no-audit","--no-fund"],cwd=web,env=env,timeout=300)
            advance("fixture-inputs")
            stage_visual_inputs(fixture_root,web,report)
            advance("typescript")
            try:
                ts_lock = read_json((web/"package-lock.json").read_bytes())["packages"]["node_modules/typescript"]["version"]
                ts_installed = read_json((web/"node_modules/typescript/package.json").read_bytes())["version"]
                guard(ts_lock==ts_installed=="5.9.3","one_a_typescript_pin")
            except (OSError,RuntimeError,ValueError,KeyError,TypeError):
                report["typescript_failure"]={"phase":"compiler_version_pin"}
                raise RuntimeError("one_a_typescript_pin") from None
            typescript_check(web,env,report)
            advance("axe-pin")
            axe_asset=axe_preflight(web,report)
            advance("chromium")
            bounded(["node","node_modules/playwright/cli.js","install","--with-deps","chromium"],cwd=web,env=env,timeout=220)
            advance("web")
            build = edge / "web-a-on"
            bounded(["npm","run","build","--","--outDir",str(build)],cwd=web,
                    env={**env,**lane["web"],"VITE_LAYOUT109_PREVIEW":"true","VITE_VOLCANO110_PREVIEW":"true"},timeout=180)
            guard(read_json((build/"site-profile.json").read_bytes())["siteId"]==SITE_A,"one_a_web_profile")
            advance("launcher")
            shutil.copyfile(axe_asset,edge/"axe.min.js")
            # Vite-pinned esbuild compiles the private node wrapper once; app build stays one A-on fingerprint.
            bounded(["node_modules/.bin/esbuild",VISUAL_ENTRY,"--bundle",
                     "--platform=node","--external:@playwright/test","--external:axe-core","--outfile="+VISUAL_BINARY],
                    cwd=web,env=env,timeout=20)
            (fixture/"quiet.sql").write_bytes(QUIET_SQL)
            shutil.copyfile(fixture_root/"seed.py",fixture/"seed.py")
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

            settings = fixture_secrets()
            seed = seed_env_for(settings)
            redis = fixture/"redis.conf"
            redis.write_text("bind 0.0.0.0\nprotected-mode yes\nrequirepass "+settings["REDISCLI_AUTH"]+"\n")
            redis.chmod(0o644)
            (fixture/"seed.py").chmod(0o644)
            pin = make_tls(edge,env)["a-on"]
            spki = bytearray(base64.b64decode(pin)); spki[0] ^= 1
            wrong_pin = base64.b64encode(spki).decode()
            (edge/"nginx.conf").write_text(edge_config((web/"nginx/default.conf").read_text()))
            config = one_a_topology(composition(api=tags["api"],django=tags["django"],environment=settings,redis_conf=redis),
                                    profiles,pins["edge"],fixture,seed)
            path = fixture/"compose.json"
            path.write_text(json.dumps(config))
            def compose(*args, **kwargs):
                return docker("compose","-f",str(path),"--project-name",project,*args,**kwargs)
            normalized = read_json(compose("config","--format","json",output=True))
            audit(normalized,fixture,ROOT/"postgres/bootstrap-workspace-role.sh",api_image=tags["api"],
                  django_image=tags["django"],edge_image=pins["edge"],postgres=POSTGRES,redis=REDIS)
            advance("schema")
            try:
                compose("up", "-d", "--no-build", "--pull", "never", "--wait", "--wait-timeout", "70",
                        "postgres", "redis", timeout=110)
                for task, *arguments in [("roles",), ("api-migrate",), ("django","manage.py","migrate","--noinput")]:
                    compose("run", "-T", "--rm", "--no-deps", task, *arguments, timeout=160)
                advance("seed")
                compose("run", "-T", "--rm", "--no-deps", "seed", timeout=90)

                advance("identity")
                admin = ["-U",settings["POSTGRES_USER"],"-d",settings["POSTGRES_DB"]]
                actors_raw = compose("exec","-T","postgres","psql","-X","-A","-t","-q","-v","ON_ERROR_STOP=1",
                                     *admin,"-f","-",data=SEED_SQL,output=True)
                seed_actors(actors_raw)  # prove synthetic membership; never forward actor IDs
                observer = secrets.token_hex(24)
                grant = (fixture_root/"fixture-grants.sql").read_text().replace("__READ_PASS__",observer)
                compose("exec","-T","postgres","psql","-X","-v","ON_ERROR_STOP=1",*admin,data=grant.encode())
                pg = dict(PGPASSWORD=observer,PGUSER="m3_preview_ro",PGDATABASE="base2_e2e_leads_compose",
                          PGHOST="127.0.0.1",PGPORT="5432",PGOPTIONS="-c statement_timeout=4000",PGCONNECT_TIMEOUT="3")
                forwarded = [part for key in pg for part in ("-e",key)]
                rls = b"""BEGIN TRANSACTION READ ONLY;
SELECT current_database(),current_user,
  (SELECT count(*) FROM api_identity_organizations WHERE tenant_id='lead-e2e-m3-a'),
  (SELECT count(*) FROM sitecontent_formdeliveryoutbox
      WHERE adapter<>'disabled' OR attempts<>0 OR delivered_at IS NOT NULL);
COMMIT;
"""
                observed = bounded([*docker_cmd,"compose","-f",str(path),"--project-name",project,"exec","-T",
                    *forwarded,"postgres","psql","-X","-A","-t","-q","-v","ON_ERROR_STOP=1","-f","-"],
                    env={**env,**pg},data=rls,output=True)
                guard(observed==b"base2_e2e_leads_compose|m3_preview_ro|0|0\n","one_a_observer_scope")
                advance("edge")
                compose("up","-d","--no-build","--pull","never","--wait","--wait-timeout","70","api-a-on",timeout=110)
                compose("up","-d","--no-build","--pull","never","edge")
                network = project+"_isolated"
                bridge, = read_json(docker("network","inspect",network,output=True))
                guard(bridge["Internal"] is True and bridge["Driver"]=="bridge"
                      and bridge["Labels"]["com.docker.compose.project"]==project,"one_a_internal_bridge")
                def container(service,image):
                    locator = compose("ps","-q",service,output=True).decode().strip()
                    row, = read_json(docker("inspect",locator,output=True))
                    host = exact_host_endpoint(row,network,locator,image,bridge["IPAM"]["Config"][0]["Subnet"])
                    guard(row["Config"]["Labels"]["com.docker.compose.service"]==service,"one_a_container_service")
                    return locator, host
                edge_image = docker("image","inspect","--format","{{.Id}}",pins["edge"],output=True).decode().strip()
                _, host = container("edge",edge_image)
                api_id, _ = container("api-a-on",ids["api"])
                advance("edge-readiness")
                await_edge_port(host)
                advance("edge-profile")
                relay = PrivateEdgeRelay(host,8441)
                thread = threading.Thread(target=relay.serve_forever,daemon=True); thread.start()
                owned.callback(relay.server_close); owned.callback(relay.shutdown)
                origin = "https://127.0.0.1:"+str(relay.server_address[1])
                ctx = ssl.create_default_context(cafile=str(edge/"ca.crt"))
                class NoRedirect(urllib.request.HTTPRedirectHandler):
                    def redirect_request(self,*args,**kwargs):
                        return None
                opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect(),
                                                  urllib.request.HTTPSHandler(context=ctx))
                for route in ("/site-profile.json","/api/site"):
                    with opener.open(origin+route,timeout=4) as response:
                        body=response.read(32769)
                        guard(len(body)<=32768 and json.loads(body)["siteId"]==SITE_A,"one_a_origin_profile")
                advance("browser")
                plan=dict(project=project,dir=tmp,docker=docker_bin,container=api_id,image=ids["api"],
                          origin=origin,pin=pin,wrongPin=wrong_pin,observerPassword=observer,
                          ownerPassword=seed["BASE2_M3_E2E_OWNER_PASSWORD"])
                node_env={**env,"NODE_EXTRA_CA_CERTS":str(edge/"ca.crt")}
                result=bounded(["node",VISUAL_BINARY],cwd=web,env=node_env,
                    data=json.dumps(plan).encode(),timeout=180,output=True,allow_test_failure=True)
                guard(len(result)<=4096,"one_a_browser_result_bound")
                browser_result=read_json(result)
                attempt=stage_report(browser_result,cleaned=True)
                guard(attempt["status"]=="passed","one_a_browser_incomplete")
                report["stages"]["browser"]="passed"
            finally:
                cleanup_started = time.monotonic()
                try:
                    compose("down","--volumes","--timeout","6",timeout=70)
                    for command in (("ps","--all"),("network","ls"),("volume","ls")):
                        guard(not docker(*command,"--quiet","--filter",f"label=com.docker.compose.project={project}",
                                         output=True).strip(),"one_a_teardown_resources")
                    cleaned=True
                    report["stages"]["compose-cleanup"]="passed"
                except Exception:
                    report["stages"]["compose-cleanup"]="failed"
                finally:
                    report["elapsed_ms"]["compose-cleanup"] = min(900000, int((time.monotonic()-cleanup_started)*1000))
    except Exception:
        report["stages"][stage]="failed"
        report["first_failure_stage"]=stage
    finally:
        report["elapsed_ms"][stage] = min(900000, int((time.monotonic()-stage_started)*1000))
    if browser_result is not None:
        try: report["acceptance"]=stage_report(browser_result,cleaned=cleaned)
        except Exception: report["acceptance"]={"status":"failed","reason":"one_a_browser_report_rejected"}
    if cleaned and all(value=="passed" for value in report["stages"].values()) and report.get("acceptance",{}).get("status")=="passed":
        report["status"]="passed"
    print(json.dumps(report,sort_keys=True))
    return 0 if report["status"]=="passed" else 1


if __name__=="__main__":
    raise SystemExit(main())
