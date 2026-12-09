-- REVIEW ONLY. Confined PostgreSQL fixture; apply exact 001/004/005 source first.
-- Run after the separately reviewed draft install in the owned synthetic DB.
\set ON_ERROR_STOP on
BEGIN;
DO $guard$
BEGIN
  IF pg_catalog.current_database() <> 'base2_m1_fence_disposable'
     OR current_user <> 'm1_fence_disposable'
     OR (pg_catalog.inet_server_addr() IS NOT NULL
         AND pg_catalog.inet_server_addr() <> '127.0.0.1'::inet)
     OR EXISTS (SELECT 1 FROM public.api_auth_users)
     OR EXISTS (SELECT 1 FROM public.api_identity_organizations)
     OR EXISTS (SELECT 1 FROM base2_preview_fence_private.control WHERE enabled)
     OR EXISTS (SELECT 1 FROM base2_preview_fence_private.fence) THEN
    RAISE EXCEPTION 'not the empty owned disposable fence fixture';
  END IF;
END
$guard$;

CREATE FUNCTION pg_temp.must(condition boolean, code text) RETURNS void
LANGUAGE plpgsql SET search_path = pg_catalog
AS $f$
BEGIN
  IF condition IS DISTINCT FROM true THEN RAISE EXCEPTION 'fence fixture: %',code; END IF;
END
$f$;
CREATE FUNCTION pg_temp.gen(dimension smallint,a uuid,b uuid DEFAULT NULL) RETURNS bigint
LANGUAGE sql SECURITY INVOKER SET search_path = pg_catalog
AS $f$
  SELECT f.generation
  FROM base2_preview_fence_private.control c
  JOIN base2_preview_fence_private.fence f ON f.kind=dimension
    AND f.scope_key=base2_preview_fence_private.scope_key(c.key_bytes,dimension,a,b)
  WHERE c.singleton
$f$;

SELECT pg_temp.must(
  base2_preview_fence_private.scope_key(pg_catalog.decode('000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f','hex'),1::smallint,
      '00000000-0000-0000-0000-000000000101'::uuid,NULL)
    = pg_catalog.decode('953691a265284f34ae2c1cbf0a619aadc51817e67e87b48c0282f02e1ba347f8','hex'),'hmac_account_vector'
);
SELECT pg_temp.must(
  base2_preview_fence_private.scope_key(pg_catalog.decode('000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f','hex'),2::smallint,
      '00000000-0000-0000-0000-000000000201'::uuid,'00000000-0000-0000-0000-000000000101'::uuid)
    = pg_catalog.decode('e81d7a5dec4436b2fad6dab24f7f2d3d6a271407b27b0dcb709e3d0f35f8e70e','hex'),'hmac_membership_vector'
);
SELECT pg_temp.must(NOT EXISTS(
  SELECT 1 FROM pg_catalog.pg_namespace n
  CROSS JOIN LATERAL pg_catalog.aclexplode(n.nspacl) AS item WHERE n.nspname='base2_preview_fence_private' AND item.grantee=0
),'no_public_schema_acl');
SELECT pg_temp.must(NOT EXISTS(
  SELECT 1 FROM pg_catalog.pg_proc p
  JOIN pg_catalog.pg_namespace n ON n.oid=p.pronamespace
  CROSS JOIN LATERAL pg_catalog.aclexplode(COALESCE(p.proacl,pg_catalog.acldefault('f',p.proowner))) AS item
  WHERE n.nspname='base2_preview_fence_private' AND item.grantee=0
),'no_public_function_acl');
SELECT pg_temp.must(NOT EXISTS(
  SELECT 1 FROM pg_catalog.pg_class c
  JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
  CROSS JOIN LATERAL pg_catalog.aclexplode(COALESCE(c.relacl,
     pg_catalog.acldefault((CASE WHEN c.relkind='S' THEN 's' ELSE 'r' END)::"char",c.relowner))) item
  WHERE n.nspname='base2_preview_fence_private' AND c.relkind IN ('r','S') AND item.grantee=0
),'no_public_table_or_sequence_acl');

-- Pre-existing fixture identities under the unchanged default-disabled path.
INSERT INTO public.api_auth_users(id,email,password_hash,is_email_verified) VALUES
 ('00000000-0000-0000-0000-000000000101','fixture-a@example.invalid','fixture-hash-a',true),
 ('00000000-0000-0000-0000-000000000102','fixture-b@example.invalid','fixture-hash-b',true);
INSERT INTO public.api_identity_organizations(id,tenant_id,name) VALUES
 ('00000000-0000-0000-0000-000000000201','fence-fixture-a','Synthetic A'),
 ('00000000-0000-0000-0000-000000000202','fence-fixture-b','Synthetic B');
INSERT INTO public.api_identity_memberships(organization_id,user_id,role,status) VALUES
 ('00000000-0000-0000-0000-000000000201','00000000-0000-0000-0000-000000000101','owner','active'),
 ('00000000-0000-0000-0000-000000000202','00000000-0000-0000-0000-000000000101','owner','active');
