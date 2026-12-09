"""Source-only orchestrator for one disposable M1 canonical sign-in qualification."""
from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import select
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
from time import monotonic, time
from uuid import uuid4

APP = "0d970ccecc97e8783e28e5e7273431723f0f1285"
TREE = "77f02b5b1a571c56b8c3699a2ef9bdf6723fdc57"
PARENT = "5950da014f14f935c31727b590d5cd687897e554"
DB = "base2_m1_canonical_fixture"
PROJECT_PATTERN = "m1canon[a-f0-9]{12}"
PG = "mirror.gcr.io/library/postgres@sha256:075f7ba66bc9b3ce7d6b8b635208ff61cd7cf1a67d71ec530eec5d7ae0cbe571"
REDIS = "mirror.gcr.io/library/redis@sha256:b5dee736fa6758052556cc97b5d5423177dcd8e26ce9746e6e3d58484a5a4143"
IMAGES = {"api":"sha256:1475c4f5b6bcb7d35e57661d6f5d7429ec4041275633c15f2b49350ac898276d",
          "django":"sha256:4a68d3169325c47e1bafbb86425220f03fbdff6f079a419e8d39407183288217"}
FIXTURES = {
    "canonical_fixture_helper.py":"d15eccdd43f4486d37ae4aebf0f4b36f1305f0c71d47cfc0aa28536a0684e52d",
    "canonical_fixture_portal.py":"fb78997a76f6f129a771b458b3c0e8a3406ade304bab3a0b8fd0f0d2b467a2a8",
    "seed.py":"f4e193026d2cd897c1e1dc35d0779655ca384251c1ace3d31db45af92f6ce1e5",
    "browser.cjs":"27bb02fa3b8dc36ace9378602b3a670be22244ad75274c119c4eea4bbf11e864",
    "verdict.cjs":"49eb4460e480cb4f7221811937473d3c247631b3b6989e41c0392ba1c12e7fd0",
    "relay_host.py":"96859b99a7bb832f142b9e40298c48cdb63b6d74b7c5282a6bf1193f50fd8402",
    "relay_container.py":"2e0389d605e154070f5a839d670a41af78401c6e9dd016e074bb8ffcfcc2cf06",
    "source_selector.py":"d4abb418387c230fa3cee382629556188d5c4f65626e2ef5bbb8bda5f97bc3f8",
    "bootstrap.py":"b5ddb41fdc8d9f3b2416a7004c71a67f18a9a30c43930ad0c1e9757de2243e5e",
    "security/wizard_preview_admission.py":"8f07d619dcd9a51239f4ac889feb995071cfed5ea976a69757c2336dc0894eb4",
    "security/wizard_preview_local_broker.py":"5b5131d89f45e46a9a36642fcae059015ec48e6eff33df7c6ace5e18911bb7b4",
}
PRIVATE_MOUNT = {"canonical_fixture_helper.py","canonical_fixture_portal.py","relay_container.py",
                 "bootstrap.py","security/wizard_preview_admission.py","security/wizard_preview_local_broker.py"}
ROLE_NAMES = {
    "WORKSPACE_DB":"m1_workspace","WORKSPACE_WORKER_DB":"m1_workspace_worker",
    "API_RUNTIME_DB":"m1_api_runtime","RUNTIME_WORKER_DB":"m1_runtime",
    "DATA_RIGHTS_WORKER_DB":"m1_data_rights","EMAIL_WORKER_DB":"m1_email_worker",
}
PORT = 18467
SAFE_STAGES = ("exact_source","pinned_inputs","browser_inputs","backend_images","compose_topology",
              "canonical_schema","synthetic_mfa_seed","tls_private_binding","native_signin","owned_teardown")


def require(value):
    if not value:
        raise RuntimeError("fixture_guard")


