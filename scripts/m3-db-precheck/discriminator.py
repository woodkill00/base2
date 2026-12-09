#!/usr/bin/env python3
"""Disposable-stock-PG Compose/psql discriminator only; never launches hosted CI."""

import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import tempfile

POSTGRES = "mirror.gcr.io/library/postgres@sha256:075f7ba66bc9b3ce7d6b8b635208ff61cd7cf1a67d71ec530eec5d7ae0cbe571"
DB = "base2_e2e_leads_compose"
SOURCE = Path(__file__).resolve().parent
EXPECTED_STOCK = {"postgres"}
CODES = {
    "passed", "exec_failed", "stdin_failed", "empty_stdout", "composite_mismatch",
    "invalid_stdout_shape", "database_identity_mismatch", "verifier_role_mismatch",
    "primary_tenant_unverified", "secondary_tenant_unverified", "outbox_not_quiet",
    "select1_output_mismatch",
}
CHECKS = {"direct_original","direct_split","wrapper_original","wrapper_split",
          "container_original_stdin","container_select1_stdin","container_select1_flag"}


def guard(check):
    if not check:
        raise RuntimeError("fixture_guard")


def cmd(args, *, env, data=None, timeout=45, reply=False, allow_failure=False):
    completed = subprocess.run(args, input=data, env=env, check=False, timeout=timeout,
        stdout=subprocess.PIPE if reply else subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    guard(completed.returncode == 0 or (allow_failure and completed.returncode == 1))
    if reply:
        guard(len(completed.stdout) < 65536)
    return completed.stdout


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

def create_proof_roles(compose, *, owner, reader_pass, mutator_pass):
    # The SQL is exactly the original trial's least-privilege disposable grants.
    sql = (SOURCE / "fixture-grants.sql").read_text()
    sql = sql.replace("__READ_PASS__", reader_pass).replace("__MUTATE_PASS__", mutator_pass)
    compose("exec","-T","postgres","psql","-X","-v","ON_ERROR_STOP=1","-U",owner,
            "-d",DB,data=sql.encode())


def probe_exact(label, *, directory, docker, compose_args, reader_pass, env):
    guard(label in {"stock_transport", "after_seed", "after_api_ready"})
    wrapper = directory / (label + "-psql")
    config = directory / (label + ".json")
    split = compose_args.index("compose")
    prefix = compose_args[:split]
    project = compose_args[-1]
    guard(re.fullmatch(r"m3(?:transport|fullprecheck)[0-9a-f]{12}", project))
    ident = cmd([docker,*compose_args,"ps","-q","postgres"],env=env,reply=True).decode().strip()
    guard(re.fullmatch(r"[0-9a-f]{64}",ident))
    observed,=json.loads(cmd([docker,*prefix,"container","inspect",ident],env=env,reply=True))
    labels=observed["Config"]["Labels"]
    guard(observed["Id"]==ident and labels["com.docker.compose.project"]==project
          and labels["com.docker.compose.service"]=="postgres" and observed["State"]["Running"] is True
          and observed["Config"]["Image"]==POSTGRES
          and set(observed["NetworkSettings"]["Networks"])=={project+"_isolated"}
          and not any(observed["NetworkSettings"].get("Ports",{}).values()))
    psql_wrapper(wrapper, [docker, *compose_args], ["m3_preview_mutator","m3_preview_ro"])
    config.write_text(json.dumps({"docker": docker, "composeArgs": compose_args, "dockerPrefix": prefix,
                                  "inspectedPgContainer": ident, "wrapper": str(wrapper),
                                  "readerPassword": reader_pass}))
    config.chmod(0o600)
    try:
        raw = cmd(["node", str(SOURCE / "probe.mjs"), str(config)], env=env,
                  reply=True, timeout=40, allow_failure=True)
        row = json.loads(raw)
        guard(set(row) == CHECKS and all(isinstance(v,str) and v in CODES for v in row.values()))
        return row
    finally:
        config.unlink()
        wrapper.unlink()


def verify_full_schema(compose, *, owner="m3_owner"):
    """Read metadata only, after the exact previous API/Django migration steps."""
    sql = b"""BEGIN TRANSACTION READ ONLY;
    SELECT json_build_object(
      'django_merge_leaf', EXISTS (SELECT 1 FROM django_migrations
        WHERE app='sitecontent' AND name='0047_merge_feature126_preview_and_lead_privacy'),
      'api_identity_tables', to_regclass('public.api_identity_organizations') IS NOT NULL
        AND to_regclass('public.api_identity_memberships') IS NOT NULL,
      'outbox_tables', to_regclass('public.sitecontent_formdeliveryoutbox') IS NOT NULL
        AND to_regclass('public.api_email_outbox') IS NOT NULL,
      'canonical_unassign_trigger', EXISTS (SELECT 1 FROM pg_trigger
        WHERE tgrelid=to_regclass('public.api_identity_memberships')
          AND tgname='lead_inbox_unassign' AND NOT tgisinternal AND tgenabled='O')
    );
    COMMIT;
    """
    raw = compose("exec","-T","postgres","psql","-X","-A","-t","-q","-v","ON_ERROR_STOP=1",
                  "-U",owner,"-d",DB,"-f","-",data=sql,reply=True)
    result = json.loads(raw)
    expected = {"django_merge_leaf","api_identity_tables","outbox_tables","canonical_unassign_trigger"}
    guard(set(result)==expected and all(type(v) is bool for v in result.values()))
    return {key: "passed" if value else "failed" for key,value in result.items()}


def run():
    # Optional future full-schema callers use probe_exact() only from the audited old
    # exact minimal backend Compose runner; this CLI never builds or starts that lane.
    if os.environ.get("BASE2_M3_APPROVED_DISPOSABLE_TRANSPORT") != "1":
        print(json.dumps({"scope":"stock-postgresql-compose-transport-only","checks":{},
                          "cleanup":"not_run","status":"failed","stage_failure":"disposable_opt_in"}))
        return 2
    report = {"scope":"stock-postgresql-compose-transport-only","checks":{},"cleanup":"not_run"}
    stage = "engine"
    project = "m3transport" + secrets.token_hex(6)
    docker = shutil.which("docker")
    try:
        guard(docker is not None and Path("/var/run/docker.sock").is_socket())
        with tempfile.TemporaryDirectory(prefix="base2-m3-transport-",dir="/tmp") as tmp:
            private = Path(tmp)
            dconf = private / "docker"
            dconf.mkdir(mode=0o700)
            env = {"PATH":os.environ["PATH"],"HOME":tmp,"DOCKER_CONFIG":str(dconf)}
            prefix = ["--host","unix:///var/run/docker.sock","--config",str(dconf)]
            def cli(*args, **kw):
                return cmd([docker,*prefix,*args],env=env,**kw)
            engine = cli("version","--format","{{.Server.Version}}",reply=True).decode().strip()
            compose_version = cli("compose","version","--short",reply=True).decode().strip()
            guard(re.fullmatch(r"[0-9.]+",engine) and int(engine.split(".")[0])>=28
                  and re.fullmatch(r"v?[0-9.]+",compose_version))
            report.update(engine=engine,compose=compose_version)
            stage = "exact_cli_versions"
            # Stock forensics: versions are deliberate experimental inputs, not optional metadata.
            node_version=cmd(["node","--version"],env=env,reply=True).decode().strip()
            guard(engine=="28.0.4" and compose_version.lstrip("v")=="2.38.2" and node_version=="v24.20.0")
            report["node"]=node_version
            stage = "postgres_image_pull"
            cli("pull","--platform","linux/amd64",POSTGRES,timeout=180)
            stage = "pinned_local_postgres"
            image, = json.loads(cli("image","inspect",POSTGRES,reply=True))
            guard(image["Os"]=="linux" and image["Architecture"]=="amd64"
                  and any(rd.endswith(POSTGRES.split("@")[1]) for rd in image["RepoDigests"]))
            report["postgres_image"] = image["Id"]
            fixture = {
                "services":{"postgres":{"image":POSTGRES,"platform":"linux/amd64",
                    "pull_policy":"never","networks":["isolated"],
                    "environment":{"POSTGRES_DB":DB,"POSTGRES_USER":"m3_owner",
                                   "POSTGRES_PASSWORD":secrets.token_hex(24)},
                    "volumes":["pgdata:/var/lib/postgresql/data"],
                    "healthcheck":{"test":["CMD","pg_isready","-h","127.0.0.1","-U","m3_owner","-d",DB],
                                   "interval":"2s","timeout":"3s","retries":30}}},
                "networks":{"isolated":{"internal":True,"driver":"bridge"}},
                "volumes":{"pgdata":{}},
            }
            config = private / "compose.json"
            config.touch(mode=0o600,exist_ok=False)
            config.write_text(json.dumps(fixture))
            ca = [*prefix,"compose","-f",str(config),"--project-name",project]
            def compose(*args, **kw):
                return cmd([docker,*ca,*args],env=env,**kw)
            stage = "compose_topology"
            parsed = json.loads(compose("config","--format","json",reply=True))
            guard(set(parsed["services"])==EXPECTED_STOCK
                  and parsed["networks"]["isolated"].get("internal") is True
                  and set(parsed["networks"])=={"isolated"} and set(parsed["volumes"])=={"pgdata"})
            one=parsed["services"]["postgres"]
            guard(one["image"]==POSTGRES and one["pull_policy"]=="never"
                  and not any(one.get(k) for k in ("ports","expose","network_mode","privileged","build","devices"))
                  and set(one["networks"])=={"isolated"}
                  and one["healthcheck"]["test"]==["CMD","pg_isready","-h","127.0.0.1","-U","m3_owner","-d",DB])
            try:
                stage = "stock_postgres"
                compose("up","-d","--no-build","--pull","never","--wait","--wait-timeout","65","postgres",timeout=90)
                stage = "synthetic_marker_subset"
                sql = (SOURCE / "transport-shape.sql").read_bytes()
                compose("exec","-T","postgres","psql","-X","-v","ON_ERROR_STOP=1","-U",
                        "m3_owner","-d",DB,data=sql)
                reader_pass, mutator_pass = secrets.token_hex(24), secrets.token_hex(24)
                create_proof_roles(compose,owner="m3_owner",reader_pass=reader_pass,
                                   mutator_pass=mutator_pass)
                stage = "exact_node_exec"
                report["checks"] = probe_exact("stock_transport",directory=private,docker=docker,
                    compose_args=ca,reader_pass=reader_pass,env=env)
            finally:
                try:
                    compose("down","--volumes","--timeout","5",timeout=55)
                    for args in [("ps","--all"),("network","ls"),("volume","ls")]:
                        guard(not cli(*args,"--quiet","--filter",
                             f"label=com.docker.compose.project={project}",reply=True).strip())
                    report["cleanup"]="passed"
                except Exception:
                    report["cleanup"]="failed"
    except Exception:
        report["stage_failure"]=stage
    report["status"]="passed" if (report["cleanup"]=="passed" and set(report["checks"])==CHECKS
         and all(v=="passed" for v in report["checks"].values())) else "failed"
    print(json.dumps(report,sort_keys=True))
    return 0 if report["status"]=="passed" else 1


if __name__ == "__main__":
    raise SystemExit(run())
