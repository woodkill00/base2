"""Unit checks for release transaction boundaries; PostgreSQL tests remain separate."""

from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock
from uuid import UUID

import pytest

from api.repositories import lifecycle_release as repo
from api.services.lifecycle_release import ReleaseError, ReleaseManifest
from api.services.lifecycle_release_capture import RELEASE_CHECKS, VerifiedReleaseReport


SITE = "owner-pilot"
ACTOR = UUID(int=125)
RELEASE = UUID(int=126)
CURRENT = UUID(int=127)
APPROVAL = UUID(int=128)
EVIDENCE = UUID(int=129)
REVIEWER = UUID(int=130)
NOW = datetime(2026, 12, 9, 1, tzinfo=UTC)
MANIFEST = ReleaseManifest({
    "schemaVersion": 1, "pages": {"/": {"title": "Synthetic"}},
    "navigation": [], "metadata": {}, "redirects": {}, "media": {},
})
DRAFT = (3, MANIFEST.digest, MANIFEST.payload())
ARTIFACT = "a" * 64


@pytest.fixture
def db():
    conn, cur, auth = MagicMock(), MagicMock(), MagicMock(return_value=True)
    conn.cursor.return_value.__enter__.return_value = cur

    @contextmanager
    def connection(*, tenant_id):
        assert tenant_id == SITE
        yield conn

    return repo.SiteReleaseRepository(authorize=auth, connection=connection), conn, cur, auth


def keyword(**extra):
    return {"site_id": SITE, "actor": ACTOR, "release_id": RELEASE,
            "manifest_digest": MANIFEST.digest, "mode": "publish", "expected_generation": 3, **extra}


@pytest.mark.parametrize(("opts", "code"), [
    ({"expected_generation": True}, "site_release_input_invalid"),
    ({"mode": "unsupported"}, "site_release_mode_invalid"),
    ({"actor": "unknown"}, "site_release_not_found"),
])
def test_bad_release_input_or_actor_cannot_read_or_write(db, opts, code):
    subject, conn, cur, _auth = db
    with pytest.raises(ReleaseError, match=code):
        subject.approve(**keyword(**opts))
    cur.execute.assert_not_called()
    conn.commit.assert_not_called()


@pytest.mark.parametrize(("reply", "code"), [
    ([None], "site_release_not_found"),
    ([(2, None)], "site_release_stale"),
    ([(3, None), None], "site_release_not_found"),
    ([(3, None), (3, ARTIFACT, MANIFEST.payload())], "site_release_stale"),
    ([(3, RELEASE), DRAFT], "site_release_stale"),
    ([(3, CURRENT), DRAFT, (EVIDENCE, False)], "site_release_evidence_required"),
    ([(3, CURRENT), DRAFT, None], "site_release_evidence_required"),
])
def test_approval_denials_never_commit(db, reply, code):
    subject, conn, cur, _auth = db
    cur.fetchone.side_effect = reply
    with pytest.raises(ReleaseError, match=code):
        subject.approve(**keyword())
    conn.commit.assert_not_called()


def test_approval_rechecks_live_membership_after_lock(db):
    subject, conn, cur, auth = db
    auth.side_effect = [True, False]
    cur.fetchone.return_value = (3, CURRENT)
    with pytest.raises(ReleaseError, match="site_release_not_found"):
        subject.approve(**keyword())
    assert cur.execute.call_count == 1
    conn.commit.assert_not_called()


def test_publish_approval_binds_generation_candidate_evidence_and_actor(db):
    subject, conn, cur, auth = db
    cur.fetchone.side_effect = [(3, CURRENT), DRAFT, (EVIDENCE, True)]
    approval = subject.approve(**keyword())
    assert auth.call_args_list[0].args == (cur, SITE, ACTOR, repo.PUBLISH)
    assert "FOR UPDATE OF p FOR SHARE OF ts" in cur.execute.call_args_list[0].args[0]
    sql, arguments = cur.execute.call_args.args
    assert "lcreleaseapproval" in sql
    assert arguments == (str(approval), SITE, str(RELEASE), 3, str(EVIDENCE), "publish", str(ACTOR))
    conn.commit.assert_called_once()


