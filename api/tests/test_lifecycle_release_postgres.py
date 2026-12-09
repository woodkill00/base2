"""Native, isolated PostgreSQL integration; opt in with BASE2_RELEASE_TEST_DSN."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import importlib.util
import os
from pathlib import Path
from threading import Barrier
from uuid import UUID, uuid4

import pytest

from api.repositories.lifecycle_release import EVIDENCE, SiteReleaseRepository
from api.services.lifecycle_release import ReleaseError
from api.services.lifecycle_release_capture import (
    RELEASE_CHECKS,
    CaptureSelection,
    NavigationLink,
    PageReference,
    PublicPageRevision,
    PublicRedirect,
    PublishedSiteSource,
    SeoPage,
    VerifiedReleaseReport,
    build_captured_manifest,
)

DSN = os.environ.get('BASE2_RELEASE_TEST_DSN')
pytestmark = pytest.mark.skipif(not DSN, reason='requires isolated PostgreSQL test server')
TENANT = 'pilot-a'
OTHER_TENANT = 'pilot-b'


def payload(title, *, site=TENANT):
    home = PageReference('/', UUID(int=1), 1)
    about = PageReference('/about', UUID(int=2), 1)
    selection = CaptureSelection(site, 'a' * 64, 'b' * 64, (home, about), ())
    source = PublishedSiteSource(
        site,
        selection.site_revision,
        selection.seo_revision,
        (
            PublicPageRevision(site, home, 'published', False, title, '', ''),
            PublicPageRevision(site, about, 'published', False, 'About', '', ''),
        ),
        (NavigationLink(title, '/about'),),
        (SeoPage('/', title, '', '/', True),),
        (PublicRedirect('/old', '/about', 301),),
        (),
    )
    return selection, source


@pytest.fixture(scope='module')
def pg():
    driver = pytest.importorskip('psycopg2')
    sql = pytest.importorskip('psycopg2.sql')
    db = 'base2_release_' + uuid4().hex[:12]
    role = db + '_runtime'
    migration = (
        Path(__file__).resolve().parents[2] / 'django/sitecontent/feature126/release_schema.py'
    )
    spec = importlib.util.spec_from_file_location('release_schema', migration)
    schema = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(schema)
    control = driver.connect(DSN)
    control.autocommit = True
    try:
        with control.cursor() as cursor:
            cursor.execute(
                sql.SQL('CREATE ROLE {} NOLOGIN NOSUPERUSER NOBYPASSRLS').format(
                    sql.Identifier(role)
                )
            )
            cursor.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(db)))

        def owner():
            return driver.connect(DSN, dbname=db)

        with owner() as conn, conn.cursor() as cursor:
            schema.create_schema(cursor, sql.Identifier(role).as_string(conn))
            cursor.execute(
                """CREATE TABLE sitecontent_tenantlifecyclestate (site_id text PRIMARY KEY, state text);
                   CREATE TABLE sitecontent_contentrecord (
                       id uuid PRIMARY KEY, site_id text NOT NULL, state text NOT NULL,
                       version integer NOT NULL, title text NOT NULL, excerpt text NOT NULL,
                       body text NOT NULL, deleted_at timestamptz, publish_at timestamptz);
                   ALTER TABLE sitecontent_contentrecord ENABLE ROW LEVEL SECURITY;
                   CREATE POLICY synthetic_materializer_tenant ON sitecontent_contentrecord FOR SELECT
                     USING (site_id=current_setting('app.tenant_id', true));
                   CREATE TABLE pilot_draft (site_id text, body text);
                   CREATE TABLE pilot_submission (site_id text, payload text);
                   INSERT INTO sitecontent_tenantlifecyclestate VALUES('pilot-a','active'), ('pilot-b','active');
                   INSERT INTO sitecontent_lcreleasepointer (site_id,enabled) VALUES('pilot-a',true),('pilot-b',false);
                   INSERT INTO pilot_draft VALUES('pilot-a','new draft');
                   INSERT INTO pilot_submission VALUES('pilot-a','previous lead');"""
            )
            cursor.execute(
                sql.SQL(
                    'GRANT SELECT, UPDATE (state) ON sitecontent_tenantlifecyclestate TO {}'
                ).format(sql.Identifier(role))
            )

            cursor.execute(
                sql.SQL('GRANT SELECT ON sitecontent_contentrecord TO {}').format(sql.Identifier(role))
            )

        @contextmanager
        def connection(*, tenant_id):
            conn = owner()
            try:
                with conn, conn.cursor() as cur:
                    cur.execute(sql.SQL('SET LOCAL ROLE {}').format(sql.Identifier(role)))
                    cur.execute("SELECT set_config('app.tenant_id', %s, true)", (tenant_id,))
                    yield conn
            finally:
                conn.close()

        yield owner, connection
    finally:
        with control.cursor() as cursor:
            cursor.execute(
                sql.SQL('DROP DATABASE IF EXISTS {} WITH (FORCE)').format(sql.Identifier(db))
            )
            cursor.execute(sql.SQL('DROP ROLE IF EXISTS {}').format(sql.Identifier(role)))
        control.close()


def test_native_release_rollback_race_and_tenant_isolation(pg):
    owner, connection = pg
    operator, verifier, stranger = uuid4(), uuid4(), uuid4()
    revoked = set()

    def authorize(_cursor, site, actor, permission):
        if actor in revoked:
            return False
        if permission == EVIDENCE:
            return actor == verifier and site == TENANT
        return actor == operator and site in {TENANT, OTHER_TENANT}

    repo = SiteReleaseRepository(authorize=authorize, connection=connection)

    def capture_source(selection, source):
        def read(cursor, site, expected):
            assert expected == selection
            cursor.execute("SELECT current_setting('app.tenant_id')")
            assert cursor.fetchone() == (site,)
            return source

        return read

    def prepare(title, generation):
        selection, source = payload(title)
        candidate = repo.capture_release(
            site_id=TENANT,
            actor=operator,
            expected_generation=generation,
            selection=selection,
            source=capture_source(selection, source),
        )
        manifest = build_captured_manifest(site_id=TENANT, selection=selection, source=source)
        return dict(release_id=candidate, manifest_digest=manifest.digest)

    def resolver(healthy, completed=None):
        def resolve(cursor, site, release_id, manifest_digest, artifact_digest):
            cursor.execute("SELECT current_setting('app.tenant_id'), clock_timestamp()")
            actual_site, now = cursor.fetchone()
            assert actual_site == site
            checks = tuple(
                (key, 'passed' if healthy else 'failed') for key in sorted(RELEASE_CHECKS)
            )
            return VerifiedReleaseReport(
                site, release_id, manifest_digest, artifact_digest, completed or now, checks
            )

        return resolve

    def checks(candidate, healthy):
        return repo.accept_evidence(
            site_id=TENANT,
            verifier=verifier,
            artifact_digest=uuid4().hex * 2,
            resolve=resolver(healthy),
            **candidate,
        )

    def approve(candidate, generation, mode='publish'):
        return repo.approve(
            site_id=TENANT, actor=operator, mode=mode, expected_generation=generation, **candidate
        )

    def activate(candidate, generation, approval, mode='publish'):
        return repo.activate(
            site_id=TENANT,
            actor=operator,
            mode=mode,
            approval_id=approval,
            expected_generation=generation,
            **candidate,
        )

    assert repo.active(site_id=TENANT) is None
    assert repo.active(site_id=OTHER_TENANT) is None
    assert repo.public_state(site_id=TENANT).mode == 'unavailable'
    assert repo.public_state(site_id=OTHER_TENANT).mode == 'legacy'

    candidate_selection, candidate_source = payload('No', site=OTHER_TENANT)
    with pytest.raises(ReleaseError, match='not_found'):
        repo.capture_release(
            site_id=OTHER_TENANT,
            actor=operator,
            expected_generation=0,
            selection=candidate_selection,
            source=capture_source(candidate_selection, candidate_source),
        )
    first = prepare('A', 0)
    assert prepare('A', 0) == first
    with pytest.raises(ReleaseError, match='not_found'):
        repo.review(site_id=TENANT, actor=stranger, release_id=first['release_id'])
    with pytest.raises(ReleaseError, match='not_found'):
        repo.accept_evidence(
            site_id=TENANT,
            verifier=operator,
            resolve=resolver(True),
            artifact_digest='a' * 64,
            **first,
        )
    with pytest.raises(ReleaseError, match='evidence_invalid'):
        repo.accept_evidence(
            site_id=TENANT,
            verifier=verifier,
            resolve=lambda *_: {'healthy': True},
            artifact_digest='a' * 64,
            **first,
        )
    local_selection, _ = payload('Foreign source')
    with pytest.raises(ReleaseError, match='source_unavailable'):
        repo.capture_release(
            site_id=TENANT,
            actor=operator,
            expected_generation=0,
            selection=local_selection,
            source=capture_source(local_selection, candidate_source),
        )
    assert (
        repo.review(site_id=TENANT, actor=operator, release_id=first['release_id'])['evidence'][
            'status'
        ]
        == 'pending'
    )
    with owner() as conn, conn.cursor() as cursor:
        cursor.execute('SELECT clock_timestamp()')
        prior_check_timestamp = cursor.fetchone()[0]
    checks(first, False)
    with pytest.raises(ReleaseError, match='evidence_stale'):
        repo.accept_evidence(
            site_id=TENANT,
            verifier=verifier,
            resolve=resolver(True, prior_check_timestamp),
            artifact_digest='f' * 64,
            **first,
        )
    with pytest.raises(ReleaseError, match='evidence_required'):
        approve(first, 0)
    checks(first, True)
    revoked_approval = approve(first, 0)
    repo.revoke(site_id=TENANT, actor=operator, approval_id=revoked_approval, mode='publish')
    with pytest.raises(ReleaseError, match='approval_required'):
        activate(first, 0, revoked_approval)
    first_approval = approve(first, 0)
    checks(first, False)
    with pytest.raises(ReleaseError, match='evidence_required'):
        activate(first, 0, first_approval)
    checks(first, True)
    with pytest.raises(ReleaseError, match='approval_required'):
        activate(first, 0, first_approval)
    first_approval = approve(first, 0)
    revoked.add(operator)
    with pytest.raises(ReleaseError, match='not_found'):
        activate(first, 0, first_approval)
    revoked.remove(operator)
    with pytest.raises(ReleaseError, match='stale'):
        activate({**first, 'manifest_digest': 'b' * 64}, 0, first_approval)
    first_active = activate(first, 0, first_approval)
    assert first_active.generation == 1
    p1 = first_active.cache_key('public', '/')
    warmed = {p1: first_active.manifest.payload()}
    assert warmed[p1]['pages']['/']['title'] == 'A'

    b, c = prepare('B', 1), prepare('C', 1)
    checks(b, True)
    checks(c, True)
    apb, apc = approve(b, 1), approve(c, 1)
    barrier = Barrier(2)

    def competing(candidate, approval):
        barrier.wait(timeout=10)
        try:
            return activate(candidate, 1, approval)
        except ReleaseError as error:
            return str(error)

    with ThreadPoolExecutor(max_workers=2) as executor:
        challenger1 = executor.submit(competing, b, apb)
        challenger2 = executor.submit(competing, c, apc)
        results = [challenger1.result(timeout=10), challenger2.result(timeout=10)]
    assert results.count('site_release_stale') == 1
    active = repo.active(site_id=TENANT)
    assert active.generation == 2
    assert active.manifest.payload()['pages']['/']['title'] in ('B', 'C')
    unselected = c if active.release_id == b['release_id'] else b
    with pytest.raises(ReleaseError, match='rollback_unavailable'):
        approve(unselected, 2, 'rollback')
    warmed[active.cache_key('public', '/')] = active.manifest.payload()
    assert active.cache_key('public', '/') != p1

    rollback_approval = approve(first, 2, 'rollback')
    restored = activate(first, 2, rollback_approval, 'rollback')
    assert restored.generation == 3
    assert restored.manifest.payload() == warmed[p1]
    assert restored.cache_key('public', '/') not in warmed
    assert repo.public_state(site_id=TENANT).snapshot == restored
    with owner() as conn, conn.cursor() as cursor:
        cursor.execute(
            "UPDATE sitecontent_tenantlifecyclestate SET state='suspended' WHERE site_id=%s",
            (TENANT,),
        )
    assert repo.public_state(site_id=TENANT).mode == 'unavailable'
    with owner() as conn, conn.cursor() as cursor:
        cursor.execute(
            "UPDATE sitecontent_tenantlifecyclestate SET state='active' WHERE site_id=%s", (TENANT,)
        )

    assert [item['generation'] for item in repo.history(site_id=TENANT, actor=operator)] == [
        3,
        2,
        1,
    ]
    assert repo.history(site_id=TENANT, actor=operator)[0]['mode'] == 'rollback'
    assert repo.history(site_id=OTHER_TENANT, actor=operator) == ()

    with connection(tenant_id=OTHER_TENANT) as conn, conn.cursor() as cursor:
        cursor.execute('SELECT count(*) FROM sitecontent_lcrelease')
        assert cursor.fetchone()[0] == 0
    with owner() as conn, conn.cursor() as cursor:
        cursor.execute('SELECT body FROM pilot_draft')
        assert cursor.fetchone() == ('new draft',)
        cursor.execute('SELECT payload FROM pilot_submission')
        assert cursor.fetchone() == ('previous lead',)

    driver = pytest.importorskip('psycopg2')
    for statement in (
        "UPDATE sitecontent_lcrelease SET digest=repeat('a',64)",
        'DELETE FROM sitecontent_lcreleasetransition',
        'UPDATE sitecontent_lcreleasepointer SET enabled=false',
    ):
        with (
            pytest.raises(driver.errors.InsufficientPrivilege),
            connection(tenant_id=TENANT) as conn,
            conn.cursor() as cursor,
        ):
            cursor.execute(statement)
