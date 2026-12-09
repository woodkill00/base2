"""Exercise the guarded request ledger on a disposable migrated PostgreSQL instance."""
from concurrent.futures import ThreadPoolExecutor
import os
from uuid import UUID, uuid4

import psycopg2
import pytest

from api.db import workspace_db_conn
from api.repositories import site_wizard as repo
from api.services.site_wizard_control import WizardRequest, make_attempt

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.getenv("BASE2_WIZARD_TEST_DB") != "1",
                       reason="Requires disposable migrated PostgreSQL with runtime-role credentials"),
]


def intent(actor, *, tenant, request_id, name="Atlas Studio"):
    req = WizardRequest.model_validate({
        "requestId": str(request_id), "name": name, "description": "A local site for acceptance.",
        "theme": "obsidian", "modules": ["gallery", "forms"],
    })
    return make_attempt(req, actor=actor, site_id=tenant, source_commit="a" * 40)


def test_concurrent_replay_same_tenant_is_idempotent_and_cancel_is_versioned():
    owner = uuid4()
    key = uuid4()
    site = f"pilot-{uuid4().hex}"
    with ThreadPoolExecutor(max_workers=2) as worker:
        calls = worker.map(repo.create_attempt, [intent(owner, tenant=site, request_id=key) for _ in range(2)])
        (a, ar), (b, br) = tuple(calls)
    assert a == b and {ar, br} == {True, False}
    assert a["status"] == "queued" and a["previewUrl"] is None
    with pytest.raises(repo.WizardConflict, match="replay_conflict"):
        repo.create_attempt(intent(owner, tenant=site, request_id=key, name="Conflicting Studio"))
    target = UUID(a["attemptId"])
    assert repo.lookup(site_id=site, actor=uuid4(), attempt_id=target) is None
    assert repo.lookup(site_id="other-test-site", actor=owner, attempt_id=target) is None
    with pytest.raises(repo.WizardConflict, match="stale_or_already_started"):
        repo.cancel(site_id=site, actor=owner, attempt_id=target, expected_revision=2)
    stopped = repo.cancel(site_id=site, actor=owner, attempt_id=target, expected_revision=1)
    assert stopped and stopped["status"] == "canceled" and stopped["revision"] == 2
    assert repo.cancel(site_id=site, actor=owner, attempt_id=target, expected_revision=1) == stopped


def test_row_security_rejects_missing_actor_and_role_cannot_forge_runner_result():
    owner = uuid4()
    site = f"pilot-{uuid4().hex}"
    rec, _ = repo.create_attempt(intent(owner, tenant=site, request_id=uuid4()))
    with workspace_db_conn(tenant_id=site) as conn, conn.cursor() as cur:
        cur.execute("SELECT id FROM public.sitecontent_sitewizardattempt WHERE id=%s", (rec["attemptId"],))
        assert cur.fetchone() is None
        cur.execute("SELECT set_config('app.site_wizard_actor', %s, true)", (str(owner),))
        cur.execute("SELECT id FROM public.sitecontent_sitewizardattempt WHERE id=%s", (rec["attemptId"],))
        assert cur.fetchone() is not None
        with pytest.raises(psycopg2.errors.InsufficientPrivilege):
            cur.execute("UPDATE public.sitecontent_sitewizardattempt SET status='generated' WHERE id=%s",
                        (rec["attemptId"],))


@pytest.mark.skipif(not os.getenv("BASE2_WIZARD_WORKER_TEST_DSN"),
                    reason="Requires explicit dedicated worker capability in disposable PostgreSQL")