def test_rollback_can_only_target_a_previously_active_exact_candidate(db):
    subject, conn, cur, auth = db
    cur.fetchone.side_effect = [(3, CURRENT), (1, *DRAFT[1:]), None]
    with pytest.raises(ReleaseError, match="site_release_rollback_unavailable"):
        subject.approve(**keyword(mode="rollback"))
    assert auth.call_args.args[-1] == repo.ROLLBACK
    assert cur.execute.call_args.args[1] == (SITE, str(RELEASE))
    conn.commit.assert_not_called()


@pytest.mark.parametrize(("rows", "code"), [
    ([(3, CURRENT), DRAFT, (EVIDENCE, True), None], "site_release_approval_required"),
    ([(3, CURRENT), DRAFT, (EVIDENCE, True), (REVIEWER,), None], "site_release_stale"),
])
def test_activation_fails_closed_for_missing_approval_or_stale_pointer(db, rows, code):
    subject, conn, cur, _auth = db
    cur.fetchone.side_effect = rows
    with pytest.raises(ReleaseError, match=code):
        subject.activate(**keyword(approval_id=APPROVAL))
    conn.commit.assert_not_called()


def test_activation_rechecks_both_actors_then_binds_transition_to_new_generation(db):
    subject, conn, cur, auth = db
    cur.fetchone.side_effect = [(3, CURRENT), DRAFT, (EVIDENCE, True), (REVIEWER,), (4,)]
    state = subject.activate(**keyword(approval_id=APPROVAL))
    assert state.site_id == SITE and state.generation == 4 and state.release_id == RELEASE
    assert auth.call_args_list[-2].args == (cur, SITE, REVIEWER, repo.PUBLISH)
    assert auth.call_args_list[-1].args == (cur, SITE, ACTOR, repo.PUBLISH)
    approval_sql, approval_args = cur.execute.call_args_list[3].args
    assert "lcreleaserevocation" in approval_sql and "lcreleasetransition" in approval_sql
    assert approval_args == (SITE, str(APPROVAL), str(RELEASE), 3, str(EVIDENCE), "publish")
    assert cur.execute.call_args.args[1] == (
        SITE, 4, str(RELEASE), str(CURRENT), str(APPROVAL), "publish", str(ACTOR),
    )
    conn.commit.assert_called_once()


@pytest.mark.parametrize("exists", [False, True])
def test_revocation_is_site_and_mode_bound_and_safe_to_repeat(db, exists):
    subject, conn, cur, _auth = db
    cur.fetchone.side_effect = [(3, CURRENT), (1,) if exists else None]
    if not exists:
        with pytest.raises(ReleaseError, match="site_release_not_found"):
            subject.revoke(site_id=SITE, actor=ACTOR, approval_id=APPROVAL, mode="rollback")
        conn.commit.assert_not_called()
    else:
        subject.revoke(site_id=SITE, actor=ACTOR, approval_id=APPROVAL, mode="rollback")
        assert cur.execute.call_args_list[1].args[1] == (SITE, str(APPROVAL), "rollback")
        assert "ON CONFLICT (approval_id) DO NOTHING" in cur.execute.call_args.args[0]
        conn.commit.assert_called_once()


@pytest.mark.parametrize(("evidence_row", "expected"), [
    (None, "pending"), ((True, NOW, False), "stale"), ((False, NOW, True), "failed"),
    ((True, NOW, True), "healthy"),
])
def test_review_distinguishes_evidence_status_and_redacts_projection(db, evidence_row, expected):
    subject, conn, cur, _auth = db
    cur.fetchone.side_effect = [(3, CURRENT), DRAFT, DRAFT, evidence_row]
    view = subject.review(site_id=SITE, actor=ACTOR, release_id=RELEASE)
    assert view["evidence"]["status"] == expected
    assert view["evidence"]["checkedAt"] == (NOW.isoformat() if evidence_row else None)
    assert "Synthetic" not in str(view)
    conn.commit.assert_not_called()


@pytest.mark.parametrize(("row", "expected"), [
    (None, "legacy"), ((False, 3, CURRENT, None, None, "active"), "legacy"),
    ((True, 3, CURRENT, None, None, "suspended"), "unavailable"),
    ((True, 0, CURRENT, None, None, "active"), "unavailable"),
    ((True, 3, CURRENT, ARTIFACT, MANIFEST.payload(), "active"), "unavailable"),
    ((True, 3, CURRENT, MANIFEST.digest, MANIFEST.payload(), "active"), "active"),
])
def test_public_projection_never_falls_back_after_failed_opt_in(db, row, expected):
    subject, conn, cur, _auth = db
    cur.fetchone.return_value = row
    snapshot = subject.public_state(site_id=SITE)
    assert snapshot.mode == expected
    assert (subject.active(site_id=SITE) is not None) == (expected == "active")
    conn.commit.assert_not_called()