def run(argv, env, *, cwd=None, payload=None, deadline=45, limit=0):
    with tempfile.TemporaryFile() as combined:
        child = subprocess.run(argv, env=env, cwd=cwd, input=payload, stdout=combined if limit else subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=deadline, check=False)
        require(child.returncode == 0)
        combined.seek(0,2)
        require(combined.tell()<=limit)
        combined.seek(0)
        return combined.read(limit)


def consume(proc, limit, deadline):
    require(proc.stdout is not None)
    output = bytearray()
    while True:
        left = deadline - monotonic()
        require(left > 0 and select.select([proc.stdout], [], [], left)[0])
        data = os.read(proc.stdout.fileno(), min(1024,limit-len(output)+1))
        if not data:
            return bytes(output)
        output.extend(data)
        require(len(output)<=limit)


def first_line(proc):
    deadline = monotonic()+24
    output = bytearray()
    while len(output)<96:
        left = deadline-monotonic()
        require(left>0 and select.select([proc.stdout],[],[],left)[0])
        chunk=os.read(proc.stdout.fileno(),1)
        require(chunk)
        output.extend(chunk)
        if chunk==b"\n":
            return bytes(output)
    raise RuntimeError("fixture_ready_guard")


def stop(proc):
    if proc is None:
        return
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=3)
    for p in (proc.stdin, proc.stdout):
        if p and not p.closed:
            p.close()


def credential_plan():
    rows = {scene:{"password":secrets.token_urlsafe(28),
                   "totp":base64.b32encode(secrets.token_bytes(20)).decode("ascii")}
            for scene in ("owner_a","owner_b","admin_a")}
    return {"accounts":rows}


def browser_codes(rows):
    step=int(time())//30
    def totp(seed,counter):
        digest=hmac.digest(base64.b32decode(seed),struct.pack(">Q",counter),"sha1")
        offset=digest[-1]&15
        return f"{(struct.unpack('>I',digest[offset:offset+4])[0]&0x7fffffff)%1000000:06d}"
    result={}
    for name,row in rows["accounts"].items():
        unseen={totp(row["totp"],n) for n in range(step-2,step+4)}
        value=next(f"{i:06d}" for i in range(999999) if f"{i:06d}" not in unseen)
        result[name]={"password":row["password"],
                      "valid":{str(n):totp(row["totp"],n) for n in range(step-1,step+3)},
                      "wrong":value}
    return result


def credentials():
    secret=secrets.token_hex
    common={"POSTGRES_USER":"m1_seed_owner","POSTGRES_DB":DB,"POSTGRES_PASSWORD":secret(24)}
    for key,user in ROLE_NAMES.items():
        common[key+"_USER"]=user
        common[key+"_PASSWORD"]=secret(24)
    redis_password=secret(24)
    def key():
        return base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii")
    app={"ENV":"test","DB_HOST":"postgres","DB_PORT":"5432","DB_NAME":DB,"DB_SSLMODE":"disable",
         "BASE2_EMAIL_ADAPTER":"disabled","BASE2_M1_DISPOSABLE_CANONICAL_AUTH":"1",
         "PYTHONPATH":"/app:/m1","PYTHONDONTWRITEBYTECODE":"1"}
    admin={**app,**common,"DB_USER":common["POSTGRES_USER"],"DB_PASSWORD":common["POSTGRES_PASSWORD"]}
    runtime={**app,"DB_USER":common["API_RUNTIME_DB_USER"],"DB_PASSWORD":common["API_RUNTIME_DB_PASSWORD"],
         "WORKSPACE_DB_USER":common["WORKSPACE_DB_USER"],"WORKSPACE_DB_PASSWORD":common["WORKSPACE_DB_PASSWORD"],
         "JWT_SECRET":secret(32),"TOKEN_PEPPER":secret(32),"IDENTITY_ENCRYPTION_KEY":key(),
         "AUTH_REFRESH_COOKIE":"false","COOKIE_SECURE":"true","API_MIGRATIONS_ENABLED":"false",
         "BASE2_PROCESS_ROLE":"api","CELERY_BROKER_URL":f"redis://:{redis_password}@redis:6379/0",
         "CELERY_RESULT_BACKEND":f"redis://:{redis_password}@redis:6379/1",
         "CONTENT_WORKSPACE_STORAGE_BACKEND":"local","CONTENT_WORKSPACE_STORAGE_ROOT":"/tmp/m1-storage",
         "CONTENT_WORKSPACE_STORAGE_KEY":key()}
    return common,admin,runtime,redis_password


