"""Exercise one loopback listener and real RLS-scoped PostgreSQL release rows."""

import os
import socket
from dataclasses import replace
from http.client import HTTPConnection
from threading import Thread
from time import monotonic, sleep
from uuid import uuid4

import pytest

from api.repositories.lifecycle_release import EVIDENCE, SiteReleaseRepository
from api.repositories.lifecycle_release_materialize import PublishedTextCatalog
from api.services.lifecycle_release import ReleaseError
from api.services.lifecycle_release_capture import (
    RELEASE_CHECKS,
    VerifiedReleaseReport,
    build_captured_manifest,
)
from api.site_manifest import load_runtime_manifest
from api.site_release_local_app import LocalReleaseConfig, build_local_release_app
from api.tests.test_lifecycle_release_postgres import payload
from api.tests.test_lifecycle_release_postgres import pg as _release_pg

pytestmark = pytest.mark.skipif(
    not os.environ.get('BASE2_RELEASE_TEST_DSN'),
    reason='requires a dedicated local PostgreSQL test server',
)
SITE = 'journey-reference'
# Expose the existing decorated fixture locally without a shadowed import name.
pg = _release_pg


def test_native_loopback_admission_activate_and_rollback(pg):
    uvicorn = pytest.importorskip('uvicorn')
    owner, connection = pg
    operator, verifier = uuid4(), uuid4()
    _, profile_digest = load_runtime_manifest(SITE)
    with owner() as conn, conn.cursor() as cur:
        cur.execute(
            'INSERT INTO sitecontent_tenantlifecyclestate (site_id,state) VALUES(%s,%s)',
            (SITE, 'active'),
        )
        cur.execute(
            'INSERT INTO sitecontent_lcreleasepointer (site_id,enabled) VALUES(%s,true)', (SITE,)
        )
        draft, submission = uuid4(), 'Existing synthetic lead'
        cur.execute(
            "INSERT INTO sitecontent_contentrecord VALUES (%s,%s,'draft',7,'Working draft','','Draft retained',NULL,NULL)",
            (str(draft), SITE),
        )
        cur.execute('INSERT INTO pilot_submission (site_id,payload) VALUES(%s,%s)', (SITE, submission))
    repository = SiteReleaseRepository(
        authorize=lambda _, site, actor, perm: (
            site == SITE and (actor == verifier if perm == EVIDENCE else actor == operator)
        ),
        connection=connection,
    )
    public_repository = SiteReleaseRepository(authorize=lambda *args: False, connection=connection)
    observed = []

    def reader(site_id):
        observed.append(site_id)
        return public_repository.public_state(site_id=site_id)

    def verified(cursor, site, release_id, manifest_digest, artifact_digest):
        # Synthetic report; this test never claims or affects external release approval.
        cursor.execute('SELECT clock_timestamp()')
        return VerifiedReleaseReport(
            site,
            release_id,
            manifest_digest,
            artifact_digest,
            cursor.fetchone()[0],
            tuple((name, 'passed') for name in sorted(RELEASE_CHECKS)),
        )

    def capture(title, generation):
        selection, source = payload(title, site=SITE)
        revision = generation + 1
        pages = tuple(replace(ref, revision=revision) for ref in selection.pages)
        selection = replace(selection, site_revision=profile_digest, pages=pages)
        source = replace(source, site_revision=profile_digest, pages=tuple(
            replace(row, reference=ref) for row, ref in zip(source.pages, pages, strict=True)
        ))
        with owner() as conn, conn.cursor() as cur:
            for record in source.pages:
                cur.execute(
                    """INSERT INTO sitecontent_contentrecord
                       VALUES (%s,%s,'published',%s,%s,%s,%s,NULL,NULL)
                       ON CONFLICT(id) DO UPDATE SET title=excluded.title, version=excluded.version""",
                    (str(record.reference.record_id), SITE, revision, record.title,
                     record.excerpt, record.body_text),
                )
        catalog = PublishedTextCatalog(
            SITE, profile_digest, selection.seo_revision,
            tuple((ref.path, ref.record_id) for ref in pages),
            source.navigation, source.seo, source.redirects,
        )
        stale = replace(selection, pages=(replace(pages[0], revision=revision + 1), pages[1]))
        with pytest.raises(ReleaseError, match='source_stale'):
            repository.capture_release(
                site_id=SITE, actor=operator, expected_generation=generation, selection=stale, source=catalog,
            )
        release_id = repository.capture_release(
            site_id=SITE, actor=operator, expected_generation=generation, selection=selection, source=catalog,
        )
        manifest = build_captured_manifest(site_id=SITE, selection=selection, source=source)
        candidate = {'release_id': release_id, 'manifest_digest': manifest.digest}
        with pytest.raises(ReleaseError, match='evidence_required'):
            repository.approve(site_id=SITE, actor=operator, expected_generation=generation,
                               mode='publish', **candidate)
        with pytest.raises(ReleaseError, match='evidence_invalid'):
            repository.accept_evidence(
                site_id=SITE, verifier=verifier, artifact_digest='c' * 64,
                resolve=lambda *args: replace(verified(*args), artifact_digest='d' * 64), **candidate,
            )
        repository.accept_evidence(
            site_id=SITE, verifier=verifier, artifact_digest=uuid4().hex * 2, resolve=verified, **candidate,
        )
        return candidate

    def activate(candidate, generation, mode='publish'):
        approval = repository.approve(
            site_id=SITE,
            actor=operator,
            expected_generation=generation,
            mode=mode,
            **candidate,
        )
        repository.activate(
            site_id=SITE,
            actor=operator,
            expected_generation=generation,
            mode=mode,
            approval_id=approval,
            **candidate,
        )

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as reserved:
        reserved.bind(('127.0.0.1', 0))
        port = reserved.getsockname()[1]
        authority = f'journey.example:{port}'
        app = build_local_release_app(
            config=LocalReleaseConfig(SITE, profile_digest, port, enabled=True),
            environment='test',
            read_state=reader,
        )
        server = uvicorn.Server(
            uvicorn.Config(app, host='127.0.0.1', port=port, proxy_headers=False, access_log=False),
        )
        server_thread = Thread(target=server.run, kwargs={'sockets': [reserved]}, daemon=True)
        server_thread.start()
        deadline = monotonic() + 5
        try:
            while not server.started:
                assert server_thread.is_alive() and monotonic() < deadline
                sleep(0.01)

            def get(path='/', *, host=authority, match=None, method='GET'):
                conn = HTTPConnection('127.0.0.1', port, timeout=5)
                try:
                    headers = {'Host': host}
                    if match is not None:
                        headers['If-None-Match'] = match
                    conn.request(method, path, headers=headers)
                    result = conn.getresponse()
                    return result.status, result.read(), dict(result.getheaders())
                finally:
                    conn.close()

            assert get(host=f'ember.example:{port}')[0] == 421 and observed == []
            assert get()[0] == 503
            a = capture('Original release', 0)
            activate(a, 0)
            first_status, first_bytes, first_headers = get()
            assert first_status == 200 and b'Original release' in first_bytes
            assert first_headers['cache-control'].startswith('no-store')
            assert first_headers['x-robots-tag'] == 'noindex, nofollow'
            b = capture('Replacement release', 1)
            activate(b, 1)
            b_status, b_bytes, b_headers = get(match=first_headers['etag'])
            assert b_status == 200 and b'Replacement release' in b_bytes and b_bytes != first_bytes
            activate(a, 2, 'rollback')
            restored_status, restored_bytes, restored_headers = get(match=first_headers['etag'])
            assert restored_status == 200 and restored_bytes == first_bytes
            assert (
                len({headers['etag'] for headers in (first_headers, b_headers, restored_headers)})
                == 3
            )
            assert get('/not-in-release')[0] == 404
            assert get('/contact', method='POST')[0] == 405
            assert set(observed) == {SITE}
            with owner() as conn, conn.cursor() as cur:
                cur.execute(
                    'SELECT state, version, body FROM sitecontent_contentrecord WHERE id=%s',
                    (str(draft),),
                )
                assert cur.fetchone() == ('draft', 7, 'Draft retained')
                cur.execute('SELECT payload FROM pilot_submission WHERE site_id=%s', (SITE,))
                assert cur.fetchall() == [(submission,)]
                cur.execute(
                    'UPDATE sitecontent_tenantlifecyclestate SET state=%s WHERE site_id=%s',
                    ('suspended', SITE),
                )
            assert get()[0] == 503
        finally:
            server.should_exit = True
            server_thread.join(timeout=5)
            assert not server_thread.is_alive()