SELECT pg_temp.must(NOT EXISTS (SELECT 1 FROM base2_preview_fence_private.fence),'disabled_is_inert');

-- Fixture only: hold all canonical tables before toggling anything; no
-- backfill, no broad RLS/grant/role modification. Reliant on this DB guard.
LOCK TABLE public.api_auth_users, public.api_identity_memberships,
  public.api_identity_authenticators, public.api_identity_recovery_codes,
  public.api_auth_oauth_accounts IN ACCESS EXCLUSIVE MODE;
UPDATE base2_preview_fence_private.control
  SET enabled=true, local_incarnation=pg_catalog.gen_random_uuid(),
      key_bytes=pg_catalog.uuid_send(pg_catalog.gen_random_uuid()) ||
                pg_catalog.uuid_send(pg_catalog.gen_random_uuid())
  WHERE singleton;
ALTER TABLE public.api_auth_users ENABLE TRIGGER base2_preview_fence_account;
ALTER TABLE public.api_identity_memberships ENABLE TRIGGER base2_preview_fence_membership;
ALTER TABLE public.api_identity_authenticators ENABLE TRIGGER base2_preview_fence_authenticator;
ALTER TABLE public.api_identity_recovery_codes ENABLE TRIGGER base2_preview_fence_recovery;
ALTER TABLE public.api_auth_oauth_accounts ENABLE TRIGGER base2_preview_fence_oauth;

DO $cases$
DECLARE
  account_a uuid := '00000000-0000-0000-0000-000000000101';
  account_b uuid := '00000000-0000-0000-0000-000000000102';
  org_a uuid := '00000000-0000-0000-0000-000000000201';
  org_b uuid := '00000000-0000-0000-0000-000000000202';
  factor uuid := '00000000-0000-0000-0000-000000000301';
  recovery uuid := '00000000-0000-0000-0000-000000000302';
  oauth uuid := '00000000-0000-0000-0000-000000000303';
  f bigint;
  sibling bigint;
  account_baseline bigint;
  restored bigint;