def topology(app, mount, redis_conf, images, common, admin, runtime, redis_password):
    def health(command):
        return {"test":command,"interval":"2s","timeout":"3s","retries":30}
    def service(image, **attrs):
        return {"image":image,"platform":"linux/amd64","pull_policy":"never","networks":["isolated"],**attrs}
    confined={"cap_drop":["ALL"],"security_opt":["no-new-privileges:true"],"read_only":True,"tmpfs":["/tmp"]}
    return {"services":{
      "postgres":service(PG,environment={k:common[k] for k in ("POSTGRES_USER","POSTGRES_PASSWORD","POSTGRES_DB")},
         volumes=["pgdata:/var/lib/postgresql/data"],healthcheck=health(
             ["CMD","pg_isready","-h","127.0.0.1","-U","m1_seed_owner","-d",DB])),
      "redis":service(REDIS,environment={"REDISCLI_AUTH":redis_password},command=["redis-server","/m1-redis.conf"],
         volumes=[str(redis_conf)+":/m1-redis.conf:ro"],
         healthcheck=health(["CMD-SHELL","redis-cli ping | grep -qx PONG"])),
      "roles":service(PG,environment=common,entrypoint=["/bin/sh","/m1-roles.sh"],
         volumes=[str(app/"postgres/bootstrap-workspace-role.sh")+":/m1-roles.sh:ro"],**confined),
      "migrate_api":service(images["api"],environment={**admin,"BASE2_PROCESS_ROLE":"migration",
          "API_MIGRATIONS_ENABLED":"true"},entrypoint=["python","-m","api.scripts.migrate"],**confined),
      "migrate_django":service(images["django"],environment={**admin,"DJANGO_SETTINGS_MODULE":"project.settings.base",
          "PYTHONPATH":"/app"},entrypoint=["python","manage.py","migrate","--noinput"],**confined),
      "seed":service(images["api"],environment={**admin,"IDENTITY_ENCRYPTION_KEY":runtime["IDENTITY_ENCRYPTION_KEY"]},
          entrypoint=["python","-B","/m1/seed.py"],volumes=[str(mount/"seed.py")+":/m1/seed.py:ro"],**confined),
      "auth":service(images["api"],environment=runtime,
          stdin_open=True,tty=False,entrypoint=["python","-B","/m1/bootstrap.py"],
          volumes=[str(mount/'auth')+":/m1:ro"],**confined)},
      "volumes":{"pgdata":{}},"networks":{"isolated":{"internal":True,"driver":"bridge"}}}


def audit_topology(rendered, expected):
    require(set(rendered["services"])==set(expected["services"]) and set(rendered["networks"])=={"isolated"}
            and rendered["networks"]["isolated"].get("internal") is True
            and set(rendered["volumes"])=={"pgdata"} and not rendered["volumes"]["pgdata"].get("external"))
    forbidden=("ports","expose","network_mode","privileged","build","devices","external_links","pid","ipc")
    for name,service in rendered["services"].items():
        before=expected["services"][name]
        require(service["image"]==before["image"] and service["platform"]=="linux/amd64"
            and service["pull_policy"]=="never" and set(service["networks"])=={"isolated"}
            and not any(service.get(key) for key in forbidden))
        require(sorted((x["source"],x["target"],x.get("read_only",False),x["type"])
                      for x in service.get("volumes",[])) ==
                sorted((v.split(":")[0],v.split(":")[1],v.endswith(":ro"),
                        "volume" if v.startswith("pgdata:") else "bind") for v in before.get("volumes",[])))
    require(not set(rendered["services"]["auth"]["environment"]) & {"POSTGRES_PASSWORD","POSTGRES_USER"}
            and rendered["services"]["auth"]["environment"]["DB_USER"]=="m1_api_runtime")


