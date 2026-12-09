"""Create synthetic local-only Lead Inbox browser pilot tenants and owners."""

import os
import re
from urllib.parse import unquote, urlsplit
from uuid import uuid4

import psycopg2

from api.auth.passwords import hash_password, verify_password


SITE = re.compile(r'lead-e2e-[a-z0-9-]{1,24}')
EMAIL = re.compile(r'[a-z0-9._+-]+@example\.invalid', re.I)
DATABASE = re.compile(r'base2_e2e_leads(?:_[a-z0-9]+)?')


def main() -> None:
    if os.environ.get('BASE2_M3_E2E_SEED') != '1':
        raise ValueError('lead_e2e_seed_requires_explicit_opt_in')
    dsn = urlsplit(os.environ['BASE2_M3_E2E_DATABASE_URL'])
    if (
        dsn.scheme != 'postgresql'
        or dsn.hostname not in {'127.0.0.1', 'localhost', '::1'}
        or not DATABASE.fullmatch(dsn.path[1:])
        or dsn.query
        or dsn.fragment
    ):
        raise ValueError('lead_e2e_seed_requires_disposable_loopback_database')

    records = [
        (
            os.environ[f'BASE2_M3_E2E_{prefix}SITE'],
            os.environ[f'BASE2_M3_E2E_{prefix}OWNER_EMAIL'].lower(),
            os.environ[f'BASE2_M3_E2E_{prefix}OWNER_PASSWORD'],
        )
        for prefix in ('', 'OTHER_')
    ]
    if (
        len({r[0] for r in records}) != 2
        or len({r[1] for r in records}) != 2
        or len({r[2] for r in records}) != 2
        or any(
            not SITE.fullmatch(s) or not EMAIL.fullmatch(e) or not 16 <= len(p) <= 128
            for s, e, p in records
        )
    ):
        raise ValueError('lead_e2e_seed_requires_distinct_synthetic_tenants_and_owners')

    with (
        psycopg2.connect(
            host=dsn.hostname,
            port=dsn.port or 5432,
            dbname=dsn.path[1:],
            user=unquote(dsn.username or ''),
            password=unquote(dsn.password or ''),
            connect_timeout=3,
            options='-c statement_timeout=4000',
        ) as conn,
        conn.cursor() as cur,
    ):
        cur.execute('SELECT current_database()')
        if cur.fetchone()[0] != dsn.path[1:]:
            raise ValueError('lead_e2e_database_identity_mismatch')
        for site, email, password in records:
            cur.execute(
                'SELECT id,password_hash,is_active,is_email_verified FROM api_auth_users WHERE email=%s',
                (email,),
            )
            user = cur.fetchone()
            if user:
                user_id, digest, active, verified = user
                if not active or not verified or not verify_password(password, digest):
                    raise ValueError('lead_e2e_owner_fixture_conflict')
            else:
                user_id = str(uuid4())
                cur.execute(
                    """INSERT INTO api_auth_users(id,email,password_hash,is_email_verified,display_name)
                       VALUES(%s,%s,%s,TRUE,'Synthetic Lead Pilot Owner')""",
                    (user_id, email, hash_password(password)),
                )
            cur.execute(
                """INSERT INTO api_identity_organizations(id,tenant_id,name)
                   VALUES(%s,%s,'Synthetic Lead Pilot') ON CONFLICT(tenant_id) DO NOTHING""",
                (str(uuid4()), site),
            )
            cur.execute(
                'SELECT id,name FROM api_identity_organizations WHERE tenant_id=%s', (site,)
            )
            org, name = cur.fetchone()
            if name != 'Synthetic Lead Pilot':
                raise ValueError('lead_e2e_organization_fixture_conflict')
            cur.execute(
                """INSERT INTO api_identity_memberships(organization_id,user_id,role)
                   VALUES(%s,%s,'owner') ON CONFLICT(organization_id,user_id) DO NOTHING""",
                (org, user_id),
            )
            cur.execute(
                """SELECT role,status FROM api_identity_memberships
                   WHERE organization_id=%s AND user_id=%s""",
                (org, user_id),
            )
            if cur.fetchone() != ('owner', 'active'):
                raise ValueError('lead_e2e_membership_fixture_conflict')
    print('Seeded two synthetic Lead Inbox owners; no external account or email created.')


if __name__ == '__main__':
    main()
