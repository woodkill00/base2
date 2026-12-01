"""Manual, provider-free Site Health observations for an opted-in local pilot."""

import argparse
import json
import os
from uuid import UUID

from api.security.site_owner_pilot import is_owner_pilot_site
from api.services.owner_site_health_operator import (
    LocalDatabaseRole,
    LocalHealthOperator,
    OperatorHealthError,
)
from api.site_manifest import load_runtime_manifest


def _roles():
    port = int(os.environ['BASE2_SITE_HEALTH_DB_PORT'])
    database = os.environ['BASE2_SITE_HEALTH_DB_NAME']
    reader = LocalDatabaseRole(
        port, database, os.environ['WORKSPACE_DB_USER'], os.environ['WORKSPACE_DB_PASSWORD']
    )
    writer = LocalDatabaseRole(
        port,
        database,
        os.environ['BASE2_LOCAL_HEALTH_WRITER_ROLE'],
        os.environ['BASE2_LOCAL_HEALTH_WRITER_PASSWORD'],
    )
    if not reader.password or not writer.password:
        raise OperatorHealthError('site_health_local_roles_required')
    return reader, writer


def _owner_guard(actor: UUID):
    def authorize(connection, tenant):
        with connection.cursor() as cur:
            cur.execute(
                'SELECT public.base2_release_member_role(%s::uuid) '
                "WHERE current_setting('app.tenant_id',true)=%s",
                (str(actor), tenant),
            )
            return cur.fetchone() == ('owner',)

    return authorize


def run(action: str) -> dict:
    if action not in {'observe', 'prune-expired'}:
        raise OperatorHealthError('site_health_action_invalid')
    if os.environ.get('ENV', '').strip().lower() not in {'development', 'test'}:
        raise OperatorHealthError('site_health_operator_not_admitted')
    # Do not use the manifest loader's default profile for a mutating tool.
    if not os.environ.get('SITE_PROFILE', '').strip():
        raise OperatorHealthError('site_health_profile_required')
    profile, profile_digest = load_runtime_manifest()
    site = profile.get('siteId')

    def eligible(selected):
        return is_owner_pilot_site(selected, profile_id=site)

    if not isinstance(site, str) or not eligible(site):
        raise OperatorHealthError('site_health_operator_not_admitted')
    actor = UUID(os.environ['BASE2_SITE_HEALTH_OPERATOR_ID'])
    reader, writer = _roles()
    operator = LocalHealthOperator(reader, writer, eligible)
    authorize = _owner_guard(actor)
    if action == 'observe':
        written = operator.observe_current(site, profile_digest=profile_digest, authorize=authorize)
        return {'status': 'recorded' if written else 'not_due'}
    return {
        'status': 'prune_complete',
        'expiredRemoved': operator.prune_authorized(site, authorize=authorize),
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group()
    action.add_argument('--observe', action='store_true')
    action.add_argument('--prune-expired', action='store_true')
    parser.add_argument('--confirm-local', action='store_true')
    args = parser.parse_args(argv)
    if not args.observe and not args.prune_expired and not args.confirm_local:
        print(json.dumps({'status': 'not_applied', 'detail': 'no_action_selected'}))
        return 0
    if not args.confirm_local or not (args.observe or args.prune_expired):
        print(json.dumps({'status': 'not_applied', 'detail': 'action_and_confirmation_required'}))
        return 2
    try:
        result = run('observe' if args.observe else 'prune-expired')
    except Exception:
        # Never print DSNs, driver exceptions, profile contents or actor credentials.
        print(json.dumps({'status': 'not_applied', 'detail': 'site_health_local_unavailable'}))
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
