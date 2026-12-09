from dataclasses import replace
from unittest.mock import Mock
from uuid import UUID

import pytest

from api.repositories.lifecycle_release_materialize import PublishedTextCatalog
from api.services.lifecycle_release import ReleaseError
from api.services.lifecycle_release_capture import (
    CaptureSelection,
    MediaReference,
    NavigationLink,
    PageReference,
    build_captured_manifest,
)

SITE = 'pilot-materialize'
HOME, ABOUT = UUID(int=1), UUID(int=2)
CATALOG = PublishedTextCatalog(
    SITE, 'a' * 64, 'b' * 64, (('/', HOME), ('/about', ABOUT)),
    navigation=(NavigationLink('About', '/about'),),
)
SELECTION = CaptureSelection(
    SITE, CATALOG.site_revision, CATALOG.seo_revision,
    (PageReference('/', HOME, 4), PageReference('/about', ABOUT, 2)), (),
)
ROWS = (
    (str(HOME), SITE, 4, 'Exact home', 'Summary', 'Published home body'),
    (str(ABOUT), SITE, 2, 'Exact about', '', 'Published about body'),
)


def test_exact_public_fields_from_one_tenant_scoped_snapshot():
    cursor = Mock()
    cursor.fetchall.return_value = ROWS[::-1]
    source = CATALOG(cursor, SITE, SELECTION)
    cursor.execute.assert_called_once()
    statement, args = cursor.execute.call_args.args
    assert args == (SITE, [str(HOME), str(ABOUT)])
    assert "state='published' AND deleted_at IS NULL" in statement
    assert 'publish_at<=statement_timestamp()' in statement
    assert 'metadata' not in statement and 'values' not in statement
    manifest = build_captured_manifest(site_id=SITE, selection=SELECTION, source=source).payload()
    assert manifest['pages']['/']['bodyText'] == 'Published home body'
    assert manifest['sourceRevisions']['pages']['/about'] == {'recordId': str(ABOUT), 'revision': 2}
    assert manifest['navigation'] == [{'label': 'About', 'path': '/about'}]
    assert not manifest['media']


@pytest.mark.parametrize('selection', (
    replace(SELECTION, site_id='another-site'),
    replace(SELECTION, site_revision='c' * 64),
    replace(SELECTION, seo_revision='c' * 64),
    replace(SELECTION, pages=(replace(SELECTION.pages[0], path='/different'), SELECTION.pages[1])),
    replace(SELECTION, pages=(SELECTION.pages[0], SELECTION.pages[0])),
    replace(SELECTION, media=(MediaReference(UUID(int=3), 1, 'd' * 64),)),
))
def test_disallowed_or_drifted_selection_does_not_query(selection):
    cursor = Mock()
    with pytest.raises(ReleaseError, match='source_(stale|unavailable)'):
        CATALOG(cursor, SITE, selection)
    cursor.execute.assert_not_called()


@pytest.mark.parametrize('rows', (
    (),  # deleted, draft, scheduled or missing records never arrive from the SELECT
    (ROWS[0],),
    ((ROWS[0][0], 'another-site', *ROWS[0][2:]), ROWS[1]),
    ((ROWS[0][0], SITE, 5, *ROWS[0][3:]), ROWS[1]),
    (ROWS[0], ROWS[0]),
))
def test_missing_stale_foreign_or_duplicate_published_row_refuses_materialization(rows):
    cursor = Mock()
    cursor.fetchall.return_value = rows
    with pytest.raises(ReleaseError, match='source_(stale|unavailable)'):
        CATALOG(cursor, SITE, SELECTION)
