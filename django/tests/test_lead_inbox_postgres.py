"""Lead inbox model checks and native migrated-PostgreSQL acceptance."""

import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from queue import Queue
from time import monotonic, sleep
from uuid import uuid4

import pytest
from django.db import IntegrityError, connection, connections, transaction
from django.utils import timezone

from sitecontent.models import (
    FormSubmission,
    LeadInboxNote,
    LeadInboxPrivacyTombstone,
    LeadInboxState,
)

pytestmark = pytest.mark.django_db(transaction=True)


def _member(site, user, role):
    with connection.cursor() as cur:
        cur.execute("SELECT id FROM api_identity_organizations WHERE tenant_id=%s", (site,))
        org = cur.fetchone()
        if org is None:
            org = (uuid4(),)
            cur.execute(
                "INSERT INTO api_identity_organizations(id,tenant_id,name) VALUES (%s,%s,%s)",
                (str(org[0]), site, "Synthetic fixture"),
            )
        cur.execute(
            "INSERT INTO api_auth_users(id,email,password_hash) VALUES (%s,%s,%s)",
            (str(user), f"{user}@example.invalid", "unusable-fixture"),
        )
        cur.execute(
            "INSERT INTO api_identity_memberships(organization_id,user_id,role) VALUES (%s,%s,%s)",
            (str(org[0]), str(user), role),
        )


def _submission(site):
    return FormSubmission.objects.create(
        site_id=site,
        form_key="contact",
        replay_key=str(uuid4()),
        request_digest="a" * 64,
        status="queued",
        payload={"message": "synthetic contact"},
        retained_until=timezone.now() + timedelta(hours=1),
    )


def _run(site, sql, params):
    with connection.cursor() as cur:
        cur.execute("SELECT set_config('app.tenant_id',%s,false)", (site,))
        try:
            cur.execute(sql, params)
            value = cur.fetchone()[0]
            return json.loads(value) if isinstance(value, str) else value
        finally:
            cur.execute("RESET app.tenant_id")


def _find(site, actor, lead=None, assignment="any"):
    return _run(
        site,
        """
        SELECT public.base2_lead_inbox_find(%s::uuid,%s::uuid,NULL,%s,NULL,25,NULL,NULL)
    """,
        (str(actor), str(lead) if lead else None, assignment),
    )


def _patch(site, actor, lead, revision=1, status=None, assignment="keep", assignee=None, note=None):
    return _run(
        site,
        """
        SELECT public.base2_lead_inbox_patch(%s::uuid,%s::uuid,%s,%s,%s,%s::uuid,%s)
    """,
        (
            str(actor),
            str(lead),
            revision,
            status,
            assignment,
            str(assignee) if assignee else None,
            note,
        ),
    )


