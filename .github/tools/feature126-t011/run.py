"""Prepare and run exactly one disposable T011 Compose backend qualification."""

from __future__ import annotations

import base64
from hashlib import sha256
from contextlib import ExitStack
from io import BytesIO
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tarfile
import tempfile

from scripts.python.site_wizard_native_preload import _override_dockerfile, _read_lock

APP_TREE = '77f02b5b1a571c56b8c3699a2ef9bdf6723fdc57'
BASE_SHA = '5950da014f14f935c31727b590d5cd687897e554'
SITE = 'journey-reference'
BRANCH = 'refs/heads/qualify/t011-backend-intake-77f02b5'
PLATFORM = 'linux/amd64'
POSTGRES = 'mirror.gcr.io/library/postgres@sha256:075f7ba66bc9b3ce7d6b8b635208ff61cd7cf1a67d71ec530eec5d7ae0cbe571'
REDIS = 'mirror.gcr.io/library/redis@sha256:b5dee736fa6758052556cc97b5d5423177dcd8e26ce9746e6e3d58484a5a4143'
SERVICE_SET = {'postgres', 'redis', 'roles', 'api-migrate', 'django', 'api-off', 'probe'}
RECEIPT_KEYS = ('checkout', 'engine', 'pull-pinned', 'build-api', 'build-django', 'compose-topology',
                'postgres-and-redis', 'roles', 'api-schema', 'django-schema', 'serving',
                'django-seed', 'routed-intake', 'compose-cleanup', 'image-cleanup')
REV = re.compile(r'[a-f0-9]{40}')
IMAGE_ID = re.compile(r'sha256:[a-f0-9]{64}')
SAFE_STAGE = re.compile(rb't011-trial:([a-z0-9_]{1,95})')
PROBE_PHASES = {'scope','intake_before','managed_a','intake_a','managed_b_stale','intake_b','rollback_a','intake_after','persistence'}
OVERLAY = {'.github/workflows/feature126-t011-rehearsal.yml', *[f'.github/tools/feature126-t011/{name}.py' for name in ('run','probe','seed')]}
ATTACHED_BYTES = {'.github/tools/feature126-t011/seed.py': '7e0356ecf53b964ff04d2e4ffc1b0f37c89219902c93afa25aa35437fc691058', '.github/tools/feature126-t011/probe.py': '05e617c7ead80ea42615a1f552b2f73586eb1bfb002d298fd7ad759f7b04dd1e'}
PROOF_MARKER = b't011-proof:managed_aba_stale_and_ordinary_intake_disabled_delivery'
DOCKER = ['docker', '--host', 'unix:///var/run/docker.sock']
SITE_ROOT = Path(__file__).resolve().parents[3]


class TrialFailure(RuntimeError):
    def __init__(self, reason, exit_code=None):
        self.reason = reason
        self.exit_code = exit_code


def check(condition, reason):
    if not condition:
        raise TrialFailure(reason)


def private_run(args, *, environment=None, bound=180, data=None, output=True):
    try:
        result = subprocess.run(
            args, input=data, check=False, stdout=subprocess.PIPE if output else subprocess.DEVNULL,
            stderr=subprocess.PIPE if output else subprocess.DEVNULL,
            timeout=bound, env=environment, cwd=SITE_ROOT,
        )
    except subprocess.TimeoutExpired:
        raise TrialFailure('stage_timed_out') from None
    if result.returncode:
        # No raw output. A named synthetic fixture can emit a small safe reason.
        matched = next((SAFE_STAGE.fullmatch(line) for line in (result.stderr or b'').splitlines()
                        if SAFE_STAGE.fullmatch(line)), None)
        candidate = matched.group(1).decode('ascii') if matched else ''
        reason = 'probe_' + candidate if candidate in PROBE_PHASES else 'command_failed'
        raise TrialFailure(reason, result.returncode)
    return result.stdout


