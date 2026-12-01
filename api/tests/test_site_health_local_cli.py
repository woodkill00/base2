"""One-shot local tool tests. No web route, provider or shared runtime."""

import json
import os
from pathlib import Path
import subprocess
import sys
from uuid import UUID

import pytest

from api.scripts import site_health_local as cli


def test_explicit_confirmation_precedes_profile_database_or_action(monkeypatch, capsys):
    monkeypatch.setattr(cli, 'run', lambda _: pytest.fail('unconfirmed action'))
    assert cli.main([]) == 0
    assert json.loads(capsys.readouterr().out)['status'] == 'not_applied'
    for args in (['--observe'], ['--confirm-local'], ['--prune-expired']):
        assert cli.main(args) == 2
        assert json.loads(capsys.readouterr().out)['status'] == 'not_applied'


def test_selection_validated_prior_to_opening_roles(monkeypatch):
    monkeypatch.setattr(cli, '_roles', lambda: pytest.fail('unadmitted database connection'))
    monkeypatch.setenv('ENV', 'production')
    with pytest.raises(ValueError, match='not_admitted'):
        cli.run('observe')
    monkeypatch.setenv('ENV', 'test')
    monkeypatch.delenv('SITE_PROFILE', raising=False)
    with pytest.raises(ValueError, match='profile_required'):
        cli.run('observe')
    monkeypatch.setenv('SITE_PROFILE', 'base2-obsidian')
    monkeypatch.setenv('BASE2_SITE_OWNER_PILOT_SITE', 'other')
    with pytest.raises(ValueError, match='not_admitted'):
        cli.run('observe')


def test_cli_never_prints_driver_or_profile_error(monkeypatch, capsys):
    def fail(_):
        raise RuntimeError('postgres:private-password and visitor@example.com')

    monkeypatch.setattr(cli, 'run', fail)
    assert cli.main(['--confirm-local', '--prune-expired']) == 1
    assert json.loads(capsys.readouterr().out) == {
        'status': 'not_applied',
        'detail': 'site_health_local_unavailable',
    }


