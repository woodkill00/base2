-- Disposable projection only; never apply to application DBs.
BEGIN;
DO $only$
BEGIN
  IF current_user<>'m1_fence_bootstrap' OR current_database()<>'base2_m1_fence_disposable'
     OR inet_server_addr() IS NOT NULL
     OR current_setting('server_version_num')::int<>170012
     OR to_regclass('public.api_identity_memberships') IS NOT NULL
     OR to_regclass('public.sitecontent_sitewizardattempt') IS NOT NULL THEN
    RAISE EXCEPTION 'projection_database_guard';
  END IF;
END
$only$;

CREATE ROLE m1_read_projection_owner NOLOGIN NOINHERIT NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE NOREPLICATION;
CREATE ROLE m1_read_projection_reader LOGIN NOINHERIT NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE NOREPLICATION;
CREATE ROLE m1_read_projection_api LOGIN NOINHERIT NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE NOREPLICATION;
CREATE ROLE m1_read_projection_workspace LOGIN NOINHERIT NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE NOREPLICATION;
-- No role membership, passwords, user changes, existing auth paths or hba changes.
CREATE SCHEMA m1_read_projection;
REVOKE ALL ON SCHEMA m1_read_projection FROM PUBLIC;
CREATE TYPE m1_read_projection.verdict AS ENUM ('matched','denied','unavailable');

CREATE TABLE public.api_identity_organizations (id uuid PRIMARY KEY,tenant_id text UNIQUE NOT NULL);
CREATE TABLE public.api_identity_memberships (
  organization_id uuid NOT NULL REFERENCES public.api_identity_organizations(id),
  user_id uuid NOT NULL,role text NOT NULL,status text NOT NULL,
  PRIMARY KEY (organization_id,user_id)
);
CREATE TABLE public.sitecontent_sitewizardattempt (
  id uuid PRIMARY KEY,site_id text NOT NULL,actor_id uuid NOT NULL,
  source_commit text NOT NULL,profile_id text NOT NULL,
  status text NOT NULL,revision int NOT NULL,expires_at timestamptz NOT NULL
);
ALTER TABLE public.api_identity_organizations ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.api_identity_organizations FORCE ROW LEVEL SECURITY;
ALTER TABLE public.api_identity_memberships ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.api_identity_memberships FORCE ROW LEVEL SECURITY;
ALTER TABLE public.sitecontent_sitewizardattempt ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.sitecontent_sitewizardattempt FORCE ROW LEVEL SECURITY;

-- Exact policy CONDITIONS projected from 0032 (role literal + tenant/EXISTS)
-- and 0036 (TO workspace + tenant and actor); no statement claimed as migration.
CREATE POLICY api_runtime_tenant_scope ON public.api_identity_organizations
  FOR SELECT USING (current_user='m1_read_projection_api' AND tenant_id=current_setting('app.tenant_id',true));
CREATE POLICY api_runtime_tenant_scope ON public.api_identity_memberships
  FOR SELECT USING (current_user='m1_read_projection_api' AND EXISTS (
    SELECT 1 FROM public.api_identity_organizations AS o
    WHERE o.id=api_identity_memberships.organization_id AND o.tenant_id=current_setting('app.tenant_id',true)
  ));
CREATE POLICY site_wizard_read ON public.sitecontent_sitewizardattempt
  FOR SELECT TO m1_read_projection_workspace USING (
    site_id=current_setting('app.tenant_id',true) AND actor_id::text=current_setting('app.site_wizard_actor',true)
  );
GRANT SELECT (id,tenant_id) ON public.api_identity_organizations TO m1_read_projection_api;
GRANT SELECT (organization_id,user_id,role,status) ON public.api_identity_memberships TO m1_read_projection_api;
GRANT SELECT (id,site_id,actor_id,source_commit,profile_id,status,revision,expires_at)
  ON public.sitecontent_sitewizardattempt TO m1_read_projection_workspace;

