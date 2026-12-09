from uuid import uuid4

import pytest
from pydantic import ValidationError

from api.services.page_composer import ComposerDraftInput, ComposerLayout, StagedComposerRevision


def block(kind='hero', **fields):
    return {'id': str(uuid4()), 'kind': kind, **fields}


def layout(*blocks):
    return {'schemaVersion': 1, 'blocks': list(blocks)}


def test_catalog_preserves_order_and_never_emits_publish_state():
    data = ComposerDraftInput.model_validate({
        'expectedRevision': 0,
        'layout': layout(
            block(title='Welcome', text='Explore what we do'),
            block('services', title='Services', items=[{'title': 'Care', 'text': 'Support'}]),
            block('faq', title='FAQ', items=[{'question': 'When?', 'answer': 'Today'}]),
            block('contact', title='Contact', text='Tell us about your project'),
        ),
    })
    snapshot = StagedComposerRevision(pageId=uuid4(), revision=1, layout=data.layout)
    frozen = snapshot.model_dump(mode='json')
    assert [b['kind'] for b in frozen['layout']['blocks']] == ['hero', 'services', 'faq', 'contact']
    assert set(frozen) == {'pageId', 'revision', 'layout'}


@pytest.mark.parametrize('value', [
    {'schemaVersion': 2, 'blocks': []},
    layout(block('unknown', title='Unknown')),
    layout(block(title='')),
    layout(block(title='high', text='not allowed', extraField='invalid')),
    layout(block('faq', title='FAQ', items=[])),
    layout(block('hero', title='One'), block('hero', title='Two')),
    layout(block('hero', title='Media needs alt', assetId=str(uuid4()))),
    layout(block('hero', title='Alt needs media', imageAlt='Alt')),
])
def test_rejects_invalid_layout(value):
    with pytest.raises(ValidationError):
        ComposerLayout.model_validate(value)


def test_rejects_duplicate_ids_and_expected_revision_coercion():
    item = block('faq', title='FAQ', items=[{'question': 'When?', 'answer': 'Today'}])
    with pytest.raises(ValidationError):
        ComposerLayout.model_validate(layout(item, item))
    with pytest.raises(ValidationError):
        ComposerDraftInput.model_validate({'expectedRevision': '1', 'layout': layout()})


def test_opt_in_permissions_conflict_and_private_headers(monkeypatch):
    from types import SimpleNamespace
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from api.routes import page_composer as route

    app = FastAPI()
    app.include_router(route.router)
    page_id = uuid4()
    actor = uuid4()
    monkeypatch.setattr(route, 'require_authenticated_principal', lambda request: SimpleNamespace(user_id=actor))
    monkeypatch.setattr(route, 'require_tenant', lambda request: 'composer-fixture')
    monkeypatch.setattr(route, 'SITE_MANIFEST', {'siteId': 'composer-fixture'})
    path = f'/content/v1/composer/pages/{page_id}'
    client = TestClient(app)
    monkeypatch.setattr(route, 'enabled', lambda: False)
    assert client.get(path).status_code == 404
    monkeypatch.setattr(route, 'enabled', lambda: True)
    permissions = []

    def authorize(**kw):
        permissions.append(kw['permission'])
        if kw['permission'].endswith('.write') and len(permissions) == 2:
            raise PermissionError

    class Repo:
        def read(self, **kw):
            assert kw == {'site_id': 'composer-fixture', 'page_id': page_id}
            return StagedComposerRevision(pageId=page_id, revision=1, layout=layout())

        def save(self, **kw):
            assert kw['actor_id'] == actor and kw['site_id'] == 'composer-fixture'
            raise route.ComposerConflict

    monkeypatch.setattr(route, 'require_permission', authorize)
    monkeypatch.setattr(route, 'get_repository', Repo)
    response = client.get(path)
    assert response.status_code == 200
    assert response.headers['cache-control'] == 'private, no-store'
    assert response.json()['revision'] == 1
    draft = {'expectedRevision': 0, 'layout': layout()}
    assert client.put(path, json=draft).status_code == 404
    assert client.put(path, json=draft).status_code == 409
    response = client.put(path, json={'secret': 'draft text should not be reflected'})
    assert response.status_code == 422
    assert 'draft text should not be reflected' not in response.text


