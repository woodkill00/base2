"""Explicit local-only operator action. No API mutation or active pointer write."""

from __future__ import annotations

import argparse
import json
import os
import re
from contextlib import closing
from urllib.parse import unquote, urlsplit
from uuid import UUID

import psycopg2

from api.repositories.site_seo_profile_inventory import provision_profile_inventory
from api.security.site_owner_pilot import is_owner_pilot_site
from api.site_manifest import load_runtime_manifest


def _local_database_config(value: str) -> dict:
    parts = urlsplit(value)
    if (
        parts.scheme not in ("postgres", "postgresql")
        or parts.hostname != "127.0.0.1"
        or not parts.port
        or not parts.username
        or not parts.path.startswith("/")
        or len(parts.path) < 2
        or parts.query
        or parts.fragment
        or "/" in parts.path[1:]
    ):
        raise ValueError("seo_pilot_database_must_be_loopback")
    username, database = unquote(parts.username), unquote(parts.path[1:])
    if not all(re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,62}", item) for item in (username, database)):
        raise ValueError("seo_pilot_database_must_be_loopback")
    return dict(
        host="127.0.0.1", port=parts.port, user=username,
        password=unquote(parts.password) if parts.password else None,
        dbname=database, connect_timeout=3,
        options="-c statement_timeout=5000 -c idle_in_transaction_session_timeout=5000",
    )


def run(*, site_id: str, actor: UUID, expected_version: UUID | None) -> str:
    if not os.environ.get("SITE_PROFILE"):
        raise ValueError("seo_pilot_profile_required")
    profile, exact = load_runtime_manifest()
    if not is_owner_pilot_site(site_id, profile_id=profile.get("siteId")):
        raise ValueError("seo_pilot_not_admitted")
    config = _local_database_config(os.environ.get("BASE2_SEO_PROVISION_DATABASE_URL", ""))
    with closing(psycopg2.connect(**config)) as conn, conn, conn.cursor() as cursor:
        cursor.execute("SELECT set_config('app.tenant_id',%s,true)", (site_id,))
        return provision_profile_inventory(
            cursor=cursor, site_id=site_id, actor=actor, profile=profile,
            profile_digest=exact, expected_version=expected_version,
        )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site", required=True)
    parser.add_argument("--actor", required=True, type=UUID)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--create", action="store_true")
    mode.add_argument("--expected-version", type=UUID)
    args = parser.parse_args()
    try:
        version = run(site_id=args.site, actor=args.actor, expected_version=args.expected_version)
    except Exception:
        print(json.dumps({"status": "failed", "detail": "seo_pilot_not_applied"}))
        return 1
    print(json.dumps({"status": "draft_ready", "version": version}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
