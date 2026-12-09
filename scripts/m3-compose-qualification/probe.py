"""Synthetic internal-network backend probe for one explicitly disposable Compose project."""

import json
import os
import re
import sys
from uuid import UUID, uuid4

import psycopg2

SITE = 'journey-reference'
FOREIGN = 'base2-obsidian'
PATH = '/api/leads/v1'
OWNER_EMAIL = 'synthetic-owner@example.invalid'
CONTROL_EMAIL = 'synthetic-control@example.invalid'
CONTACT_EMAIL = 'synthetic-contact@example.invalid'


class TrialFailure(RuntimeError):
    pass


def expect(condition, reason):
    if not condition:
        raise TrialFailure(reason)


def database(sql, params=(), *, fetch=True):
    with psycopg2.connect(
        dbname=os.environ['DB_NAME'], user=os.environ['DB_USER'], password=os.environ['DB_PASSWORD'],
        host=os.environ['DB_HOST'], port=5432, connect_timeout=3,
        options='-c statement_timeout=4000',
    ) as conn, conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall() if fetch else None


def lock_fixture():
    expect(
        os.environ.get('M3_DISPOSABLE_COMPOSE') == 'yes'
        and os.environ.get('DB_HOST') == 'postgres'
        and os.environ.get('DB_NAME') == 'base2_e2e_leads_compose',
        'disposable_database_unavailable',
    )
    expect(database('SELECT current_database()') == [('base2_e2e_leads_compose',)],
           'wrong_disposable_database')


def api(service, method, path, status, label, *, token=None, tenant=SITE, **opts):
    import httpx

    expect(service in ('api-off', 'api-on'), 'invalid_internal_service')
    headers = {'X-Tenant-Id': tenant, **opts.pop('headers', {})}
    if token:
        headers['Authorization'] = f'Bearer {token}'
    with httpx.Client(trust_env=False, timeout=7, follow_redirects=False) as client:
        result = client.request(method, f'http://{service}:5001' + path, headers=headers, **opts)
    expect(result.status_code == status, f'{label}_status_{result.status_code}_expected_{status}')
    return result.json()


def login(service, email, password):
    return api(service, 'POST', '/api/auth/login', 200, 'owner_login',
               json={'email': email, 'password': password})['access_token']


def intake(service, fields):
    receipt = api(service, 'POST', '/api/forms/contact', 202, 'ordinary_intake',
                  headers={'Idempotency-Key': uuid4().hex}, json={'payload': fields})
    return str(UUID(receipt['id']))


def create_fixtures():
    from api.auth.passwords import hash_password

    organization, owner, control = (str(uuid4()) for _ in range(3))
    own_secret, control_secret = uuid4().hex, uuid4().hex
    database('INSERT INTO api_identity_organizations(id,tenant_id,name) VALUES (%s,%s,%s)',
             (organization, SITE, 'Synthetic lead qualification'), fetch=False)
    for ident, email, secret in ((owner, OWNER_EMAIL, own_secret), (control, CONTROL_EMAIL, control_secret)):
        database('INSERT INTO api_auth_users(id,email,password_hash,is_email_verified) '
                 'VALUES (%s,%s,%s,true)', (ident, email, hash_password(secret)), fetch=False)
        database('INSERT INTO api_identity_memberships(organization_id,user_id,role) VALUES (%s,%s,%s)',
                 (organization, ident, 'owner'), fetch=False)
    return owner, own_secret, control_secret


def before_scrub():
    owner, own_secret, control_secret = create_fixtures()
    for name in ('api-off', 'api-on'):
        meta = api(name, 'GET', '/api/site', 200, 'compiled_profile')
        expect(meta.get('siteId') == SITE and meta.get('manifestDigest') ==
               '7fb77c353b0702ebbf5043cd132f79f678fe215317b3f76e36f2b1653e9c6ee8',
               'compiled_profile_mismatch')
    owner_token = login('api-off', OWNER_EMAIL, own_secret)
    lead = intake('api-off', {'name': 'Synthetic', 'email': CONTACT_EMAIL, 'message': 'Synthetic fixture'})
    detail = PATH + '/' + lead
    for path in (PATH, PATH + '/assignees', detail):
        api('api-off', 'GET', path, 404, 'default_off_private_get', token=owner_token)
    api('api-off', 'PATCH', detail, 404, 'default_off_private_patch', token=owner_token,
        json={'expectedRevision': 1, 'note': 'Synthetic note'})
    api('api-on', 'GET', PATH, 200, 'opt_in_private_list', token=owner_token)
    visible = api('api-on', 'GET', detail, 200, 'opt_in_same_database_detail', token=owner_token)
    expect(visible['fields']['message'] == 'Synthetic fixture', 'canonical_contact_not_matched')
    api('api-on', 'GET', detail, 404, 'other_profile_denied', token=owner_token, tenant=FOREIGN)
    api('api-on', 'PATCH', detail, 200, 'owner_triage', token=owner_token,
        json={'expectedRevision': 1, 'note': 'Synthetic note'})
    api('api-on', 'PATCH', detail, 409, 'stale_revision_denied', token=owner_token,
        json={'expectedRevision': 1, 'note': 'Synthetic stale note'})
    blank = intake('api-on', {})
    return {'owner': owner, 'owner_token': owner_token, 'control_secret': control_secret,
            'lead': lead, 'blank': blank}


