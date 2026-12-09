"""Unit contracts for persisted owner drafts, frozen SEO capture, and authority."""

from contextlib import contextmanager
from unittest.mock import MagicMock
from uuid import UUID

import pytest

from api.repositories import site_lifecycle_seo as repo
from api.services.site_lifecycle_seo import ReleasePage, SeoDefaults, SeoPolicyError


SITE = "seo-pilot"
ACTOR = UUID(int=126)
VERSION = UUID(int=42)
ROOT = {"path": "/", "title": "Home", "public": True, "indexable": True}
OTHER = {"path": "/catalog", "title": "Catalog", "public": True, "indexable": True}
PRIVATE = {"path": "/private", "title": "Private", "public": False, "indexable": False}


def row(*, pages=None, media=None, metadata=None, redirects=None):
    return (
        VERSION, [ROOT, OTHER, PRIVATE] if pages is None else pages,
        ["/media/cover.jpg", "/media/cover.jpg"] if media is None else media,
        [], {} if metadata is None else metadata, {} if redirects is None else redirects,
    )


@pytest.fixture
def db(monkeypatch: pytest.MonkeyPatch):
    conn, cur = MagicMock(), MagicMock()
    conn.cursor.return_value.__enter__.return_value = cur
    access = []

    @contextmanager
    def connection(**kwargs):
        access.append(kwargs)
        assert kwargs["tenant_id"] == SITE
        yield conn

    monkeypatch.setattr(repo, "db_conn", connection)
    return conn, cur, access


@pytest.mark.parametrize("role", [None, ("viewer",)])
def test_no_membership_or_wrong_role_never_reads_draft(db, role):
    conn, cur, access = db
    cur.fetchone.return_value = role
    with pytest.raises(repo.DraftUnavailable):
        repo.SeoDraftRepository().read(site_id=SITE, user_id=ACTOR)
    assert cur.execute.call_count == 1
    sql, args = cur.execute.call_args.args
    assert "m.status='active'" in sql and args == (SITE, str(ACTOR))
    assert access == [{"tenant_id": SITE, "isolation_level": "REPEATABLE READ", "readonly": True}]
    conn.commit.assert_not_called()


def test_read_excludes_duplicate_media_and_uses_opt_in_scope(db):
    conn, cur, _ = db
    cur.fetchone.side_effect = [("owner",), row(metadata={"/catalog/": {"title": "Catalog SEO"}})]
    result = repo.SeoDraftRepository().read(site_id=SITE, user_id=ACTOR)
    assert result["siteId"] == SITE and result["version"] == str(VERSION)
    assert result["approvedShareImagePaths"] == ["/media/cover.jpg"]
    assert result["pages"][1]["metadata"] == {"title": "Catalog SEO"}
    assert result["pages"][2]["public"] is False
    statement, args = cur.execute.call_args.args
    assert "WHERE site_id=%s AND enabled" in statement and args == (SITE,)
    conn.commit.assert_not_called()


@pytest.mark.parametrize("catalog", [
    [], [{"path": "/"}], [ROOT, {**OTHER, "title": " "}],
    [ROOT, {**OTHER, "path": "/bad?variant"}], [ROOT, OTHER, {**OTHER, "path": "/catalog/"}],
    [{**ROOT, "public": False}], [OTHER],
])
def test_invalid_or_ambiguous_stored_inventory_fails_closed(db, catalog):
    _conn, cur, _ = db
    cur.fetchone.side_effect = [("owner",), row(pages=catalog)]
    with pytest.raises(repo.DraftInventoryError):
        repo.SeoDraftRepository().read(site_id=SITE, user_id=ACTOR)


@pytest.mark.parametrize("data", [
    row(media="invalid"), row(media=["https://example.invalid/cover"]), row(metadata=[]),
    row(metadata={"/missing": {"title": "Missing"}}),
    row(metadata={"/catalog": {"title": "A"}, "/catalog/": {"title": "B"}}),
    row(redirects={"/previous": {"targetPath": "/", "statusCode": 302}}),
    row(redirects={"/previous": {"targetPath": "/", "statusCode": 301},
                   "/previous/": {"targetPath": "/catalog", "statusCode": 308}}),
])
def test_inconsistent_persisted_draft_never_projects_as_valid(db, data):
    _conn, cur, _ = db
    cur.fetchone.side_effect = [("owner",), data]
    with pytest.raises(repo.DraftInventoryError):
        repo.SeoDraftRepository().read(site_id=SITE, user_id=ACTOR)


