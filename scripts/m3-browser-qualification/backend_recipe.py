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