def canonical_maintenance(state, *, delete):
    import django
    django.setup()
    from sitecontent.models import FormSubmission

    ident = UUID(state['lead'])
    rows = FormSubmission.objects.filter(pk=ident, site_id=SITE, status='queued')
    expect(rows.count() == 1, 'exact_canonical_parent_missing')
    if delete:
        expect(rows.filter(payload={}).count() == 1, 'unprotected_delete_refused')
        rows.delete()
    else:
        expect(rows.exclude(payload={}).count() == 1, 'exact_scrub_transition_missing')
        expect(rows.update(payload={}) == 1, 'canonical_scrub_unavailable')


def after_scrub(state):
    lead = str(UUID(state['lead']))
    token = state['owner_token']
    api('api-on', 'GET', PATH + '/' + lead, 404, 'scrubbed_detail', token=token)
    api('api-on', 'PATCH', PATH + '/' + lead, 404, 'scrubbed_late_write', token=token,
        json={'expectedRevision': 2, 'note': 'Synthetic late write'})
    listing = api('api-on', 'GET', PATH, 200, 'scrubbed_list', token=token)
    expect({x['submissionId'] for x in listing['items']} == {state['blank']}, 'scrubbed_lead_present')
    blank = api('api-on', 'GET', PATH + '/' + state['blank'], 200, 'genuine_empty_stays', token=token)
    expect(blank['fields'] == {}, 'genuine_empty_field_mismatch')
    expect(database('SELECT count(*) FROM sitecontent_leadinboxprivacytombstone WHERE submission_id=%s',
                    (lead,)) == [(1,)], 'canonical_marker_missing')
    expect(database('SELECT retained_until>now(),status FROM sitecontent_formsubmission WHERE id=%s',
                    (lead,)) == [(True, 'queued')], 'canonical_state_changed')
    expect(database('SELECT count(*) FROM sitecontent_leadinboxnote WHERE state_id=%s',
                    (lead,)) == [(0,)], 'scrubbed_note_resurrected')
    for synthetic in (lead, state['blank']):
        expect(database('SELECT adapter,status,attempts,delivered_at FROM sitecontent_formdeliveryoutbox '
                        'WHERE submission_id=%s', (synthetic,)) == [('disabled', 'queued', 0, None)],
               'unexpected_delivery_state')
    expect(database('SELECT count(*) FROM api_email_outbox WHERE to_email=%s', (CONTACT_EMAIL,)) == [(0,)],
           'unexpected_outbox_email')


def revocation_after_delete(state):
    lead = str(UUID(state['lead']))
    for table, pk in (
        ('sitecontent_formsubmission', 'id'),
        ('sitecontent_leadinboxprivacytombstone', 'submission_id'),
        ('sitecontent_formdeliveryoutbox', 'submission_id'),
    ):
        expect(database(f'SELECT count(*) FROM {table} WHERE {pk}=%s', (lead,)) == [(0,)],
               'canonical_cleanup_missing')
    control = login('api-on', CONTROL_EMAIL, state['control_secret'])
    database("UPDATE api_identity_memberships SET status='suspended' WHERE user_id=%s",
             (str(UUID(state['owner'])),), fetch=False)
    token = state['owner_token']
    blank = PATH + '/' + str(UUID(state['blank']))
    api('api-on', 'GET', PATH, 404, 'revoked_owner_list', token=token)
    api('api-on', 'GET', blank, 404, 'revoked_owner_detail', token=token)
    api('api-on', 'PATCH', blank, 404, 'revoked_owner_write', token=token,
        json={'expectedRevision': 1, 'note': 'Synthetic revoked'})
    api('api-on', 'GET', blank, 200, 'independent_live_control_owner', token=control)


def main():
    stage, = sys.argv[1:]
    lock_fixture()
    if stage == 'before-scrub':
        # Raw stdout is private to the orchestration process, never log it.
        print(json.dumps(before_scrub()))
        return
    state = json.loads(sys.stdin.buffer.read(16_384))
    expect(set(state) == {'owner', 'owner_token', 'control_secret', 'lead', 'blank'},
           'internal_checkpoint_invalid')
    if stage in ('scrub', 'cleanup'):
        canonical_maintenance(state, delete=stage == 'cleanup')
    elif stage == 'after-scrub':
        after_scrub(state)
    elif stage == 'revocation':
        revocation_after_delete(state)
    else:
        raise TrialFailure('unknown_phase')


if __name__ == '__main__':
    try:
        main()
    except TrialFailure as error:
        if re.fullmatch(r'[a-z0-9_]{1,95}', str(error)):
            print(f'm3-trial:{error}', file=sys.stderr)
        raise SystemExit(1) from None
    except Exception as error:
        kind = type(error).__name__.lower()
        if re.fullmatch(r'[a-z0-9_]{1,40}', kind):
            print(f'm3-trial:fixture_exception_{kind}', file=sys.stderr)
        raise SystemExit(1) from None