def composition(*, api, django, environment, redis_conf):
    owner = {key: environment[key] for key in (
        'POSTGRES_USER', 'POSTGRES_PASSWORD', 'POSTGRES_DB', 'WORKSPACE_DB_USER',
        'WORKSPACE_DB_PASSWORD', 'WORKSPACE_WORKER_DB_USER', 'WORKSPACE_WORKER_DB_PASSWORD',
        'API_RUNTIME_DB_USER', 'API_RUNTIME_DB_PASSWORD', 'RUNTIME_WORKER_DB_USER',
        'RUNTIME_WORKER_DB_PASSWORD', 'DATA_RIGHTS_WORKER_DB_USER', 'DATA_RIGHTS_WORKER_DB_PASSWORD',
        'EMAIL_WORKER_DB_USER', 'EMAIL_WORKER_DB_PASSWORD',
    )}
    common = dict(ENV='test', BASE2_EMAIL_ADAPTER='disabled', SITE_PROFILE='journey-reference',
                  DB_HOST='postgres', DB_PORT='5432', DB_NAME=owner['POSTGRES_DB'], DB_SSLMODE='disable')
    admin = {**common, **owner, 'DB_USER': owner['POSTGRES_USER'],
             'DB_PASSWORD': owner['POSTGRES_PASSWORD'], 'T011_DISPOSABLE_COMPOSE': 'yes'}
    runtime = {**common, 'DB_USER': owner['API_RUNTIME_DB_USER'],
               'DB_PASSWORD': owner['API_RUNTIME_DB_PASSWORD'],
               'WORKSPACE_DB_USER': owner['WORKSPACE_DB_USER'],
               'WORKSPACE_DB_PASSWORD': owner['WORKSPACE_DB_PASSWORD'],
               'BASE2_PROCESS_ROLE': 'api', 'API_MIGRATIONS_ENABLED': 'false',
               'AUTH_REFRESH_COOKIE': 'false', 'COOKIE_SECURE': 'false',
               'API_WORKERS': '1', 'PORT': '5001', 'CONTENT_WORKSPACE_STORAGE_BACKEND': 'local',
               'CONTENT_WORKSPACE_STORAGE_ROOT': '/tmp/t011-qualification-storage',
               **{key: environment[key] for key in (
                   'JWT_SECRET', 'TOKEN_PEPPER', 'IDENTITY_ENCRYPTION_KEY',
                   'CONTENT_WORKSPACE_STORAGE_KEY', 'CELERY_BROKER_URL', 'CELERY_RESULT_BACKEND',
               )}}
    probe = str(SITE_ROOT / '.github/tools/feature126-t011/probe.py')
    seed = str(SITE_ROOT / '.github/tools/feature126-t011/seed.py')
    bootstrap = str(SITE_ROOT / 'postgres/bootstrap-workspace-role.sh')

    def health(command):
        return dict(test=command, interval='2s', timeout='3s', retries=30)

    def service(image, **values):
        return {'image': image, 'platform': PLATFORM, 'pull_policy': 'never',
                'networks': ['isolated'], **values}

    def bounds():
        return dict(cap_drop=['ALL'], security_opt=['no-new-privileges:true'],
                    read_only=True, tmpfs=['/tmp'])

    def api_service():
        return service(api, environment={**runtime, 'BASE2_LEAD_INBOX_SITES': ''},
                       healthcheck=health(['CMD', 'python', '-c',
                       "import urllib.request; assert urllib.request.urlopen("
                       "'http://127.0.0.1:5001/api/health',timeout=2).status==200"]),
                       **bounds())

    return {
        'services': {
            'postgres': service(POSTGRES, environment={key: owner[key] for key in (
                'POSTGRES_USER', 'POSTGRES_PASSWORD', 'POSTGRES_DB')},
                volumes=['pgdata:/var/lib/postgresql/data'],
                healthcheck=health(['CMD', 'pg_isready', '-U', owner['POSTGRES_USER'],
                                    '-d', owner['POSTGRES_DB']])),
            'redis': service(REDIS, command=['redis-server', '/t011-redis.conf'],
                             environment={'REDISCLI_AUTH': environment['REDISCLI_AUTH']},
                             volumes=[str(redis_conf) + ':/t011-redis.conf:ro'],
                             healthcheck=health(['CMD-SHELL', "redis-cli ping | grep -qx PONG"])),
            'roles': service(POSTGRES, environment=owner, entrypoint=['/bin/sh', '/t011-bootstrap.sh'],
                             volumes=[bootstrap + ':/t011-bootstrap.sh:ro'], **bounds()),
            'api-migrate': service(api, environment={**admin, 'BASE2_PROCESS_ROLE': 'migration',
                                                   'API_MIGRATIONS_ENABLED': 'true'},
                                   entrypoint=['python', '-m', 'api.scripts.migrate'], **bounds()),
            'django': service(django, environment={**admin, 'DJANGO_SETTINGS_MODULE': 'project.settings.base',
                                                   'PYTHONDONTWRITEBYTECODE': '1', 'PYTHONPATH': '/app'},
                              entrypoint=['python'], volumes=[seed + ':/t011-seed.py:ro'], **bounds()),
            'api-off': api_service(),
            'probe': service(api, environment={**admin, 'CELERY_BROKER_URL': environment['CELERY_BROKER_URL']},  entrypoint=['python', '/t011-probe.py'],
                             volumes=[probe + ':/t011-probe.py:ro'], **bounds()),
        },
        'networks': {'isolated': {'internal': True, 'driver': 'bridge'}},
        'volumes': {'pgdata': {}},
    }