@pytest.mark.integration
def test_native_inbox_privacy_revocation_revision_and_parent_retention():
    if connection.vendor != "postgresql":
        pytest.skip("requires the migrated PostgreSQL test stack")
    site, other = "lead-a", "lead-b"
    actor, assignee, viewer = uuid4(), uuid4(), uuid4()
    _member(site, actor, "owner")
    _member(site, assignee, "admin")
    _member(site, viewer, "viewer")
    lead, foreign = _submission(site), _submission(other)
    assert _find(site, viewer) is None
    assert _find(site, actor, foreign.pk) is None
    assert "fields" not in _find(site, actor)[0]
    assert _find(site, actor, lead.pk)["fields"]["message"] == "synthetic contact"
    assert _patch(site, actor, lead.pk, status="handled") == {"error": "invalid_transition"}
    assert _patch(site, actor, lead.pk, assignment="set", assignee=viewer) == {
        "error": "invalid_assignee"
    }
    assert _patch(
        site,
        actor,
        lead.pk,
        status="in_progress",
        assignment="set",
        assignee=assignee,
        note="synthetic private note",
    ) == {"revision": 2}
    assert _patch(site, actor, lead.pk, note="outdated") == {"error": "revision_conflict"}

    with connection.cursor() as cur:
        cur.execute(
            "UPDATE api_identity_memberships SET status='suspended' WHERE user_id=%s",
            (str(assignee),),
        )
    assert _find(site, assignee, lead.pk) is None
    assert _find(site, actor, assignment="unassigned")[0]["assigneeId"] is None
    assert _find(site, actor, lead.pk)["notes"][0]["body"] == "synthetic private note"

    def concurrent_update(note):
        try:
            return _patch(site, actor, lead.pk, revision=3, note=note)
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        result = list(pool.map(concurrent_update, ["first", "second"]))
    assert {"revision": 4} in result
    assert {"error": "revision_conflict"} in result

    FormSubmission.objects.filter(pk=lead.pk).update(
        retained_until=timezone.now() - timedelta(minutes=1)
    )
    assert _find(site, actor, lead.pk) is None
    with connection.cursor() as cur:
        cur.execute(
            "SELECT count(*) FROM sitecontent_leadinboxnote WHERE state_id=%s", (str(lead.pk),)
        )
        assert cur.fetchone()[0] == 0
        cur.execute(
            """
            SELECT count(*), max(metadata::text)
            FROM sitecontent_workspaceauditevent
            WHERE site_id=%s AND object_type='lead_inbox'
        """,
            (site,),
        )
        assert cur.fetchone() == (2, "{}")
    assert FormSubmission.objects.get(pk=foreign.pk).payload["message"] == "synthetic contact"


@pytest.mark.integration
def test_native_scrub_cannot_reappear_or_accept_a_writer_waiting_on_the_parent():
    if connection.vendor != "postgresql":
        pytest.skip("requires the migrated PostgreSQL test stack")
    site, other = "privacy-a", "privacy-b"
    actor, other_actor = uuid4(), uuid4()
    _member(site, actor, "owner")
    _member(other, other_actor, "owner")
    retired, foreign = _submission(site), _submission(other)
    originally_empty = FormSubmission.objects.create(
        site_id=site, form_key="contact", replay_key=str(uuid4()), request_digest="b" * 64,
        status="queued", payload={}, retained_until=timezone.now() + timedelta(hours=1),
    )
    assert _patch(site, actor, retired.pk, note="synthetic state before scrub") == {"revision": 2}
    assert _patch(site, actor, originally_empty.pk, note="genuine empty intake") == {"revision": 2}
    assert _patch(other, other_actor, foreign.pk, note="separate site note") == {"revision": 2}

    writer_pid: Queue[int] = Queue()

    def late_patch():
        try:
            with connection.cursor() as cur:
                cur.execute("SELECT pg_backend_pid()")
                writer_pid.put(cur.fetchone()[0])
            return _patch(site, actor, retired.pk, revision=2, note="synthetic late note")
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=1) as workers:
        with transaction.atomic(), connection.cursor() as owner:
            owner.execute("SELECT pg_backend_pid()")
            owner_pid = owner.fetchone()[0]
            # Change only the canonical payload; leave the original retention
            # and queued status untouched to reproduce this specific path.
            assert FormSubmission.objects.filter(pk=retired.pk).update(payload={}) == 1
            pending = workers.submit(late_patch)
            late_pid = writer_pid.get(timeout=5)
            deadline = monotonic() + 5
            while monotonic() < deadline:
                owner.execute("SELECT pg_blocking_pids(%s)", (late_pid,))
                if owner_pid in owner.fetchone()[0]:
                    break
                sleep(0.02)
            else:
                pytest.fail("synthetic writer did not reach the canonical row lock")
        assert pending.result(timeout=5) == {"error": "not_found"}

    retired.refresh_from_db()
    assert retired.payload == {} and retired.status == "queued"
    assert retired.retained_until > timezone.now()
    assert _find(site, actor, retired.pk) is None
    assert {row["submissionId"] for row in _find(site, actor)} == {str(originally_empty.pk)}
    assert _find(site, actor, originally_empty.pk)["fields"] == {}
    assert _find(other, other_actor, retired.pk) is None
    assert _find(site, actor, foreign.pk) is None
    assert _find(other, other_actor, foreign.pk)["notes"][0]["body"] == "separate site note"
    assert _patch(site, actor, retired.pk, revision=1, note="synthetic retry") == {
        "error": "not_found",
    }
    assert not LeadInboxState.objects.filter(pk=retired.pk).exists()
    assert not LeadInboxNote.objects.filter(state_id=retired.pk).exists()

    # Rewriting this retired parent from a maintenance flow cannot recreate the
    # Lead Inbox record, regardless of why the new payload is nonempty.
    FormSubmission.objects.filter(pk=retired.pk).update(payload={"test": "synthetic"})
    assert _find(site, actor, retired.pk) is None
    with connection.cursor() as cur:
        cur.execute(
            "SELECT submission_id FROM sitecontent_leadinboxprivacytombstone "
            "WHERE submission_id=%s",
            (str(retired.pk),),
        )
        assert str(cur.fetchone()[0]) == str(retired.pk)
        cur.execute("DELETE FROM sitecontent_formsubmission WHERE id=%s", (str(retired.pk),))
        cur.execute(
            "SELECT count(*) FROM sitecontent_leadinboxprivacytombstone WHERE submission_id=%s",
            (str(retired.pk),),
        )
        assert cur.fetchone() == (0,)
    assert FormSubmission.objects.filter(pk=originally_empty.pk).exists()
    assert FormSubmission.objects.filter(pk=foreign.pk).exists()


