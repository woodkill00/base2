"""Prepare and run exactly one backend-only M3 Compose qualification."""

from __future__ import annotations

import base64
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
BRANCH = 'refs/heads/experiment/base2-m3-compose-native-20261209'
PLATFORM = 'linux/amd64'
POSTGRES = 'mirror.gcr.io/library/postgres@sha256:075f7ba66bc9b3ce7d6b8b635208ff61cd7cf1a67d71ec530eec5d7ae0cbe571'
REDIS = 'mirror.gcr.io/library/redis@sha256:b5dee736fa6758052556cc97b5d5423177dcd8e26ce9746e6e3d58484a5a4143'
SERVICE_SET = {'postgres', 'redis', 'roles', 'api-migrate', 'django', 'api-off', 'api-on', 'probe'}
RECEIPT_KEYS = ('checkout', 'engine', 'pull-pinned', 'build-api', 'build-django', 'compose-topology',
                'postgres-and-redis', 'roles', 'api-schema', 'django-schema', 'serving',
                'default-off-and-opt-in', 'django-scrub', 'retention-and-delivery',
                'django-cleanup', 'live-revocation', 'compose-cleanup')
REV = re.compile(r'[a-f0-9]{40}')
IMAGE_ID = re.compile(r'sha256:[a-f0-9]{64}')
SAFE_STAGE = re.compile(rb'm3-trial:([a-z0-9_]{1,95})')
DOCKER = ['docker', '--host', 'unix:///var/run/docker.sock']
SITE_ROOT = Path(__file__).resolve().parents[2]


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
        reason = matched.group(1).decode('ascii') if matched else 'command_failed'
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
             'DB_PASSWORD': owner['POSTGRES_PASSWORD'], 'M3_DISPOSABLE_COMPOSE': 'yes'}
    runtime = {**common, 'DB_USER': owner['API_RUNTIME_DB_USER'],
               'DB_PASSWORD': owner['API_RUNTIME_DB_PASSWORD'],
               'WORKSPACE_DB_USER': owner['WORKSPACE_DB_USER'],
               'WORKSPACE_DB_PASSWORD': owner['WORKSPACE_DB_PASSWORD'],
               'BASE2_PROCESS_ROLE': 'api', 'API_MIGRATIONS_ENABLED': 'false',
               'AUTH_REFRESH_COOKIE': 'false', 'COOKIE_SECURE': 'false',
               'API_WORKERS': '1', 'PORT': '5001', 'CONTENT_WORKSPACE_STORAGE_BACKEND': 'local',
               'CONTENT_WORKSPACE_STORAGE_ROOT': '/tmp/m3-qualification-storage',
               **{key: environment[key] for key in (
                   'JWT_SECRET', 'TOKEN_PEPPER', 'IDENTITY_ENCRYPTION_KEY',
                   'CONTENT_WORKSPACE_STORAGE_KEY', 'CELERY_BROKER_URL', 'CELERY_RESULT_BACKEND',
               )}}
    probe = str(SITE_ROOT / 'scripts/m3-compose-qualification/probe.py')
    bootstrap = str(SITE_ROOT / 'postgres/bootstrap-workspace-role.sh')

    def health(command):
        return dict(test=command, interval='2s', timeout='3s', retries=30)

    def service(image, **values):
        return {'image': image, 'platform': PLATFORM, 'pull_policy': 'never',
                'networks': ['isolated'], **values}

    def bounds():
        return dict(cap_drop=['ALL'], security_opt=['no-new-privileges:true'],
                    read_only=True, tmpfs=['/tmp'])

    def api_service(enabled):
        return service(api, environment={**runtime, 'BASE2_LEAD_INBOX_SITES': SITE if enabled else ''},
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
            'redis': service(REDIS, command=['redis-server', '/m3-redis.conf'],
                             environment={'REDISCLI_AUTH': environment['REDISCLI_AUTH']},
                             volumes=[str(redis_conf) + ':/m3-redis.conf:ro'],
                             healthcheck=health(['CMD-SHELL', "redis-cli ping | grep -qx PONG"])),
            'roles': service(POSTGRES, environment=owner, entrypoint=['/bin/sh', '/m3-bootstrap.sh'],
                             volumes=[bootstrap + ':/m3-bootstrap.sh:ro'], **bounds()),
            'api-migrate': service(api, environment={**admin, 'BASE2_PROCESS_ROLE': 'migration',
                                                   'API_MIGRATIONS_ENABLED': 'true'},
                                   entrypoint=['python', '-m', 'api.scripts.migrate'], **bounds()),
            'django': service(django, environment={**admin, 'DJANGO_SETTINGS_MODULE': 'project.settings.base',
                                                   'PYTHONDONTWRITEBYTECODE': '1', 'PYTHONPATH': '/app'},
                              entrypoint=['python'], volumes=[probe + ':/m3-probe.py:ro'], **bounds()),
            'api-off': api_service(False),
            'api-on': api_service(True),
            'probe': service(api, environment=admin, entrypoint=['python', '/m3-probe.py'],
                             volumes=[probe + ':/m3-probe.py:ro'], **bounds()),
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
    env = {'POSTGRES_USER': 'm3_owner', 'POSTGRES_PASSWORD': value(24),
           'POSTGRES_DB': 'base2_e2e_leads_compose', 'JWT_SECRET': value(32),
           'TOKEN_PEPPER': value(32)}
    for role in users:
        env[role + '_USER'] = 'm3_' + role.lower()
        env[role + '_PASSWORD'] = value(24)
    for name in ('IDENTITY_ENCRYPTION_KEY', 'CONTENT_WORKSPACE_STORAGE_KEY'):
        env[name] = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode('ascii')
    env['REDISCLI_AUTH'] = value(24)
    for key, db in (('CELERY_BROKER_URL', 0), ('CELERY_RESULT_BACKEND', 1)):
        env[key] = f"redis://:{env['REDISCLI_AUTH']}@redis:6379/{db}"
    return env


def audit_rendered(config, app_images):
    services = config['services']
    check(set(services) == SERVICE_SET, 'unexpected_compose_service')
    check(set(config['networks']) == {'isolated'} and
          config['networks']['isolated'].get('internal') is True, 'compose_network_not_isolated')
    check(set(config['volumes']) == {'pgdata'} and not config['volumes']['pgdata'].get('external'),
          'unowned_compose_volume')
    for name, service in services.items():
        check(service.get('platform') == PLATFORM and service.get('pull_policy') == 'never'
              and set(service['networks']) == {'isolated'}
              and not any(service.get(k) for k in ('ports', 'expose', 'network_mode', 'build',
                                                   'privileged', 'devices', 'external_links')),
              'unacceptable_compose_container')
        for mount in service.get('volumes', []):
            check(mount['type'] == 'volume' and mount['source'] == 'pgdata' and name == 'postgres'
                  or mount['type'] == 'bind' and mount.get('read_only') is True
                  and mount['target'] in ('/m3-redis.conf', '/m3-bootstrap.sh', '/m3-probe.py'),
                  'unacceptable_compose_mount')
    off, on = (services[name] for name in ('api-off', 'api-on'))
    check(off['image'] == on['image'] == app_images['api'], 'api_runtime_image_mismatch')
    off_env, on_env = off['environment'], on['environment']
    check(off_env.get('BASE2_LEAD_INBOX_SITES') == '' and
          on_env.get('BASE2_LEAD_INBOX_SITES') == 'journey-reference' and
          on_env == {**off_env, 'BASE2_LEAD_INBOX_SITES': 'journey-reference'} and
          on_env.get('BASE2_EMAIL_ADAPTER') == 'disabled' and
          on_env.get('DB_USER') != services['postgres']['environment'].get('POSTGRES_USER'),
          'api_scope_or_runtime_role_mismatch')


def main():
    report = {key: {'status': 'not_run'} for key in RECEIPT_KEYS}
    proof = {'schema': 1, 'scope': 'private-same-compose-m3-backend', 'app_tree': APP_TREE,
             'browser': False, 'api_mode': 'default_off_and_explicit_site_opt_in_same_database',
             'run_id': int(os.environ.get('GITHUB_RUN_ID', '0')),
             'run_attempt': 1, 'stages': report}
    output = Path(os.environ['RUNNER_TEMP']) / 'm3-compose-verdict.json'
    current = 'checkout'

    def mark(next_stage):
        nonlocal current
        report[current] = {'status': 'passed'}
        current = next_stage

    try:
        check(os.environ.get('GITHUB_REPOSITORY') == 'woodkill00/base2' and
              os.environ.get('GITHUB_REF') == BRANCH and os.environ.get('GITHUB_RUN_ATTEMPT') == '1',
              'unapproved_workflow_context')
        source = os.environ['M3_EXACT_APP_SHA']
        check(REV.fullmatch(source) is not None, 'invalid_exact_app_sha')
        source_tree = private_run(['git', 'rev-parse', f'{source}^{{tree}}']).decode().strip()
        check(source_tree == APP_TREE and
              private_run(['git', 'rev-parse', 'HEAD^']).decode().strip() == source and
              private_run(['git', 'rev-parse', f'{source}^']).decode().strip() == BASE_SHA and
              not private_run(['git', 'status', '--porcelain', '--untracked-files=no']),
              'incorrect_or_dirty_exact_app_source')
        proof['app_commit'] = source
        mark('engine')
        with tempfile.TemporaryDirectory(prefix='base2-m3-compose-', dir=os.environ['RUNNER_TEMP']) as tmp:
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
            for ref in refs:
                docker('pull', '--platform', PLATFORM, ref, bound=180, output=False)
                image, = json.loads(docker('image', 'inspect', ref, bound=20))
                check(PLATFORM == image['Os'] + '/' + image['Architecture'] and
                      IMAGE_ID.fullmatch(image['Id']) is not None and
                      any(d.rsplit('@', 1)[-1] == ref.rsplit('@', 1)[-1]
                          for d in image.get('RepoDigests') or []), 'pinned_runtime_identity_unavailable')
            mark('build-api')
            contexts = private_run(['git', 'archive', '--format=tar', source, '--', 'api', 'django'])
            with tarfile.open(fileobj=BytesIO(contexts)) as archive:
                archive.extractall(temp / 'source', filter='data')
            tags, runtime_ids = {}, {}
            for app in ('api', 'django'):
                context = temp / 'source' / app
                resolved = _override_dockerfile((context / 'Dockerfile').read_text(), app, inputs)
                dockerfile = temp / f'{app}.Dockerfile'
                dockerfile.write_text(resolved)
                tag = f'base2-m3-compose-{app}:{secrets.token_hex(8)}'
                tags[app] = tag
                docker('build', '--platform', PLATFORM, '--pull=false', '--file', str(dockerfile),
                       '--tag', tag, '--label', f'org.opencontainers.image.revision={source}',
                       '--label', f'dev.base2.m3.compose.tree={APP_TREE}', str(context),
                       bound=540, output=False)
                image, = json.loads(docker('image', 'inspect', tag, bound=20))
                labels = image['Config']['Labels']
                check(IMAGE_ID.fullmatch(image['Id']) is not None and
                      labels.get('org.opencontainers.image.revision') == source and
                      labels.get('dev.base2.m3.compose.tree') == APP_TREE, 'verified_scoped_build_missing')
                runtime_ids[app] = image['Id']
                mark('build-django' if app == 'api' else 'compose-topology')
            proof['images'] = runtime_ids

            project = 'base2m3trial-' + secrets.token_hex(8)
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
            audit_rendered(json.loads(compose('config', '--format', 'json', bound=20)), tags)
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
                mark('serving')
                compose('up', '-d', '--no-build', '--pull', 'never', '--wait', '--wait-timeout',
                        '70', 'api-off', 'api-on', bound=110, output=False)
                for name in ('api-off', 'api-on'):
                    ident = compose('ps', '-q', name, bound=20).decode().strip()
                    check(re.fullmatch('[a-f0-9]{64}', ident) is not None, 'api_container_identity_missing')
                    image = docker('inspect', '--format', '{{.Image}}', ident, bound=20).decode().strip()
                    check(runtime_ids['api'] == image, 'api_container_image_identity_mismatch')
                mark('default-off-and-opt-in')
                state = compose('run', '-T', '--rm', '--no-deps', 'probe', 'before-scrub', bound=45)
                check(0 < len(state) <= 16_384, 'internal_checkpoint_unavailable')
                mark('django-scrub')
                compose('run', '-T', '--rm', '--no-deps', 'django', '/m3-probe.py', 'scrub',
                        data=state, bound=35)
                mark('retention-and-delivery')
                compose('run', '-T', '--rm', '--no-deps', 'probe', 'after-scrub', data=state, bound=45)
                mark('django-cleanup')
                compose('run', '-T', '--rm', '--no-deps', 'django', '/m3-probe.py', 'cleanup',
                        data=state, bound=35)
                mark('live-revocation')
                compose('run', '-T', '--rm', '--no-deps', 'probe', 'revocation', data=state, bound=45)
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
