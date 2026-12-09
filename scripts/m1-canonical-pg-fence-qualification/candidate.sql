-- PRIVATE REVIEW ONLY: transactional account + membership fence primitives.
-- No repository migration is wired, no role is granted, no authorization reader.
-- PostgreSQL 16/17 built-ins only. Install only by a reviewed schema owner.
BEGIN;
CREATE SCHEMA base2_preview_fence_private;
REVOKE ALL ON SCHEMA base2_preview_fence_private FROM PUBLIC;

CREATE SEQUENCE base2_preview_fence_private.generation AS bigint NO CYCLE;
CREATE TABLE base2_preview_fence_private.control (
  singleton boolean PRIMARY KEY CHECK (singleton),
  enabled boolean NOT NULL DEFAULT false,
  local_incarnation uuid NOT NULL,
  key_bytes bytea NOT NULL CHECK (pg_catalog.octet_length(key_bytes) = 32)
);
INSERT INTO base2_preview_fence_private.control(singleton,enabled,local_incarnation,key_bytes)
VALUES (
  true,false,pg_catalog.gen_random_uuid(),
  pg_catalog.uuid_send(pg_catalog.gen_random_uuid()) ||
  pg_catalog.uuid_send(pg_catalog.gen_random_uuid())
);
CREATE TABLE base2_preview_fence_private.fence (
  kind smallint NOT NULL CHECK (kind IN (1,2)),
  scope_key bytea NOT NULL CHECK (pg_catalog.octet_length(scope_key) = 32),
  generation bigint NOT NULL CHECK (generation > 0),
  PRIMARY KEY (kind,scope_key)
);

-- Read a protected policy row with a share lock. If an old REPEATABLE READ
-- mutation spans explicit activation this either sees the current unchanged
-- row or serializes/aborts; it cannot silently write under a stale enabled flag.
CREATE FUNCTION base2_preview_fence_private.observed_key()
RETURNS bytea
LANGUAGE sql VOLATILE
SET search_path = pg_catalog
AS $sql$
  SELECT CASE WHEN enabled THEN key_bytes ELSE NULL END
  FROM base2_preview_fence_private.control
  WHERE singleton
  FOR SHARE
$sql$;

-- RFC 2104 HMAC-SHA-256 using core SHA-256; fixed 32-byte private key and
-- disjoint fixed-width typed UUID domains. This is an opaque index key,
-- not a session credential or an authentication protocol.
CREATE FUNCTION base2_preview_fence_private.scope_key(
  secret bytea, dimension smallint, a uuid, b uuid DEFAULT NULL
) RETURNS bytea
LANGUAGE plpgsql IMMUTABLE
SET search_path = pg_catalog
AS $fn$
DECLARE
  message bytea;
  inner_pad bytea := pg_catalog.decode(pg_catalog.repeat('36',64),'hex');
  outer_pad bytea := pg_catalog.decode(pg_catalog.repeat('5c',64),'hex');
  i integer;
