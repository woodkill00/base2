-- Owned disposable DB only. No general writes or application-role escalation.
DO $$
BEGIN
    IF current_database() <> 'base2_e2e_leads_compose' OR current_user <> 'm3_owner' THEN
        RAISE EXCEPTION 'fixture_database_scope';
    END IF;
END $$;
CREATE ROLE m3_preview_ro LOGIN PASSWORD '__READ_PASS__';
CREATE ROLE m3_preview_mutator LOGIN PASSWORD '__MUTATE_PASS__';
GRANT CONNECT ON DATABASE base2_e2e_leads_compose TO m3_preview_ro, m3_preview_mutator;
GRANT USAGE ON SCHEMA public TO m3_preview_ro, m3_preview_mutator;
GRANT SELECT (tenant_id) ON api_identity_organizations TO m3_preview_ro;
GRANT SELECT (adapter, attempts, delivered_at, status, submission_id)
    ON sitecontent_formdeliveryoutbox TO m3_preview_ro;
GRANT SELECT (to_email) ON api_email_outbox TO m3_preview_ro;
GRANT SELECT (id, tenant_id, name) ON api_identity_organizations TO m3_preview_mutator;
GRANT SELECT (id, email, display_name) ON api_auth_users TO m3_preview_mutator;
GRANT SELECT (organization_id, user_id, role, status), UPDATE (status)
    ON api_identity_memberships TO m3_preview_mutator;
