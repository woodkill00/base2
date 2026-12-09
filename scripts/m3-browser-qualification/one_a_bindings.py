"""Private seed-ID and retained quiet-delivery bindings for the owned A-on runner."""
from uuid import UUID
import json
import re

SEED_SQL = b"""
BEGIN TRANSACTION READ ONLY;
SELECT json_build_object('db', current_database(), 'role', current_user, 'actors',
   coalesce(json_agg(json_build_object('id', u.id, 'member', m.role)
      ORDER BY m.role), '[]'::json))
FROM api_identity_organizations o
JOIN api_identity_memberships m ON m.organization_id=o.id
JOIN api_auth_users u ON u.id=m.user_id
WHERE o.tenant_id='lead-e2e-m3-a' AND o.name='Synthetic Lead Pilot'
   AND m.status='active' AND u.is_active AND u.is_email_verified
   AND ((m.role='owner' AND u.email='owner@example.invalid'
                             AND u.display_name='Synthetic Lead Pilot Owner')
     OR (m.role='admin' AND u.email='colleague@example.invalid'
                             AND u.display_name='Synthetic Lead Pilot Colleague'));
COMMIT;
"""
QUIET_SQL = b"""
BEGIN TRANSACTION READ ONLY;
SELECT current_database(),current_user,
  (SELECT adapter || ':' || status || ':' || attempts || ':' || (delivered_at IS NULL)::text
      FROM sitecontent_formdeliveryoutbox WHERE submission_id=:'submission_id'::uuid),
  (SELECT count(*) FROM api_email_outbox WHERE lower(to_email)=lower(:'contact_email'));
COMMIT;
"""
SUBJECT = re.compile(r"lead-[a-z0-9-]{1,96}@example\.invalid", re.ASCII)


def guard(condition, code):
    if not condition:
        raise RuntimeError(code)


def seed_actors(raw):
    """Accept only the fixed guarded seed result; return IDs privately to the host."""
    guard(type(raw) is bytes and len(raw) <= 512, "one_a_seed_receipt_bound")
    try:
        row = json.loads(raw)
        actors = row["actors"]
        guard(type(actors) is list and [value["member"] for value in actors] == ["admin","owner"]
              and set(row) == {"db","role","actors"} and row["role"] == "m3_owner"
              and row["db"] == "base2_e2e_leads_compose", "one_a_seed_memberships")
        values = [UUID(v["id"]) for v in actors if set(v) == {"id","member"}]
        guard(len(values) == len(set(values)) == 2 and all(v.version == 4 for v in values),
              "one_a_seed_actor_ids")
        return values[1], values[0]
    except (TypeError, ValueError, AttributeError, KeyError, IndexError):
        raise RuntimeError("one_a_seed_receipt_shape") from None


def quiet_args(submission, contact_email):
    # Caller must privately bind these values to the same real synthetic Contact
    # request that returned 202; shape validation on its own is not provenance.
    guard(type(submission) is UUID and submission.version == 4
          and type(contact_email) is str and SUBJECT.fullmatch(contact_email) is not None,
          "one_a_delivery_subject")
    return ("-v", "submission_id=" + str(submission), "-v", "contact_email=" + contact_email)


def quiet_receipt(raw):
    guard(raw == b"base2_e2e_leads_compose|m3_preview_ro|disabled:queued:0:true|0\n",
          "one_a_delivery_not_quiet")
    return "passed"