CREATE TABLE m1_read_projection.control (
  singleton boolean PRIMARY KEY CHECK(singleton),
  enabled boolean NOT NULL DEFAULT false,
  epoch uuid NOT NULL
);
CREATE TABLE m1_read_projection.slot (
  epoch uuid NOT NULL,
  reader_oid oid NOT NULL,
  database_oid oid NOT NULL,
  backend integer NOT NULL,
  transaction_id xid8 NOT NULL,
  permit_digest bytea NOT NULL CHECK(octet_length(permit_digest)=32),
  organization_id uuid NOT NULL,
  tenant_id text NOT NULL,
  actor_id uuid NOT NULL,
  attempt_id uuid NOT NULL,
  browser_context uuid NOT NULL,
  expected_commit text NOT NULL CHECK(expected_commit ~ '^[a-f0-9]{40}$'),
  expected_profile text NOT NULL,
  created_at timestamptz NOT NULL,
  expires_at timestamptz NOT NULL,
  CHECK(expires_at>created_at AND expires_at<=created_at+interval '2 seconds'),
  PRIMARY KEY(epoch,reader_oid,database_oid,backend,transaction_id)
);
REVOKE ALL ON ALL TABLES IN SCHEMA m1_read_projection FROM PUBLIC;
-- Confined owner-only synthetic provisioner below. No production sealer.
GRANT USAGE ON SCHEMA m1_read_projection TO m1_read_projection_owner,m1_read_projection_reader;
GRANT SELECT ON m1_read_projection.control,m1_read_projection.slot TO m1_read_projection_owner;
REVOKE ALL ON TYPE m1_read_projection.verdict FROM PUBLIC;
GRANT USAGE ON TYPE m1_read_projection.verdict TO m1_read_projection_owner,m1_read_projection_reader;

CREATE FUNCTION m1_read_projection.current_slot()
RETURNS SETOF m1_read_projection.slot
LANGUAGE sql STABLE SECURITY INVOKER SET search_path=pg_catalog SET row_security=on AS $s$
  SELECT s.*
  FROM m1_read_projection.slot s JOIN m1_read_projection.control c ON c.singleton AND c.enabled AND c.epoch=s.epoch
  WHERE session_user='m1_read_projection_reader' AND current_user='m1_read_projection_owner'
    AND inet_server_addr() IS NULL AND inet_client_addr() IS NULL
    AND NOT pg_is_in_recovery()
    AND current_setting('transaction_isolation')='read committed'
    AND current_setting('transaction_read_only')='on'
    AND s.reader_oid=session_user::pg_catalog.regrole::oid
    AND s.database_oid=(SELECT oid FROM pg_catalog.pg_database WHERE datname=current_database())
    AND s.backend=pg_backend_pid()
    AND s.transaction_id=pg_current_xact_id_if_assigned()
    AND s.created_at<=statement_timestamp() AND s.expires_at>statement_timestamp()
$s$;
REVOKE ALL ON FUNCTION m1_read_projection.current_slot() FROM PUBLIC;
ALTER FUNCTION m1_read_projection.current_slot() OWNER TO m1_read_projection_owner;

-- Proposed new reader policies, private projection only. No user GUC in these predicates.
CREATE POLICY m1_cap_org ON public.api_identity_organizations FOR SELECT TO m1_read_projection_owner
 USING (EXISTS (SELECT 1 FROM m1_read_projection.current_slot() AS s
  WHERE s.organization_id=api_identity_organizations.id AND s.tenant_id=api_identity_organizations.tenant_id));
CREATE POLICY m1_cap_member ON public.api_identity_memberships FOR SELECT TO m1_read_projection_owner
 USING (EXISTS (SELECT 1 FROM m1_read_projection.current_slot() AS s
  WHERE s.organization_id=api_identity_memberships.organization_id AND s.actor_id=api_identity_memberships.user_id
    AND api_identity_memberships.role='owner' AND api_identity_memberships.status='active'));
CREATE POLICY m1_cap_attempt ON public.sitecontent_sitewizardattempt FOR SELECT TO m1_read_projection_owner
 USING (EXISTS (SELECT 1 FROM m1_read_projection.current_slot() AS s
  WHERE s.attempt_id=sitecontent_sitewizardattempt.id AND s.actor_id=sitecontent_sitewizardattempt.actor_id
    AND s.tenant_id=sitecontent_sitewizardattempt.site_id));
GRANT SELECT (id,tenant_id) ON public.api_identity_organizations TO m1_read_projection_owner;
GRANT SELECT (organization_id,user_id,role,status) ON public.api_identity_memberships TO m1_read_projection_owner;
GRANT SELECT (id,site_id,actor_id,source_commit,profile_id,status,revision,expires_at)
  ON public.sitecontent_sitewizardattempt TO m1_read_projection_owner;

