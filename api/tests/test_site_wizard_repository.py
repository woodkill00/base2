"""Unit proof for actor-scoped wizard SQL bindings and fail-closed receipts."""

from contextlib import contextmanager
from datetime import datetime, timezone
import json
from unittest.mock import MagicMock
from uuid import UUID

import pytest

from api.repositories import site_wizard as repo
from api.services.site_wizard_control import AttemptIntent


ACTOR = UUID(int=80)
REQUEST = UUID(int=81)
ATTEMPT = UUID(int=82)
SITE = "wizard-pilot"
PROFILE = "wizard-synthetic"
SOURCE = "a" * 40
DIGEST = "b" * 64
EXPIRY = datetime(2026, 12, 9, tzinfo=timezone.utc)
INPUT = {"theme": "obsidian", "modules": ["gallery", "forms"]}


def row(status="queued", rev=1, *, expired=False):
    return (ATTEMPT, PROFILE, status, rev, EXPIRY, expired)


@pytest.fixture
def db(monkeypatch: pytest.MonkeyPatch):
    conn, cur = MagicMock(), MagicMock()
    conn.cursor.return_value.__enter__.return_value = cur

    @contextmanager
    def workspace(*, tenant_id: str):
        assert tenant_id == SITE
        yield conn

    monkeypatch.setattr(repo, "workspace_db_conn", workspace)
    return conn, cur


def assert_scope(cur):
    cur.execute.assert_any_call("SELECT set_config('app.site_wizard_actor', %s, true)", (str(ACTOR),))


def create():
    return repo.create_attempt(AttemptIntent(
        id=ATTEMPT, site_id=SITE, actor=ACTOR, request_id=REQUEST, profile_id=PROFILE,
        request_digest=DIGEST, source_commit=SOURCE, runner_input=INPUT,
    ))


def test_create_binds_provenance_and_hides_private_fields(db):
    conn, cur = db
    cur.fetchone.return_value = (*row(), "private marker")
    receipt, replayed = create()
    assert not replayed
    assert receipt == {"attemptId": str(ATTEMPT), "childId": f"base2-child-{PROFILE}",
                       "status": "queued", "revision": 1, "expiresAt": EXPIRY.isoformat(),
                       "previewUrl": None}
    assert_scope(cur)
    insert_sql, params = cur.execute.call_args_list[1].args
    assert "ON CONFLICT (site_id, actor_id, request_id)" in insert_sql
    assert params[:7] == (str(ATTEMPT), SITE, str(ACTOR), str(REQUEST), PROFILE, DIGEST, SOURCE)
    assert json.loads(params[7]) == INPUT
    conn.commit.assert_called_once()


def test_deduplicated_create_returns_exact_same_actor_scope(db):
    conn, cur = db
    cur.fetchone.side_effect = [None, (*row("generated"), DIGEST)]
    receipt, replayed = create()
    assert replayed and receipt["status"] == "generated" and receipt["previewUrl"] is None
    assert_scope(cur)
    sql, args = cur.execute.call_args.args
    assert repo.OWNED in sql and args == (SITE, str(ACTOR), str(REQUEST))
    conn.commit.assert_called_once()


@pytest.mark.parametrize("existing", [None, (*row(), "different-digest")])
def test_deduplication_cannot_reuse_a_foreign_or_mutated_intent(db, existing):
    conn, cur = db
    cur.fetchone.side_effect = [None, existing]
    with pytest.raises(repo.WizardConflict, match="wizard_replay_conflict"):
        create()
    conn.commit.assert_not_called()


@pytest.mark.parametrize(
    ("status", "expired", "presented"),
    [("queued", True, "expired"), ("generating", True, "expired"),
     ("generated", True, "generated"), ("queued", False, "queued")],
)
def test_read_projects_expiration_without_preview_credentials(db, status, expired, presented):
    _, cur = db
    cur.fetchone.return_value = row(status, expired=expired)
    receipt = repo.lookup(site_id=SITE, actor=ACTOR, attempt_id=ATTEMPT)
    assert receipt is not None and receipt["status"] == presented and receipt["previewUrl"] is None
    assert_scope(cur)
    assert cur.execute.call_args.args[1] == (SITE, str(ACTOR), str(ATTEMPT))


def test_cancel_enforces_queue_and_revision_then_commits(db):
    conn, cur = db
    cur.fetchone.return_value = row("canceled", 2)
    receipt = repo.cancel(site_id=SITE, actor=ACTOR, attempt_id=ATTEMPT, expected_revision=1)
    assert receipt is not None and receipt["revision"] == 2 and receipt["status"] == "canceled"
    assert_scope(cur)
    sql, args = cur.execute.call_args.args
    assert "status='queued' AND revision=%s AND expires_at>NOW()" in sql
    assert args == (SITE, str(ACTOR), str(ATTEMPT), 1)
    conn.commit.assert_called_once()


@pytest.mark.parametrize("current", [("queued", 2), ("generating", 1), ("canceled", 3)])
def test_cancel_does_not_treat_stale_or_started_as_success(db, current):
    conn, cur = db
    cur.fetchone.side_effect = [None, current]
    with pytest.raises(repo.WizardConflict, match="wizard_stale_or_already_started"):
        repo.cancel(site_id=SITE, actor=ACTOR, attempt_id=ATTEMPT, expected_revision=1)
    conn.commit.assert_not_called()


def test_missing_lookup_and_cancel_are_not_presented_as_receipts(db):
    conn, cur = db
    cur.fetchone.return_value = None
    assert repo.lookup(site_id=SITE, actor=ACTOR, attempt_id=ATTEMPT) is None
    assert repo.cancel(site_id=SITE, actor=ACTOR, attempt_id=ATTEMPT, expected_revision=1) is None
    conn.commit.assert_not_called()


def test_repeat_of_same_cancel_reads_only_the_scoped_canceled_receipt(db):
    conn, cur = db
    cur.fetchone.side_effect = [None, ("canceled", 2), row("canceled", 2)]
    receipt = repo.cancel(site_id=SITE, actor=ACTOR, attempt_id=ATTEMPT, expected_revision=1)
    assert receipt is not None and receipt["revision"] == 2
    for call in cur.execute.call_args_list[1:]:
        sql, args = call.args
        assert repo.OWNED in sql and args[:3] == (SITE, str(ACTOR), str(ATTEMPT))
    conn.commit.assert_called_once()