@pytest.mark.integration
def test_local_wrapper_native_exact_profile_owner_release_and_prune():
    if not (dsn := os.environ.get('BASE2_HEALTH_CLI_TEST_DSN')):
        pytest.skip('requires synthetic role bootstrap on isolated local PostgreSQL')
    import psycopg2
    from psycopg2.extensions import parse_dsn

    from api.services.lifecycle_release import ReleaseManifest
    from api.site_manifest import load_runtime_manifest

    site = 'base2-obsidian'
    _profile, exact = load_runtime_manifest(site)
    owner = str(UUID(int=501))
    other = str(UUID(int=502))
    release = str(UUID(int=503))
    evidence = str(UUID(int=504))
    approval = str(UUID(int=505))
    organization = str(UUID(int=506))
    manifest = ReleaseManifest(
        {
            'schemaVersion': 1,
            'pages': {'/': {'title': 'Synthetic'}},
            'navigation': [],
            'metadata': {},
            'redirects': {},
            'media': {},
            'sourceRevisions': {
                'site': exact,
                'seo': 'a' * 64,
                'media': {},
                'pages': {'/': {'recordId': str(UUID(int=507)), 'revision': 1}},
            },
        }
    )

    with psycopg2.connect(dsn) as conn, conn.cursor() as cur:
        for actor, email in ((owner, 'owner@example.test'), (other, 'other@example.test')):
            cur.execute(
                'INSERT INTO api_auth_users(id,email,password_hash) VALUES (%s,%s,%s)',
                (actor, email, 'invalid-fixture-password'),
            )
        cur.execute(
            'INSERT INTO api_identity_organizations(id,tenant_id,name) VALUES (%s,%s,%s)',
            (organization, site, 'Synthetic'),
        )
        cur.execute(
            'INSERT INTO api_identity_memberships(organization_id,user_id,role) VALUES (%s,%s,%s),(%s,%s,%s)',
            (organization, owner, 'owner', organization, other, 'editor'),
        )
        cur.execute(
            """INSERT INTO sitecontent_tenantlifecyclestate
               (id,site_id,state,owner_ref,configuration,revision,last_operation_id,
                last_receipt_digest,created_at,updated_at)
               VALUES (gen_random_uuid(),%s,'active','synthetic','{}',1,gen_random_uuid(),
                       repeat('0',64),NOW(),NOW())""",
            (site,),
        )
        cur.execute(
            """INSERT INTO sitecontent_lcrelease
               (release_id,site_id,base_generation,digest,manifest,created_by)
               VALUES (%s,%s,0,%s,%s,%s)""",
            (release, site, manifest.digest, manifest.canonical.decode(), owner),
        )
        cur.execute(
            """INSERT INTO sitecontent_lcreleaseevidence
               (evidence_id,site_id,release_id,artifact_digest,sequence,healthy)
               VALUES (%s,%s,%s,repeat('2',64),1,true)""",
            (evidence, site, release),
        )
        cur.execute(
            """INSERT INTO sitecontent_lcreleaseapproval
               (approval_id,site_id,release_id,expected_generation,evidence_id,mode,approved_by)
               VALUES (%s,%s,%s,0,%s,'publish',%s)""",
            (approval, site, release, evidence, owner),
        )
        cur.execute(
            """INSERT INTO sitecontent_lcreleasetransition
               (site_id,generation,release_id,approval_id,mode,activated_by)
               VALUES (%s,1,%s,%s,'publish',%s)""",
            (site, release, approval, owner),
        )
        cur.execute(
            'INSERT INTO sitecontent_lcreleasepointer (site_id,generation,release_id,enabled) VALUES (%s,1,%s,true)',
            (site, release),
        )

    parsed = parse_dsn(dsn)
    env = dict(
        os.environ,
        ENV='test',
        SITE_PROFILE=site,
        BASE2_SITE_OWNER_PILOT_SITE=site,
        BASE2_SITE_HEALTH_OPERATOR_ID=owner,
        BASE2_SITE_HEALTH_DB_PORT=parsed['port'],
        BASE2_SITE_HEALTH_DB_NAME=parsed['dbname'],
        WORKSPACE_DB_USER='health_workspace',
        WORKSPACE_DB_PASSWORD=os.environ['WORKSPACE_DB_PASSWORD'],
        BASE2_LOCAL_HEALTH_WRITER_ROLE='health_writer',
        BASE2_LOCAL_HEALTH_WRITER_PASSWORD=os.environ['BASE2_LOCAL_HEALTH_WRITER_PASSWORD'],
        PYTHON_BIN=sys.executable,
    )
    wrapper = Path(__file__).resolve().parents[2] / 'scripts/site-health-local.sh'

    def invoke(*args, overrides=None):
        result = subprocess.run(
            [str(wrapper), *args],
            env={**env, **(overrides or {})},
            check=False,
            text=True,
            capture_output=True,
            timeout=15,
        )
        assert result.stderr == ''
        return result.returncode, json.loads(result.stdout)

    assert invoke('--observe')[0] == 2
    assert (
        invoke('--observe', '--confirm-local', overrides={'WORKSPACE_DB_PASSWORD': 'wrong-secret'})[
            0
        ]
        == 1
    )
    assert (
        invoke('--observe', '--confirm-local', overrides={'WORKSPACE_DB_USER': 'health_admin'})[0]
        == 1
    )
    assert (
        invoke('--observe', '--confirm-local', overrides={'BASE2_SITE_HEALTH_OPERATOR_ID': other})[
            0
        ]
        == 1
    )
    assert invoke('--observe', '--confirm-local') == (0, {'status': 'recorded'})
    assert invoke('--observe', '--confirm-local') == (0, {'status': 'not_due'})
    assert invoke('--prune-expired', '--confirm-local') == (
        0,
        {'status': 'prune_complete', 'expiredRemoved': 0},
    )

    with psycopg2.connect(dsn) as conn, conn.cursor() as cur:
        cur.execute(
            'SELECT release_generation,release_manifest_digest,status FROM sitecontent_ownersitehealthobservation WHERE site_id=%s',
            (site,),
        )
        assert cur.fetchone() == (1, manifest.digest, 'healthy')
        cur.execute(
            "UPDATE sitecontent_ownersitehealthobservation SET observed_at=NOW()-interval '31 days' WHERE site_id=%s",
            (site,),
        )
    assert invoke('--prune-expired', '--confirm-local') == (
        0,
        {'status': 'prune_complete', 'expiredRemoved': 1},
    )
