"""Conditional synthetic M3 precheck, using only the prior exact backend recipes."""
from contextlib import ExitStack
import copy
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import tempfile

from .backend_recipe import POSTGRES, REDIS, composition, fixture_secrets
from .discriminator import CHECKS, probe_exact, verify_full_schema, create_proof_roles, cmd as execute
from .profile_adapter import APP_COMMIT, APP_TREE, assert_exact_worktree, compile_synthetic
from scripts.python.site_wizard_native_preload import _override_dockerfile, _read_lock

ROOT = Path(__file__).resolve().parents[2]
SOURCE = Path(__file__).resolve().parent
BRANCH = "refs/heads/experiment/base2-m3-db-precheck-20261209"
LANES = ("a-on", "b-on", "a-off")
IMAGE_ID = re.compile(r"sha256:[a-f0-9]{64}")
STAGES = ("exact_context","pinned_base_images","profiles","api_build","django_build",
          "compose_contract","migrations_and_grants","verified_schema","synthetic_seed",
          "before_api","secure_api_readiness","after_api","owned_cleanup")


def guard(value):
    if not value:
        raise RuntimeError("disposable_trial_guard")


def synthetic_seed(fixture, env, lanes):
    profile = {row["lane"]:row for row in lanes}
    items = {"BASE2_M3_E2E_EXTENDED":"1", "BASE2_M3_E2E_SEED":"1","PYTHONPATH":"/app",
             "BASE2_M3_E2E_SITE":profile["a-on"]["site"],"BASE2_M3_E2E_OTHER_SITE":profile["b-on"]["site"],
             "BASE2_M3_E2E_DATABASE_URL":"postgresql://{}:{}@127.0.0.1:5432/{}".format(
                   env["POSTGRES_USER"],env["POSTGRES_PASSWORD"],env["POSTGRES_DB"])}
    for key in ("OWNER","OTHER_OWNER","COLLEAGUE"):
        items["BASE2_M3_E2E_"+key+"_EMAIL"]=key.lower().replace("_","-")+"@example.invalid"
        items["BASE2_M3_E2E_"+key+"_PASSWORD"]=secrets.token_hex(24)
    shutil.copyfile(SOURCE/"seed.py",fixture/"seed.py")
    (fixture/"seed.py").chmod(0o644)
    return items


def make_compose(api,django,env,redis,lanes,fixture):
    result=composition(api=api,django=django,environment=env,redis_conf=redis)
    services=result["services"]
    health = services["postgres"]["healthcheck"]["test"]
    guard(health[:2]==["CMD","pg_isready"])
    services["postgres"]["healthcheck"]["test"] = health[:2]+["-h","127.0.0.1"]+health[2:]
    default=services.pop("api-on")
    services.pop("api-off")
    services.pop("probe")
    services["django"].pop("volumes")
    guard(tuple(row["lane"] for row in lanes)==LANES)
    for row in lanes:
        lane=row["lane"]
        config=copy.deepcopy(default)
        config["environment"].update(row["api"],AUTH_REFRESH_COOKIE="true",
          COOKIE_SECURE="true",COOKIE_SAMESITE="Lax",JWT_ISSUER="m3-browser-"+lane,
          JWT_AUDIENCE="m3-browser-"+lane,JWT_SECRET=secrets.token_hex(32))
        services["api-"+lane]=config
    services["seed"]={"image":api,"platform":"linux/amd64","pull_policy":"never",
        "network_mode":"service:postgres","entrypoint":["python","/m3-seed.py"],
        "volumes":[str(fixture/"seed.py")+":/m3-seed.py:ro"],
        "environment":synthetic_seed(fixture,env,lanes),"cap_drop":["ALL"],
        "read_only":True,"tmpfs":["/tmp"],"security_opt":["no-new-privileges:true"]}
    return result


