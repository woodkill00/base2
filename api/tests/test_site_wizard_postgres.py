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