BEGIN
  PERFORM pg_temp.must(pg_temp.gen(1::smallint,account_a) IS NULL,'pre_optin_unknown_fails_closed');
  UPDATE public.api_auth_users SET password_hash='fixture-hash-reset' WHERE id=account_a;
  f := pg_temp.gen(1::smallint,account_a);
  PERFORM pg_temp.must(f>0,'account_mutation_allocated');
  UPDATE public.api_auth_users SET display_name='Visible fixture rename',failed_login_attempts=1 WHERE id=account_a;
  PERFORM pg_temp.must(pg_temp.gen(1::smallint,account_a)=f,'cosmetic_and_counter_do_not_fence');
  UPDATE public.api_auth_users SET password_hash='fixture-hash-a' WHERE id=account_a;
  PERFORM pg_temp.must(pg_temp.gen(1::smallint,account_a)>f,'restored_password_never_revives_epoch');
  f := pg_temp.gen(1::smallint,account_a);
  UPDATE public.api_auth_users SET is_active=false,is_email_verified=false WHERE id=account_a;
  PERFORM pg_temp.must(pg_temp.gen(1::smallint,account_a)>f,'inactive_unverified_fenced');
  f := pg_temp.gen(1::smallint,account_a);
  UPDATE public.api_auth_users SET is_active=true,is_email_verified=true WHERE id=account_a;
  PERFORM pg_temp.must(pg_temp.gen(1::smallint,account_a)>f,'account_reactivation_fresh_epoch');

  DELETE FROM public.api_identity_memberships WHERE organization_id IN (org_a,org_b) AND user_id=account_a;
  INSERT INTO public.api_identity_memberships(organization_id,user_id,role) VALUES
    (org_a,account_a,'owner'),(org_b,account_a,'owner');
  f := pg_temp.gen(2::smallint,org_a,account_a);
  sibling := pg_temp.gen(2::smallint,org_b,account_a);
  account_baseline := pg_temp.gen(1::smallint,account_a);
  UPDATE public.api_identity_memberships SET role='viewer',status='suspended'
    WHERE organization_id=org_a AND user_id=account_a;
  PERFORM pg_temp.must(pg_temp.gen(2::smallint,org_a,account_a)>f,'membership_demote_suspend');
  f := pg_temp.gen(2::smallint,org_a,account_a);
  UPDATE public.api_identity_memberships SET role='owner',status='active'
    WHERE organization_id=org_a AND user_id=account_a;
  PERFORM pg_temp.must(pg_temp.gen(2::smallint,org_a,account_a)>f,'membership_regrant_fresh');
  f := pg_temp.gen(2::smallint,org_a,account_a);
  DELETE FROM public.api_identity_memberships WHERE organization_id=org_a AND user_id=account_a;
  PERFORM pg_temp.must(pg_temp.gen(2::smallint,org_a,account_a) IS NULL,'membership_delete_removes_key');
  INSERT INTO public.api_identity_memberships(organization_id,user_id,role) VALUES (org_a,account_a,'owner');
  PERFORM pg_temp.must(pg_temp.gen(2::smallint,org_a,account_a)>f,'membership_reinsert_fresh');
  PERFORM pg_temp.must(pg_temp.gen(2::smallint,org_b,account_a)=sibling,'other_membership_unaffected');
  PERFORM pg_temp.must(pg_temp.gen(1::smallint,account_a)=account_baseline,'member_changes_do_not_overfence_account');

  f := pg_temp.gen(1::smallint,account_a);
  INSERT INTO public.api_identity_authenticators(id,user_id,kind,secret_ciphertext,is_active)
    VALUES(factor,account_a,'totp','synthetic-ciphertext-a',false);
  PERFORM pg_temp.must(pg_temp.gen(1::smallint,account_a)=f,'pending_factor_not_active');
  UPDATE public.api_identity_authenticators SET is_active=true WHERE id=factor;
  PERFORM pg_temp.must(pg_temp.gen(1::smallint,account_a)>f,'factor_activation_fences');
  f := pg_temp.gen(1::smallint,account_a);
  UPDATE public.api_identity_authenticators SET last_used_at=pg_catalog.clock_timestamp() WHERE id=factor;
  PERFORM pg_temp.must(pg_temp.gen(1::smallint,account_a)=f,'normal_factor_use_not_a_rotation');
  UPDATE public.api_identity_authenticators SET secret_ciphertext='synthetic-ciphertext-b' WHERE id=factor;
  PERFORM pg_temp.must(pg_temp.gen(1::smallint,account_a)>f,'factor_change_fences');
  f := pg_temp.gen(1::smallint,account_a);
  INSERT INTO public.api_identity_recovery_codes(id,user_id,code_hash) VALUES(recovery,account_a,'synthetic-code-hash');
  PERFORM pg_temp.must(pg_temp.gen(1::smallint,account_a)>f,'recovery_set_change_fences');
  f := pg_temp.gen(1::smallint,account_a);
  UPDATE public.api_identity_recovery_codes SET used_at=pg_catalog.clock_timestamp() WHERE id=recovery;
  PERFORM pg_temp.must(pg_temp.gen(1::smallint,account_a)=f,'recovery_consumption_not_a_rotation');
  UPDATE public.api_identity_recovery_codes SET used_at=NULL WHERE id=recovery;
  PERFORM pg_temp.must(pg_temp.gen(1::smallint,account_a)>f,'restored_recovery_fences');
  f := pg_temp.gen(1::smallint,account_a);
  INSERT INTO public.api_auth_oauth_accounts(id,user_id,provider,provider_account_id)
    VALUES(oauth,account_a,'fixture','synthetic-link');
  PERFORM pg_temp.must(pg_temp.gen(1::smallint,account_a)>f,'oauth_link_fences');
  f := pg_temp.gen(1::smallint,account_a);
  UPDATE public.api_auth_oauth_accounts SET provider_account_id='synthetic-link-rotated' WHERE id=oauth;
  PERFORM pg_temp.must(pg_temp.gen(1::smallint,account_a)>f,'oauth_rebind_fences');

  f := pg_temp.gen(1::smallint,account_a);
  BEGIN
    UPDATE public.api_auth_users SET locked_until=pg_catalog.clock_timestamp()+interval '5 minutes' WHERE id=account_a;
    PERFORM pg_temp.must(pg_temp.gen(1::smallint,account_a)>f,'lock_boundary_fenced');
    RAISE EXCEPTION USING ERRCODE='P0002', MESSAGE='fixture intentional rollback';
  EXCEPTION WHEN NO_DATA_FOUND THEN
    NULL;
  END;
  PERFORM pg_temp.must(pg_temp.gen(1::smallint,account_a)=f,'rollback_does_not_publish_epoch');

  UPDATE public.api_auth_users SET email='fixture-b-new@example.invalid' WHERE id=account_b;
  sibling := pg_temp.gen(1::smallint,account_b);
  DELETE FROM public.api_auth_users WHERE id=account_a;
  PERFORM pg_temp.must(pg_temp.gen(1::smallint,account_a) IS NULL,'account_delete_removes_key');
  PERFORM pg_temp.must(pg_temp.gen(2::smallint,org_a,account_a) IS NULL,'membership_cascade_removes_key');
  PERFORM pg_temp.must(pg_temp.gen(2::smallint,org_b,account_a) IS NULL,'second_cascade_removes_key');
  INSERT INTO public.api_auth_users(id,email,password_hash,is_email_verified) VALUES
    (account_a,'fixture-a@example.invalid','fixture-hash-a',true);
  restored := pg_temp.gen(1::smallint,account_a);
  PERFORM pg_temp.must(restored>f,'account_reinsert_fresh_epoch');
  PERFORM pg_temp.must(pg_temp.gen(1::smallint,account_b)=sibling,'other_account_unaffected');
END
$cases$;
ROLLBACK;
SELECT 'canonical_fence_fixture_single_session_controls_passed' AS verdict;
