"""Opt-in, loopback-only synthetic edge for one digest-pinned site release."""

from __future__ import annotations

import argparse
import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from starlette.requests import Request
from starlette.responses import Response
from starlette.types import Receive, Scope, Send

from api.repositories.lifecycle_release import SiteReleaseRepository
from api.security.tenant_context import canonical_tenant_id
from api.services.lifecycle_release import ReleaseServingState, digest
from api.services.lifecycle_release_public import (
    AdmittedPublicSite,
    AssetReader,
    AssetResolver,
    read_public_release,
)
from api.services.site_seo_profile_inventory import compose_profile_inventory
from api.site_manifest import load_runtime_manifest

_LOCAL = '127.0.0.1'
_HOST_COMPONENT = re.compile(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\Z')
_ALLOWED_ENVS = frozenset({'development', 'test'})
_SYNTHETIC_HOST_SUFFIXES = ('.example', '.test')
# These headers are not a public site selector. Reject this topology instead of
# accidentally letting it depend on proxy forwarding or caller-supplied tenancy.
_UNSUPPORTED_ROUTING_HEADERS = frozenset(
    {
        b'forwarded',
        b'x-forwarded-host',
        b'x-forwarded-for',
        b'x-forwarded-proto',
        b'x-forwarded-port',
        b'x-original-host',
        b'x-original-uri',
        b'x-rewrite-url',
        b'x-tenant-id',
    }
)


@dataclass(frozen=True)
class LocalReleaseConfig:
    profile_id: str
    profile_digest: str
    port: int
    # Default is off; choosing a profile is not itself authorization to serve it.
    enabled: bool = False
    mode: Literal['managed', 'legacy'] = 'managed'


def _admit(config: LocalReleaseConfig, *, environment: str) -> AdmittedPublicSite | None:
    if not isinstance(config, LocalReleaseConfig) or type(config.enabled) is not bool:
        raise ValueError('pilot_config_invalid')
    if not config.enabled:
        return None
    if (
        environment not in _ALLOWED_ENVS
        or type(config.port) is not int
        or not 1024 <= config.port <= 65535
        or config.mode not in ('managed', 'legacy')
    ):
        raise ValueError('pilot_config_invalid')
    wanted = canonical_tenant_id(config.profile_id)
    if wanted != config.profile_id:
        raise ValueError('pilot_profile_invalid')
    expected = digest(config.profile_digest)
    try:
        profile, compiled_digest = load_runtime_manifest(wanted)
        if digest(compiled_digest) != expected:
            raise ValueError
        inventory = compose_profile_inventory(
            site_id=wanted, profile=profile, profile_digest=expected, stored_pages=()
        )
        host = inventory.defaults.canonical_host
        if (
            len(host) > 253
            or not host.endswith(_SYNTHETIC_HOST_SUFFIXES)
            or not all(_HOST_COMPONENT.fullmatch(part) for part in host.split('.'))
        ):
            raise ValueError
    except (KeyError, OSError, TypeError, RuntimeError, ValueError):
        raise ValueError('pilot_profile_invalid') from None
    return AdmittedPublicSite(
        wanted,
        config.mode,
        expected,
        host,
        inventory.defaults.title_template,
        inventory.defaults.description,
        # A loopback assurance site must never be advertised for indexing, even
        # if the compiled profile's canonical public indexing policy allows it.
        False,
    )


def _deny(status: int, *, head: bool = False, tag: str = 'unavailable') -> Response:
    values = {
        'unavailable': b'Site unavailable.\n',
        'legacy': b'Legacy content is not served by this local release pilot.\n',
        'disabled': b'Local release pilot is disabled.\n',
        'request': b'Request unavailable.\n',
    }
    message = values[tag]
    return Response(
        b'' if head else message,
        status_code=status,
        media_type='text/plain',
        headers={
            'Cache-Control': 'no-store, max-age=0',
            'Content-Length': str(len(message)),
            'X-Content-Type-Options': 'nosniff',
            'X-Robots-Tag': 'noindex, nofollow',
        },
    )


def _live_reader() -> Callable[[str], ReleaseServingState]:
    # No write permission is assigned by the edge under any invocation.
    repository = SiteReleaseRepository(authorize=lambda *_: False)
    return lambda site_id: repository.public_state(site_id=site_id)


def build_local_release_app(
    *,
    config: LocalReleaseConfig | None = None,
    environment: str = 'development',
    read_state: Callable[[str], ReleaseServingState] | None = None,
    resolve_asset: AssetResolver | None = None,
    read_asset: AssetReader | None = None,
):
    """Return a separate local ASGI entry point, never a shared application mount.

    No request data participates in selecting the compiled profile or tenant.
    The canonical synthetic Host on the wired listener is checked separately.
    """
    site = _admit(config, environment=environment) if config is not None else None
    if (resolve_asset is None) != (read_asset is None):
        raise ValueError('pilot_asset_adapter_pair_required')
    port = config.port if config is not None else None
    reader = (read_state or _live_reader()) if site is not None else None
    authority = f'{site.canonical_host}:{port}'.encode('ascii') if site is not None else None

    def handle(request: Request) -> Response:
        head = request.method == 'HEAD'
        if site is None or port is None or reader is None:
            return _deny(404, head=head, tag='disabled')
        peer = request.scope.get('client')
        listener = request.scope.get('server')
        if (
            not isinstance(peer, (tuple, list))
            or len(peer) != 2
            or peer[0] != _LOCAL
            or not isinstance(listener, (tuple, list))
            or tuple(listener) != (_LOCAL, port)
            or request.scope.get('root_path', '') != ''
            or request.scope.get('scheme') != 'http'
        ):
            return _deny(421, head=head, tag='request')
        headers = request.scope.get('headers', ())
        hosts = tuple(value for key, value in headers if key.lower() == b'host')
        if hosts != (authority,) or any(
            key.lower() in _UNSUPPORTED_ROUTING_HEADERS for key, _ in headers
        ):
            return _deny(421, head=head, tag='request')
        if request.method not in ('GET', 'HEAD'):
            result = _deny(405, tag='request')
            result.headers['Allow'] = 'GET, HEAD'
            return result
        raw = request.scope.get('raw_path')
        # No normalization, implicit SPA index, health page, or old route alias.
        if not isinstance(raw, bytes) or len(raw) > 200 or request.scope.get('query_string', b''):
            return _deny(400, head=head, tag='request')
        try:
            path = raw.decode('ascii')
        except UnicodeError:
            return _deny(400, head=head, tag='request')
        if not path.startswith('/') or path != request.scope.get('path') or '%' in path:
            return _deny(400, head=head, tag='request')
        # Reject bodies on this read-only listener, including HTTP transfer-coded
        # input. Normal public browser GET/HEAD has no request body.
        lengths = tuple(value for key, value in headers if key.lower() == b'content-length')
        if any(key.lower() == b'transfer-encoding' for key, _ in headers) or lengths not in (
            (),
            (b'0',),
        ):
            return _deny(400, head=head, tag='request')
        outcome = read_public_release(
            site=site, path=path, read_state=reader, method=request.method,
            resolve_asset=resolve_asset, read_asset=read_asset,
        )
        if outcome.disposition == 'legacy':
            # Explicitly distinguish operator opt-out without forwarding to the
            # ordinary API, frontend, or external upstream. This app owns none.
            return _deny(404, head=head, tag='legacy')
        return Response(
            outcome.body,
            status_code=outcome.status,
            headers={**dict(outcome.headers), 'X-Robots-Tag': 'noindex, nofollow'},
        )

    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        from starlette.concurrency import run_in_threadpool

        if scope['type'] == 'lifespan':
            while True:
                message = await receive()
                if message['type'] == 'lifespan.startup':
                    await send({'type': 'lifespan.startup.complete'})
                elif message['type'] == 'lifespan.shutdown':
                    await send({'type': 'lifespan.shutdown.complete'})
                    return
        if scope['type'] == 'websocket':
            await send({'type': 'websocket.close', 'code': 1008})
            return
        if scope['type'] != 'http':
            return
        request = Request(scope, receive)
        response = await run_in_threadpool(handle, request)
        await response(scope, receive, send)

    return app


def main() -> None:
    import uvicorn

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=58449)
    args = parser.parse_args()
    if os.environ.get('BASE2_LOCAL_RELEASE_EDGE_ENABLED', '') != 'true':
        parser.error('Set BASE2_LOCAL_RELEASE_EDGE_ENABLED=true for this isolated pilot')
    mode = os.environ.get('BASE2_LOCAL_RELEASE_EDGE_MODE', 'managed')
    if mode != 'managed' and mode != 'legacy':
        parser.error('Use managed or legacy mode for this isolated pilot')
    admitted_mode: Literal['managed', 'legacy'] = 'managed' if mode == 'managed' else 'legacy'
    config = LocalReleaseConfig(
        os.environ.get('BASE2_LOCAL_RELEASE_EDGE_PROFILE', ''),
        os.environ.get('BASE2_LOCAL_RELEASE_EDGE_PROFILE_DIGEST', ''),
        args.port,
        enabled=True,
        mode=admitted_mode,
    )
    try:
        app = build_local_release_app(
            config=config, environment=os.environ.get('ENV', 'development')
        )
    except ValueError:
        parser.error('Use a digest-pinned compiled synthetic profile in development or test')
    uvicorn.run(
        app,
        host=_LOCAL,
        port=config.port,
        proxy_headers=False,
        access_log=False,
        limit_concurrency=8,
        timeout_keep_alive=3,
    )


if __name__ == '__main__':
    main()