CREATE FUNCTION m1_read_projection.observe(opaque_permit uuid)
RETURNS m1_read_projection.verdict
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog SET row_security=on AS $o$
DECLARE bound m1_read_projection.slot%ROWTYPE;
BEGIN
  IF NOT row_security_active('public.api_identity_organizations'::regclass)
     OR NOT row_security_active('public.api_identity_memberships'::regclass)
     OR NOT row_security_active('public.sitecontent_sitewizardattempt'::regclass)
  THEN RETURN 'unavailable'; END IF;
  SELECT * INTO bound FROM m1_read_projection.current_slot();
  IF NOT FOUND OR opaque_permit IS NULL OR sha256(uuid_send(opaque_permit))<>bound.permit_digest
    THEN RETURN 'denied'; END IF;
  IF EXISTS (
    SELECT 1 FROM public.api_identity_organizations o
    JOIN public.api_identity_memberships m ON m.organization_id=o.id AND m.user_id=bound.actor_id
      AND m.role='owner' AND m.status='active'
    JOIN public.sitecontent_sitewizardattempt a ON a.site_id=o.tenant_id AND a.actor_id=m.user_id
    WHERE o.id=bound.organization_id AND o.tenant_id=bound.tenant_id AND a.id=bound.attempt_id
      AND a.source_commit=bound.expected_commit AND a.profile_id=bound.expected_profile
      AND a.status='generated' AND a.revision=3 AND a.expires_at>statement_timestamp()
  ) THEN RETURN 'matched'; END IF;
  RETURN 'denied';
EXCEPTION WHEN insufficient_privilege OR undefined_table THEN RETURN 'unavailable';
END
$o$;
REVOKE ALL ON FUNCTION m1_read_projection.observe(uuid) FROM PUBLIC;
ALTER FUNCTION m1_read_projection.observe(uuid) OWNER TO m1_read_projection_owner;
GRANT EXECUTE ON FUNCTION m1_read_projection.observe(uuid) TO m1_read_projection_reader;

-- Test-only sealer/mutator, separate from the evaluated reader; no product analogue.
GRANT USAGE ON SCHEMA m1_read_projection TO m1_fence_disposable;
GRANT SELECT (singleton,epoch), UPDATE (enabled,epoch) ON m1_read_projection.control TO m1_fence_disposable;
GRANT INSERT ON m1_read_projection.slot TO m1_fence_disposable;
GRANT SELECT (organization_id,user_id), UPDATE (status) ON public.api_identity_memberships TO m1_fence_disposable;
CREATE POLICY projection_mutator_select ON public.api_identity_memberships FOR SELECT TO m1_fence_disposable
  USING (organization_id='00000000-0000-0000-0000-0000000000a1'::uuid AND user_id='00000000-0000-0000-0000-0000000000a2'::uuid);
CREATE POLICY projection_mutator_update ON public.api_identity_memberships FOR UPDATE TO m1_fence_disposable
  USING (organization_id='00000000-0000-0000-0000-0000000000a1'::uuid AND user_id='00000000-0000-0000-0000-0000000000a2'::uuid)
  WITH CHECK (organization_id='00000000-0000-0000-0000-0000000000a1'::uuid AND user_id='00000000-0000-0000-0000-0000000000a2'::uuid);

INSERT INTO m1_read_projection.control(singleton,epoch) VALUES (true,'00000000-0000-0000-0000-0000000000e1');
INSERT INTO public.api_identity_organizations VALUES
 ('00000000-0000-0000-0000-0000000000a1','scope-a'),
 ('00000000-0000-0000-0000-0000000000b1','scope-b'),
 ('00000000-0000-0000-0000-0000000000c1','unrelated');
INSERT INTO public.api_identity_memberships VALUES
 ('00000000-0000-0000-0000-0000000000a1','00000000-0000-0000-0000-0000000000a2','owner','active'),
 ('00000000-0000-0000-0000-0000000000b1','00000000-0000-0000-0000-0000000000b2','owner','active'),
 ('00000000-0000-0000-0000-0000000000c1','00000000-0000-0000-0000-0000000000c2','admin','active');
INSERT INTO public.sitecontent_sitewizardattempt VALUES
 ('00000000-0000-0000-0000-0000000000a3','scope-a','00000000-0000-0000-0000-0000000000a2',repeat('a',40),'synthetic-a','generated',3,statement_timestamp()+interval '10 minutes'),
 ('00000000-0000-0000-0000-0000000000b3','scope-b','00000000-0000-0000-0000-0000000000b2',repeat('b',40),'synthetic-b','generated',3,statement_timestamp()+interval '10 minutes'),
 ('00000000-0000-0000-0000-0000000000c3','unrelated','00000000-0000-0000-0000-0000000000c2',repeat('c',40),'unrelated-c','generated',3,statement_timestamp()+interval '10 minutes');
COMMIT;
