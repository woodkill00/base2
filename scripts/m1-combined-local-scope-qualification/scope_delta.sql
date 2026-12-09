-- PRIVATE REVIEW ONLY. Apply only after exact disabled canonical fence fixture.
-- No enroll/activate writer, no product route or grant. Stored IDs are opaque.
BEGIN;
ALTER TABLE base2_preview_fence_private.control
  ADD COLUMN local_authority_enabled boolean NOT NULL DEFAULT false;

CREATE TABLE base2_preview_fence_private.local_mfa_family (
  id uuid PRIMARY KEY,
  generation uuid NOT NULL UNIQUE,
  browser_context uuid NOT NULL,
  local_incarnation uuid NOT NULL,
  account_key bytea NOT NULL CHECK (octet_length(account_key)=32),
  member_key bytea NOT NULL CHECK (octet_length(member_key)=32),
  account_generation bigint NOT NULL CHECK (account_generation>0),
  member_generation bigint NOT NULL CHECK (member_generation>0),
  expires_at timestamptz NOT NULL,
  retired_at timestamptz,
  UNIQUE (id,generation)
);
CREATE TABLE base2_preview_fence_private.local_pilot (
  id uuid PRIMARY KEY,
  incarnation uuid NOT NULL UNIQUE,
  family_id uuid NOT NULL,
  family_generation uuid NOT NULL,
  local_incarnation uuid NOT NULL,
  expires_at timestamptz NOT NULL,
  retired_at timestamptz,
  UNIQUE (id,incarnation),
  FOREIGN KEY (family_id,family_generation)
    REFERENCES base2_preview_fence_private.local_mfa_family(id,generation) ON DELETE CASCADE
);
CREATE TABLE base2_preview_fence_private.local_worker (
  id uuid PRIMARY KEY,
  incarnation uuid NOT NULL UNIQUE,
  pilot_id uuid NOT NULL,
  pilot_incarnation uuid NOT NULL,
  local_incarnation uuid NOT NULL,
  attempt_id uuid NOT NULL,
  source_tree text NOT NULL CHECK (source_tree ~ '^[a-f0-9]{40}$'),
  manifest_digest bytea NOT NULL CHECK (octet_length(manifest_digest)=32),
  listener_identity uuid NOT NULL,
  expires_at timestamptz NOT NULL,
  retired_at timestamptz,
  FOREIGN KEY (pilot_id,pilot_incarnation)
    REFERENCES base2_preview_fence_private.local_pilot(id,incarnation) ON DELETE CASCADE
);
-- A scoped relationship is immutable. Only one-way retirement is allowed;
-- replacement needs fresh authenticated enrollment/registration and IDs.
CREATE FUNCTION base2_preview_fence_private.retire_local_once() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog AS $guard$
BEGIN
  IF OLD.retired_at IS NOT NULL OR NEW.retired_at IS NULL
     OR (pg_catalog.to_jsonb(OLD)-'retired_at') IS DISTINCT FROM
        (pg_catalog.to_jsonb(NEW)-'retired_at') THEN
    RAISE EXCEPTION 'local_preview_lifecycle_not_append_only';
  END IF;
  RETURN NEW;
END
$guard$;
REVOKE ALL ON FUNCTION base2_preview_fence_private.retire_local_once() FROM PUBLIC;
CREATE TRIGGER retire_local_family BEFORE UPDATE ON base2_preview_fence_private.local_mfa_family
  FOR EACH ROW EXECUTE FUNCTION base2_preview_fence_private.retire_local_once();
CREATE TRIGGER retire_local_pilot BEFORE UPDATE ON base2_preview_fence_private.local_pilot
  FOR EACH ROW EXECUTE FUNCTION base2_preview_fence_private.retire_local_once();
CREATE TRIGGER retire_local_worker BEFORE UPDATE ON base2_preview_fence_private.local_worker
  FOR EACH ROW EXECUTE FUNCTION base2_preview_fence_private.retire_local_once();

REVOKE ALL ON TABLE base2_preview_fence_private.local_mfa_family,
  base2_preview_fence_private.local_pilot,base2_preview_fence_private.local_worker FROM PUBLIC;
DO $acl$
BEGIN
  IF EXISTS (
    SELECT 1 FROM pg_catalog.pg_class AS c
    JOIN pg_catalog.pg_namespace AS n ON n.oid=c.relnamespace
    CROSS JOIN LATERAL pg_catalog.aclexplode(
      COALESCE(c.relacl,pg_catalog.acldefault('r',c.relowner))) AS a
    WHERE n.nspname='base2_preview_fence_private'
      AND c.relname IN ('local_mfa_family','local_pilot','local_worker')
      AND a.grantee<>c.relowner
  ) OR EXISTS (
    SELECT 1 FROM pg_catalog.pg_proc AS p
    CROSS JOIN LATERAL pg_catalog.aclexplode(
      COALESCE(p.proacl,pg_catalog.acldefault('f',p.proowner))) AS a
    WHERE p.oid='base2_preview_fence_private.retire_local_once()'::pg_catalog.regprocedure
      AND a.grantee<>p.proowner
  ) THEN RAISE EXCEPTION 'local_preview_private_acl_unexpected'; END IF;
END
$acl$;
COMMIT;