def topology(config, lanes, fixture, api):
    services=config["services"]
    guard(set(services)=={"postgres","redis","roles","api-migrate","django","seed",
                          *{"api-"+key for key in LANES}})
    guard(set(config["networks"])=={"isolated"} and config["networks"]["isolated"]["internal"] is True
          and set(config["volumes"])=={"pgdata"} and not config["volumes"]["pgdata"].get("external"))
    for name, service in services.items():
        guard(service["platform"]=="linux/amd64" and service["pull_policy"]=="never"
          and not any(service.get(k) for k in ("ports","build","expose","privileged","devices","external_links")))
        if name=="seed":
            guard(service.get("network_mode")=="service:postgres" and not service.get("networks"))
        else:
            guard(not service.get("network_mode") and set(service["networks"])=={"isolated"})
        for mount in service.get("volumes",()):
            safe = (
              ("redis","/m3-redis.conf",str(fixture/"redis.conf")),
              ("seed","/m3-seed.py",str(fixture/"seed.py")),
              ("roles","/m3-bootstrap.sh",str(ROOT/"postgres/bootstrap-workspace-role.sh")),
            )
            if name=="postgres":
                guard(mount["type"]=="volume" and mount["source"]=="pgdata"
                       and mount["target"]=="/var/lib/postgresql/data")
            else:
                guard(mount["type"]=="bind" and mount["read_only"] is True
                      and (name,mount["target"],mount["source"]) in safe)
    guard(services["postgres"]["healthcheck"]["test"][:4]==["CMD","pg_isready","-h","127.0.0.1"])
    for row in lanes:
        service=services["api-"+row["lane"]]
        values=service["environment"]
        guard(service["image"]==api and all(values[key]==val for key,val in row["api"].items())
              and values["BASE2_EMAIL_ADAPTER"]=="disabled" and values["AUTH_REFRESH_COOKIE"]=="true"
              and values["COOKIE_SECURE"]=="true" and values["COOKIE_SAMESITE"]=="Lax"
              and values["DB_USER"] != services["postgres"]["environment"]["POSTGRES_USER"])