def strict_tls_mount(temp,mount,env):
    root=temp/"cert"
    root.mkdir(mode=0o700)
    def cert(args):
        run(["openssl",*args],env,cwd=root,deadline=15)
    cert(["req","-x509","-sha256","-nodes","-newkey","rsa:2048","-days","1",
          "-subj","/CN=Base2 Disposable M1 CA","-keyout","CA.key","-out","CA.pem",
          "-addext","basicConstraints=critical,CA:TRUE"])
    cert(["req","-nodes","-newkey","rsa:2048","-subj","/CN=127.0.0.1","-keyout","leaf.key","-out","leaf.csr"])
    (root/"extensions.cnf").write_text("subjectAltName=IP:127.0.0.1\nbasicConstraints=critical,CA:FALSE\nextendedKeyUsage=serverAuth\n")
    cert(["x509","-req","-sha256","-days","1","-in","leaf.csr","-CA","CA.pem","-CAkey","CA.key",
          "-CAcreateserial","-extfile","extensions.cnf","-out","leaf.pem"])
    cert(["verify","-CAfile","CA.pem","-verify_ip","127.0.0.1","leaf.pem"])
    # Top temp directory is 0700; bind only the selected private leaf and key
    # to the isolated fixture service, never the CA private key.
    tls=mount/"auth/tls"
    tls.mkdir()
    for name in ("leaf.key","leaf.pem"):
        shutil.copyfile(root/name,tls/name)
        (tls/name).chmod(0o444)
    import ssl
    leaf=ssl.PEM_cert_to_DER_cert((root/"leaf.pem").read_text())
    return root/"CA.pem", hashlib.sha256(leaf).hexdigest()


def enrolled_browser_home(temp, ca, env):
    home=temp/"browser-home"
    nss=home/".pki/nssdb"
    nss.mkdir(parents=True, mode=0o700)
    for name in ("config","cache","runtime","tmp"):
        (home/name).mkdir(mode=0o700)
    env={**env,"HOME":str(home),"XDG_CONFIG_HOME":str(home/"config"),"XDG_CACHE_HOME":str(home/"cache"),
         "XDG_RUNTIME_DIR":str(home/"runtime"),"TMPDIR":str(home/"tmp")}
    for args in (["-N","--empty-password"],["-A","-n","Base2 M1 fixture CA","-t","C,,","-i",str(ca)]):
        run(["certutil","-d","sql:"+str(nss),*args],env,deadline=10)
    return env


def observed_leaf(ca, expected):
    import socket
    import ssl
    context=ssl.create_default_context(cafile=str(ca))
    with socket.create_connection(("127.0.0.1",PORT),timeout=4) as raw:
        with context.wrap_socket(raw,server_hostname="127.0.0.1") as secure:
            require(hashlib.sha256(secure.getpeercert(binary_form=True)).hexdigest()==expected)