def safe_services_snapshot(compose):
    """Keep only fixed service, state, health and exit; never container args/logs."""
    try:
        raw = compose('ps', '--all', '--format', 'json', bound=15)
        if not raw or len(raw) > 96_000:
            return []
        if raw.lstrip().startswith(b'['):
            rows = json.loads(raw)
        else:
            rows = [json.loads(line) for line in raw.splitlines() if line.strip()]
        statuses = {'created', 'dead', 'exited', 'paused', 'restarting', 'running', 'removing'}
        health = {'', 'healthy', 'unhealthy', 'starting'}
        return sorted([
            {'service': item['Service'], 'state': item['State'], 'health': item['Health'],
             'exit_code': item['ExitCode']}
            for item in rows
            if item.get('Service') in SERVICE_SET and item.get('State') in statuses
            and item.get('Health') in health and type(item.get('ExitCode')) is int
            and 0 <= item['ExitCode'] <= 255
        ], key=lambda item: item['service'])[:len(SERVICE_SET)]
    except (TrialFailure, ValueError, TypeError, AttributeError):
        return []


def fixture_secrets():
    value = secrets.token_hex
    users = ('WORKSPACE_DB', 'WORKSPACE_WORKER_DB', 'API_RUNTIME_DB', 'RUNTIME_WORKER_DB',
             'DATA_RIGHTS_WORKER_DB', 'EMAIL_WORKER_DB')
    env = {'POSTGRES_USER': 't011_owner', 'POSTGRES_PASSWORD': value(24),
           'POSTGRES_DB': 'base2_e2e_t011_integrated', 'JWT_SECRET': value(32),
           'TOKEN_PEPPER': value(32)}
    for role in users:
        env[role + '_USER'] = 't011_' + role.lower()
        env[role + '_PASSWORD'] = value(24)
    for name in ('IDENTITY_ENCRYPTION_KEY', 'CONTENT_WORKSPACE_STORAGE_KEY'):
        env[name] = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode('ascii')
    env['REDISCLI_AUTH'] = value(24)
    for key, db in (('CELERY_BROKER_URL', 0), ('CELERY_RESULT_BACKEND', 1)):
        env[key] = f"redis://:{env['REDISCLI_AUTH']}@redis:6379/{db}"
    return env


