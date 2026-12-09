-- ONLY inside disposable PG17.12 projection after known 42501 was reproduced.
-- No observer/definer/application grants. Adds SELECT on two named columns
-- for the individual synthetic mutator, restricted by the existing FORCE RLS.
BEGIN;
DO $gate$
BEGIN
  IF current_user<>'m1_fence_bootstrap'
    OR current_database()<>'base2_m1_fence_disposable'
    OR inet_server_addr() IS NOT NULL
    OR current_setting('server_version_num')::int<>170012
    OR NOT EXISTS(SELECT 1 FROM pg_class c
                  WHERE c.oid='public.api_identity_organizations'::regclass
                    AND c.relrowsecurity AND c.relforcerowsecurity)
    OR has_any_column_privilege('m1_fence_disposable','public.api_identity_organizations','SELECT')
    OR NOT EXISTS(SELECT 1 FROM pg_roles r WHERE r.rolname='m1_fence_disposable'
                  AND r.rolcanlogin AND NOT (r.rolsuper OR r.rolbypassrls OR r.rolinherit
                    OR r.rolcreatedb OR r.rolcreaterole OR r.rolreplication)
                  AND NOT EXISTS(SELECT 1 FROM pg_auth_members g WHERE g.member=r.oid))
  THEN RAISE EXCEPTION 'synthetic_mutator_org_guard'; END IF;
END
$gate$;
GRANT SELECT (id,tenant_id) ON public.api_identity_organizations TO m1_fence_disposable;
CREATE POLICY projection_mutator_org_select ON public.api_identity_organizations
  FOR SELECT TO m1_fence_disposable
  USING (id='00000000-0000-0000-0000-0000000000a1'::uuid AND tenant_id='scope-a');
COMMIT;
