"""Call only the two private, tenant-bound inbox database capabilities."""

from datetime import datetime
from uuid import UUID

from api.db import workspace_db_conn


class PostgresLeadInboxRepository:
    def assignees(self, *, site: str, actor: UUID, prefix: str) -> list | None:
        with (
            workspace_db_conn(tenant_id=site) as connection,
            connection,
            connection.cursor() as cursor,
        ):
            cursor.execute(
                'SELECT public.base2_lead_inbox_assignees(%s::uuid,%s)', (str(actor), prefix)
            )
            return cursor.fetchone()[0]

    def find(
        self,
        *,
        site: str,
        actor: UUID,
        submission: UUID | None = None,
        status: str | None = None,
        assignment: str = 'any',
        assignee: UUID | None = None,
        limit: int = 25,
        before_at: datetime | None = None,
        before_id: UUID | None = None,
    ) -> dict | list | None:
        with (
            workspace_db_conn(tenant_id=site) as connection,
            connection,
            connection.cursor() as cursor,
        ):
            cursor.execute(
                'SELECT public.base2_lead_inbox_find(%s::uuid,%s::uuid,%s,%s,%s::uuid,%s,%s::timestamptz,%s::uuid)',
                (
                    str(actor),
                    str(submission) if submission else None,
                    status,
                    assignment,
                    str(assignee) if assignee else None,
                    limit,
                    before_at,
                    str(before_id) if before_id else None,
                ),
            )
            return cursor.fetchone()[0]

    def patch(
        self,
        *,
        site: str,
        actor: UUID,
        submission: UUID,
        revision: int,
        status: str | None,
        assignment: str,
        assignee: UUID | None,
        note: str | None,
    ) -> dict:
        with (
            workspace_db_conn(tenant_id=site) as connection,
            connection,
            connection.cursor() as cursor,
        ):
            cursor.execute(
                'SELECT public.base2_lead_inbox_patch(%s::uuid,%s::uuid,%s,%s,%s,%s::uuid,%s)',
                (
                    str(actor),
                    str(submission),
                    revision,
                    status,
                    assignment,
                    str(assignee) if assignee else None,
                    note,
                ),
            )
            return cursor.fetchone()[0]