def audit_rendered(config, app_images, redis_conf):
    expected_binds = {
        'redis': (str(redis_conf), '/t011-redis.conf'),
        'roles': (str(SITE_ROOT / 'postgres/bootstrap-workspace-role.sh'), '/t011-bootstrap.sh'),
        'django': (str(SITE_ROOT / '.github/tools/feature126-t011/seed.py'), '/t011-seed.py'),
        'probe': (str(SITE_ROOT / '.github/tools/feature126-t011/probe.py'), '/t011-probe.py'),
    }
    services = config['services']
    check(set(services) == SERVICE_SET, 'unexpected_compose_service')
    check(set(config['networks']) == {'isolated'} and
          config['networks']['isolated'].get('internal') is True, 'compose_network_not_isolated')
    check(set(config['volumes']) == {'pgdata'} and not config['volumes']['pgdata'].get('external'),
          'unowned_compose_volume')
    expected_images = {'postgres':POSTGRES, 'redis':REDIS, 'roles':POSTGRES,
                       'api-migrate':app_images['api'],'django':app_images['django'],
                       'api-off':app_images['api'],'probe':app_images['api']}
    for name, service in services.items():
        check(service.get('image') == expected_images[name], 'unexpected_compose_image')
        check(service.get('platform') == PLATFORM and service.get('pull_policy') == 'never'
              and set(service['networks']) == {'isolated'}
              and not any(service.get(k) for k in ('ports', 'expose', 'network_mode', 'build',
                                                   'privileged', 'devices', 'external_links', 'cap_add', 'pid', 'ipc', 'volumes_from')),
              'unacceptable_compose_container')
        mounts = service.get('volumes', [])
        check(len(mounts) == int(name == 'postgres' or name in expected_binds), 'unexpected_mount_count')
        for mount in mounts:
            check(mount['type'] == 'volume' and mount['source'] == 'pgdata' and name == 'postgres' and mount['target'] == '/var/lib/postgresql/data'
                  or mount['type'] == 'bind' and mount.get('read_only') is True
                  and (mount['source'], mount['target']) == expected_binds.get(name),
                  'unacceptable_compose_mount')
    off = services['api-off']['environment']
    check(off.get('BASE2_LEAD_INBOX_SITES') == '' and off.get('BASE2_EMAIL_ADAPTER') == 'disabled'
          and off.get('DB_USER') != services['postgres']['environment'].get('POSTGRES_USER')
          and off.get('API_MIGRATIONS_ENABLED') == 'false'
          and not any(off.get(key) for key in ('BASE2_WIZARD_PILOT_SITE', 'BASE2_LOCAL_RELEASE_EDGE_ENABLED',
                                               'BASE2_SITE_OWNER_PILOT_SITE')),
          'api_scope_or_runtime_role_mismatch')
    probe = services['probe']['environment']
    django = services['django']['environment']
    check(all(env.get('ENV') == 'test' and env.get('BASE2_EMAIL_ADAPTER') == 'disabled'
              and env.get('DB_HOST') == 'postgres' and env.get('DB_NAME') == 'base2_e2e_t011_integrated'
              for env in (off, probe, django))
          and off.get('CELERY_BROKER_URL') == probe.get('CELERY_BROKER_URL'),
          'fixture_environment_mismatch')