def test_missing_opt_in_draft_is_not_available(db):
    _conn, cur, _ = db
    cur.fetchone.side_effect = [("owner",), None]
    with pytest.raises(repo.DraftUnavailable):
        repo.SeoDraftRepository().read(site_id=SITE, user_id=ACTOR)


@pytest.mark.parametrize(
    ("state", "change", "expected"),
    [
        (row(), {"type": "metadata", "path": "/catalog/", "metadata": {"title": "Reviewed SEO"}},
         ("metadata", {"title": "Reviewed SEO"})),
        (row(metadata={"/catalog": {"title": "Obsolete"}}),
         {"type": "metadata", "path": "/catalog", "metadata": {}}, ("metadata", {})),
        (row(), {"type": "upsertRedirect", "sourcePath": "/old/", "targetPath": "/catalog/",
                 "statusCode": 308}, ("redirect", [{"sourcePath": "/old", "targetPath": "/catalog",
                                                  "statusCode": 308}])),
        (row(redirects={"/old": {"targetPath": "/", "statusCode": 301}}),
         {"type": "removeRedirect", "sourcePath": "/old/"}, ("redirect", [])),
    ],
)
def test_edit_locks_exact_membership_and_version_then_audits_metadata_only(
    db, state, change, expected,
):
    conn, cur, _ = db
    cur.fetchone.side_effect = [("owner",), state]
    cur.rowcount = 1
    view = repo.SeoDraftRepository().edit(
        site_id=SITE, user_id=ACTOR, expected_version=VERSION, change=change,
    )
    assert view["version"] != str(VERSION)
    assert (view["pages"][1]["metadata"] if expected[0] == "metadata" else view["redirects"]
            ) == expected[1]
    sql = [call.args for call in cur.execute.call_args_list]
    assert "FOR SHARE OF m" in sql[0][0] and sql[0][1] == (SITE, str(ACTOR))
    assert "FOR UPDATE" in sql[1][0] and sql[1][1] == (SITE,)
    assert "AND enabled AND version=%s" in sql[2][0]
    assert sql[2][1][-2:] == (SITE, str(VERSION))
    assert sql[3][1][1] == str(ACTOR)
    assert sql[3][1][2].adapted == {"tenant_id": SITE, "action_type": change["type"]}
    conn.commit.assert_called_once()


@pytest.mark.parametrize(("expected_version", "rowcount", "calls"), [(UUID(int=989), 1, 2), (VERSION, 0, 3)])
def test_stale_or_lost_version_does_not_commit_or_audit(db, expected_version, rowcount, calls):
    conn, cur, _ = db
    cur.fetchone.side_effect = [("owner",), row()]
    cur.rowcount = rowcount
    with pytest.raises(repo.DraftVersionConflict):
        repo.SeoDraftRepository().edit(
            site_id=SITE, user_id=ACTOR, expected_version=expected_version,
            change={"type": "metadata", "path": "/", "metadata": {"title": "New"}},
        )
    assert cur.execute.call_count == calls
    conn.commit.assert_not_called()


@pytest.mark.parametrize(
    ("change", "error"),
    [
        ({"type": "metadata", "path": "/foreign", "metadata": {"title": "Other"}}, "invalid_metadata_route"),
        ({"type": "removeRedirect", "sourcePath": "/missing"}, "invalid_redirect"),
        ({"type": "publish"}, "invalid_change"),
    ],
)
def test_invalid_change_cannot_write_audit_or_release(db, change, error):
    conn, cur, _ = db
    cur.fetchone.side_effect = [("owner",), row()]
    with pytest.raises(SeoPolicyError, match=error):
        repo.SeoDraftRepository().edit(
            site_id=SITE, user_id=ACTOR, expected_version=VERSION, change=change,
        )
    assert cur.execute.call_count == 2
    conn.commit.assert_not_called()


def test_frozen_capture_does_not_leak_draft_only_metadata_or_accept_wrong_version():
    cur = MagicMock()
    cur.fetchone.return_value = row(metadata={"/": {"title": "Home SEO"}, "/private": {"title": "Draft"}})
    attrs = dict(
        cursor=cur, site_id=SITE, page_inventory=(ReleasePage("/", "Home", True, True),),
        approved_media_paths=(), defaults=SeoDefaults("example.invalid", "%s", "Description", True),
    )
    with pytest.raises(repo.DraftVersionConflict):
        repo.capture_seo_candidate(expected_version=UUID(int=989), **attrs)
    result = repo.capture_seo_candidate(expected_version=VERSION, **attrs)
    assert result == {"seoDraftVersion": str(VERSION), "metadata": {"/": {"title": "Home SEO"}},
                      "redirects": {}}
    assert "FOR UPDATE" in cur.execute.call_args.args[0]