def run():
    report={"scope":"m3_exact_full_schema_precheck_only","app_commit":APP_COMMIT,"app_tree":APP_TREE,
            "stages":{key:"not_run" for key in STAGES},"browser":False}
    destination=Path(os.environ["RUNNER_TEMP"])/"m3-full-precheck-verdict.json"
    stage="exact_context"
    project="m3fullprecheck"+secrets.token_hex(6)

    def mark(key):
        nonlocal stage
        report["stages"][stage]="passed"
        stage=key

    try:
        guard(os.environ.get("BASE2_M3_APPROVED_DISPOSABLE_TRANSPORT")=="1"
              and os.environ.get("GITHUB_REPOSITORY")=="woodkill00/base2"
              and os.environ.get("GITHUB_REF")==BRANCH
              and os.environ.get("GITHUB_EVENT_NAME")=="push" and os.environ.get("GITHUB_RUN_ATTEMPT")=="1")
        report.update(run_id=int(os.environ["GITHUB_RUN_ID"]),overlay=os.environ["GITHUB_SHA"])
        stock=json.loads((Path(os.environ["RUNNER_TEMP"])/"m3-stock-transport-verdict.json").read_bytes())
        guard(stock["status"]=="passed" and stock["cleanup"]=="passed"
              and set(stock["checks"])==CHECKS and all(v=="passed" for v in stock["checks"].values()))
        with tempfile.TemporaryDirectory(prefix="base2-m3-full-precheck-",dir="/tmp") as temp, ExitStack() as undo:
            fixture=Path(temp)
            dconf=fixture/".docker"
            dconf.mkdir(mode=0o700)
            env={"PATH":os.environ["PATH"],"HOME":temp,"CI":"true","DOCKER_CONFIG":str(dconf)}
            docker=shutil.which("docker")
            guard(docker is not None and Path("/var/run/docker.sock").is_socket())
            prefix=["--host","unix:///var/run/docker.sock","--config",str(dconf)]
            def cli(*args,**kw): return execute([docker,*prefix,*args],env=env,**kw)
            mark("pinned_base_images")
            pins=_read_lock(json.loads((ROOT/"scripts/config/site-wizard-native-images.json").read_text()))
            for ref in (POSTGRES, REDIS, pins["python_api"],pins["python_django"]):
                if ref != POSTGRES:  # Verified stock image already exists on this worker.
                    cli("pull","--platform","linux/amd64",ref,timeout=180)
                image,=json.loads(cli("image","inspect",ref,reply=True))
                guard(image["Os"]=="linux" and image["Architecture"]=="amd64"
                      and IMAGE_ID.fullmatch(image["Id"])
                      and any(rd.endswith(ref.split("@")[1]) for rd in image["RepoDigests"]))
            mark("profiles")
            app=fixture/"app"
            execute(["git","worktree","add","--detach",str(app),APP_COMMIT],env=env,timeout=70)
            undo.callback(execute,["git","worktree","remove","--force",str(app)],env=env,timeout=25)
            app.chmod(0o700)
            assert_exact_worktree(app)
            profile=compile_synthetic(app)
            lanes=profile["lanes"]
            report["profile_digests"]=profile["profile_digests"]
            images={}
            for role in ("api","django"):
                mark(role+"_build")
                source=app/role
                target=fixture/(role+".Dockerfile")
                target.write_text(_override_dockerfile((source/"Dockerfile").read_text(),role,pins))
                tag=project+"-"+role+":isolated"
                cli("build","--platform","linux/amd64","--pull=false","--file",str(target),
                    "--tag",tag,"--label","org.opencontainers.image.revision="+APP_COMMIT,str(source),timeout=520)
                undo.callback(cli,"image","rm",tag)
                identity=cli("image","inspect","--format","{{.Id}}",tag,reply=True).decode().strip()
                guard(IMAGE_ID.fullmatch(identity))
                images[role]=(tag,identity)
            report["images"]={key:val[1] for key,val in images.items()}
            mark("compose_contract")
            settings=fixture_secrets()
            redis=fixture/"redis.conf"
            redis.write_text("bind 0.0.0.0\nprotected-mode yes\nrequirepass "+settings["REDISCLI_AUTH"]+"\n")
            redis.chmod(0o644)
            config=fixture/"compose.json"
            config.touch(mode=0o600)
            config.write_text(json.dumps(make_compose(images["api"][0],images["django"][0],settings,redis,lanes,fixture)))
            ca=[*prefix,"compose","-f",str(config),"--project-name",project]
            def compose(*args,**kw): return execute([docker,*ca,*args],env=env,**kw)
            topology(json.loads(compose("config","--format","json",reply=True)),lanes,fixture,images["api"][0])
            try:
                mark("migrations_and_grants")
                compose("up","-d","--no-build","--pull","never","--wait","--wait-timeout","70","postgres","redis",timeout=105)
                for lane, *tail in [("roles",),("api-migrate",),("django","manage.py","migrate","--noinput")]:
                    compose("run","-T","--rm","--no-deps",lane,*tail,timeout=160)
                mark("verified_schema")
                report["schema"]=verify_full_schema(compose)
                guard(all(v=="passed" for v in report["schema"].values()))
                mark("synthetic_seed")
                compose("run","-T","--rm","--no-deps","seed",timeout=80)
                reader_pass,mutator_pass=secrets.token_hex(24),secrets.token_hex(24)
                create_proof_roles(compose,owner="m3_owner",reader_pass=reader_pass,mutator_pass=mutator_pass)
                mark("before_api")
                test=lambda key:probe_exact(key,directory=fixture,docker=docker,compose_args=ca,reader_pass=reader_pass,env=env)
                report["before_api"]=test("after_seed")
                guard(all(v=="passed" for v in report["before_api"].values()))
                mark("secure_api_readiness")
                compose("up","-d","--no-build","--pull","never","--wait","--wait-timeout","70",
                        *("api-"+key for key in LANES),timeout=105)
                for lane in LANES:
                    ident=compose("ps","-q","api-"+lane,reply=True).decode().strip()
                    guard(re.fullmatch("[0-9a-f]{64}",ident))
                    data,=json.loads(cli("inspect",ident,reply=True))
                    guard(data["Image"]==images["api"][1] and data["State"]["Health"]["Status"]=="healthy"
                          and not any(data["NetworkSettings"].get("Ports",{}).values()))
                    site_check=("from urllib.request import urlopen; import json; "
                                "r=urlopen('http://127.0.0.1:5001/api/site',timeout=3); "
                                "print(json.loads(r.read(32768))['siteId'])")
                    reported=compose("exec","-T","api-"+lane,"python","-c",site_check,
                                     reply=True,timeout=10).decode().strip()
                    guard(reported==next(row["site"] for row in lanes if row["lane"]==lane))
                mark("after_api")
                report["after_api"]=test("after_api_ready")
                guard(all(v=="passed" for v in report["after_api"].values()))
                report["stages"][stage]="passed"
            finally:
                try:
                    compose("down","--volumes","--timeout","6",timeout=65)
                    for args in [("ps","--all"),("network","ls"),("volume","ls")]:
                        guard(not cli(*args,"--quiet","--filter",
                                   "label=com.docker.compose.project="+project,reply=True).strip())
                    report["stages"]["owned_cleanup"]="passed"
                except Exception:
                    report["stages"]["owned_cleanup"]="failed"
    except Exception:
        report["stages"][stage]="failed"
        report["first_failure_stage"]=stage
    report["status"]="passed" if all(v=="passed" for v in report["stages"].values()) else "failed"
    destination.write_text(json.dumps(report,sort_keys=True)+"\n")
    print(json.dumps(report,sort_keys=True))
    return 0 if report["status"]=="passed" else 1


if __name__=="__main__":
    raise SystemExit(run())
