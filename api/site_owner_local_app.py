"""Explicitly started loopback-only API for receiving pilot wizard requests."""
from __future__ import annotations

import argparse
import os

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from starlette.datastructures import Headers, MutableHeaders
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.responses import JSONResponse

from api.routes.site_wizard import build_local_router

MAX_REQUEST_BYTES = 4096


class BoundedLocalRequests:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_private(message):
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)["Cache-Control"] = "no-store"
            await send(message)

        async def deny(code, detail):
            await JSONResponse({"detail": detail}, code)(scope, receive, send_private)

        if scope["method"] not in {"GET", "POST"}:
            await deny(405, "method_unavailable")
            return
        if scope["method"] == "GET":
            await self.app(scope, receive, send_private)
            return
        headers = Headers(scope=scope)
        lengths = headers.getlist("content-length")
        mime = headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if mime != "application/json":
            await deny(415, "content_type_unavailable")
            return
        if len(lengths) != 1 or not lengths[0].isascii() or not lengths[0].isdigit() or len(lengths[0]) > 5:
            await deny(411, "content_length_required")
            return
        limit = int(lengths[0])
        if limit > MAX_REQUEST_BYTES:
            await deny(413, "wizard_request_too_large")
            return
        data = bytearray()
        while True:
            event = await receive()
            if event["type"] == "http.disconnect":
                return
            part = event.get("body", b"")
            if len(data) + len(part) > MAX_REQUEST_BYTES:
                await deny(413, "wizard_request_too_large")
                return
            data.extend(part)
            if not event.get("more_body", False):
                break
        if len(data) != limit:
            await deny(400, "content_length_mismatch")
            return
        handed_off = False

        async def replay():
            nonlocal handed_off
            if handed_off:
                return await receive()
            handed_off = True
            return {"type": "http.request", "body": bytes(data), "more_body": False}

        await self.app(scope, replay, send_private)


def create_app(*, pilot_site: str, source_commit: str) -> FastAPI:
    app = FastAPI(title="Base2 local site wizard", docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(BoundedLocalRequests)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1"], www_redirect=False)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_request, _exc):
        return JSONResponse({"detail": "wizard_request_invalid"}, 422,
                            headers={"Cache-Control": "no-store"})

    app.include_router(build_local_router(pilot_site_id=pilot_site, source_commit=source_commit))
    return app


def main() -> None:
    import uvicorn

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=58426)
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error("A non-privileged loopback port is required")
    if os.environ.get("ENV", "development").strip().lower() not in {"development", "test"}:
        parser.error("The site wizard service is local development/test only")
    pilot_site = os.environ.get("BASE2_WIZARD_PILOT_SITE", "")
    source_commit = os.environ.get("BASE2_WIZARD_SOURCE_COMMIT", "")
    if not pilot_site or not source_commit:
        parser.error("Set an explicit pilot site and committed source")
    app = create_app(pilot_site=pilot_site, source_commit=source_commit)
    uvicorn.run(app, host="127.0.0.1", port=args.port, proxy_headers=False, access_log=False,
                limit_concurrency=8, timeout_keep_alive=3)


if __name__ == "__main__":
    main()