def main():
    report = {key: {'status': 'not_run'} for key in RECEIPT_KEYS}
    proof = {'schema': 1, 'scope': 'private-t011-backend-rehearsal', 'app_tree': APP_TREE,
             'browser': False, 'product_enablement': False, 'managed_cache': 'no_store_bypass',
             'run_id': int(os.environ.get('GITHUB_RUN_ID', '0')),
             'run_attempt': 1, 'stages': report}
    output = Path(os.environ['RUNNER_TEMP']) / 't011-compose-verdict.json'
    current = 'checkout'

    def mark(next_stage):
        nonlocal current
        report[current] = {'status': 'passed'}
        current = next_stage

    try:
        check(os.environ.get('GITHUB_REPOSITORY') == 'woodkill00/base2' and
              os.environ.get('GITHUB_REF') == BRANCH and os.environ.get('GITHUB_RUN_ATTEMPT') == '1',
              'unapproved_workflow_context')
        source = os.environ['T011_EXACT_APP_SHA']
        check(REV.fullmatch(source) is not None, 'invalid_exact_app_sha')
        source_tree = private_run(['git', 'rev-parse', f'{source}^{{tree}}']).decode().strip()
        check(source_tree == APP_TREE and
              private_run(['git', 'rev-parse', 'HEAD^']).decode().strip() == source and
              private_run(['git', 'rev-parse', f'{source}^']).decode().strip() == BASE_SHA and
              not private_run(['git', 'status', '--porcelain', '--untracked-files=no']),
              'incorrect_or_dirty_exact_app_source')
        changed = private_run(['git','diff','--name-status',source,'HEAD']).decode().splitlines()
        check(set(changed) == {'A\t' + path for path in OVERLAY}, 'unexpected_overlay_paths')
        check(all(sha256((SITE_ROOT / path).read_bytes()).hexdigest() == value
                  for path,value in ATTACHED_BYTES.items()) and len(ATTACHED_BYTES) == 2,
              'fixture_content_digest_mismatch')
        proof['app_commit'] = source
        proof['overlay_commit'] = os.environ.get('GITHUB_SHA','')
        proof['overlay_tree'] = private_run(['git','rev-parse','HEAD^{tree}']).decode().strip()
        proof['fixture_hashes'] = ATTACHED_BYTES
        mark('engine')
        with tempfile.TemporaryDirectory(prefix='base2-t011-compose-', dir=os.environ['RUNNER_TEMP']) as tmp, ExitStack() as cleanup:
            temp = Path(tmp)
            docker_home = temp / 'docker-config'
            docker_home.mkdir(mode=0o700)
            env = {'PATH': os.environ['PATH'], 'HOME': tmp, 'DOCKER_CONFIG': str(docker_home)}
            def docker(*args, **opts):
                return private_run([*DOCKER, *args], environment=env, **opts)
            engine = docker('version', '--format', '{{.Server.Version}}', bound=10).decode().strip()
            cli = docker('compose', 'version', '--short', bound=10).decode().strip()
            check(re.fullmatch(r'[0-9]+[.][0-9]+[.][0-9]+(?:[-+][0-9A-Za-z.-]+)?', engine) is not None
                  and int(engine.split('.')[0]) >= 28, 'unsupported_docker_version')
            found = re.fullmatch(r'v?([0-9]+)[.]([0-9]+)[.]([0-9]+)(?:[-+][0-9A-Za-z.-]+)?', cli)
            check(found is not None and tuple(map(int, found.groups())) >= (2, 24, 4),
                  'unsupported_compose_version')
            proof.update(engine=engine, compose=cli)
            mark('pull-pinned')
            lock_path = 'scripts/config/site-wizard-native-images.json'
            pins = _read_lock(json.loads(private_run(['git', 'show', f'{source}:{lock_path}'])))
            inputs = {key: pins[key] for key in ('python_api', 'python_django')}
            refs = sorted(set(inputs.values()) | {POSTGRES, REDIS})
            proof['runtime_inputs'] = {}
            for ref in refs:
                docker('pull', '--platform', PLATFORM, ref, bound=180, output=False)
                image, = json.loads(docker('image', 'inspect', ref, bound=20))
                check(PLATFORM == image['Os'] + '/' + image['Architecture'] and
                      IMAGE_ID.fullmatch(image['Id']) is not None and
                      any(d.rsplit('@', 1)[-1] == ref.rsplit('@', 1)[-1]
                          for d in image.get('RepoDigests') or []), 'pinned_runtime_identity_unavailable')
                proof['runtime_inputs'][ref] = image['Id']
            mark('build-api')
            contexts = private_run(['git', 'archive', '--format=tar', source, '--', 'api', 'django'])
            with tarfile.open(fileobj=BytesIO(contexts)) as archive:
                archive.extractall(temp / 'source', filter='data')
            tags, runtime_ids = {}, {}

            def clean_images():
                try:
                    for tag in tags.values():
                        found = docker('image','ls','--quiet','--filter',f'reference={tag}',bound=10)
                        if found.strip():
                            docker('image','rm',tag,bound=20,output=False)
                        check(not docker('image','ls','--quiet','--filter',f'reference={tag}',bound=10).strip(),
                              'compose_owned_images_remain')
                    report['image-cleanup'] = {'status': 'passed'}
                except TrialFailure as problem:
                    report['image-cleanup'] = {'status':'failed','reason':problem.reason}

            cleanup.callback(clean_images)
            for app in ('api', 'django'):
                context = temp / 'source' / app
                resolved = _override_dockerfile((context / 'Dockerfile').read_text(), app, inputs)
                dockerfile = temp / f'{app}.Dockerfile'
                dockerfile.write_text(resolved)
                tag = f'base2-t011-compose-{app}:{secrets.token_hex(8)}'
                tags[app] = tag
                docker('build', '--platform', PLATFORM, '--pull=false', '--file', str(dockerfile),
                       '--tag', tag, '--label', f'org.opencontainers.image.revision={source}',
                       '--label', f'dev.base2.t011.compose.tree={APP_TREE}', str(context),
                       bound=540, output=False)
                image, = json.loads(docker('image', 'inspect', tag, bound=20))
                labels = image['Config']['Labels']
                check(IMAGE_ID.fullmatch(image['Id']) is not None and
                      labels.get('org.opencontainers.image.revision') == source and
                      labels.get('dev.base2.t011.compose.tree') == APP_TREE, 'verified_scoped_build_missing')
                runtime_ids[app] = image['Id']
                mark('build-django' if app == 'api' else 'compose-topology')
            proof['images'] = runtime_ids

            project = 'base2t011trial-' + secrets.token_hex(8)
            secrets_env = fixture_secrets()
            redis_conf = temp / 'redis.conf'
            redis_conf.write_text('bind 0.0.0.0\nprotected-mode yes\nsave ""\nappendonly no\n'
                                  'requirepass ' + secrets_env['REDISCLI_AUTH'] + '\n')
            # Redis' UID can read only the mount; host temp dir remains 0700.
            redis_conf.chmod(0o644)
            files = temp / 'compose.json'
            files.write_text(json.dumps(composition(api=tags['api'], django=tags['django'],
                                                    environment=secrets_env, redis_conf=redis_conf)))
            def compose(*args, **opts):
                return docker('compose', '-f', str(files), '--project-name', project, *args, **opts)
            audit_rendered(json.loads(compose('config', '--format', 'json', bound=20)), tags, redis_conf)
            mark('postgres-and-redis')
            try:
                compose('up', '-d', '--no-build', '--pull', 'never', '--wait',
                        '--wait-timeout', '70', 'postgres', 'redis', bound=110, output=False)
                mark('roles')
                compose('run', '-T', '--rm', '--no-deps', 'roles', bound=60, output=False)
                mark('api-schema')
                compose('run', '-T', '--rm', '--no-deps', 'api-migrate', bound=90, output=False)
                mark('django-schema')
                compose('run', '-T', '--rm', '--no-deps', 'django', 'manage.py', 'migrate',
                        '--noinput', bound=140, output=False)
                mark('django-seed')
                compose('run', '-T', '--rm', '--no-deps', 'django', '/t011-seed.py', bound=60, output=False)
                mark('serving')
                compose('up', '-d', '--no-build', '--pull', 'never', '--wait',
                        '--wait-timeout', '70', 'api-off', bound=110, output=False)
                ident = compose('ps', '-q', 'api-off', bound=20).decode().strip()
                check(re.fullmatch('[a-f0-9]{64}', ident) is not None, 'api_container_identity_missing')
                image = docker('inspect', '--format', '{{.Image}}', ident, bound=20).decode().strip()
                check(runtime_ids['api'] == image, 'api_container_image_identity_mismatch')
                mark('routed-intake')
                outcome = compose('run', '-T', '--rm', '--no-deps', 'probe', bound=120)
                check(len(outcome) <= 8192 and outcome.splitlines().count(PROOF_MARKER) == 1,
                      'synthetic_probe_verdict_missing')
                report[current] = {'status': 'passed'}
            finally:
                if sys.exc_info()[0] is not None:
                    proof['services_before_cleanup'] = safe_services_snapshot(compose)
                try:
                    compose('down', '--volumes', '--timeout', '6', bound=60, output=False)
                    for resource in (('ps', '--all'), ('network', 'ls'), ('volume', 'ls')):
                        leftovers = docker(*resource, '--quiet', '--filter',
                                           f'label=com.docker.compose.project={project}', bound=20)
                        check(not leftovers.strip(), 'compose_owned_resources_remain')
                    report['compose-cleanup'] = {'status': 'passed'}
                except TrialFailure as problem:
                    report['compose-cleanup'] = {'status': 'failed', 'reason': problem.reason}
    except TrialFailure as failure:
        report[current] = {'status': 'failed', 'reason': failure.reason}
        if failure.exit_code is not None:
            report[current]['exit_code'] = failure.exit_code
    except Exception as failure:
        kind = type(failure).__name__.lower()
        report[current] = {'status': 'failed', 'reason': 'internal_' + kind[:40]}
    proof['status'] = 'passed' if all(r['status'] == 'passed' for r in report.values()) else 'failed'
    encoded = json.dumps(proof, sort_keys=True)
    output.write_text(encoded + '\n')
    print(encoded)
    return 0 if proof['status'] == 'passed' else 1


if __name__ == '__main__':
    raise SystemExit(main())