@pytest.mark.integration
def test_native_inbox_functions_not_granted_to_public_api_role():
    if connection.vendor != "postgresql":
        pytest.skip("requires the migrated PostgreSQL test stack")
    signature = "public.base2_lead_inbox_find(uuid,uuid,text,text,uuid,integer,timestamptz,uuid)"
    public_role = os.environ["API_RUNTIME_DB_USER"]
    workspace_role = os.environ["WORKSPACE_DB_USER"]
    with connection.cursor() as cur:
        cur.execute(
            "SELECT has_function_privilege(%s,%s,%s), has_function_privilege(%s,%s,%s)",
            (public_role, signature, "EXECUTE", workspace_role, signature, "EXECUTE"),
        )
        assert cur.fetchone() == (False, True)
        cur.execute(
            "SELECT has_table_privilege(%s,%s,%s)",
            (workspace_role, "public.sitecontent_leadinboxnote", "SELECT"),
        )
        assert cur.fetchone() == (False,)
        for role in (workspace_role, public_role):
            for privilege in ("SELECT", "INSERT", "UPDATE", "DELETE"):
                cur.execute(
                    "SELECT has_table_privilege(%s,%s,%s)",
                    (role, "public.sitecontent_leadinboxprivacytombstone", privilege),
                )
                assert cur.fetchone() == (False,)


def test_unit_lead_inbox_state_is_parent_scoped_and_cascades_with_submission():
    lead, foreign = _submission("lead-model-a"), _submission("lead-model-b")
    state = LeadInboxState.objects.create(submission=lead)
    foreign_state = LeadInboxState.objects.create(submission=foreign)
    note = LeadInboxNote.objects.create(state=state, author_id=uuid4(), body="synthetic note")
    marker = LeadInboxPrivacyTombstone.objects.create(submission=lead)

    assert state.pk == lead.pk and state.status == LeadInboxState.Status.NEW
    assert state.revision == 1 and state.assignee_id is None
    with pytest.raises(IntegrityError), transaction.atomic():
        LeadInboxState.objects.filter(pk=state.pk).update(revision=0)

    lead.delete()
    assert not LeadInboxState.objects.filter(pk=state.pk).exists()
    assert not LeadInboxNote.objects.filter(pk=note.pk).exists()
    assert not LeadInboxPrivacyTombstone.objects.filter(pk=marker.pk).exists()
    assert LeadInboxState.objects.filter(pk=foreign_state.pk).exists()