def test_restricted_dispatch_claim_respects_membership_and_rechecks_before_finish(tmp_path):
    from contextlib import closing

    from api.db import db_conn
    from scripts.python.site_wizard_dispatch import DispatchError, local_dsn, run_one

    person, organization = uuid4(), uuid4()
    site = f"pilot-{uuid4().hex}"
    receipt, _ = repo.create_attempt(intent(person, tenant=site, request_id=uuid4()))
    target = UUID(receipt["attemptId"])
    options = local_dsn(os.environ["BASE2_WIZARD_WORKER_TEST_DSN"])
    params = dict(site=site, attempt_id=target, source_commit="a" * 40, state_root=tmp_path)

    with closing(psycopg2.connect(**options)) as worker:
        with pytest.raises(DispatchError, match="attempt_unavailable"):
            run_one(worker, **params)
        with worker, worker.cursor() as cursor:
            with pytest.raises(psycopg2.errors.InsufficientPrivilege):
                cursor.execute("SELECT runner_input FROM public.sitecontent_sitewizardattempt")
            worker.rollback()

        with db_conn() as db, db.cursor() as cursor:
            cursor.execute(
                "INSERT INTO api_auth_users(id,email,password_hash) VALUES (%s,%s,%s)",
                (str(person), f"{person.hex}@fixture.test", "placeholder-not-a-password"),
            )
            cursor.execute(
                "INSERT INTO api_identity_organizations(id,tenant_id,name) VALUES (%s,%s,'Pilot')",
                (str(organization), site),
            )
            cursor.execute(
                """INSERT INTO api_identity_memberships(organization_id,user_id,role,status)
                   VALUES (%s,%s,'owner','active')""",
                (str(organization), str(person)),
            )
            db.commit()

        def simulate_authority_change(payload, *, source_commit, state_root):
            assert state_root == tmp_path
            with db_conn() as db, db.cursor() as cursor:
                cursor.execute(
                    """UPDATE api_identity_memberships SET status='suspended'
                       WHERE organization_id=%s AND user_id=%s""",
                    (str(organization), str(person)),
                )
                db.commit()
            return {"status": "generated", "stage": "complete", "attempt_id": str(target),
                    "child_id": f"base2-child-{payload['profile_id']}", "source_commit": source_commit,
                    "source_tree": "b" * 40, "error_code": None}

        with pytest.raises(DispatchError, match="no_longer_admitted"):
            run_one(worker, **params, generator=simulate_authority_change)
        assert repo.lookup(site_id=site, actor=person, attempt_id=target)["status"] == "expired"