def main(opts):
    from importlib.util import module_from_spec, spec_from_file_location
    stage="exact_source"
    report={"scope":"m1_canonical_signin_only","app":APP,"tree":TREE,"stages":[],
      "preview_per_request_revocation":"not_run","generated_preview_bridge":"not_run",
      "human_t007":"not_run","canonical_challenge_replay":"not_run","owned_cleanup":False}
    managed=relay=relayer=browser=None
    app=cfg=None
    images={}
    owned_images=[]
    owned_started=False
    auth_output=browser_output=b""
    browser_exit=portal_exit=-1
    safe_verdict=None
    project="m1canon"+secrets.token_hex(6)
    origin=f"https://127.0.0.1:{PORT}"
    with tempfile.TemporaryDirectory(prefix="base2-canonical-m1-",dir="/tmp") as tmp:
      private=Path(tmp)
      env={"PATH":os.environ["PATH"],"HOME":tmp,"CI":"true","DOCKER_CONFIG":str(private/".docker"),
           "GIT_NO_LAZY_FETCH":"1","GIT_CONFIG_NOSYSTEM":"1","GIT_OPTIONAL_LOCKS":"0",
           "GIT_TERMINAL_PROMPT":"0","PLAYWRIGHT_BROWSERS_PATH":str(private/"chromium")}
      (private/".docker").mkdir(mode=0o700)
      src=fixture=None
      build_mount=private/"mount"
      auth_mount=build_mount/"auth"
      (auth_mount/"security").mkdir(parents=True)
      app=private/"app"
      source_code="source_opt_in"
      argv=["docker","--host","unix:///var/run/docker.sock","--config",env["DOCKER_CONFIG"]]
      def docker(*tail, **kw):
          return run([*argv,*tail],env,**kw)
      def done(next_stage):
          nonlocal stage
          report["stages"].append(stage)
          stage=next_stage
      try:
        require(os.environ.get("BASE2_M1_DISPOSABLE_CANONICAL_AUTH")=="1"
                and opts.stage_known_locked_assets in (True,False))
        source_code="source_workspace_paths"
        src=Path(opts.source).resolve(strict=True)
        fixture=Path(opts.fixtures).resolve(strict=True)
        require(src.is_dir() and fixture.is_dir() and fixture.is_relative_to(src))
        git=lambda *tail,**kw: run(["git","-C",str(src),"-c","core.hooksPath=/dev/null",
            "-c","core.fsmonitor=false","-c","submodule.recurse=false",
            "-c","protocol.allow=never",*tail],env,**kw)
        source_code="source_checkout_ownership"
        require(src.stat().st_uid == os.geteuid())
        source_code="source_sanitized_git_view"
        git_directory=Path(git("rev-parse","--absolute-git-dir",limit=4096).decode().strip())
        require(git_directory.is_dir() and git_directory.stat().st_uid==os.geteuid()
                and git("config","--type","bool","--default","false","--get","core.sparseCheckout",
                        limit=96).strip()==b"false")
        source_code="source_tmp_capacity"
        scratch=os.statvfs(private)
        require(scratch.f_bavail*scratch.f_frsize>=16*1024*1024
              and (scratch.f_files==0 or scratch.f_favail>1024))
        source_code="source_app_tree_reachable"
        require(git("rev-parse","--verify",APP+"^{tree}",limit=96).strip().decode()==TREE)
        source_code="source_app_parent_reachable"
        require(git("rev-parse","--verify",APP+"^1",limit=96).strip().decode()==PARENT)
        source_code="source_fixture_inventory"
        require(set(p.relative_to(fixture).as_posix() for p in fixture.rglob("*") if p.is_file())
                ==set(FIXTURES)|{"run.py"})
        source_code="source_fixture_integrity"
        for name,digest in FIXTURES.items():
            source=fixture/name
            require(not source.is_symlink() and source.resolve().is_relative_to(fixture))
            data=source.read_bytes()
            require(hashlib.sha256(data).hexdigest()==digest)
            if name in PRIVATE_MOUNT:
                (auth_mount/name).write_bytes(data)
            if name=="seed.py":
                (build_mount/name).write_bytes(data)
        source_code="source_selector_import"
        selector_source=(fixture/"source_selector.py").read_bytes()
        require(hashlib.sha256(selector_source).hexdigest()==FIXTURES["source_selector.py"])
        from types import ModuleType
        selector=ModuleType("m1_source_selector")
        exec(compile(selector_source,"<verified m1 source selector>","exec"),selector.__dict__)
        source_code="source_selective_object_extract"
        selector.materialize(src,app,env)
        source_code="source_pin_module_import"
        from importlib.machinery import ModuleSpec
        # These are intentionally namespace packages in this exact app tree.
        # Bind them exclusively to authenticated materialization before importing
        # their code; an ambient similarly named Python package cannot run.
        for package,directory in (("scripts",app/"scripts"),("scripts.python",app/"scripts/python")):
            require(package not in sys.modules and directory.is_dir())
            namespace=ModuleType(package)
            namespace.__package__=package
            namespace.__path__=[str(directory)]
            namespace.__spec__=ModuleSpec(package,loader=None,is_package=True)
            namespace.__spec__.submodule_search_locations=namespace.__path__
            sys.modules[package]=namespace
        sys.modules["scripts"].python=sys.modules["scripts.python"]
        from scripts.python import site_wizard_native_preload as preload
        require(Path(preload.__file__).resolve()
                == app/"scripts/python/site_wizard_native_preload.py")
        _override_dockerfile=preload._override_dockerfile
        source_code="source_pin_lock_decode"
        pins=preload._read_lock(json.loads((app/"scripts/config/site-wizard-native-images.json").read_text()))
        source_code="source_pin_lock_identity"
        require(all(pins["python_"+role].endswith("@"+expected) for role,expected in IMAGES.items()))
        done("pinned_inputs")
        pinned_code="pinned_certutil_available"
        require(shutil.which("certutil"))
        pinned_code="pinned_openssl_available"
        require(shutil.which("openssl"))
        pinned_code="pinned_node_version"
        require(run(["node","--version"],env,limit=32).strip()==b"v24.20.0")
        pinned_code="pinned_bundled_npm_version"
        require(run(["npm","--version"],env,limit=32).strip()==b"11.19.0")
        pinned_code="pinned_docker_engine_version"
        require(docker("version","--format","{{.Server.Version}}",limit=32).strip()==b"28.0.4")
        pinned_code="pinned_docker_compose_version"
        require(docker("compose","version","--short",limit=32).strip().lstrip(b"v")==b"2.38.2")
        pinned_code="pinned_stock_and_base_image_identity"
        def prove_pin(pin):
            if opts.stage_known_locked_assets:
                docker("pull","--platform","linux/amd64",pin,deadline=160)
            row,=json.loads(docker("image","inspect",pin,limit=18000))
            require(row["Os"]=="linux" and row["Architecture"]=="amd64" and
                    any(item.endswith(pin.split("@",1)[1]) for item in row["RepoDigests"]))
        for pin in (PG,REDIS,pins["python_api"],pins["python_django"]):
            prove_pin(pin)
        done("browser_inputs")
        web=private/"browser-src"
        web.mkdir()
        for f in (".npmrc","package.json","package-lock.json",
                  "scripts/apply-tooling-compatibility.cjs","scripts/tooling-compatibility.json"):
            target=web/f
            target.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(app/"react-app"/f,target)
        shutil.copytree(app/"react-app/patches",web/"patches")
        if opts.stage_known_locked_assets:
            run(["npm","ci","--legacy-peer-deps","--no-audit","--no-fund"],env,cwd=web,deadline=150)
            run(["node","node_modules/playwright/cli.js","install","--with-deps","chromium"],env,cwd=web,deadline=220)
        else:
            # Offline mode requires an independently verified owned staging input, not a
            # random mutable npm tree. A private execution review must supply this input.
            require(opts.staged_browser is not None)
            stage_root=Path(opts.staged_browser).resolve(strict=True)
            require((stage_root/"package-lock.json").read_bytes()==(web/"package-lock.json").read_bytes())
            require((stage_root/"node_modules").is_dir() and (stage_root/"chromium").is_dir())
            os.symlink(stage_root/"node_modules",web/"node_modules")
            env["PLAYWRIGHT_BROWSERS_PATH"]=str(stage_root/"chromium")
        require(json.loads((web/"node_modules/@playwright/test/package.json").read_text())["version"]=="1.58.2")
        shutil.copyfile(fixture/"browser.cjs",web/"browser.cjs")
        done("backend_images")
        for role in ("api","django"):
            if opts.stage_known_locked_assets:
                recipe=private/f"{role}.Dockerfile"
                recipe.write_text(_override_dockerfile((app/role/"Dockerfile").read_text(),role,pins))
                image=project+"-"+role+":canonical"
                docker("build","--platform","linux/amd64","--pull=false","--file",str(recipe),"--tag",image,
                       "--label","org.opencontainers.image.revision="+APP,str(app/role),deadline=510)
                owned_images.append(image)
            else:
                # Independent authenticated image provenance must have been
                # reviewed before this path. Never fetch or build in offline mode.
                image=getattr(opts,role+"_image")
                require(image and re.fullmatch("sha256:[a-f0-9]{64}",image))
            inspected,=json.loads(docker("image","inspect",image,limit=18000))
            require(inspected["Architecture"]=="amd64" and inspected["Os"]=="linux"
                and inspected["Config"]["Labels"]["org.opencontainers.image.revision"]==APP)
            if not opts.stage_known_locked_assets:
                require(inspected["Id"]==image)
            images[role]=image
        auth_image=docker("image","inspect","--format","{{.Id}}",images["api"],limit=100).decode().strip()
        require(re.fullmatch("sha256:[a-f0-9]{64}",auth_image))
        done("compose_topology")
        common,admin,runtime,password=credentials()
        redis_conf=private/"redis.conf"
        redis_conf.write_text("bind 0.0.0.0\nprotected-mode yes\nrequirepass "+password+"\n")
        redis_conf.chmod(0o644)
        config=topology(app,build_mount,redis_conf,images,common,admin,runtime,password)
        ca,leaf=strict_tls_mount(private,build_mount,env)
        cfg=private/"compose.json"
        cfg.touch(mode=0o600,exist_ok=False)
        cfg.write_text(json.dumps(config))
        compose_cmd=[*argv,"compose","-f",str(cfg),"--project-name",project]
        compose=lambda *tail,**kw: run([*compose_cmd,*tail],env,**kw)
        audit_topology(json.loads(compose("config","--format","json",limit=56000)),config)
        done("canonical_schema")
        for command in (("ps","--all","--quiet"),("network","ls","--quiet"),("volume","ls","--quiet")):
            require(not docker(*command,"--filter",f"label=com.docker.compose.project={project}",limit=2048).strip())
        owned_started=True
        compose("up","-d","--no-build","--pull","never","--wait","--wait-timeout","70","postgres","redis",deadline=105)
        for unit in ("roles","migrate_api","migrate_django"):
            compose("run","-T","--rm","--no-deps",unit,deadline=120)
        done("synthetic_mfa_seed")
        plan=credential_plan()
        require(compose("run","-T","--rm","--no-deps","seed",payload=json.dumps(plan).encode(),
                        limit=200,deadline=30).strip()==b"m1_seed_ready")
        done("tls_private_binding")
        keys={k:secrets.token_hex(32) for k in ("portal","a","b")}
        context={"context":str(uuid4()),"keys":keys,"leaf_sha256":leaf}
        managed=subprocess.Popen([*compose_cmd,"run","-T","--rm","--no-deps","auth"],env=env,bufsize=0,
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
        managed.stdin.write(json.dumps(context).encode()+b"\n")
        auth_output=first_line(managed)
        require(auth_output==b"m1_tls_fixture_ready\n")
        owner=docker("ps","--quiet","--no-trunc","--filter",f"label=com.docker.compose.project={project}",
            "--filter","label=com.docker.compose.service=auth",limit=1024).decode().strip()
        require(re.fullmatch("[a-f0-9]{64}",owner))
        spec=spec_from_file_location("private_m1_relay",fixture/"relay_host.py")
        module=module_from_spec(spec)
        spec.loader.exec_module(module)
        relay=module.Relay(container=owner,image=auth_image,project=project,home=private)
        relayer=threading.Thread(target=relay.serve_forever)
        relayer.start()
        observed_leaf(ca,leaf)
        browser_env=enrolled_browser_home(private,ca,env)
        done("native_signin")
        browser=subprocess.Popen(["node",str(web/"browser.cjs")],env=browser_env,cwd=web,bufsize=0,
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
        browser.stdin.write(json.dumps({"origin":origin,"key":keys["portal"],
                            "accounts":browser_codes(plan)}).encode()+b"\n")
        browser.stdin.close()
        browser_output=consume(browser,4096,monotonic()+40)
        browser_exit=browser.wait(timeout=3)
        if relayer and relay:
            relay.shutdown()
            relayer.join(6)
        relay.server_close()
        relay=relayer=None
        managed.stdin.write(b"stop\n")
        managed.stdin.close()
        auth_output+=consume(managed,3968,monotonic()+20)
        portal_exit=managed.wait(timeout=3)
      except Exception as exc:
        report["first_failure"]=stage
        if stage=="exact_source":
            report["source_preflight_reason"]=source_code
            if source_code=="source_selective_object_extract":
                code=getattr(exc,"code",None)
                if code in selector.SAFE:
                    report["source_selector_reason"]=code
        elif stage=="pinned_inputs":
            report["pinned_preflight_reason"]=pinned_code
      finally:
        try:
          stop(browser)
          if relay is not None:
              if relayer is not None and relayer.is_alive(): relay.shutdown()
              if relayer is not None: relayer.join(6)
              relay.server_close()
          stop(managed)
          if owned_started:
              compose("down","--volumes","--remove-orphans","--timeout","5",deadline=55)
          if cfg is not None or images:
              for command in (("ps","--all","--quiet"),("network","ls","--quiet"),("volume","ls","--quiet")):
                  require(not docker(*command,"--filter",f"label=com.docker.compose.project={project}",limit=2048).strip())
          for image in owned_images:
              docker("image","rm",image,deadline=15)
          report["owned_cleanup"]=True
        except Exception:
          report.setdefault("first_failure","owned_teardown")
      if auth_output or browser_output:
        try:
          helper=("const fs=require('node:fs'),x=JSON.parse(fs.readFileSync(0,'utf8'));"
                  "console.log(JSON.stringify(require(process.argv[1]).adjudicate(...x)));")
          raw=run(["node","--eval",helper,str(fixture/"verdict.cjs")],env,limit=2000,payload=json.dumps([
                  browser_output.decode("ascii"),auth_output.decode("ascii"),browser_exit,portal_exit,
                  report["owned_cleanup"]]).encode())
          safe_verdict=json.loads(raw)
        except Exception:
          safe_verdict=None
    report["owned_cleanup"]=report["owned_cleanup"] and not private.exists()
    if safe_verdict:
        report["browser_completed"]=safe_verdict["browser_completed"]
        report["canonical_completed_stages"]=safe_verdict["portal_completed_stages"]
    passed=(not report.get("first_failure") and report["owned_cleanup"] and safe_verdict is not None
            and safe_verdict["status"]=="passed")
    if passed:
        report["stages"].extend(("native_signin","owned_teardown"))
    else:
        report.setdefault("first_failure","native_signin")
    report["status"]="passed" if passed else "failed"
    print(json.dumps(report,sort_keys=True))
    return 0 if passed else 1


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--source",required=True)
    parser.add_argument("--fixtures",required=True)
    parser.add_argument("--stage-known-locked-assets",action="store_true")
    parser.add_argument("--staged-browser")
    parser.add_argument("--api-image")
    parser.add_argument("--django-image")
    raise SystemExit(main(parser.parse_args()))
