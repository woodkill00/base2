"""Scoped persistence for local provisioning intent; no runner or provider access."""
from __future__ import annotations

import json
from typing import Any
from uuid import UUID

from api.db import workspace_db_conn
from api.services.site_wizard_control import AttemptIntent


class WizardConflict(ValueError):
    pass


TABLE = "public.sitecontent_sitewizardattempt"
PUBLIC_FIELDS = "id, profile_id, status, revision, expires_at, expires_at <= NOW()"
OWNED = "site_id=%s AND actor_id=%s"


def _scope(cursor, actor: UUID) -> None:
    cursor.execute("SELECT set_config('app.site_wizard_actor', %s, true)", (str(actor),))


def _public(row: Any) -> dict[str, object] | None:
    if row is None:
        return None
    identifier, profile, status, revision, expires_at, expired = row[:6]
    return {
        "attemptId": str(identifier),
        "childId": f"base2-child-{profile}",
        "status": "expired" if expired and status in {"queued", "generating"} else str(status),
        "revision": int(revision),
        "expiresAt": expires_at.isoformat(),
        "previewUrl": None,
    }


def create_attempt(intent: AttemptIntent) -> tuple[dict[str, object], bool]:
    with workspace_db_conn(tenant_id=intent.site_id) as conn, conn.cursor() as cursor:
        _scope(cursor, intent.actor)
        cursor.execute(
            f"""INSERT INTO {TABLE} (
                 id, site_id, actor_id, request_id, profile_id, request_digest, source_commit,
                 runner_input, status, revision, created_at, updated_at, expires_at
               ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s::jsonb,'queued',1,NOW(),NOW(),NOW()+INTERVAL '24 hours')
               ON CONFLICT (site_id, actor_id, request_id) DO NOTHING RETURNING {PUBLIC_FIELDS}""",
            (str(intent.id), intent.site_id, str(intent.actor), str(intent.request_id), intent.profile_id,
             intent.request_digest, intent.source_commit, json.dumps(intent.runner_input)),
        )
        row = cursor.fetchone()
        replayed = row is None
        if replayed:
            cursor.execute(
                f"SELECT {PUBLIC_FIELDS}, request_digest FROM {TABLE} WHERE {OWNED} AND request_id=%s",
                (intent.site_id, str(intent.actor), str(intent.request_id)),
            )
            row = cursor.fetchone()
            if row is None or row[6] != intent.request_digest:
                raise WizardConflict("wizard_replay_conflict")
        result = _public(row)
        if result is None:
            raise WizardConflict("wizard_request_unavailable")
        conn.commit()
        return result, replayed


def lookup(*, site_id: str, actor: UUID, attempt_id: UUID) -> dict[str, object] | None:
    with workspace_db_conn(tenant_id=site_id) as conn, conn.cursor() as cursor:
        _scope(cursor, actor)
        cursor.execute(f"SELECT {PUBLIC_FIELDS} FROM {TABLE} WHERE {OWNED} AND id=%s",
                       (site_id, str(actor), str(attempt_id)))
        return _public(cursor.fetchone())


def cancel(*, site_id: str, actor: UUID, attempt_id: UUID, expected_revision: int) -> dict[str, object] | None:
    with workspace_db_conn(tenant_id=site_id) as conn, conn.cursor() as cursor:
        _scope(cursor, actor)
        cursor.execute(
            f"""UPDATE {TABLE} SET status='canceled',revision=revision+1,updated_at=NOW()
                 WHERE {OWNED} AND id=%s AND status='queued' AND revision=%s AND expires_at>NOW()
                 RETURNING {PUBLIC_FIELDS}""",
            (site_id, str(actor), str(attempt_id), expected_revision),
        )
        row = cursor.fetchone()
        if row is None:
            cursor.execute(f"SELECT status, revision FROM {TABLE} WHERE {OWNED} AND id=%s",
                           (site_id, str(actor), str(attempt_id)))
            current = cursor.fetchone()
            if current is None:
                return None
            if current != ("canceled", expected_revision + 1):
                raise WizardConflict("wizard_stale_or_already_started")
            cursor.execute(f"SELECT {PUBLIC_FIELDS} FROM {TABLE} WHERE {OWNED} AND id=%s",
                           (site_id, str(actor), str(attempt_id)))
            row = cursor.fetchone()
        result = _public(row)
        conn.commit()
        return result