@pytest.mark.skipif(not all(os.getenv(k) for k in (
    "BASE2_WIZARD_WORKER_TEST_DSN", "BASE2_WIZARD_NATIVE_SOURCE_COMMIT", "JWT_SECRET",
)), reason="Requires exact source and dedicated role in a disposable local fixture")
def test_local_bearer_request_dispatches_real_child_and_reports_receipt(tmp_path):
    from contextlib import closing

    from fastapi.testclient import TestClient

    from api.auth.tokens import create_access_token
    from api.db import db_conn
    from api.site_owner_local_app import create_app
    from scripts.python.site_wizard_dispatch import local_dsn, run_one

    actor, organization = uuid4(), uuid4()
    site = f"pilot-{uuid4().hex}"
    email = f"{actor.hex}@example.test"
    source_commit = os.environ["BASE2_WIZARD_NATIVE_SOURCE_COMMIT"]
    with db_conn() as db, db.cursor() as cursor:
        cursor.execute("INSERT INTO api_auth_users(id,email,password_hash) VALUES (%s,%s,'not-a-password')",
                       (str(actor), email))
        cursor.execute("INSERT INTO api_identity_organizations(id,tenant_id,name) VALUES (%s,%s,'Pilot')",
                       (str(organization), site))
        cursor.execute("INSERT INTO api_identity_memberships(organization_id,user_id,role) VALUES (%s,%s,'owner')",
                       (str(organization), str(actor)))
        db.commit()

    token = create_access_token(subject=str(actor), email=email, ttl_minutes=5)
    headers = {"Authorization": f"Bearer {token}", "X-Tenant-Id": site}
    app = create_app(pilot_site=site, source_commit=source_commit)
    client = TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 39000))
    path = f"/site-owner/v1/{site}/wizard/attempts"
    request = {"requestId": str(uuid4()), "name": "Native Pilot",
               "description": "A local portfolio for the native test.",
               "theme": "obsidian", "modules": ["forms", "gallery"]}
    queued = client.post(path, json=request, headers=headers)
    assert queued.status_code == 201 and queued.json()["status"] == "queued"
    attempt_id = UUID(queued.json()["attemptId"])
    state = tmp_path / "owned-attempts"
    state.mkdir(mode=0o700)
    with closing(psycopg2.connect(**local_dsn(os.environ["BASE2_WIZARD_WORKER_TEST_DSN"]))) as worker:
        result = run_one(worker, site=site, attempt_id=attempt_id, source_commit=source_commit, state_root=state)
    assert result == {"attemptId": str(attempt_id), "status": "generated", "previewReady": False}
    with closing(psycopg2.connect(**local_dsn(os.environ["BASE2_WIZARD_WORKER_TEST_DSN"]))) as worker:
        def allowed(*, source=source_commit, revision=3, profile=f"pilot-{attempt_id.hex}",
                    check_revocation_wait=False):
            with worker, worker.cursor() as cursor:
                cursor.execute("SELECT public.base2_wizard_preview_allowed(%s,%s,%s,%s,%s)",
                               (site, source, str(attempt_id), revision, profile))
                admitted = cursor.fetchone()[0]
                if check_revocation_wait:
                    # Hold the same member lock used while emitting the private
                    # local receipt; a revoker cannot interleave before emit.
                    with db_conn() as db, db.cursor() as revoker:
                        revoker.execute("SET LOCAL lock_timeout = '150ms'")
                        with pytest.raises(psycopg2.errors.LockNotAvailable):
                            revoker.execute(
                                "UPDATE api_identity_memberships SET status='suspended' "
                                "WHERE organization_id=%s AND user_id=%s",
                                (str(organization), str(actor)),
                            )
                        db.rollback()
                return admitted

        assert allowed(check_revocation_wait=True) is True
        assert allowed(revision=2) is False
        assert allowed(source="b" * 40) is False
        assert allowed(profile="another-child") is False
        with db_conn() as db, db.cursor() as cursor:
            cursor.execute("UPDATE api_identity_memberships SET status='suspended' "
                           "WHERE organization_id=%s AND user_id=%s", (str(organization), str(actor)))
            db.commit()
        assert allowed() is False
        with db_conn() as db, db.cursor() as cursor:
            cursor.execute("UPDATE api_identity_memberships SET status='active' "
                           "WHERE organization_id=%s AND user_id=%s", (str(organization), str(actor)))
            db.commit()
    with workspace_db_conn(tenant_id=site) as conn, conn.cursor() as cursor:
        with pytest.raises(psycopg2.errors.InsufficientPrivilege):
            cursor.execute("SELECT public.base2_wizard_preview_allowed(%s,%s,%s,%s,%s)",
                           (site, source_commit, str(attempt_id), 3, f"pilot-{attempt_id.hex}"))
        conn.rollback()
    saved = client.get(f"{path}/{attempt_id}", headers=headers).json()
    assert saved["status"] == "generated" and saved["previewUrl"] is None
    profile = state / str(attempt_id) / "site" / "site_profiles" / f"pilot-{attempt_id.hex}.json"
    assert profile.is_file()
    assert "Native Pilot" in profile.read_text(encoding="utf-8")


def test_native_release_admission_reads_only_active_membership_in_bound_site():
    from api.db import db_conn
    from api.repositories.lifecycle_release import EVIDENCE, PUBLISH
    from api.security.site_release_admission import authorize_transactional_actor

    site = f"pilot-{uuid4().hex}"
    actor, organization = uuid4(), uuid4()
    with db_conn() as db, db.cursor() as cursor:
        cursor.execute("INSERT INTO api_auth_users(id,email,password_hash) VALUES (%s,%s,'not-a-password')",
                       (str(actor), f"{actor.hex}@example.test"))
        cursor.execute("INSERT INTO api_identity_organizations(id,tenant_id,name) VALUES (%s,%s,'Pilot')",
                       (str(organization), site))
        cursor.execute("INSERT INTO api_identity_memberships(organization_id,user_id,role) VALUES (%s,%s,'owner')",
                       (str(organization), str(actor)))
        db.commit()

    with workspace_db_conn(tenant_id=site) as db, db.cursor() as cursor:
        assert authorize_transactional_actor(cursor, site, actor, PUBLISH)
        assert not authorize_transactional_actor(cursor, site, actor, EVIDENCE)
        assert not authorize_transactional_actor(cursor, "wrong-pilot", actor, PUBLISH)
    with db_conn() as db, db.cursor() as cursor:
        cursor.execute("UPDATE api_identity_memberships SET status='suspended' WHERE user_id=%s", (str(actor),))
        db.commit()
    with workspace_db_conn(tenant_id=site) as db, db.cursor() as cursor:
        assert not authorize_transactional_actor(cursor, site, actor, PUBLISH)