def test_history_is_bounded_and_projected_without_payloads(db):
    subject, conn, cur, _auth = db
    for invalid in (True, 0, 101):
        with pytest.raises(ReleaseError, match="site_release_input_invalid"):
            subject.history(site_id=SITE, actor=ACTOR, limit=invalid)
    cur.fetchall.return_value = [(3, CURRENT, RELEASE, "publish", NOW), (2, RELEASE, None, "publish", NOW)]
    records = subject.history(site_id=SITE, actor=ACTOR, limit=7)
    assert [item["previousReleaseId"] for item in records] == [str(RELEASE), None]
    assert records[0]["activatedAt"] == NOW.isoformat()
    assert cur.execute.call_args.args[1] == (SITE, 7)
    conn.commit.assert_not_called()


@pytest.mark.parametrize(("rows", "code"), [
    ([(EVIDENCE, False, NOW)], "site_release_stale"),
    ([None, (False,)], "site_release_evidence_invalid"),
    ([None, (True,), (NOW + timedelta(minutes=1),)], "site_release_evidence_stale"),
])
def test_evidence_cannot_replace_prior_result_or_backdate(db, rows, code):
    subject, conn, cur, _auth = db
    cur.fetchone.side_effect = [(3, CURRENT), DRAFT, *rows]
    resolver = MagicMock(return_value=VerifiedReleaseReport(
        SITE, RELEASE, MANIFEST.digest, ARTIFACT, NOW,
        tuple((name, "passed") for name in RELEASE_CHECKS),
    ))
    with pytest.raises(ReleaseError, match=code):
        subject.accept_evidence(site_id=SITE, verifier=ACTOR, release_id=RELEASE,
                                manifest_digest=MANIFEST.digest, artifact_digest=ARTIFACT,
                                resolve=resolver)
    resolver.assert_called_once_with(cur, SITE, RELEASE, MANIFEST.digest, ARTIFACT)
    conn.commit.assert_not_called()


@pytest.mark.parametrize("existing", [False, True])
def test_same_evidence_is_idempotent_and_new_observations_keep_bound_identity(db, existing):
    subject, conn, cur, auth = db
    cur.fetchone.side_effect = [
        (3, CURRENT), DRAFT,
        *([(EVIDENCE, True, NOW)] if existing else [None, (True,), None]),
    ]
    resolver = MagicMock(return_value=VerifiedReleaseReport(
        SITE, RELEASE, MANIFEST.digest, ARTIFACT, NOW,
        tuple((name, "passed") for name in RELEASE_CHECKS),
    ))
    receipt = subject.accept_evidence(
        site_id=SITE, verifier=ACTOR, release_id=RELEASE, manifest_digest=MANIFEST.digest,
        artifact_digest=ARTIFACT, resolve=resolver,
    )
    assert isinstance(receipt, UUID)
    if existing:
        assert receipt == EVIDENCE
    else:
        assert cur.execute.call_args.args[1][1:6] == (SITE, str(RELEASE), ARTIFACT, True, NOW)
    assert auth.call_args.args[-1] == repo.EVIDENCE
    conn.commit.assert_called_once()


@pytest.mark.parametrize("changed", ["site_id", "release_id", "manifest_digest", "artifact_digest"])
def test_wrong_verified_evidence_binding_never_writes_evidence(db, changed):
    from dataclasses import replace

    subject, conn, cur, _auth = db
    cur.fetchone.side_effect = [(3, CURRENT), DRAFT]
    proof = VerifiedReleaseReport(
        SITE, RELEASE, MANIFEST.digest, ARTIFACT, NOW,
        tuple((name, "passed") for name in sorted(RELEASE_CHECKS)),
    )
    wrong = {"site_id": "other-site", "release_id": CURRENT, "manifest_digest": "b" * 64,
             "artifact_digest": "c" * 64}
    with pytest.raises(ReleaseError, match="site_release_evidence_invalid"):
        subject.accept_evidence(
            site_id=SITE, verifier=ACTOR, release_id=RELEASE, manifest_digest=MANIFEST.digest,
            artifact_digest=ARTIFACT, resolve=lambda *_: replace(proof, **{changed: wrong[changed]}),
        )
    assert cur.execute.call_count == 2
    conn.commit.assert_not_called()