def test_repository_save_stale_and_stage_exact_revision(monkeypatch):
    from contextlib import contextmanager
    from unittest.mock import MagicMock
    from api.repositories import page_composer as repo

    page_id = uuid4()
    actor_id = uuid4()
    hero = block(title='Preview')
    old = ComposerDraftInput.model_validate({'expectedRevision': 1, 'layout': layout(hero)})
    cursor = MagicMock()
    conn = MagicMock()
    conn.cursor.return_value.__enter__.return_value = cursor

    @contextmanager
    def connection(*, tenant_id):
        assert tenant_id == 'composer-fixture'
        yield conn

    monkeypatch.setattr(repo, 'workspace_db_conn', connection)
    instance = repo.PostgresPageComposerRepository()
    cursor.fetchone.side_effect = [(1,), (1, old.layout.model_dump(mode='json')), (2, old.layout.model_dump(mode='json'))]
    saved = instance.save(site_id='composer-fixture', page_id=page_id, actor_id=actor_id, draft=old)
    assert saved.revision == 2
    queries = [entry.args[0] for entry in cursor.execute.call_args_list]
    assert 'ON CONFLICT' in queries[2]
    assert 'workspaceauditevent' in queries[3]
    assert 'Preview' not in str(cursor.execute.call_args_list[3])

    cursor.reset_mock()
    cursor.fetchone.side_effect = [(1,), (2, old.layout.model_dump(mode='json'))]
    with pytest.raises(repo.ComposerConflict):
        instance.save(site_id='composer-fixture', page_id=page_id, actor_id=actor_id, draft=old)
    assert cursor.execute.call_count == 2

    cursor.reset_mock()
    cursor.fetchone.side_effect = [(1,), (1, old.layout.model_dump(mode='json'))]
    staged = instance.stage(site_id='composer-fixture', page_id=page_id, revision=1)
    assert staged.revision == 1
    assert cursor.execute.call_args.args[1] == ('composer-fixture', str(page_id), 1)


def test_repository_stage_revalidates_formerly_approved_image(monkeypatch):
    from contextlib import contextmanager
    from unittest.mock import MagicMock
    from api.repositories import page_composer as repo

    cursor = MagicMock()
    connection = MagicMock()
    connection.cursor.return_value.__enter__.return_value = cursor

    @contextmanager
    def workspace(*, tenant_id):
        assert tenant_id == 'composer-fixture'
        yield connection

    monkeypatch.setattr(repo, 'workspace_db_conn', workspace)
    image_id = uuid4()
    image_layout = layout(block(title='Preview', assetId=str(image_id), imageAlt='Approved picture'))
    cursor.fetchone.side_effect = [(1,), (1, image_layout), None]
    with pytest.raises(repo.ComposerMediaUnavailable):
        repo.PostgresPageComposerRepository().stage(site_id='composer-fixture', page_id=uuid4(), revision=1)
    assert cursor.execute.call_args.args[1] == ('composer-fixture', str(image_id))


def test_main_draft_entry_denies_owner_revoked_while_body_arrives(monkeypatch):
    from types import SimpleNamespace

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from api.routes import page_composer as route

    app = FastAPI()
    app.include_router(route.router)
    page_id, actor = uuid4(), uuid4()
    site = 'composer-fixture'
    body_seen = False
    checks = []

    monkeypatch.setattr(route, 'enabled', lambda: True)
    monkeypatch.setattr(
        route, 'require_authenticated_principal', lambda request: SimpleNamespace(user_id=actor)
    )
    monkeypatch.setattr(route, 'require_tenant', lambda request: site)
    monkeypatch.setattr(route, 'SITE_MANIFEST', {'siteId': site})

    def authorize(**kwargs):
        assert kwargs == {
            'user_id': actor, 'tenant_id': site, 'permission': 'content-workspace.write',
        }
        checks.append(body_seen)
        if body_seen:
            raise PermissionError('revoked')

    def unexpected_repository():
        pytest.fail('revoked request must not touch the composer repository')

    async def revoke_after_body(scope, receive, send):
        async def observe_receive():
            nonlocal body_seen
            message = await receive()
            if message['type'] == 'http.request' and message.get('body'):
                body_seen = True
            return message

        await app(scope, observe_receive, send)

    monkeypatch.setattr(route, 'require_permission', authorize)
    monkeypatch.setattr(route, 'get_repository', unexpected_repository)
    with TestClient(revoke_after_body) as client:
        response = client.put(
            f'/content/v1/composer/pages/{page_id}',
            json={'expectedRevision': 1, 'layout': layout(block(title='Private unsaved draft'))},
        )
    assert checks == [False, True]
    assert response.status_code == 404
    assert response.headers['cache-control'] == 'private, no-store'
    assert 'Private unsaved draft' not in response.text