@pytest.mark.skipif(not all(os.getenv(k) for k in (
    "BASE2_WIZARD_WORKER_TEST_DSN", "BASE2_WIZARD_NATIVE_SOURCE_COMMIT", "JWT_SECRET",
    "BASE2_WIZARD_BRIDGE_NATIVE_DEPS", "BASE2_WIZARD_BRIDGE_NATIVE_BASES",
)), reason="Requires the exact-source disposable ledger and preloaded local Docker images")
def test_native_operator_bridge_keeps_second_preview_after_revoking_first(tmp_path):
    """Run the actual foreground CLI twice; revoke an owner while Chromium is open."""
    import json
    from pathlib import Path
    import re
    import selectors
    import signal
    import subprocess
    import sys

    from fastapi.testclient import TestClient

    from api.auth.tokens import create_access_token
    from api.db import db_conn
    from api.site_owner_local_app import create_app
    from scripts.python import site_wizard_native_acceptance as native
    from scripts.python import site_wizard_preview as preview

    commit = os.environ["BASE2_WIZARD_NATIVE_SOURCE_COMMIT"]
    deps = Path(os.environ["BASE2_WIZARD_BRIDGE_NATIVE_DEPS"]).resolve()
    bases = Path(os.environ["BASE2_WIZARD_BRIDGE_NATIVE_BASES"]).resolve()
    engine = preview.LocalEngine()
    state = tmp_path / "operator-state"
    state.mkdir(mode=0o700)
    tenant, org = f"pilot-{uuid4().hex}", uuid4()
    process_env = {key: os.environ[key] for key in ("PATH", "HOME", "LANG") if key in os.environ}
    process_env.update(BASE2_WIZARD_WORKER_DSN=os.environ["BASE2_WIZARD_WORKER_TEST_DSN"],
                       BASE2_WIZARD_PILOT_SITE=tenant, BASE2_WIZARD_SOURCE_COMMIT=commit,
                       BASE2_WIZARD_STATE_ROOT=str(state), PYTHONDONTWRITEBYTECODE="1")
    app = create_app(pilot_site=tenant, source_commit=commit)
    client = TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 39000))
    endpoint = f"/site-owner/v1/{tenant}/wizard/attempts"
    processes, owners, configs, active = {}, {}, [], []
    with db_conn() as db, db.cursor() as cursor:
        cursor.execute("INSERT INTO api_identity_organizations(id,tenant_id,name) VALUES (%s,%s,'Pilot')",
                       (str(org), tenant))
        db.commit()

    def record(process, *, timeout):
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ)
            if not selector.select(timeout=timeout):
                raise native.AcceptanceError("native_dispatch_timeout")
        # Do not emit any operator URLs or credentials into the CI receipt.
        raw = process.stdout.readline(4097)
        if not raw or len(raw) > 4096:
            raise native.AcceptanceError("native_dispatch_invalid_receipt")
        return json.loads(raw)

    def revoke(attempt):
        with db_conn() as db, db.cursor() as cursor:
            cursor.execute(
                "UPDATE api_identity_memberships SET status='suspended' WHERE organization_id=%s AND user_id=%s",
                (str(org), str(owners[attempt])),
            )
            assert cursor.rowcount == 1
            db.commit()
        process = processes[attempt]
        assert process.wait(timeout=50) == 2
        assert record(process, timeout=1) == {"errorCode": "wizard_preview_not_admitted"}
        assert not (state / attempt / "preview").exists()

    try:
        for name in ("A", "B"):
            actor = uuid4()
            email = f"{actor.hex}@example.test"
            with db_conn() as db, db.cursor() as cursor:
                cursor.execute("INSERT INTO api_auth_users(id,email,password_hash) VALUES (%s,%s,'not-a-password')",
                               (str(actor), email))
                cursor.execute(
                    "INSERT INTO api_identity_memberships(organization_id,user_id,role) VALUES (%s,%s,'owner')",
                    (str(org), str(actor)),
                )
                db.commit()
            token = create_access_token(subject=str(actor), email=email, ttl_minutes=15)
            headers = {"Authorization": f"Bearer {token}", "X-Tenant-Id": tenant}
            response = client.post(endpoint, json={
                "requestId": str(uuid4()), "name": f"Synthetic Studio {name}",
                "description": "An isolated synthetic studio fixture.", "theme": "obsidian" if name == "A" else "volcanic",
                "modules": ["gallery", "forms"],
            }, headers=headers)
            assert response.status_code == 201
            document = response.json()
            attempt = str(UUID(document["attemptId"]))
            profile = f"pilot-{UUID(attempt).hex}"
            assert document["status"] == "queued" and document["childId"] == f"base2-child-{profile}"
            assert document["previewUrl"] is None
            owners[attempt] = actor
            process = subprocess.Popen([
                sys.executable, "-m", "scripts.python.site_wizard_dispatch", attempt, "--preview",
                "--node-modules", str(deps), "--pinned-base-images", str(bases),
            ], cwd=native.ROOT, env=process_env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                start_new_session=True)
            processes[attempt] = process
            # Bound the held operator record even on an unexpectedly malformed endpoint.
            ready = record(process, timeout=650)
            if (ready.get("previewReady") is not True or ready.get("scope") != "local-operator-pilot"
                    or ready.get("attemptId") != attempt or ready.get("status") != "generated"):
                raise native.AcceptanceError("native_dispatch_ready_missing")
            parsed = re.fullmatch(r"https://127\.0\.0\.1:([1-9][0-9]{0,4})/", ready.get("previewUrl", ""))
            if not parsed or int(parsed.group(1)) > 65535:
                raise native.AcceptanceError("native_dispatch_non_loopback_receipt")
            assert client.get(f"{endpoint}/{attempt}", headers=headers).json()["previewUrl"] is None
            certificate = state / attempt / "preview/edge.crt"
            configs.append({
                "attempt_id": attempt, "profile_id": profile, "project": preview.project_name(attempt),
                "fixture": f"Synthetic Gallery {name}", "email": f"{profile}@example.test",
                "url": ready["previewUrl"], "certificate": str(certificate), "spki": native._spki(certificate),
                "password": (state / attempt / "preview/owner-password.txt").read_text().strip(),
            })
            native._synthetic_rows(engine, state, configs[-1])
            active.append(attempt)
        if configs[0]["url"] == configs[1]["url"]:
            raise native.AcceptanceError("native_dispatch_preview_collision")
        for child, peer in ((configs[0], configs[1]), (configs[1], configs[0])):
            native._reject_peer(child, peer["password"])
        native._browser(engine, state, configs, commit, deps, active, stop_first=revoke)
        assert len(active) == 1 and processes[active[0]].poll() is None
    finally:
        pending = []
        for attempt, process in processes.items():
            if process.poll() is None:
                process.send_signal(signal.SIGINT)
                try:
                    process.wait(timeout=50)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait(timeout=10)
            if process.stdout is not None:
                process.stdout.close()
            if (state / attempt / "preview").exists():
                try:
                    preview.stop(state=state, attempt=attempt, source_commit=commit, engine=engine)
                except (OSError, ValueError):
                    pending.append(attempt)
            if (state / attempt / "preview").exists():
                continue
            for role in ("api", "django", "web"):
                tag = f"base2-wizard-{role}:{UUID(attempt).hex}"
                if engine.run(["image", "ls", "--quiet", "--filter", f"reference={tag}"]):
                    pending.append(attempt)
        if pending:
            raise native.AcceptanceError("native_dispatch_cleanup_pending")