BEGIN
  IF secret IS NULL OR pg_catalog.octet_length(secret) <> 32 OR a IS NULL THEN
    RAISE EXCEPTION 'invalid preview fence key input';
  END IF;
  IF dimension = 1 AND b IS NULL THEN
    message := pg_catalog.decode('01','hex') || pg_catalog.uuid_send(a);
  ELSIF dimension = 2 AND b IS NOT NULL THEN
    message := pg_catalog.decode('02','hex') ||
               pg_catalog.uuid_send(a) || pg_catalog.uuid_send(b);
  ELSE
    RAISE EXCEPTION 'invalid preview fence scope';
  END IF;
  FOR i IN 0..31 LOOP
    inner_pad := pg_catalog.set_byte(inner_pad,i,54 # pg_catalog.get_byte(secret,i));
    outer_pad := pg_catalog.set_byte(outer_pad,i,92 # pg_catalog.get_byte(secret,i));
  END LOOP;
  RETURN pg_catalog.sha256(outer_pad || pg_catalog.sha256(inner_pad || message));
END
$fn$;

-- Stamp at actual row mutation, after any conflicting row lock, matching
-- the prior native lifecycle prototype. Speculative INSERT gaps are fine.
CREATE FUNCTION base2_preview_fence_private.stamp_fence_epoch() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog
AS $fn$
BEGIN
  IF TG_OP = 'UPDATE' THEN
    IF (OLD.kind,OLD.scope_key) IS DISTINCT FROM (NEW.kind,NEW.scope_key) THEN
      RAISE EXCEPTION 'preview fence identity is immutable';
    END IF;
  END IF;
  NEW.generation := pg_catalog.nextval('base2_preview_fence_private.generation'::pg_catalog.regclass);
  RETURN NEW;
END
$fn$;
CREATE TRIGGER stamp_preview_fence_epoch
BEFORE INSERT OR UPDATE ON base2_preview_fence_private.fence
FOR EACH ROW EXECUTE FUNCTION base2_preview_fence_private.stamp_fence_epoch();

-- Actions are private to the row triggers: 0=remove, 1=allocate/bump,
-- 2=bump existing account only. Factors may cascade after account deletion;
-- they must never recreate an absent account fence.
CREATE FUNCTION base2_preview_fence_private.change_fence(
  secret bytea, dimension smallint, a uuid, b uuid, operation integer
) RETURNS void
LANGUAGE plpgsql VOLATILE
SET search_path = pg_catalog
AS $fn$
DECLARE
  k bytea := base2_preview_fence_private.scope_key(secret,dimension,a,b);
BEGIN
  IF operation = 0 THEN
    DELETE FROM base2_preview_fence_private.fence WHERE kind=dimension AND scope_key=k;
  ELSIF operation = 1 THEN
    INSERT INTO base2_preview_fence_private.fence AS existing(kind,scope_key)
    VALUES (dimension,k)
    ON CONFLICT(kind,scope_key) DO UPDATE SET generation=existing.generation;
  ELSIF operation = 2 AND dimension = 1 THEN
    UPDATE base2_preview_fence_private.fence
    SET generation=generation
    WHERE kind=dimension AND scope_key=k;
  ELSE
    RAISE EXCEPTION 'invalid preview fence transition';
  END IF;
END
$fn$;

CREATE FUNCTION base2_preview_fence_private.account_changed() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog
AS $fn$
DECLARE
  s bytea := base2_preview_fence_private.observed_key();
BEGIN
  IF s IS NULL THEN RETURN NULL; END IF;
  IF TG_OP = 'DELETE' THEN
    PERFORM base2_preview_fence_private.change_fence(s,1::smallint,OLD.id,NULL,0);
  ELSIF TG_OP = 'INSERT' THEN
    PERFORM base2_preview_fence_private.change_fence(s,1::smallint,NEW.id,NULL,1);
  ELSIF OLD.id IS DISTINCT FROM NEW.id THEN
    PERFORM base2_preview_fence_private.change_fence(s,1::smallint,OLD.id,NULL,0);
    PERFORM base2_preview_fence_private.change_fence(s,1::smallint,NEW.id,NULL,1);
  ELSIF (OLD.email,OLD.password_hash,OLD.is_active,OLD.is_email_verified,OLD.locked_until)
    IS DISTINCT FROM (NEW.email,NEW.password_hash,NEW.is_active,NEW.is_email_verified,NEW.locked_until) THEN
    PERFORM base2_preview_fence_private.change_fence(s,1::smallint,NEW.id,NULL,1);
  END IF;
  RETURN NULL;
END
$fn$;

CREATE FUNCTION base2_preview_fence_private.membership_changed() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog
AS $fn$
DECLARE
  s bytea := base2_preview_fence_private.observed_key();
BEGIN
  IF s IS NULL THEN RETURN NULL; END IF;
  IF TG_OP = 'DELETE' THEN
    PERFORM base2_preview_fence_private.change_fence(s,2::smallint,OLD.organization_id,OLD.user_id,0);
  ELSIF TG_OP = 'INSERT' THEN
    PERFORM base2_preview_fence_private.change_fence(s,2::smallint,NEW.organization_id,NEW.user_id,1);
  ELSIF (OLD.organization_id,OLD.user_id) IS DISTINCT FROM (NEW.organization_id,NEW.user_id) THEN
    PERFORM base2_preview_fence_private.change_fence(s,2::smallint,OLD.organization_id,OLD.user_id,0);
    PERFORM base2_preview_fence_private.change_fence(s,2::smallint,NEW.organization_id,NEW.user_id,1);
  ELSIF (OLD.role,OLD.status) IS DISTINCT FROM (NEW.role,NEW.status) THEN
    PERFORM base2_preview_fence_private.change_fence(s,2::smallint,NEW.organization_id,NEW.user_id,1);
  END IF;
  RETURN NULL;
END
$fn$;

CREATE FUNCTION base2_preview_fence_private.auth_state_changed() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog
AS $fn$
DECLARE
  s bytea := base2_preview_fence_private.observed_key();
  old_user uuid;
  new_user uuid;
  affected uuid;
BEGIN
  IF s IS NULL THEN RETURN NULL; END IF;

  IF TG_TABLE_SCHEMA <> 'public' THEN
    RAISE EXCEPTION 'invalid preview fence trigger source';
  ELSIF TG_TABLE_NAME = 'api_identity_authenticators' THEN
    IF TG_OP = 'DELETE' THEN
      IF OLD.is_active THEN old_user := OLD.user_id; END IF;
    ELSIF TG_OP = 'INSERT' THEN
      IF NEW.is_active THEN new_user := NEW.user_id; END IF;
    ELSIF (OLD.is_active OR NEW.is_active) AND
      (OLD.id,OLD.user_id,OLD.kind,OLD.credential_id,OLD.secret_ciphertext,OLD.is_active)
      IS DISTINCT FROM (NEW.id,NEW.user_id,NEW.kind,NEW.credential_id,NEW.secret_ciphertext,NEW.is_active) THEN
      IF OLD.is_active THEN old_user := OLD.user_id; END IF;
      IF NEW.is_active THEN new_user := NEW.user_id; END IF;
    END IF;
  ELSIF TG_TABLE_NAME = 'api_identity_recovery_codes' THEN
    IF TG_OP = 'DELETE' THEN
      old_user := OLD.user_id;
    ELSIF TG_OP = 'INSERT' THEN
      new_user := NEW.user_id;
    ELSIF (OLD.id,OLD.user_id,OLD.code_hash) IS DISTINCT FROM (NEW.id,NEW.user_id,NEW.code_hash)
      OR (OLD.used_at IS NOT NULL AND NEW.used_at IS NULL) THEN
      -- Normal one-way redemption is not a factor-set rotation. Restoring
      -- ability to use a previously consumed code *is* a fence event.
      old_user := OLD.user_id; new_user := NEW.user_id;
    END IF;
  ELSIF TG_TABLE_NAME = 'api_auth_oauth_accounts' THEN
    IF TG_OP = 'DELETE' THEN
      old_user := OLD.user_id;
    ELSIF TG_OP = 'INSERT' THEN
      new_user := NEW.user_id;
    ELSIF (OLD.id,OLD.user_id,OLD.provider,OLD.provider_account_id,OLD.email)
      IS DISTINCT FROM (NEW.id,NEW.user_id,NEW.provider,NEW.provider_account_id,NEW.email) THEN
      old_user := OLD.user_id; new_user := NEW.user_id;
    END IF;
  ELSE
    RAISE EXCEPTION 'invalid preview fence trigger source';
  END IF;

  -- Stable per-statement row order when a factor moves between subjects.
  FOR affected IN SELECT DISTINCT ids.id
    FROM pg_catalog.unnest(ARRAY[old_user,new_user]::uuid[]) AS ids(id)
    WHERE ids.id IS NOT NULL ORDER BY ids.id
  LOOP
    PERFORM base2_preview_fence_private.change_fence(s,1::smallint,affected,NULL,2);
  END LOOP;
  RETURN NULL;
END
$fn$;

CREATE TRIGGER base2_preview_fence_account
AFTER INSERT OR UPDATE OR DELETE ON public.api_auth_users
FOR EACH ROW EXECUTE FUNCTION base2_preview_fence_private.account_changed();
ALTER TABLE public.api_auth_users DISABLE TRIGGER base2_preview_fence_account;

CREATE TRIGGER base2_preview_fence_membership
AFTER INSERT OR UPDATE OR DELETE ON public.api_identity_memberships
FOR EACH ROW EXECUTE FUNCTION base2_preview_fence_private.membership_changed();
ALTER TABLE public.api_identity_memberships DISABLE TRIGGER base2_preview_fence_membership;

CREATE TRIGGER base2_preview_fence_authenticator
AFTER INSERT OR UPDATE OR DELETE ON public.api_identity_authenticators
FOR EACH ROW EXECUTE FUNCTION base2_preview_fence_private.auth_state_changed();
ALTER TABLE public.api_identity_authenticators DISABLE TRIGGER base2_preview_fence_authenticator;

CREATE TRIGGER base2_preview_fence_recovery
AFTER INSERT OR UPDATE OR DELETE ON public.api_identity_recovery_codes
FOR EACH ROW EXECUTE FUNCTION base2_preview_fence_private.auth_state_changed();
ALTER TABLE public.api_identity_recovery_codes DISABLE TRIGGER base2_preview_fence_recovery;

CREATE TRIGGER base2_preview_fence_oauth
AFTER INSERT OR UPDATE OR DELETE ON public.api_auth_oauth_accounts
FOR EACH ROW EXECUTE FUNCTION base2_preview_fence_private.auth_state_changed();
ALTER TABLE public.api_auth_oauth_accounts DISABLE TRIGGER base2_preview_fence_oauth;

REVOKE ALL ON ALL FUNCTIONS IN SCHEMA base2_preview_fence_private FROM PUBLIC;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA base2_preview_fence_private FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA base2_preview_fence_private FROM PUBLIC;

-- A migration owner's ALTER DEFAULT PRIVILEGES can silently add explicit
-- grants when objects are created. Abort this entire private install instead
-- of broadening access or editing pre-existing defaults/other-role grants.
DO $acl$
BEGIN
  IF EXISTS (
       SELECT 1 FROM pg_catalog.pg_namespace n
       CROSS JOIN LATERAL pg_catalog.aclexplode(n.nspacl) item
       WHERE n.nspname='base2_preview_fence_private' AND item.grantee<>n.nspowner
     ) OR EXISTS (
       SELECT 1 FROM pg_catalog.pg_proc p
       JOIN pg_catalog.pg_namespace n ON n.oid=p.pronamespace
       CROSS JOIN LATERAL pg_catalog.aclexplode(COALESCE(p.proacl,
           pg_catalog.acldefault('f',p.proowner))) item
       WHERE n.nspname='base2_preview_fence_private' AND item.grantee<>p.proowner
     ) OR EXISTS (
       SELECT 1 FROM pg_catalog.pg_class c
       JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
       CROSS JOIN LATERAL pg_catalog.aclexplode(COALESCE(c.relacl,
           pg_catalog.acldefault((CASE WHEN c.relkind='S' THEN 's' ELSE 'r' END)::"char",c.relowner))) item
       WHERE n.nspname='base2_preview_fence_private' AND c.relkind IN ('r','S')
         AND item.grantee<>c.relowner
     ) THEN
    RAISE EXCEPTION 'private preview fence installation inherited an unexpected ACL';
  END IF;
END
$acl$;
COMMIT;
